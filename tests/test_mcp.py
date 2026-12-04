import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from server import catalog, mcp_client, mcp_server, tools
from server.app import App, build_server, make_mcp
from server.limits import ConfigError, Limiter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE_CMD = [sys.executable, os.path.join(HERE, "mcp_fixture_server.py")]
INIT = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}


def fixture_features():
    with open(os.path.join(HERE, "fixtures", "catalog-sample.json"), encoding="utf-8") as fh:
        return json.load(fh)["quarry-lakes"]


def fake_fetch(url):
    feats = fixture_features()
    if "objectIds=" in url:
        wanted = url.split("objectIds=")[1].split("&")[0]
        feats = [f for f in feats if str(f["attributes"]["OBJECTID"]) == wanted]
    return {"features": feats}


def rpc(server, method, params=None, req_id=1):
    msg = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        msg["params"] = params
    return server.handle(msg)


class ToolServiceTests(unittest.TestCase):
    def test_only_two_read_only_tools_exist(self):
        self.assertEqual(set(tools.TOOLS), {"coverage", "edition_metadata"})

    def test_coverage_uses_catalog_rules_and_the_fixed_host(self):
        seen = []

        def fetch(url):
            seen.append(url)
            return fake_fetch(url)

        out = tools.call("coverage", {"lon": -121.976, "lat": 37.577}, fetch)
        self.assertTrue(seen[0].startswith(catalog.SERVICE))
        self.assertIn("Category%3D1+AND+Map_Scale%3C%3D62500", seen[0])
        self.assertEqual(out["raw_count"], 17)
        self.assertEqual(out["query"], {"lon": -121.976, "lat": 37.577})
        self.assertTrue(all("revision_year" in e and "base_year" in e for e in out["editions"]))

    def test_edition_metadata_returns_one_edition(self):
        out = tools.call("edition_metadata", {"objectid": 40098}, fake_fetch)
        self.assertEqual(out["edition"]["objectid"], 40098)

    def test_bad_arguments_are_rejected_before_any_fetch(self):
        def boom(url):
            raise AssertionError("fetched")

        bad = [("coverage", {}), ("coverage", {"lon": 1}), ("coverage", {"lon": "x", "lat": 40}),
               ("coverage", {"lon": True, "lat": 40}), ("coverage", {"lon": float("nan"), "lat": 40}),
               ("coverage", {"lon": 10, "lat": 40}), ("coverage", {"lon": -100, "lat": 40, "x": 1}),
               ("coverage", []), ("edition_metadata", {"objectid": "1"}), ("edition_metadata", {"objectid": 0}),
               ("edition_metadata", {"objectid": True}), ("edition_metadata", {"objectid": 1.5}),
               ("edition_metadata", {"objectid": 10 ** 9})]
        for name, args in bad:
            with self.assertRaises(tools.InvalidArguments, msg=(name, args)):
                tools.call(name, args, boom)

    def test_unknown_tool_is_refused(self):
        for name in ("export_crop", "geocode", "read_map", "__class__"):
            with self.assertRaises(tools.ToolError):
                tools.call(name, {}, fake_fetch)

    def test_provider_fetch_refuses_other_hosts_and_schemes(self):
        for url in ("https://geocoding.geo.census.gov/x", "https://evil.example/x",
                    "http://historical1.arcgis.com/x", "https://historical1.arcgis.com.evil.example/x",
                    "https://prd-tnm.s3.amazonaws.com/x"):
            with self.assertRaises(catalog.SourceError, msg=url):
                tools.provider_fetch(url)

    def test_provider_failures_become_tool_errors(self):
        def down(url):
            raise catalog.SourceError("provider unreachable or timed out")

        with self.assertRaises(tools.ToolError):
            tools.call("coverage", {"lon": -121.9, "lat": 37.5}, down)
        with self.assertRaises(tools.ToolError):
            tools.call("edition_metadata", {"objectid": 999999}, fake_fetch)


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.server = mcp_server.McpServer(fake_fetch)

    def test_initialize_negotiates_version_and_names_the_server(self):
        res = rpc(self.server, "initialize", INIT)["result"]
        self.assertEqual(res["protocolVersion"], "2025-06-18")
        self.assertEqual(res["serverInfo"]["name"], mcp_server.SERVER_NAME)
        self.assertEqual(res["capabilities"], {"tools": {"listChanged": False}})
        older = rpc(self.server, "initialize", dict(INIT, protocolVersion="2024-11-05"))["result"]
        self.assertEqual(older["protocolVersion"], "2024-11-05")
        newer = rpc(self.server, "initialize", dict(INIT, protocolVersion="2099-01-01"))["result"]
        self.assertEqual(newer["protocolVersion"], "2025-06-18")

    def test_tools_list_has_exactly_the_two_read_only_tools(self):
        listed = rpc(self.server, "tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in listed], ["coverage", "edition_metadata"])
        for t in listed:
            self.assertTrue(t["annotations"]["readOnlyHint"])
            self.assertFalse(t["inputSchema"]["additionalProperties"])

    def test_tools_call_returns_structured_and_text_content(self):
        res = rpc(self.server, "tools/call", {"name": "coverage", "arguments": {"lon": -121.976, "lat": 37.577}})["result"]
        self.assertFalse(res["isError"])
        self.assertEqual(json.loads(res["content"][0]["text"]), res["structuredContent"])

    def test_invalid_arguments_and_provider_failures_are_tool_errors(self):
        res = rpc(self.server, "tools/call", {"name": "coverage", "arguments": {"lon": "x", "lat": 1}})["result"]
        self.assertTrue(res["isError"])
        self.assertNotIn("structuredContent", res)
        failing = mcp_server.McpServer(lambda url: (_ for _ in ()).throw(catalog.SourceError("provider unreachable or timed out")))
        res = rpc(failing, "tools/call", {"name": "coverage", "arguments": {"lon": -121.9, "lat": 37.5}})["result"]
        self.assertTrue(res["isError"])
        self.assertIn("unreachable", res["content"][0]["text"])

    def test_unknown_tool_method_and_malformed_messages(self):
        self.assertEqual(rpc(self.server, "tools/call", {"name": "export_crop", "arguments": {}})["error"]["code"], -32602)
        self.assertEqual(rpc(self.server, "resources/list")["error"]["code"], -32601)
        self.assertEqual(rpc(self.server, "tools/call", [])["error"]["code"], -32602)
        self.assertEqual(self.server.handle({"id": 1, "method": "ping"})["error"]["code"], -32600)
        self.assertEqual(self.server.handle([])["error"]["code"], -32600)
        self.assertEqual(self.server.handle({"jsonrpc": "2.0", "id": True, "method": "ping"})["error"]["code"], -32600)

    def test_notifications_get_no_response_and_ping_works(self):
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "unknown/notification"}))
        self.assertEqual(rpc(self.server, "ping")["result"], {})

    def test_serve_writes_one_json_line_per_request_and_survives_garbage(self):
        stdin = io.StringIO("not json\n\n" + json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}) + "\n[1]\n")
        stdout = io.StringIO()
        self.assertEqual(mcp_server.serve(stdin, stdout, self.server), 0)
        lines = [json.loads(l) for l in stdout.getvalue().splitlines()]
        self.assertEqual([l.get("error", {}).get("code") for l in lines], [-32700, None, -32600])
        self.assertEqual(lines[1], {"jsonrpc": "2.0", "id": 7, "result": {}})

    def test_real_child_process_speaks_only_json_on_stdout(self):
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": INIT},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "coverage", "arguments": {"lon": 1}}}]
        proc = subprocess.run([sys.executable, "-E", "-m", "server.mcp_server"], cwd=ROOT, text=True, timeout=30,
                              input="".join(json.dumps(m) + "\n" for m in msgs), capture_output=True)
        out = [json.loads(l) for l in proc.stdout.splitlines()]
        self.assertEqual([o["id"] for o in out], [1, 2, 3])
        self.assertTrue(out[2]["result"]["isError"])
        self.assertEqual(proc.returncode, 0)


