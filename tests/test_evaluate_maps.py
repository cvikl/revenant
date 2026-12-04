"""Synthetic tests for scripts/evaluate_maps.py.

All data is generated in a temporary directory. No real crops, packets, model
outputs or network calls are used. Crop bytes are fake PNG-named blobs whose
SHA-256 names them, so the immutable hash check runs for real.
"""
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import evaluate_maps as em  # noqa: E402

W, H = 100, 200


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.crops = os.path.join(self.tmp.name, "crops")
        os.makedirs(self.crops)
        self.shas = {}
        for name in ("a", "b", "c", "d"):
            self.shas[name] = self.make_crop(name.encode())

    def tearDown(self):
        self.tmp.cleanup()

    def make_crop(self, payload):
        sha = hashlib.sha256(payload).hexdigest()
        with open(os.path.join(self.crops, sha + ".png"), "wb") as fh:
            fh.write(payload)
        return sha

    def human(self, name, boxes=(), unknown=False, negative=False, ann=None):
        return {"annotation_id": ann or name, "crop_sha256": self.shas[name], "width": W, "height": H,
                "annotator": "blind-1", "unknown": unknown,
                "no_listed_class_present": negative, "boxes": list(boxes)}

    def hbox(self, cls, px):
        return {"class": cls, "box": px, "label_text": None, "confidence": "high"}

    def mbox(self, cls, norm, unc="low"):
        return {"class": cls, "box": norm, "label_text": None, "uncertainty": unc}

    def model(self, name, status, boxes=()):
        return {"crop_sha256": self.shas[name], "status": status, "read_utc": "2026-12-04T12:00:00Z",
                "boxes": list(boxes)}

    def run_eval(self, humans, models, paired=None):
        hdoc = {"items": humans}
        mdoc = {"model": "fake-model", "prompt_version": "test-1", "items": models}
        return em.evaluate(hdoc, mdoc, self.crops, paired)


class MatchingTests(Fixture):
    def test_iou_exactly_at_threshold_matches(self):
        # Human box covers the whole crop. Model box covers its top half: intersection 0.5, union 1, IoU 0.5.
        self.assertEqual(em.iou([0, 0, 1, 1], [0, 0, 1, 0.5]), 0.5)
        pairs = em.match_crop([{"class": "mine", "box": [0, 0, 1, 1]}],
                              [{"class": "mine", "box": [0, 0, 1, 0.5]}])
        self.assertEqual(len(pairs), 1)
        # Just below the threshold does not match.
        self.assertEqual(em.match_crop([{"class": "mine", "box": [0, 0, 1, 1]}],
                                       [{"class": "mine", "box": [0, 0, 1, 0.49]}]), [])

    def test_matching_is_one_to_one(self):
        human = [{"class": "cemetery", "box": [0.1, 0.1, 0.5, 0.5]}]
        model = [{"class": "cemetery", "box": [0.1, 0.1, 0.5, 0.5]},
                 {"class": "cemetery", "box": [0.1, 0.1, 0.5, 0.5]}]
        self.assertEqual(len(em.match_crop(human, model)), 1)

    def test_class_must_match(self):
        human = [{"class": "mine", "box": [0.1, 0.1, 0.5, 0.5]}]
        model = [{"class": "cemetery", "box": [0.1, 0.1, 0.5, 0.5]}]
        self.assertEqual(em.match_crop(human, model), [])

    def test_extra_model_box_counts_as_false_positive(self):
        r = self.run_eval(
            [self.human("a", [self.hbox("mine", [10, 20, 60, 120])])],
            [self.model("a", "model_reading", [self.mbox("mine", [0.1, 0.1, 0.6, 0.6]),
                                               self.mbox("mine", [0.1, 0.1, 0.6, 0.6])])])
        mine = r["per_class"]["mine"]
        self.assertEqual((mine["tp"], mine["fp"], mine["fn"]), (1, 1, 0))
        self.assertEqual(mine["precision_denominator"], 2)
        self.assertEqual(mine["precision"], 0.5)


