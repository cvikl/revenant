import copy
import unittest

from server.comparison import summarize


class ComparisonRules(unittest.TestCase):
    def setUp(self):
        self.earlier = {"effective_year": 1895, "scan_id": 1, "crop_sha256": "a"}
        self.detection = {"uncertainty": "low"}
        self.checks = [
            {"effective_year": 1947, "scan_id": 2, "later_sha256": "b", "earlier_sha256": "a", "finish_reason": "STOP", "status": "not_detected"},
            {"effective_year": 1956, "scan_id": 3, "later_sha256": "c", "earlier_sha256": "a", "finish_reason": "STOP", "status": "not_detected"},
        ]

    def state(self, checks=None, earlier=None, detection=None):
        return summarize(earlier or self.earlier, detection or self.detection,
                         self.checks if checks is None else checks)["state"]

    def test_two_distinct_negative_pairs_make_candidate(self):
        self.assertEqual(self.state(), "candidate_vanished")

    def test_one_negative_is_insufficient(self):
        self.assertEqual(self.state(self.checks[:1]), "insufficient_evidence")

    def test_duplicate_scan_hash_or_year_cannot_satisfy_gate(self):
        for field in ("scan_id", "later_sha256", "effective_year"):
            with self.subTest(field=field):
                checks = copy.deepcopy(self.checks)
                checks[1][field] = checks[0][field]
                self.assertNotEqual(self.state(checks), "candidate_vanished")

    def test_same_pixels_as_earlier_are_not_new_evidence(self):
        checks = copy.deepcopy(self.checks)
        checks[0]["later_sha256"] = "a"
        self.assertNotEqual(self.state(checks), "candidate_vanished")

    def test_positive_later_check_breaks_negative_run(self):
        checks = copy.deepcopy(self.checks)
        checks[1]["status"] = "depicted"
        self.assertEqual(self.state(checks), "still_depicted")

    def test_niles_pattern_is_not_flagged(self):
        checks = copy.deepcopy(self.checks)
        checks[0]["status"] = "depicted"
        self.assertEqual(self.state(checks), "insufficient_evidence")

    def test_unresolved_and_truncated_checks_are_not_negative(self):
        for field, value in (("status", "unresolved"), ("finish_reason", "MAX_TOKENS")):
            checks = copy.deepcopy(self.checks)
            checks[1][field] = value
            self.assertEqual(self.state(checks), "unresolved")

    def test_partial_coverage_and_changed_provenance_block_candidate(self):
        for field, value in (("coverage_note", "sheet clipped"), ("earlier_sha256", "wrong")):
            checks = copy.deepcopy(self.checks)
            checks[1][field] = value
            self.assertNotEqual(self.state(checks), "candidate_vanished")

    def test_uncertain_earlier_evidence_is_unresolved(self):
        self.assertEqual(self.state(detection={"uncertainty": "high"}), "unresolved")


if __name__ == "__main__":
    unittest.main()
