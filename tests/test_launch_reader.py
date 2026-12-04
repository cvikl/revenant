import json
import unittest

from server import gemini
from server.gemini import GeminiReader, LIVE_CLASSES, PROMPT, PROMPT_VERSION

FAKE_KEY = "AIzaFAKEfakeFAKEfake0000000000000"
PNG = b"\x89PNG fake bytes"


def fake_key_loader():
    return FAKE_KEY, "test", "fake loader"


def det(cls, box=(0.1, 0.1, 0.3, 0.2), label="X", uncertainty="low"):
    return {"class": cls, "label": label, "box": list(box),
            "uncertainty": uncertainty, "uncertainty_reason": "fixture"}


class FakeTransport:
    """Records the request body and returns a canned Gemini-shaped payload."""

    def __init__(self, text=None, finish="STOP", error=None):
        self.text = text
        self.finish = finish
        self.error = error
        self.calls = []

    def __call__(self, key, body):
        self.calls.append((key, body))
        if self.error:
            raise self.error
        return 200, {"candidates": [{"content": {"parts": [{"text": self.text}]},
                                     "finishReason": self.finish}],
                     "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 2,
                                       "totalTokenCount": 3}}


def reader(transport):
    return GeminiReader(model="gemini-test", key_loader=fake_key_loader, transport=transport)


def payload(items):
    return json.dumps({"detections": items})


class LiveScopeTests(unittest.TestCase):
    def test_live_scope_is_exactly_cemetery_and_quarry(self):
        self.assertEqual(set(LIVE_CLASSES), {"cemetery", "quarry_gravel_pit"})

    def test_prompt_asks_only_for_live_classes(self):
        self.assertIn("cemetery:", PROMPT)
        self.assertIn("quarry_gravel_pit:", PROMPT)
        self.assertNotIn("mine:", PROMPT)
        self.assertNotIn("oil_gas_well:", PROMPT)

    def test_prompt_version_changed_and_is_reported(self):
        self.assertEqual(PROMPT_VERSION, "revenant-2")
        t = FakeTransport(payload([]))
        out = reader(t).read(PNG)
        self.assertEqual(out["prompt_version"], "revenant-2")
        self.assertEqual(reader(t).status()["prompt_version"], "revenant-2")

    def test_request_body_carries_the_live_prompt(self):
        t = FakeTransport(payload([]))
        reader(t).read(PNG)
        _, body = t.calls[0]
        self.assertEqual(body["contents"][0]["parts"][0]["text"], PROMPT)


class LiveFilterTests(unittest.TestCase):
    def test_in_scope_items_are_kept_and_renumbered(self):
        items = [det("mine"), det("cemetery", label="A"), det("oil_gas_well"),
                 det("quarry_gravel_pit", label="B")]
        out = reader(FakeTransport(payload(items))).read(PNG)
        self.assertEqual(out["state"], "model_reading")
        self.assertEqual([d["class"] for d in out["detections"]], ["cemetery", "quarry_gravel_pit"])
        self.assertEqual([d["id"] for d in out["detections"]], ["d1", "d2"])
        self.assertEqual(out["detections"][0]["label"], "A")

    def test_out_of_scope_items_are_counted_as_rejected(self):
        items = [det("mine"), det("cemetery"), det("oil_gas_well")]
        out = reader(FakeTransport(payload(items))).read(PNG)
        self.assertEqual(out["state"], "model_reading")
        self.assertEqual(len(out["detections"]), 1)
        self.assertEqual(len(out["rejected"]), 2)
        self.assertTrue(all(r["reason"] == "class outside live scope" for r in out["rejected"]))

    def test_only_out_of_scope_items_is_unresolved_not_empty(self):
        out = reader(FakeTransport(payload([det("mine"), det("oil_gas_well")]))).read(PNG)
        self.assertEqual(out["state"], "unresolved")
        self.assertEqual(out["detections"], [])
        self.assertEqual(len(out["rejected"]), 2)
        self.assertIn("outside the live scope", out["unresolved_reason"])

    def test_empty_list_stays_no_supported_detection(self):
        out = reader(FakeTransport(payload([]))).read(PNG)
        self.assertEqual(out["state"], "no_supported_detection")
        self.assertEqual(out["rejected"], [])

    def test_invalid_items_are_counted_and_out_of_scope_drops_add_to_count(self):
        bad = det("cemetery")
        bad["box"] = [0.5, 0.5, 0.2, 0.9]  # inverted, rejected by the shared contract
        items = [bad, det("mine"), det("cemetery", label="ok")]
        out = reader(FakeTransport(payload(items))).read(PNG)
        self.assertEqual(out["state"], "model_reading")
        self.assertEqual([d["label"] for d in out["detections"]], ["ok"])
        reasons = [r["reason"] for r in out["rejected"]]
        self.assertIn("box inverted or empty", reasons)
        self.assertIn("class outside live scope", reasons)

    def test_all_invalid_stays_unresolved_from_shared_contract(self):
        out = reader(FakeTransport(payload([{"class": "mine"}]))).read(PNG)
        self.assertEqual(out["state"], "unresolved")
        self.assertEqual(len(out["rejected"]), 1)

    def test_scope_filter_does_not_change_shared_contract(self):
        # The shared parser still accepts every schema class, so saved data and the seed
        # builder keep their existing behaviour.
        out = gemini.contract.interpret(payload([det("mine")]), "STOP")
        self.assertEqual(out["state"], "model_reading")
        self.assertEqual(out["detections"][0]["class"], "mine")


class FailureTests(unittest.TestCase):
    def test_truncated_output_is_unresolved(self):
        out = reader(FakeTransport(payload([det("cemetery")]), finish="MAX_TOKENS")).read(PNG)
        self.assertEqual(out["state"], "unresolved")
        self.assertEqual(out["detections"], [])

    def test_invalid_json_is_unresolved(self):
        out = reader(FakeTransport("not json")).read(PNG)
        self.assertEqual(out["state"], "unresolved")

    def test_transport_error_is_unresolved_and_redacted(self):
        out = reader(FakeTransport(error=RuntimeError(FAKE_KEY))).read(PNG)
        self.assertEqual(out["state"], "unresolved")
        self.assertNotIn(FAKE_KEY, json.dumps(out))

    def test_missing_key_is_unresolved_without_calling_transport(self):
        t = FakeTransport(payload([det("cemetery")]))
        r = GeminiReader(model="gemini-test", key_loader=lambda: (None, None, None), transport=t)
        out = r.read(PNG)
        self.assertEqual(out["state"], "unresolved")
        self.assertEqual(t.calls, [])


if __name__ == "__main__":
    unittest.main()
