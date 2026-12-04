"""Runtime proof that the app can use the historic-maps tools.

StdioMcpClient starts server/mcp_server.py as a child process and speaks MCP over its
stdin/stdout. DirectTools calls the same tool functions in-process; it exchanges no MCP
messages, and every result it returns says so. A failed stdio session is reported as a
failure. It never falls back to direct calls.
"""
import datetime
import json
import os
import queue
import subprocess
import sys
import threading

from . import mcp_server, tools

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLIENT_VERSION = "0.1.0"
EXPECTED_TOOLS = frozenset(tools.TOOLS)
MAX_LINE = 8 * 1024 * 1024
START_TIMEOUT = 10
CALL_TIMEOUT = 60


class McpError(Exception):
    """The MCP session failed or the server did not match what the app expects."""


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class StdioMcpClient:
    def __init__(self, command=None, cwd=ROOT, env=None):
        self.command = command or [sys.executable, "-E", "-m", "server.mcp_server"]
        self.cwd = cwd
        # The child gets no credentials: only what Python needs to start.
        self.env = env if env is not None else {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT")
                                                if k in os.environ}
        self.lock = threading.Lock()
        self.proc = None
        self.lines = None
        self.next_id = 1
        self.session = None

    def _start(self):
        try:
            self.proc = subprocess.Popen(self.command, cwd=self.cwd, env=self.env, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        except OSError:
            self.proc = None
            raise McpError("the MCP server process could not be started")
        self.lines = queue.Queue()
        threading.Thread(target=self._pump, args=(self.proc, self.lines), daemon=True).start()
        try:
            init = self._request("initialize", {
                "protocolVersion": mcp_server.SUPPORTED_VERSIONS[0], "capabilities": {},
                "clientInfo": {"name": "revenant-app", "version": CLIENT_VERSION}}, START_TIMEOUT)
            info = init.get("serverInfo") or {}
            version = init.get("protocolVersion")
            if info.get("name") != mcp_server.SERVER_NAME or version not in mcp_server.SUPPORTED_VERSIONS:
                raise McpError("the process did not identify as the historic-maps MCP server")
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            listed = self._request("tools/list", {}, START_TIMEOUT).get("tools")
            names = frozenset(t.get("name") for t in listed) if isinstance(listed, list) else None
            if names != EXPECTED_TOOLS:
                raise McpError("the MCP server lists unexpected tools")
        except McpError:
            self._stop()
            raise
        self.session = {"protocol_version": version, "server_name": info.get("name"),
                        "server_version": info.get("version"), "tools_listed": sorted(names)}

    @staticmethod
    def _pump(proc, lines):
        try:
            while True:
                line = proc.stdout.readline(MAX_LINE + 1)
                if not line or len(line) > MAX_LINE:
                    break
                lines.put(line)
        except (OSError, ValueError):
            pass
        lines.put(None)

    def _send(self, msg):
        try:
            self.proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except (OSError, ValueError):
            raise McpError("the MCP server closed its input")

    def _request(self, method, params, timeout):
        req_id = self.next_id
        self.next_id += 1
        self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        while True:
            try:
                line = self.lines.get(timeout=timeout)
            except queue.Empty:
                raise McpError("the MCP server did not answer in time")
            if line is None:
                raise McpError("the MCP server exited")
            try:
                msg = json.loads(line)
            except ValueError:
                raise McpError("the MCP server sent a message that is not JSON")
            if not isinstance(msg, dict) or msg.get("id") != req_id:
                continue
            if "error" in msg:
                err = msg["error"] if isinstance(msg["error"], dict) else {}
                raise McpError("the MCP server returned error %s" % err.get("code"))
            result = msg.get("result")
            if not isinstance(result, dict):
                raise McpError("the MCP server returned no result")
            return result

    def _stop(self):
        proc, self.proc, self.session = self.proc, None, None
        if proc is None:
            return
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        if proc.stdout:
            proc.stdout.close()

    def close(self):
        with self.lock:
            self._stop()

    def call(self, name, arguments, timeout=CALL_TIMEOUT):
        """Returns (tool result, proof). Tool-level failures raise McpToolFailure."""
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._stop()
                self._start()
            try:
                result = self._request("tools/call", {"name": name, "arguments": arguments}, timeout)
            except McpError:
                self._stop()
                raise
            session = dict(self.session)
        if result.get("isError"):
            content = result.get("content")
            text = content[0].get("text") if isinstance(content, list) and content and isinstance(content[0], dict) else None
            raise McpToolFailure(text if isinstance(text, str) else "tool failed", self._proof(name, session))
        data = result.get("structuredContent")
        if not isinstance(data, dict):
            raise McpError("the MCP server returned no structured result")
        return data, self._proof(name, session)

    @staticmethod
    def _proof(name, session):
        return {"transport": "stdio", "wire_protocol": True, "tool": name, "called_utc": _now(),
                "protocol_version": session["protocol_version"],
                "server": {"name": session["server_name"], "version": session["server_version"]},
                "tools_listed": session["tools_listed"],
                "note": "The app called this tool by exchanging MCP messages with a child process over stdio."}

    def describe(self):
        return {"transport": "stdio", "wire_protocol": True, "tools": sorted(EXPECTED_TOOLS)}


class McpToolFailure(Exception):
    def __init__(self, message, proof):
        super().__init__(message)
        self.proof = proof


class DirectTools:
    """Same tool functions, called in this process. No MCP messages are exchanged."""

    def __init__(self, fetch=tools.provider_fetch):
        self.fetch = fetch

    def call(self, name, arguments, timeout=None):
        proof = {"transport": "direct", "wire_protocol": False, "tool": name, "called_utc": _now(),
                 "protocol_version": None, "server": None, "tools_listed": sorted(EXPECTED_TOOLS),
                 "note": "The app called the tool function in its own process. No MCP messages were exchanged."}
        try:
            return tools.call(name, arguments, self.fetch), proof
        except tools.ToolError as e:
            raise McpToolFailure(str(e), proof)
        except ValueError:
            raise McpToolFailure("arguments are outside the supported range", proof)

    def close(self):
        pass

    def describe(self):
        return {"transport": "direct", "wire_protocol": False, "tools": sorted(EXPECTED_TOOLS)}
