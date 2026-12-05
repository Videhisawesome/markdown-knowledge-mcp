from pathlib import Path
import unittest

from starlette.testclient import TestClient

from markdown_knowledge_mcp.__main__ import http_app
from markdown_knowledge_mcp.access import AccessError, load_access_keys
from markdown_knowledge_mcp.index import KnowledgeIndex

ROOT = Path(__file__).resolve().parents[1] / "examples" / "knowledge"
ALEX = "a" * 32
SAM = "s" * 32
HEADERS = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {},
    "clientInfo": {"name": "test", "version": "1"}}}


def call(client, path, method, params=None):
    response = client.post(path, headers=HEADERS, json={
        "jsonrpc": "2.0", "id": 2, "method": method, "params": params or {}})
    return response


class AccessKeyTests(unittest.TestCase):
    def test_parses_names_and_keys(self):
        self.assertEqual(load_access_keys(f"alex:{ALEX}, sam:{SAM}"), {ALEX: "alex", SAM: "sam"})
        self.assertEqual(load_access_keys(""), {})

    def test_refuses_short_shared_or_malformed_keys(self):
        for spec in ("alex:short", ALEX, f"alex:{ALEX},sam:{ALEX}", f"a b:{ALEX}"):
            with self.assertRaises(AccessError):
                load_access_keys(spec)


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.index = KnowledgeIndex(ROOT)
        self.addCleanup(self.index.close)

    def client(self, **options):
        app = http_app(self.index, {ALEX: "alex", SAM: "sam"}, **options)
        client = TestClient(app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def test_only_a_valid_link_reaches_the_server(self):
        client = self.client()
        self.assertEqual(client.get("/healthz").text, "ok")
        for path in ("/mcp", "/mcp/", f"/mcp/{'x' * 32}", "/", f"/mcp/{ALEX}/extra"):
            self.assertEqual(client.post(path, headers=HEADERS, json=INIT).status_code, 404, path)
        with self.assertLogs("markdown_knowledge_mcp.access", "INFO") as logs:
            response = client.post(f"/mcp/{ALEX}", headers=HEADERS, json=INIT)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["result"]["serverInfo"]["name"], "markdown-knowledge-mcp")
        self.assertIn("alex's link", logs.output[0])

    def test_search_and_read_over_a_link(self):
        client = self.client()
        listing = call(client, f"/mcp/{SAM}", "tools/list").json()["result"]["tools"]
        self.assertEqual({tool["name"] for tool in listing},
                         {"search_knowledge", "read_section", "refresh_index"})
        found = call(client, f"/mcp/{SAM}", "tools/call",
                     {"name": "search_knowledge", "arguments": {"query": "borrowing field kit"}})
        self.assertEqual(len(found.json()["result"]["structuredContent"]["matches"]), 2)

    def test_excerpts_only_hides_whole_sections(self):
        client = self.client(excerpts_only=True)
        listing = call(client, f"/mcp/{SAM}", "tools/list").json()["result"]["tools"]
        self.assertEqual({tool["name"] for tool in listing}, {"search_knowledge", "refresh_index"})

    def test_public_mode_opens_plain_mcp(self):
        client = self.client(public=True)
        self.assertEqual(client.post("/mcp", headers=HEADERS, json=INIT).status_code, 200)

    def test_named_host_check_refuses_other_hosts(self):
        client = self.client(allowed_hosts="docs.example.com")
        good = client.post(f"/mcp/{ALEX}", headers=dict(HEADERS, host="docs.example.com"), json=INIT)
        bad = client.post(f"/mcp/{ALEX}", headers=dict(HEADERS, host="evil.example"), json=INIT)
        self.assertEqual(good.status_code, 200)
        self.assertNotEqual(bad.status_code, 200)


if __name__ == "__main__":
    unittest.main()