class StdioClientTests(unittest.TestCase):
    def client(self, **env):
        c = mcp_client.StdioMcpClient(FIXTURE_CMD, env=dict(env))
        self.addCleanup(c.close)
        return c

    def test_call_goes_over_the_wire_and_returns_proof(self):
        data, proof = self.client().call("coverage", {"lon": -121.976, "lat": 37.577})
        self.assertEqual(data["raw_count"], 17)
        self.assertEqual((proof["transport"], proof["wire_protocol"], proof["tool"]), ("stdio", True, "coverage"))
        self.assertEqual(proof["server"]["name"], mcp_server.SERVER_NAME)
        self.assertEqual(proof["tools_listed"], ["coverage", "edition_metadata"])
        self.assertEqual(proof["protocol_version"], "2025-06-18")

    def test_session_is_reused_across_calls(self):
        c = self.client()
        c.call("edition_metadata", {"objectid": 40098})
        pid = c.proc.pid
        data, _ = c.call("edition_metadata", {"objectid": 40099})
        self.assertEqual(data["edition"]["objectid"], 40099)
        self.assertEqual(c.proc.pid, pid)

    def test_tool_failure_is_reported_with_proof_not_as_a_session_failure(self):
        c = self.client()
        with self.assertRaises(mcp_client.McpToolFailure) as ctx:
            c.call("edition_metadata", {"objectid": 5})
        self.assertTrue(ctx.exception.proof["wire_protocol"])
        c.call("edition_metadata", {"objectid": 40098})

    def test_dead_server_is_restarted_on_the_next_call(self):
        c = self.client()
        c.call("edition_metadata", {"objectid": 40098})
        c.proc.kill()
        c.proc.wait()
        data, _ = c.call("edition_metadata", {"objectid": 40098})
        self.assertEqual(data["edition"]["objectid"], 40098)

    def test_a_process_that_is_not_the_historic_maps_server_is_refused(self):
        with self.assertRaises(mcp_client.McpError):
            self.client(FIXTURE_MODE="wrong-name").call("coverage", {"lon": -121.9, "lat": 37.5})

    def test_a_server_with_extra_tools_is_refused(self):
        with self.assertRaises(mcp_client.McpError):
            self.client(FIXTURE_MODE="extra-tool").call("coverage", {"lon": -121.9, "lat": 37.5})

    def test_missing_executable_and_silent_server_fail_without_fallback(self):
        with self.assertRaises(mcp_client.McpError):
            mcp_client.StdioMcpClient(["/nonexistent/server"], env={}).call("coverage", {"lon": -121.9, "lat": 37.5})
        silent = mcp_client.StdioMcpClient([sys.executable, "-c", "import time; time.sleep(30)"], env={})
        self.addCleanup(silent.close)
        with mock.patch.object(mcp_client, "START_TIMEOUT", 0.3):
            with self.assertRaises(mcp_client.McpError):
                silent.call("coverage", {"lon": -121.9, "lat": 37.5})

    def test_child_does_not_inherit_credentials(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "AIzaNOTREALNOTREAL0000", "PATH": os.environ["PATH"]}):
            c = mcp_client.StdioMcpClient(FIXTURE_CMD)
        self.assertNotIn("GEMINI_API_KEY", c.env)
        self.assertNotIn("GEMINI_API_KEY_FILE", c.env)


