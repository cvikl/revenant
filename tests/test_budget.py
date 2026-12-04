import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from server import contract
from server.app import ApiError, App
from server.limits import ConfigError, Limiter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NILES = {"source": "seed", "location_id": "niles", "objectid": 34214}
COMPARE = {"location_id": "niles", "earlier_objectid": 34220, "detection_id": "d1",
           "later_objectids": [34216, 34214]}
NO_COOLDOWN = {"model": 0, "crop": 0, "coverage": 0, "geocode": 0}


class CountingReader:
    def __init__(self):
        self.calls = 0

    def status(self):
        return {"configured": True, "credential_source": "environment", "model": "fake-model",
                "provider": "test", "prompt_version": "t"}

    def compare(self, earlier_png, later_png, det):
        self.calls += 1
        return compare_outcome()

    def read(self, png):
        self.calls += 1
        out = contract.interpret(json.dumps({"detections": []}), "STOP")
        return dict(out, origin="live", model="fake-model", prompt_version="t", read_utc="2026-12-04T00:00:00Z",
                    elapsed_seconds=0.1, finish_reason="STOP", usage=None)


def compare_outcome():
    return dict(contract.unresolved_check("test"), status="not_detected", finish_reason="STOP",
                read_utc="2026-12-04T12:00:00Z", elapsed_seconds=1.0, model="fake-model",
                prompt_version="revenant-compare-1")


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "state", "budget.json")

    def tearDown(self):
        self.tmp.cleanup()

    def limiter(self, cap, **kw):
        return Limiter(NO_COOLDOWN, cap, budget_path=self.path, **kw)

    def used_on_disk(self):
        with open(self.path, encoding="utf-8") as fh:
            return json.load(fh)["used"]

    def test_cap_holds_after_restart(self):
        first = self.limiter(2)
        for _ in range(2):
            self.assertIsNone(first.reserve_model_call())
            first.release_model_call()
        self.assertEqual(first.reserve_model_call(), "cap")
        restarted = self.limiter(2)
        self.assertEqual(restarted.snapshot()["calls_used"], 2)
        self.assertEqual(restarted.reserve_model_call(), "cap")
        self.assertEqual(self.used_on_disk(), 2)

    def test_call_is_counted_at_reservation_and_not_refunded(self):
        lim = self.limiter(3)
        self.assertIsNone(lim.reserve_model_call())
        lim.release_model_call()
        self.assertEqual(self.limiter(3).snapshot()["calls_used"], 1)

    def test_busy_refusal_does_not_spend_budget(self):
        lim = self.limiter(5, max_concurrent_model=1)
        self.assertIsNone(lim.reserve_model_call())
        self.assertEqual(lim.reserve_model_call(), "busy")
        self.assertEqual(self.used_on_disk(), 1)

    def test_cap_wins_over_busy(self):
        lim = self.limiter(1, max_concurrent_model=1)
        self.assertIsNone(lim.reserve_model_call())
        self.assertEqual(lim.reserve_model_call(), "cap")

    def test_lowering_the_cap_below_the_count_refuses(self):
        lim = self.limiter(3)
        for _ in range(3):
            self.assertIsNone(lim.reserve_model_call())
            lim.release_model_call()
        lowered = self.limiter(1)
        self.assertEqual(lowered.reserve_model_call(), "cap")
        self.assertEqual(lowered.snapshot()["calls_remaining"], 0)

    def test_corrupt_file_at_startup_is_a_config_error_and_is_left_alone(self):
        os.makedirs(os.path.dirname(self.path))
        for bad in ("not json", "[]", '{"version": 1, "used": -1}', '{"version": 1, "used": true}',
                    '{"version": 2, "used": 0}', '{"used": 0}'):
            with open(self.path, "w", encoding="utf-8") as fh:
                fh.write(bad)
            with self.assertRaises(ConfigError):
                self.limiter(5)
            with open(self.path, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), bad)

    def test_file_corrupted_while_running_fails_closed(self):
        lim = self.limiter(5)
        self.assertIsNone(lim.reserve_model_call())
        lim.release_model_call()
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("{broken")
        self.assertEqual(lim.reserve_model_call(), "budget_unavailable")
        snap = lim.snapshot()
        self.assertFalse(snap["budget_available"])
        self.assertIsNone(snap["calls_used"])
        self.assertEqual(snap["calls_remaining"], 0)
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{broken")

    def test_failed_write_refuses_without_spending_or_leaking_a_slot(self):
        lim = self.limiter(5, max_concurrent_model=1)
        with mock.patch("server.limits.os.replace", side_effect=OSError("disk full")):
            self.assertEqual(lim.reserve_model_call(), "budget_unavailable")
        self.assertEqual(lim.snapshot()["calls_used"], 0)
        self.assertIsNone(lim.reserve_model_call())
        self.assertEqual(self.used_on_disk(), 1)
        leftovers = [n for n in os.listdir(os.path.dirname(self.path)) if n.startswith(".budget-")]
        self.assertEqual(leftovers, [])

    def test_threads_cannot_exceed_the_cap(self):
        lim = self.limiter(5, max_concurrent_model=50)
        results = []
        def worker():
            results.append(lim.reserve_model_call())
        threads = [threading.Thread(target=worker) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count(None), 5)
        self.assertEqual(self.used_on_disk(), 5)

    def test_separate_processes_share_one_count(self):
        script = (
            "import sys\n"
            "from server.limits import Limiter\n"
            "lim = Limiter({}, 12, 100, budget_path=sys.argv[1])\n"
            "print(sum(1 for _ in range(10) if lim.reserve_model_call() is None))\n"
        )
        procs = [subprocess.Popen([sys.executable, "-c", script, self.path], cwd=ROOT,
                                  stdout=subprocess.PIPE, text=True) for _ in range(3)]
        granted = sum(int(p.communicate(timeout=60)[0]) for p in procs)
        self.assertEqual(granted, 12)
        self.assertEqual(self.used_on_disk(), 12)

    def test_without_a_budget_path_snapshot_says_the_count_is_not_persistent(self):
        lim = Limiter(NO_COOLDOWN, 3)
        self.assertIsNone(lim.reserve_model_call())
        snap = lim.snapshot()
        self.assertFalse(snap["budget_persistent"])
        self.assertEqual(snap["calls_used"], 1)
        self.assertEqual(Limiter(NO_COOLDOWN, 3).snapshot()["calls_used"], 0)

    def test_persistent_snapshot_says_so(self):
        self.assertTrue(self.limiter(3).snapshot()["budget_persistent"])


class AppBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "budget.json")
        self.reader = CountingReader()

    def tearDown(self):
        self.tmp.cleanup()

    def app(self, cap=1, **kw):
        return App(os.path.join(ROOT, "dist"), os.path.join(ROOT, "seed"), os.path.join(self.tmp.name, "cache"),
                   max_model_calls=cap, model_cooldown=0, reader=self.reader, budget_path=self.path, **kw)

    def test_status_is_truthful_when_the_cap_is_exhausted(self):
        app = self.app(cap=1)
        self.assertTrue(app.status()["live_reading_enabled"])
        app.do_reread("c", NILES)
        s = app.status()
        self.assertFalse(s["live_reading_enabled"])
        self.assertEqual(s["live_reading_blocked"], "call_cap")
        self.assertEqual((s["calls_used"], s["calls_cap"], s["calls_remaining"]), (1, 1, 0))
        self.assertTrue(s["budget_persistent"])

    def test_restarted_app_refuses_without_calling_the_model(self):
        self.app(cap=1).do_reread("c", NILES)
        self.assertEqual(self.reader.calls, 1)
        restarted = self.app(cap=1)
        self.assertFalse(restarted.status()["live_reading_enabled"])
        with self.assertRaises(ApiError) as ctx:
            restarted.do_reread("c", NILES)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (429, "call_cap"))
        self.assertEqual(self.reader.calls, 1)

    def test_unreadable_budget_blocks_reads_and_status_says_why(self):
        app = self.app(cap=5)
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("garbage")
        s = app.status()
        self.assertFalse(s["live_reading_enabled"])
        self.assertEqual(s["live_reading_blocked"], "budget_unavailable")
        with self.assertRaises(ApiError) as ctx:
            app.do_reread("c", NILES)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (503, "budget_unavailable"))
        self.assertEqual(self.reader.calls, 0)

    def test_unknown_refusal_reason_still_refuses(self):
        app = self.app(cap=5)
        app.limiter.reserve_model_call = lambda: "something-new"
        with self.assertRaises(ApiError) as ctx:
            app.do_reread("c", NILES)
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(self.reader.calls, 0)

    def test_missing_credential_blocks_status_even_with_budget_left(self):
        self.reader.status = lambda: {"configured": False, "credential_source": None, "model": "m",
                                      "provider": "t", "prompt_version": "t"}
        s = self.app(cap=5).status()
        self.assertFalse(s["live_reading_enabled"])
        self.assertEqual(s["live_reading_blocked"], "no_credential")

    def test_paired_review_spends_two_persistent_calls_and_stops_after_restart(self):
        app = self.app(cap=3)
        review = app.do_compare("c", dict(COMPARE))["review"]
        self.assertEqual([c["status"] for c in review["checks"]], ["not_detected", "not_detected"])
        self.assertEqual(self.reader.calls, 2)
        restarted = self.app(cap=3)
        self.assertEqual(restarted.status()["calls_remaining"], 1)
        with self.assertRaises(ApiError) as ctx:
            restarted.do_compare("c", dict(COMPARE))
        self.assertEqual((ctx.exception.status, ctx.exception.code), (429, "call_cap"))
        self.assertEqual(self.reader.calls, 2)

    def test_paired_review_with_unreadable_budget_makes_no_call(self):
        app = self.app(cap=5)
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("garbage")
        with self.assertRaises(ApiError) as ctx:
            app.do_compare("c", dict(COMPARE))
        self.assertEqual((ctx.exception.status, ctx.exception.code), (503, "budget_unavailable"))
        self.assertEqual(self.reader.calls, 0)

    def test_paired_review_checks_become_unresolved_when_the_budget_fails_between_calls(self):
        app = self.app(cap=5)
        real = app.limiter.reserve_model_call
        forced = iter([None, "budget_unavailable"])

        def reserve():
            reason = next(forced)
            return real() if reason is None else reason

        app.limiter.reserve_model_call = reserve
        review = app.do_compare("c", dict(COMPARE))["review"]
        self.assertEqual([c["status"] for c in review["checks"]], ["not_detected", "unresolved"])
        self.assertEqual(self.reader.calls, 1)
        self.assertIn("could not be verified", review["checks"][1]["explanation"])

    def test_bad_budget_file_stops_startup(self):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("garbage")
        with self.assertRaises(ConfigError):
            self.app()


if __name__ == "__main__":
    unittest.main()
