import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from server import contract
from server.app import App, build_server
from server.limits import Limiter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


class FakeReader:
    def __init__(self, configured=True):
        self.configured = configured
        self.calls = 0
        self.model = "fake-model"

    def status(self):
        return {"configured": self.configured, "credential_source": "environment" if self.configured else None,
                "model": self.model, "provider": "test", "prompt_version": "t"}

    def read(self, png):
        self.calls += 1
        out = contract.interpret(json.dumps({"detections": []}), "STOP")
        return dict(out, origin="live", model=self.model, prompt_version="t", read_utc="2026-12-04T00:00:00Z",
                    elapsed_seconds=0.1, finish_reason="STOP", usage=None)


def fake_json(url):
    if "exportImage" in url:
        return {"href": "https://historical1.arcgis.com/x.png", "width": 1600, "height": 1200,
                "extent": {"xmin": -13579991.7, "ymin": 4518577.1, "xmax": -13576620.6, "ymax": 4521105.4}}
    return {"features": [{"attributes": {"OBJECTID": 34214, "Category": 1, "Map_Scale": 24000, "Map_Name": "Niles",
                                          "State": "CA", "Scan_Id": 293551, "Date_On_Map": 1961,
                                          "Photo_Revision_Year": 1980, "DateCurrent": 1980}}]}


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.reader = FakeReader()
        self.limiter = Limiter({"model": 0, "crop": 0, "coverage": 0, "geocode": 0}, 2)
        self.app = App(os.path.join(ROOT, "dist"), os.path.join(ROOT, "seed"), self.tmp.name,
                       reader=self.reader, limiter=self.limiter, fetch_json=fake_json,
                       fetch_bytes=lambda u, m: PNG)
        self.srv = build_server("127.0.0.1", 0, self.app)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def req(self, path, body=None, method=None, headers=None, raw=None):
        h = dict(headers or {})
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def test_status_reveals_no_credential_or_path(self):
        code, body, _ = self.req("/api/status")
        self.assertEqual(code, 200)
        text = body.decode()
        for needle in ["/home", "AIza", "key\":", ".env"]:
            self.assertNotIn(needle, text)
        self.assertTrue(json.loads(text)["live_reading_enabled"])

    def test_manifest_and_seed_crop_whitelist(self):
        self.assertEqual(self.req("/api/seed/manifest")[0], 200)
        self.assertEqual(self.req("/api/seed/crop/quarry-lakes-34214.png")[0], 200)
        for p in ["/api/seed/crop/../manifest.json", "/api/seed/crop/..%2Fmanifest.json",
                  "/api/seed/crop/unknown.png", "/api/seed/crop/%2e%2e%2fserver%2fapp.py"]:
            self.assertEqual(self.req(p)[0], 404, p)

    def test_static_path_traversal_is_blocked(self):
        for p in ["/../server/app.py", "/%2e%2e/server/app.py", "/..%2fserver%2fapp.py", "/assets/../../package.json"]:
            code, body, _ = self.req(p)
            self.assertNotIn(b"ThreadingHTTPServer", body, p)
            self.assertNotIn(b'"name": "revenant"', body, p)

    def test_security_headers_present(self):
        _, _, h = self.req("/api/status")
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertIn("default-src 'self'", h["Content-Security-Policy"])

    def test_coverage_validation(self):
        for q in ["", "?lon=abc&lat=1", "?lon=0&lat=0", "?lon=-121.9&lat=95", "?lon=nan&lat=37"]:
            self.assertEqual(self.req("/api/coverage" + q)[0], 400, q)
        code, body, _ = self.req("/api/coverage?lon=-121.976&lat=37.577")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["editions"][0]["label"], "1961 base \u00b7 1980 photorevision")

    def test_geocode_validation_and_no_match(self):
        self.assertEqual(self.req("/api/geocode?address=a")[0], 400)
        self.assertEqual(self.req("/api/geocode?address=" + "x" * 300)[0], 400)
        self.app.fetch_json = lambda u: {"result": {"addressMatches": []}}
        code, body, _ = self.req("/api/geocode?address=2100+Isherwood+Way+Fremont+CA")
        self.assertEqual(code, 200)
        out = json.loads(body)
        self.assertEqual(out["matches"], [])
        self.assertIn("No match", out["note"])

    def test_crop_validation(self):
        good = {"objectid": 34214, "lon": -121.976, "lat": 37.577}
        bad = [dict(good, objectid="1"), dict(good, objectid=True), dict(good, objectid=-5), dict(good, objectid=10**12),
               dict(good, lon=0), dict(good, span=1), dict(good, span=0.0001), dict(good, width=5000),
               dict(good, width=100), dict(good, width=True), {}]
        for b in bad:
            self.assertEqual(self.req("/api/crop", b)[0], 400, b)

    def test_crop_persists_provenance_and_hides_paths(self):
        code, body, _ = self.req("/api/crop", {"objectid": 34214, "lon": -121.976, "lat": 37.577})
        self.assertEqual(code, 200, body)
        out = json.loads(body)
        sha = out["crop"]["sha256"]
        self.assertNotIn(self.tmp.name, body.decode())
        self.assertEqual(out["crop"]["url"], "/api/cache/crop/%s.png" % sha)
        with open(os.path.join(self.tmp.name, "crops", sha + ".json"), encoding="utf-8") as fh:
            prov = json.load(fh)
        self.assertEqual(prov["edition"]["objectid"], 34214)
        self.assertEqual(prov["crop_sha256"], sha)
        self.assertEqual(self.req(out["crop"]["url"])[0], 200)
        self.assertEqual(self.req("/api/cache/crop/%s.png" % ("0" * 64))[0], 404)
        self.assertEqual(self.req("/api/cache/crop/../x.png")[0], 404)

    def test_body_limits_and_types(self):
        big = b'{"a":"' + b"x" * 5000 + b'"}'
        self.assertEqual(self.req("/api/reread", raw=big, headers={"Content-Type": "application/json"})[0], 413)
        self.assertEqual(self.req("/api/reread", raw=b"{}", headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.req("/api/reread", raw=b"{bad", headers={"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.req("/api/reread", raw=b"[]", headers={"Content-Type": "application/json"})[0], 400)

    def test_reread_validation(self):
        for b in [{"source": "url", "url": "http://x"}, {"source": "seed"}, {"source": "seed", "location_id": "niles", "objectid": "1"},
                  {"source": "cache", "crop_id": "../../etc/passwd"}, {"source": "cache", "crop_id": "A" * 64}]:
            self.assertEqual(self.req("/api/reread", b)[0], 400, b)
        self.assertEqual(self.req("/api/reread", {"source": "seed", "location_id": "niles", "objectid": 1})[0], 404)
        self.assertEqual(self.reader.calls, 0)

    def test_reread_seed_calls_model_and_stops_at_cap(self):
        body = {"source": "seed", "location_id": "niles", "objectid": 34214}
        for _ in range(2):
            code, out, _ = self.req("/api/reread", body)
            self.assertEqual(code, 200)
            r = json.loads(out)["reading"]
            self.assertEqual(r["origin"], "live")
            self.assertEqual(r["state"], "no_supported_detection")
        code, out, _ = self.req("/api/reread", body)
        self.assertEqual(code, 429)
        self.assertEqual(json.loads(out)["error"]["code"], "call_cap")
        self.assertEqual(self.reader.calls, 2)

    def test_reread_without_credential_is_503_and_makes_no_call(self):
        self.reader.configured = False
        code, _, _ = self.req("/api/reread", {"source": "seed", "location_id": "niles", "objectid": 34214})
        self.assertEqual(code, 503)
        self.assertEqual(self.reader.calls, 0)

    def test_cooldown_applies_per_client(self):
        self.limiter.cooldowns["model"] = 60
        body = {"source": "seed", "location_id": "niles", "objectid": 34214}
        self.assertEqual(self.req("/api/reread", body)[0], 200)
        self.assertEqual(self.req("/api/reread", body)[0], 429)

    def test_unknown_routes_and_methods(self):
        self.assertEqual(self.req("/api/nope")[0], 404)
        self.assertEqual(self.req("/api/status", body={}, method="POST")[0], 404)
        self.assertEqual(self.req("/x", body={}, method="POST")[0], 405)


class LimiterTests(unittest.TestCase):
    def test_concurrency_limit_of_two(self):
        lim = Limiter({}, 100, 2)
        self.assertIsNone(lim.reserve_model_call())
        self.assertIsNone(lim.reserve_model_call())
        self.assertEqual(lim.reserve_model_call(), "busy")
        lim.release_model_call()
        self.assertIsNone(lim.reserve_model_call())

    def test_cooldown_uses_clock(self):
        now = [0.0]
        lim = Limiter({"model": 10}, 5, clock=lambda: now[0])
        self.assertTrue(lim.check("a", "model")[0])
        self.assertFalse(lim.check("a", "model")[0])
        self.assertTrue(lim.check("b", "model")[0])
        now[0] = 11
        self.assertTrue(lim.check("a", "model")[0])


if __name__ == "__main__":
    unittest.main()
