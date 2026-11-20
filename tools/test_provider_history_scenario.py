import copy
import json
import pathlib
import tempfile
import unittest
from unittest import mock

import provider_history_scenario as history


class HistoryScenarioTests(unittest.TestCase):
    base = "http://127.0.0.1:4444"
    token = "token1"
    def url(self, name): return f"{self.base}/history?token={self.token}&entry={name}"
    def sample(self):
        initial = {name: False for name in ("back", "forward", *history.OFFSETS, "zero", "minimum", "maximum")}
        observations = {"initial": initial}
        for key, (entry, values) in history.BOUNDS.items():
            item = dict(zip(history.OFFSETS, values))
            item.update(url=self.url(entry), back=values[2], forward=values[3], zero=True, minimum=False, maximum=False)
            observations[key] = item
        for name in ("zeroAction", "minimumAction", "maximumAction"):
            observations[name] = {"before": {"url": self.url("D")}, "after": {"url": self.url("D")}, "finishedDelta": 0}
        return {"status": "passed", "passed": True, "token": self.token,
                "checks": {key: "passed" for key in history.CHECKS}, "observations": observations,
                "pages": [self.url(entry) for entry in ("A", "B", "C", "D", "A", "C", "D")]}

    def test_baseline_and_zero_offset_comparison(self):
        baseline = self.sample(); candidate = self.sample()
        self.assertEqual(history.validate_history(candidate, self.base, baseline), ([], []))
        candidate["observations"]["backThree"]["zero"] = False
        errors, differences = history.validate_history(candidate, self.base, baseline)
        self.assertEqual(errors, [])
        self.assertEqual(differences[0]["field"], "backThree.zero")

    def test_zero_action_callback_and_url_change_are_strictly_compared(self):
        baseline = self.sample()
        candidate = copy.deepcopy(baseline)
        candidate["observations"]["zeroAction"]["finishedDelta"] = 1
        errors, differences = history.validate_history(candidate, self.base, baseline)
        self.assertFalse(errors)
        self.assertEqual(differences[0]["field"], "zeroAction")
        candidate["observations"]["zeroAction"]["finishedDelta"] = 0
        candidate["observations"]["zeroAction"]["after"]["url"] = self.url("C")
        self.assertEqual(history.validate_history(candidate, self.base, baseline)[1][0]["field"], "zeroAction")

    def test_rejects_wrong_bounds_overflow_url_trace_and_missing_checks(self):
        for kind in ("bounds", "url", "trace", "check", "initial", "direction", "action"):
            with self.subTest(kind=kind):
                result = self.sample()
                if kind == "bounds": result["observations"]["fourEntries"]["minus3"] = False
                if kind == "url": result["observations"]["cleared"]["url"] = self.url("C")
                if kind == "trace": result["pages"].remove(self.url("B"))
                if kind == "check": result["checks"].pop("clearHistory")
                if kind == "initial": result["observations"]["initial"].pop("zero")
                if kind == "direction": result["observations"]["forwardTwo"]["forward"] = False
                if kind == "action": result["observations"].pop("minimumAction")
                self.assertTrue(history.validate_history(result, self.base)[0])

    def test_extreme_query_is_observed_and_strictly_compared(self):
        stock = self.sample(); stock["observations"]["initial"]["minimum"] = True
        stock["observations"]["fourEntries"]["minimum"] = True
        candidate = self.sample()
        self.assertEqual(history.validate_history(stock, self.base)[0], [])
        errors, differences = history.validate_history(candidate, self.base, stock)
        self.assertEqual(errors, [])
        self.assertEqual({item["field"] for item in differences}, {"initial.minimum", "fourEntries.minimum"})
        device = mock.Mock(); device.run_instrumentation.return_value = candidate
        with tempfile.TemporaryDirectory() as path:
            result = history.run_history_scenario(device, {"baseUrl": self.base}, pathlib.Path(path), "candidate", stock, strict_extremes=False)
            self.assertTrue(result["passed"])
            self.assertEqual(len(result["extremeDifferences"]), 2)
            self.assertIn("extreme differences remain unresolved", result["historyScope"])

    def test_runner_preserves_failure_and_reports_candidate_difference(self):
        baseline = self.sample(); candidate = copy.deepcopy(baseline)
        candidate["observations"]["cleared"]["zero"] = False
        device = mock.Mock(); device.run_instrumentation.return_value = candidate
        with tempfile.TemporaryDirectory() as path:
            result = history.run_history_scenario(device, {"baseUrl": self.base}, pathlib.Path(path), "candidate", baseline)
            self.assertFalse(result["passed"])
            self.assertEqual(result["historyDifferences"][0]["field"], "cleared.zero")
            self.assertEqual(json.loads(pathlib.Path(path, "candidate-result.json").read_text())["status"], "failed")


if __name__ == "__main__": unittest.main()