class DirectToolsTests(unittest.TestCase):
    def test_direct_calls_say_no_wire_protocol_was_used(self):
        data, proof = mcp_client.DirectTools(fake_fetch).call("edition_metadata", {"objectid": 40098})
        self.assertEqual(data["edition"]["objectid"], 40098)
        self.assertEqual((proof["transport"], proof["wire_protocol"], proof["server"]), ("direct", False, None))
        self.assertIn("No MCP messages", proof["note"])

    def test_direct_tool_failure_keeps_the_direct_label(self):
        with self.assertRaises(mcp_client.McpToolFailure) as ctx:
            mcp_client.DirectTools(fake_fetch).call("edition_metadata", {"objectid": 5})
        self.assertFalse(ctx.exception.proof["wire_protocol"])


class AppRouteTests(unittest.TestCase):
    def serve(self, mcp):
        self.tmp = tempfile.TemporaryDirectory()
        limiter = Limiter({"coverage": 0, "model": 0}, 10)
        app = App(os.path.join(ROOT, "dist"), os.path.join(ROOT, "seed"), self.tmp.name, limiter=limiter, mcp=mcp)
        self.app = app
        self.srv = build_server("127.0.0.1", 0, app)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.close)

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()
        if self.app.mcp is not None:
            self.app.mcp.close()

    def get(self, path):
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d%s" % (self.srv.server_address[1], path), timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_disabled_by_default(self):
        self.serve(None)
        code, body = self.get("/api/mcp/status")
        self.assertEqual((code, body["enabled"], body["wire_protocol"]), (200, False, False))
        self.assertEqual(self.get("/api/mcp/coverage?lon=-121.9&lat=37.5")[0], 404)

    def test_stdio_route_returns_data_with_wire_proof(self):
        self.serve(mcp_client.StdioMcpClient(FIXTURE_CMD, env={}))
        self.assertIsNone(self.get("/api/mcp/status")[1]["last_proof"])
        code, body = self.get("/api/mcp/coverage?lon=-121.976&lat=37.577")
        self.assertEqual(code, 200)
        self.assertEqual(body["coverage"]["raw_count"], 17)
        self.assertTrue(body["mcp"]["wire_protocol"])
        status = self.get("/api/mcp/status")[1]
        self.assertEqual((status["transport"], status["wire_protocol"]), ("stdio", True))
        self.assertEqual(status["last_proof"]["tool"], "coverage")
        self.assertIn("MCP server over stdio", status["disclosure"])
        code, body = self.get("/api/mcp/edition?objectid=40098")
        self.assertEqual((code, body["edition"]["objectid"], body["mcp"]["tool"]), (200, 40098, "edition_metadata"))

    def test_direct_route_discloses_the_missing_wire_protocol(self):
        self.serve(mcp_client.DirectTools(fake_fetch))
        code, body = self.get("/api/mcp/edition?objectid=40098")
        self.assertEqual((code, body["mcp"]["wire_protocol"]), (200, False))
        status = self.get("/api/mcp/status")[1]
        self.assertFalse(status["wire_protocol"])
        self.assertIn("No MCP messages", status["disclosure"])

    def test_session_failure_is_a_502_never_a_silent_direct_call(self):
        self.serve(mcp_client.StdioMcpClient(["/nonexistent/server"], env={}))
        code, body = self.get("/api/mcp/coverage?lon=-121.9&lat=37.5")
        self.assertEqual((code, body["error"]["code"]), (502, "mcp_unavailable"))
        self.assertIsNone(self.get("/api/mcp/status")[1]["last_proof"])

    def test_tool_failure_is_a_502_with_the_tool_message(self):
        self.serve(mcp_client.DirectTools(fake_fetch))
        code, body = self.get("/api/mcp/edition?objectid=5")
        self.assertEqual((code, body["error"]["code"]), (502, "tool_failed"))

    def test_input_validation_happens_before_any_call(self):
        self.serve(mcp_client.StdioMcpClient(["/nonexistent/server"], env={}))
        for path in ("/api/mcp/coverage?lon=x&lat=1", "/api/mcp/coverage?lon=10&lat=40", "/api/mcp/coverage",
                     "/api/mcp/edition?objectid=0", "/api/mcp/edition?objectid=abc", "/api/mcp/edition"):
            self.assertEqual(self.get(path)[0], 400, path)

    def test_cooldown_applies(self):
        self.serve(mcp_client.DirectTools(fake_fetch))
        self.app.limiter.cooldowns["coverage"] = 60
        self.assertEqual(self.get("/api/mcp/edition?objectid=40098")[0], 200)
        self.assertEqual(self.get("/api/mcp/edition?objectid=40098")[0], 429)


class MakeMcpTests(unittest.TestCase):
    def test_modes(self):
        self.assertIsInstance(make_mcp("stdio"), mcp_client.StdioMcpClient)
        self.assertIsInstance(make_mcp("direct"), mcp_client.DirectTools)
        self.assertIsNone(make_mcp("off"))
        with self.assertRaises(ConfigError):
            make_mcp("http")


if __name__ == "__main__":
    unittest.main()
