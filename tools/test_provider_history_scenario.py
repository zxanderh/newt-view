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


class HistoryListScenarioTests(unittest.TestCase):
    base = "http://127.0.0.1:4444"
    token = "token1"

    def url(self, name):
        return f"{self.base}/history?token={self.token}&entry={name}"

    def snapshot(self, entries, index):
        return {"size": len(entries), "currentIndex": index,
                "items": [{"url": self.url(entry), "originalUrl": self.url(entry), "title": f"History {entry}"}
                          for entry in entries]}

    def sample(self):
        four = self.snapshot(["A", "B", "C", "D"], 3)
        observations = {"initial": self.snapshot([], -1), "fourEntries": four,
                        "afterTraversal": self.snapshot(["A", "B", "C", "D"], 1),
                        "savedAfterTraversal": copy.deepcopy(four),
                        "bounds": {"negativeIsNull": True, "sizeIsNull": True},
                        "branchReplacement": self.snapshot(["A", "B", "D"], 2),
                        "clearHistory": self.snapshot(["D"], 0),
                        "loadAfterClear": self.snapshot(["D", "E"], 1),
                        "redirectHistory": {"size": 3, "currentIndex": 2, "items": [
                            {"url": self.url("D"), "originalUrl": self.url("D"), "title": "History D"},
                            {"url": self.url("E"), "originalUrl": self.url("E"), "title": "History E"},
                            {"url": self.base + "/navigation/b", "originalUrl": self.base + "/navigation/redirect", "title": "Navigation B"}]},
                        "redirectChainHistory": {"size": 4, "currentIndex": 3, "items": [
                            {"url": self.url("D"), "originalUrl": self.url("D"), "title": "History D"},
                            {"url": self.url("E"), "originalUrl": self.url("E"), "title": "History E"},
                            {"url": self.base + "/navigation/b", "originalUrl": self.base + "/navigation/redirect", "title": "Navigation B"},
                            {"url": self.base.replace("127.0.0.1", "localhost", 1) + "/navigation/c",
                             "originalUrl": self.base + "/navigation/redirect-chain", "title": "Navigation C"}]}}
        return {"status": "passed", "passed": True, "token": self.token,
                "historyListChecks": {key: "passed" for key in history.LIST_CHECKS},
                "historyListObservations": observations,
                "pages": [self.url(entry) for entry in ("A", "B", "C", "D", "B", "D", "E")]
                         + [self.base + "/navigation/b", self.base.replace("127.0.0.1", "localhost", 1) + "/navigation/c"]}

    def test_accepts_full_list_contract(self):
        self.assertEqual(history.validate_history_list(self.sample(), self.base), ([], []))

    def test_detects_mutated_snapshot_and_wrong_item_metadata(self):
        result = self.sample()
        result["historyListObservations"]["savedAfterTraversal"]["items"][0]["title"] = "mutated"
        errors, _ = history.validate_history_list(result, self.base)
        self.assertIn("copied WebBackForwardList changed after traversal", errors)
        self.assertIn("history-list item mismatch: savedAfterTraversal[0]", errors)

    def test_compares_candidate_with_stock_after_normalizing_token(self):
        baseline = self.sample()
        candidate = copy.deepcopy(baseline)
        candidate["token"] = "token2"
        for value in candidate["historyListObservations"].values():
            for item in value.get("items", []):
                item["url"] = item["url"].replace("token=token1", "token=token2")
                item["originalUrl"] = item["originalUrl"].replace("token=token1", "token=token2")
        candidate["pages"] = [url.replace("token=token1", "token=token2") for url in candidate["pages"]]
        self.assertEqual(history.validate_history_list(candidate, self.base, baseline), ([], []))
        candidate["historyListObservations"]["clearHistory"]["items"][0]["title"] = "different"
        errors, differences = history.validate_history_list(candidate, self.base, baseline)
        self.assertTrue(errors)
        self.assertEqual(differences[0]["field"], "historyListObservations")

    def test_runner_emits_contract_check(self):
        candidate = self.sample()
        device = mock.Mock()
        device.run_instrumentation.return_value = candidate
        with tempfile.TemporaryDirectory() as path:
            result = history.run_history_list_scenario(device, {"baseUrl": self.base}, pathlib.Path(path), "candidate")
            self.assertTrue(result["passed"])
            self.assertTrue(result["checks"]["historyListContract"]["passed"])

    def test_redirect_original_url_is_observed_and_paired(self):
        stock = self.sample()
        candidate = copy.deepcopy(stock)
        self.assertEqual(history.validate_history_list(candidate, self.base, stock), ([], []))
        candidate["historyListObservations"]["redirectHistory"]["items"][2]["originalUrl"] = self.base + "/navigation/b"
        errors, differences = history.validate_history_list(candidate, self.base, stock)
        self.assertFalse(errors)
        self.assertEqual(differences[0]["field"], "historyListObservations")

    def test_cross_origin_redirect_chain_requires_one_entry_and_original_start_url(self):
        result = self.sample()
        self.assertEqual(history.validate_history_list(result, self.base), ([], []))
        chain = result["historyListObservations"]["redirectChainHistory"]
        chain["items"][3]["originalUrl"] = self.base.replace("127.0.0.1", "localhost", 1) + "/navigation/redirect-chain"
        self.assertIn("cross-origin redirect chain original/final URL or title mismatch",
                      history.validate_history_list(result, self.base)[0])
        chain["items"][3]["originalUrl"] = self.base + "/navigation/redirect-chain"
        chain["size"] = 5
        self.assertIn("cross-origin redirect chain did not create exactly one history entry",
                      history.validate_history_list(result, self.base)[0])


if __name__ == "__main__": unittest.main()