class DenominatorTests(Fixture):
    def test_unknown_and_unresolved_are_excluded_and_counted(self):
        humans = [
            self.human("a", [self.hbox("mine", [10, 20, 60, 120])]),
            self.human("b", unknown=True, ann="b1"),
            self.human("c", negative=True),
        ]
        models = [
            self.model("a", "model_reading", [self.mbox("mine", [0.1, 0.1, 0.6, 0.6])]),
            self.model("b", "model_reading", [self.mbox("mine", [0.1, 0.1, 0.6, 0.6])]),
            self.model("c", "unresolved"),
        ]
        r = self.run_eval(humans, models)
        self.assertEqual(r["counts"]["human_unknown"], 1)
        self.assertEqual(r["counts"]["human_reviewed"], 2)
        self.assertEqual(r["counts"]["model_unresolved"], 1)
        self.assertEqual(r["counts"]["scored_crops"], 1)
        self.assertEqual(r["slices"]["detection_slice_crops_with_human_boxes"], 1)
        self.assertEqual(r["slices"]["negative_slice_crops_marked_no_listed_class"], 0)
        self.assertEqual(r["slices"]["unknown_human_crops_excluded"], 1)
        self.assertEqual(r["per_class"]["mine"]["precision"], 1.0)

    def test_no_supported_detection_is_scored_as_empty_reading(self):
        humans = [self.human("a", [self.hbox("cemetery", [10, 20, 60, 120])])]
        models = [self.model("a", "no_supported_detection")]
        r = self.run_eval(humans, models)
        c = r["per_class"]["cemetery"]
        self.assertEqual((c["tp"], c["fn"], c["fp"]), (0, 1, 0))
        self.assertEqual(c["recall"], 0.0)
        self.assertIsNone(c["precision"])
        self.assertEqual(c["precision_denominator"], 0)

    def test_no_labels_means_no_numbers(self):
        humans = [self.human("a", unknown=True)]
        models = [self.model("a", "model_reading", [self.mbox("mine", [0.1, 0.1, 0.6, 0.6])])]
        r = self.run_eval(humans, models)
        self.assertIsNone(r["per_class"])
        self.assertIn("no numbers", r["note"])

    def test_empty_scored_set_gives_null_rates(self):
        humans = [self.human("a", [self.hbox("mine", [10, 20, 60, 120])])]
        r = self.run_eval(humans, [])
        self.assertEqual(r["counts"]["human_without_model"], 1)
        self.assertIsNone(r["per_class"]["mine"]["precision"])
        self.assertIsNone(r["per_class"]["mine"]["recall"])
        self.assertIn("no scored crops", r["note"])


class ValidationTests(Fixture):
    def test_invalid_model_box_is_rejected_and_counted_not_repaired(self):
        models = [self.model("a", "model_reading", [
            self.mbox("mine", [0.1, 0.1, 0.6, 0.6]),
            {"class": "lake", "box": [0.1, 0.1, 0.6, 0.6], "label_text": None, "uncertainty": "low"},
        ])]
        sha_map, rejected = em.parse_model({"items": models})
        self.assertGreaterEqual(rejected, 1)
        # A reading with any rejected box is unresolved, not scored with the surviving box.
        self.assertEqual(sha_map[self.shas["a"]]["status"], "unresolved")

    def test_out_of_range_and_inverted_boxes_rejected(self):
        self.assertIsNone(em.valid_model_box({"class": "mine", "box": [0.6, 0.1, 0.2, 0.9], "uncertainty": "low"}))
        self.assertIsNone(em.valid_model_box({"class": "mine", "box": [0.1, 0.1, 1.2, 0.9], "uncertainty": "low"}))
        self.assertIsNone(em.valid_model_box({"class": "mine", "box": [0.1, 0.1, 0.2, 0.9], "uncertainty": "maybe"}))
        self.assertIsNone(em.valid_model_box({"class": "mine", "box": [0.1, 0.1, 0.2, 0.9],
                                              "label_text": 7, "uncertainty": "low"}))
        self.assertIsNotNone(em.valid_model_box({"class": "mine", "box": [0.1, 0.1, 0.2, 0.9],
                                                 "label_text": None, "uncertainty": "low"}))

    def test_empty_model_result_with_boxes_is_rejected(self):
        sha_map, rejected = em.parse_model({"items": [self.model(
            "a", "no_supported_detection", [self.mbox("mine", [0.1, 0.1, 0.6, 0.6])])]})
        self.assertNotIn(self.shas["a"], sha_map)
        self.assertEqual(rejected, 1)

    def test_bad_human_pixel_box_is_hard_error(self):
        with self.assertRaises(em.InputError):
            self.run_eval([self.human("a", [self.hbox("mine", [10, 20, 200, 120])])], [])

    def test_human_needs_boxes_or_negative_flag(self):
        with self.assertRaises(em.InputError):
            self.run_eval([self.human("a")], [])

    def test_unknown_with_boxes_is_error(self):
        with self.assertRaises(em.InputError):
            self.run_eval([self.human("a", [self.hbox("mine", [10, 20, 60, 120])], unknown=True)], [])

    def test_duplicate_human_crop_is_error(self):
        with self.assertRaises(em.InputError):
            self.run_eval([self.human("a", negative=True), self.human("a", negative=True, ann="x")], [])

    def test_bad_class_in_human_box_is_error(self):
        with self.assertRaises(em.InputError):
            self.run_eval([self.human("a", [self.hbox("lake", [10, 20, 60, 120])])], [])


