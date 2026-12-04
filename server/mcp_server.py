"""Minimal Model Context Protocol server over stdio (newline-delimited JSON-RPC 2.0).

Run with: python3 -m server.mcp_server
Implements initialize, ping, tools/list and tools/call for the two read-only tools in
server/tools.py. Nothing but protocol messages is written to stdout.
"""
import json
import sys

from . import tools

SERVER_NAME = "revenant-historic-maps"
SERVER_VERSION = "0.1.0"
SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_LINE = 1024 * 1024

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL = -32700, -32600, -32601, -32602, -32603


def _error(req_id, code, message):
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


class McpServer:
    def __init__(self, fetch=tools.provider_fetch):
        self.fetch = fetch
        self.initialized = False

    def tool_list(self):
        return [{"name": name, "description": t["description"], "inputSchema": t["inputSchema"],
                 "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                                 "openWorldHint": True}}
                for name, t in tools.TOOLS.items()]

    def handle(self, msg):
        """Returns a response object, or None when no response is due."""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            if isinstance(msg, dict) and "method" not in msg and ("result" in msg or "error" in msg):
                return None
            return _error(msg.get("id") if isinstance(msg, dict) and isinstance(msg.get("id"), (int, str))
                          and not isinstance(msg.get("id"), bool) else None, INVALID_REQUEST, "invalid request")
        method, params = msg["method"], msg.get("params")
        req_id = msg.get("id")
        is_notification = "id" not in msg
        if not is_notification and (isinstance(req_id, bool) or not isinstance(req_id, (int, str))):
            return _error(None, INVALID_REQUEST, "id must be a string or integer")
        if is_notification:
            if method == "notifications/initialized":
                self.initialized = True
            return None
        if params is not None and not isinstance(params, dict):
            return _error(req_id, INVALID_PARAMS, "params must be an object")
        params = params or {}
        try:
            if method == "initialize":
                return self._initialize(req_id, params)
            if method == "ping":
                return {"jsonrpc": "2.0", "id": req_id, "result": {}}
            if method == "tools/list":
                return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": self.tool_list()}}
            if method == "tools/call":
                return self._call(req_id, params)
        except Exception:
            return _error(req_id, INTERNAL, "internal error")
        return _error(req_id, METHOD_NOT_FOUND, "method not found")

    def _initialize(self, req_id, params):
        asked = params.get("protocolVersion")
        if not isinstance(asked, str):
            return _error(req_id, INVALID_PARAMS, "protocolVersion is required")
        version = asked if asked in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": "Read-only catalog metadata from USGS historical topographic maps. "
                            "No imagery, no map readings.",
        }}

    def _call(self, req_id, params):
        name, arguments = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or name not in tools.TOOLS:
            return _error(req_id, INVALID_PARAMS, "unknown tool")
        try:
            data = tools.call(name, arguments, self.fetch)
            text, is_error, structured = json.dumps(data, ensure_ascii=True), False, data
        except tools.ToolError as e:
            text, is_error, structured = str(e), True, None
        except ValueError:
            text, is_error, structured = "arguments are outside the supported range", True, None
        result = {"content": [{"type": "text", "text": text}], "isError": is_error}
        if structured is not None:
            result["structuredContent"] = structured
        return {"jsonrpc": "2.0", "id": req_id, "result": result}


def serve(stdin, stdout, server=None):
    server = server or McpServer()
    while True:
        line = stdin.readline(MAX_LINE + 1)
        if not line:
            return 0
        if len(line) > MAX_LINE:
            while line and not line.endswith("\n"):
                line = stdin.readline(MAX_LINE)
            reply = _error(None, INVALID_REQUEST, "message too large")
        elif not line.strip():
            continue
        else:
            try:
                msg = json.loads(line)
            except ValueError:
                reply = _error(None, PARSE_ERROR, "parse error")
            else:
                reply = server.handle(msg) if not isinstance(msg, list) else _error(
                    None, INVALID_REQUEST, "batches are not supported")
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=True) + "\n")
            stdout.flush()


def main():
    return serve(sys.stdin, sys.stdout)


if __name__ == "__main__":
    sys.exit(main())
