import copy
import glob
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from server import contract
from server.app import App, build_server
from server.gemini import GeminiReader
from server.limits import Limiter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPICTED = {"status": "depicted", "later_label": "GRAVEL PITS", "later_box": [0.2, 0.8, 0.4, 0.9],
            "explanation": "Label still printed.", "limitation": "Map only."}
ABSENT = {"status": "not_detected", "later_label": None, "later_box": None,
          "explanation": "Area shows no such label.", "limitation": "Map only."}


def outcome(base):
    return dict(base, finish_reason="STOP", read_utc="2026-12-04T12:00:00Z", elapsed_seconds=1.5,
                model="fake-model", prompt_version="revenant-compare-1")


class FakeReader:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.compare_calls = []

    def status(self):
        return {"configured": True, "credential_source": "environment", "model": "fake-model",
                "provider": "t", "prompt_version": "t"}

    def compare(self, earlier_png, later_png, det):
        self.compare_calls.append((earlier_png, later_png, det))
        return outcome(self.outcomes.pop(0))


class CompareBase(unittest.TestCase):
    def start(self, outcomes, cap=10, cooldown=0):
        self.tmp = tempfile.TemporaryDirectory()
        self.reader = FakeReader(outcomes)
        self.limiter = Limiter({"model": cooldown}, cap)
        self.app = App(os.path.join(ROOT, "dist"), os.path.join(ROOT, "seed"), self.tmp.name,
                       reader=self.reader, limiter=self.limiter)
        self.srv = build_server("127.0.0.1", 0, self.app)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def post(self, body):
        r = urllib.request.Request("http://127.0.0.1:%d/api/compare" % self.port, data=json.dumps(body).encode(),
                                   headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(r, timeout=20) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def edition(self, loc, oid):
        loc = next(l for l in self.app.manifest["locations"] if l["id"] == loc)
        return next(e for e in loc["editions"] if e["objectid"] == oid)

    GOOD = {"location_id": "niles", "earlier_objectid": 34220, "detection_id": "d1", "later_objectids": [34216, 34214]}


class CompareRouteTests(CompareBase):
    def test_success_aggregates_two_sequential_calls(self):
        self.start([DEPICTED, ABSENT])
        code, out = self.post(self.GOOD)
        self.assertEqual(code, 200, out)
        review = out["review"]
        self.assertEqual(review["origin"], "live")
        self.assertEqual((review["earlier_objectid"], review["detection_id"]), (34220, "d1"))
        self.assertEqual([c["objectid"] for c in review["checks"]], [34216, 34214])
        self.assertEqual([c["status"] for c in review["checks"]], ["depicted", "not_detected"])
        self.assertEqual(review["summary"]["state"], "insufficient_evidence")
        self.assertEqual(len(self.reader.compare_calls), 2)
        self.assertEqual(self.limiter.snapshot()["calls_used"], 2)

    def test_two_distinct_later_not_detected_is_candidate_not_proof(self):
        self.start([ABSENT, ABSENT])
        code, out = self.post(self.GOOD)
        self.assertEqual(code, 200)
        s = out["review"]["summary"]
        self.assertEqual(s["state"], "candidate_vanished")
        self.assertIn("not proof of physical disappearance", s["reason"])

    def test_check_fields_match_seed_paired_review_shape(self):
        self.start([DEPICTED, DEPICTED])
        _, out = self.post(self.GOOD)
        seed_loc = next(l for l in self.app.manifest["locations"] if l["paired_reviews"])
        seed_keys = set(seed_loc["paired_reviews"][0]["checks"][0])
        self.assertTrue(seed_keys <= set(out["review"]["checks"][0]), seed_keys - set(out["review"]["checks"][0]))
        self.assertTrue({"earlier_objectid", "detection_id", "origin", "checks", "summary"} <= set(out["review"]))

    def test_client_supplied_label_and_box_are_ignored(self):
        self.start([DEPICTED, DEPICTED])
        body = dict(self.GOOD, label="FORGED", box=[0, 0, 1, 1], earlier_label="FORGED", class_="mine")
        code, out = self.post(body)
        self.assertEqual(code, 200)
        saved = self.edition("niles", 34220)["reading"]["detections"][0]
        for _, _, det in self.reader.compare_calls:
            self.assertEqual(det["label"], saved["label"])
            self.assertEqual(det["box"], saved["box"])
        self.assertEqual(out["review"]["checks"][0]["earlier_label"], saved["label"])
        self.assertNotIn("FORGED", json.dumps(out))

    def test_model_receives_the_real_png_bytes(self):
        self.start([DEPICTED, DEPICTED])
        self.post(self.GOOD)
        earlier_png, later_png, _ = self.reader.compare_calls[0]
        self.assertTrue(earlier_png.startswith(b"\x89PNG"))
        self.assertNotEqual(earlier_png, later_png)

    def test_provenance_is_persisted(self):
        self.start([DEPICTED, ABSENT])
        self.post(self.GOOD)
        files = glob.glob(os.path.join(self.tmp.name, "comparisons", "*.json"))
        self.assertEqual(len(files), 1)
        with open(files[0], encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertEqual(saved["checks"][0]["model"], "fake-model")
        self.assertTrue(saved["created_utc"])
        self.assertEqual(saved["checks"][1]["read_utc"], "2026-12-04T12:00:00Z")
        self.assertNotIn(self.tmp.name, json.dumps(saved))

    def test_unresolved_check_blocks_candidate(self):
        self.start([ABSENT, contract.unresolved_check("model output was not valid JSON")])
        code, out = self.post(self.GOOD)
        self.assertEqual(code, 200)
        self.assertEqual(out["review"]["checks"][1]["status"], "unresolved")
        self.assertNotEqual(out["review"]["summary"]["state"], "candidate_vanished")


class CompareValidationTests(CompareBase):
    def expect(self, body, code, calls=0):
        status, out = self.post(body)
        self.assertEqual(status, code, out)
        self.assertEqual(len(self.reader.compare_calls), calls)
        self.assertEqual(self.limiter.snapshot()["calls_used"], 0)
        return out

    def test_malformed_bodies(self):
        self.start([])
        bad = [{}, dict(self.GOOD, detection_id="../x"), dict(self.GOOD, detection_id=1),
               dict(self.GOOD, earlier_objectid="34220"), dict(self.GOOD, earlier_objectid=True),
               dict(self.GOOD, later_objectids=[34216]), dict(self.GOOD, later_objectids=[34216, 34214, 34218]),
               dict(self.GOOD, later_objectids=[34216, 34216]), dict(self.GOOD, later_objectids=[34220, 34214]),
               dict(self.GOOD, later_objectids=["a", 1]), dict(self.GOOD, later_objectids="34216,34214")]
        for b in bad:
            self.expect(b, 400)

    def test_unknown_location_edition_or_detection(self):
        self.start([])
        self.expect(dict(self.GOOD, location_id="nowhere"), 404)
        self.expect(dict(self.GOOD, later_objectids=[34216, 35706]), 404)
        self.expect(dict(self.GOOD, detection_id="d99"), 404)

    def test_earlier_without_saved_detection(self):
        self.start([])
        self.expect(dict(self.GOOD, earlier_objectid=34214, later_objectids=[34216, 34218]), 422)

    def test_earlier_must_have_low_uncertainty(self):
        self.start([])
        out = self.expect(dict(self.GOOD, detection_id="d3"), 422)
        self.assertEqual(out["error"]["code"], "not_comparable")

    def test_later_editions_must_be_later(self):
        self.start([])
        self.expect(dict(self.GOOD, earlier_objectid=34216, later_objectids=[34220, 34214]), 422)

    def test_coverage_note_blocks(self):
        self.start([])
        self.edition("niles", 34214)["coverage_note"] = "blank lower third"
        self.expect(self.GOOD, 422)

    def test_missing_crop_blocks(self):
        self.start([])
        self.edition("niles", 34214)["crop"] = None
        self.expect(self.GOOD, 422)

    def test_unequal_extents_block(self):
        self.start([])
        self.edition("niles", 34214)["crop"]["extent"]["xmin"] += 5.0
        self.expect(self.GOOD, 422)

    def test_duplicate_scan_hash_or_date_blocks(self):
        for attr, value in (("scan_id", 293546), ("effective_year", 1973)):
            self.tearDown() if hasattr(self, "srv") else None
            self.start([])
            target = self.edition("niles", 34214)
            target[attr] = value if attr != "scan_id" else self.edition("niles", 34216)["scan_id"]
            self.expect(self.GOOD, 422)
        self.tearDown()
        self.start([])
        self.edition("niles", 34214)["crop"]["sha256"] = self.edition("niles", 34216)["crop"]["sha256"]
        self.expect(self.GOOD, 422)

    def test_hash_must_match_actual_png_bytes_before_any_call(self):
        self.start([])
        self.edition("niles", 34214)["crop"]["sha256"] = "0" * 64
        out = self.expect(self.GOOD, 500)
        self.assertEqual(out["error"]["code"], "integrity")

    def test_cap_needs_two_remaining_calls(self):
        self.start([DEPICTED, DEPICTED], cap=1)
        out = self.expect(self.GOOD, 429)
        self.assertEqual(out["error"]["code"], "call_cap")

    def test_cap_counts_each_call_across_requests(self):
        self.start([DEPICTED] * 4, cap=3)
        self.assertEqual(self.post(self.GOOD)[0], 200)
        self.assertEqual(self.post(self.GOOD)[0], 429)
        self.assertEqual(self.limiter.snapshot()["calls_used"], 2)
        self.assertEqual(len(self.reader.compare_calls), 2)

    def test_cooldown_applies_per_client_request(self):
        self.start([DEPICTED] * 4, cooldown=60)
        self.assertEqual(self.post(self.GOOD)[0], 200)
        self.assertEqual(self.post(self.GOOD)[0], 429)
        self.assertEqual(len(self.reader.compare_calls), 2)

    def test_busy_model_makes_that_check_unresolved(self):
        self.start([DEPICTED, DEPICTED], cap=10)
        self.limiter.model_slots.acquire()
        self.limiter.model_slots.acquire()
        code, out = self.post(self.GOOD)
        self.assertEqual(code, 200)
        self.assertEqual([c["status"] for c in out["review"]["checks"]], ["unresolved", "unresolved"])
        self.assertEqual(self.reader.compare_calls, [])
        self.assertEqual(self.limiter.snapshot()["calls_used"], 0)

    def test_manifest_object_is_not_mutated_by_a_request(self):
        self.start([DEPICTED, ABSENT])
        before = copy.deepcopy(self.app.manifest)
        self.post(self.GOOD)
        self.assertEqual(before, self.app.manifest)


class CompareContractTests(unittest.TestCase):
    def valid(self, **over):
        d = dict(DEPICTED)
        d.update(over)
        return d

    def test_valid_outputs(self):
        self.assertEqual(contract.validate_compare_output(self.valid())[0]["status"], "depicted")
        self.assertEqual(contract.validate_compare_output(ABSENT)[0]["status"], "not_detected")
        unresolved = dict(ABSENT, status="unresolved")
        self.assertEqual(contract.validate_compare_output(unresolved)[0]["status"], "unresolved")

    def test_invalid_outputs_are_rejected(self):
        bad = [None, [], "x", {}, self.valid(status="vanished"), self.valid(status=None),
               self.valid(explanation=""), self.valid(explanation=5), self.valid(explanation="x" * 700),
               self.valid(limitation=None), self.valid(later_label=3), self.valid(later_label="y" * 200),
               self.valid(later_box=[0.5, 0.1, 0.2, 0.2]), self.valid(later_box=[0, 0, 1.5, 1]),
               self.valid(later_box=[0, 0, float("nan"), 1]), self.valid(later_box=[0, 0, 1]),
               self.valid(later_box=None), dict(ABSENT, later_box=[0.1, 0.1, 0.2, 0.2]),
               dict(ABSENT, later_label="X")]
        for b in bad:
            self.assertIsNone(contract.validate_compare_output(b)[0], b)

    def test_interpret_compare_turns_everything_unusable_into_unresolved(self):
        text = json.dumps(DEPICTED)
        self.assertEqual(contract.interpret_compare(text, "STOP")["status"], "depicted")
        for finish in ("MAX_TOKENS", "SAFETY", None):
            self.assertEqual(contract.interpret_compare(text, finish)["status"], "unresolved")
        for bad in ("{", "", None, "[]", json.dumps(dict(DEPICTED, status="gone"))):
            self.assertEqual(contract.interpret_compare(bad, "STOP")["status"], "unresolved")

    def test_missing_label_never_crashes_and_is_rejected(self):
        item = {"class": "cemetery", "box": [0.1, 0.1, 0.2, 0.2], "uncertainty": "low"}
        r = contract.interpret(json.dumps({"detections": [item]}), "STOP")
        self.assertEqual(r["state"], "unresolved")
        self.assertEqual(r["rejected"][0]["reason"], "label missing")
        self.assertEqual(contract.clean_detection(item, 0)["label"], None)

    def test_malformed_items_never_raise(self):
        weird = [{"class": ["x"]}, {"class": "mine", "box": "abcd"}, {"class": {}, "box": None}, 3, [], None,
                 {"class": "mine", "label": None, "box": [0.1, 0.1, 0.2, 0.2], "uncertainty": ["low"]}]
        r = contract.interpret(json.dumps({"detections": weird}), "STOP")
        self.assertEqual(r["state"], "unresolved")


class GeminiCompareTests(unittest.TestCase):
    def reader(self, transport):
        return GeminiReader(model="m-1", key_loader=lambda: ("TESTKEY", "environment", "x"), transport=transport)

    DET = {"class": "quarry_gravel_pit", "label": "Gravel Pits", "box": [0.1, 0.1, 0.2, 0.2]}

    def payload(self, text, finish="STOP"):
        return 200, {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": finish}]}

    def test_sends_two_images_and_earlier_facts_but_no_key(self):
        seen = {}

        def transport(key, body):
            seen["key"], seen["body"] = key, body
            return self.payload(json.dumps(DEPICTED))

        out = self.reader(transport).compare(b"\x89PNGa", b"\x89PNGb", self.DET)
        parts = seen["body"]["contents"][0]["parts"]
        self.assertEqual(sum(1 for p in parts if "inline_data" in p), 2)
        self.assertIn("Gravel Pits", parts[0]["text"])
        self.assertIn("[0.1, 0.1, 0.2, 0.2]", parts[0]["text"])
        self.assertNotIn("TESTKEY", json.dumps(seen["body"]))
        self.assertEqual(out["status"], "depicted")
        self.assertEqual(out["finish_reason"], "STOP")
        self.assertEqual(out["model"], "m-1")
        self.assertTrue(out["read_utc"])

    def test_truncated_or_invalid_becomes_unresolved(self):
        for text, finish in ((json.dumps(DEPICTED), "MAX_TOKENS"), ("{", "STOP"), ('{"status": "depicted"}', "STOP")):
            out = self.reader(lambda k, b: self.payload(text, finish)).compare(b"a", b"b", self.DET)
            self.assertEqual(out["status"], "unresolved")
            self.assertIsNone(out["later_box"])

    def test_transport_errors_become_unresolved_without_leaking_key(self):
        def http_error(k, b):
            raise urllib.error.HTTPError("https://x", 429, "no", {}, None)

        def boom(k, b):
            raise RuntimeError("TESTKEY exploded")

        for transport in (http_error, boom, lambda k, b: (_ for _ in ()).throw(TimeoutError())):
            out = self.reader(transport).compare(b"a", b"b", self.DET)
            self.assertEqual(out["status"], "unresolved")
            self.assertNotIn("TESTKEY", json.dumps(out))

    def test_missing_credential_makes_no_call(self):
        called = []
        r = GeminiReader(model="m", key_loader=lambda: (None, None, None), transport=lambda k, b: called.append(1))
        self.assertEqual(r.compare(b"a", b"b", self.DET)["status"], "unresolved")
        self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