class HashTests(Fixture):
    def test_hash_mismatch_is_refused(self):
        sha = self.shas["a"]
        with open(os.path.join(self.crops, sha + ".png"), "wb") as fh:
            fh.write(b"tampered")
        with self.assertRaises(em.InputError) as ctx:
            self.run_eval([self.human("a", negative=True)], [])
        self.assertIn("hash mismatch", str(ctx.exception))

    def test_missing_crop_is_refused(self):
        os.remove(os.path.join(self.crops, self.shas["b"] + ".png"))
        with self.assertRaises(em.InputError):
            self.run_eval([self.human("b", negative=True)], [])


class PairedTests(Fixture):
    def pair(self, pid, flag, status, adj):
        return {"pair_id": pid, "reference_annotation_id": "ref-" + pid, "model_flag": flag,
                "model_status": status, "adjudication": adj, "adjudicator": "human-2"}

    def test_false_flags_use_adjudicated_flags_as_denominator(self):
        paired = {"items": [
            self.pair("p1", True, "model_reading", "confirmed"),
            self.pair("p2", True, "model_reading", "not_confirmed"),
            self.pair("p3", True, "model_reading", "unresolved"),
            self.pair("p4", False, "model_reading", "not_confirmed"),
            self.pair("p5", True, "unresolved", "not_confirmed"),
        ]}
        humans = [self.human("a", negative=True)]
        r = self.run_eval(humans, [], paired)
        pf = r["paired_flags"]
        self.assertEqual(pf["model_flags"], 3)
        self.assertEqual(pf["adjudicated_flags"], 2)
        self.assertEqual(pf["unresolved_flags"], 1)
        self.assertEqual(pf["false_flags"], 1)
        self.assertEqual(pf["false_flag_rate"], 0.5)
        self.assertEqual(pf["reference_annotation_ids"], ["ref-p1", "ref-p2", "ref-p3"])

    def test_paired_requires_adjudicator_and_reference(self):
        bad = {"items": [dict(self.pair("p", True, "model_reading", "confirmed"), adjudicator="")]}
        with self.assertRaises(em.InputError):
            self.run_eval([self.human("a", negative=True)], [], bad)
        bad2 = {"items": [dict(self.pair("p", True, "model_reading", "confirmed"), reference_annotation_id="")]}
        with self.assertRaises(em.InputError):
            self.run_eval([self.human("a", negative=True)], [], bad2)

    def test_no_paired_numbers_without_labels(self):
        paired = {"items": [self.pair("p1", True, "model_reading", "not_confirmed")]}
        r = self.run_eval([self.human("a", unknown=True)], [], paired)
        self.assertIn("note", r["paired_flags"])
        self.assertNotIn("false_flag_rate", r["paired_flags"])


class CliTests(Fixture):
    def test_cli_error_exit_code_and_json_output(self):
        hp = os.path.join(self.tmp.name, "h.json")
        mp = os.path.join(self.tmp.name, "m.json")
        with open(hp, "w") as fh:
            json.dump({"items": [self.human("a", negative=True)]}, fh)
        with open(mp, "w") as fh:
            json.dump({"items": []}, fh)
        out = io.StringIO()
        with redirect_stdout(out):
            code = em.main(["--human", hp, "--model", mp, "--crops-dir", self.crops])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())["iou_threshold"], 0.5)
        err = io.StringIO()
        with redirect_stderr(err):
            code = em.main(["--human", hp, "--model", mp, "--crops-dir", os.path.join(self.tmp.name, "nope")])
        self.assertEqual(code, 2)
        self.assertIn("error", err.getvalue())


if __name__ == "__main__":
    unittest.main()
