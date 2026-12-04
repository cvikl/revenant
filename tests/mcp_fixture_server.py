"""Test entry point: the real MCP stdio server with the USGS fetch replaced by catalog fixtures.

Run by tests/test_mcp.py as a child process so the app's stdio client speaks real MCP to it
without any network access.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from server import mcp_server  # noqa: E402


def fetch(url):
    with open(os.path.join(HERE, "fixtures", "catalog-sample.json"), encoding="utf-8") as fh:
        feats = json.load(fh)["quarry-lakes"]
    if "objectIds=" in url:
        wanted = url.split("objectIds=")[1].split("&")[0]
        feats = [f for f in feats if str(f["attributes"]["OBJECTID"]) == wanted]
    return {"features": feats}


if __name__ == "__main__":
    mode = os.environ.get("FIXTURE_MODE", "")
    if mode == "wrong-name":
        mcp_server.SERVER_NAME = "someone-else"
    if mode == "extra-tool":
        from server import tools
        tools.TOOLS["export_crop"] = dict(tools.TOOLS["coverage"])
    sys.exit(mcp_server.serve(sys.stdin, sys.stdout, mcp_server.McpServer(fetch)))
