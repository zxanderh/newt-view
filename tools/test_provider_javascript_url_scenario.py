import copy
import pathlib
import tempfile
import unittest
from unittest import mock

import provider_javascript_url_scenario as scenario


class JavascriptUrlScenarioTests(unittest.TestCase):
    base = "http://127.0.0.1:4444"

    def sample(self):
        url = self.base + "/javascript-page"
        callbacks = [
            {"phase": "startup", "kind": "pageStarted", "url": url, "onUi": True},
            {"phase": "startup", "kind": "title", "url": "JavaScript fixture", "onUi": True},
            {"phase": "startup", "kind": "pageFinished", "url": url, "onUi": True},
            {"phase": "enabledJavascriptUrl", "kind": "title", "url": "JS URL title", "onUi": True},
        ]

        def state(name, title, doc, deltas=None):
            item = {"name": name, "url": url, "originalUrl": url, "title": title, "pageStarts": 1,
                    "pageFinishes": 1, "titleCallbacks": 1 if name == "initial" else 2,
                    "document": {"href": url, **doc}}
            if deltas is not None:
                item["callbackDelta"] = deltas
            return item

        return {"status": "passed", "passed": True, "token": "token1",
                "initial": state("initial", "JavaScript fixture", {"origin": "http://127.0.0.1", "marker": "Page global fixture"}),
                "enabled": state("enabled", "JS URL title", {"origin": "http://127.0.0.1", "sideEffect": "ran", "marker": "javascript url mutation"},
                                  {"pageStarts": 0, "pageFinishes": 0, "titleCallbacks": 1}),
                "disabled": state("disabled", "JS URL title", {"sideEffect": None, "marker": "javascript url mutation"},
                                   {"pageStarts": 0, "pageFinishes": 0, "titleCallbacks": 0}),
                "encoded": state("encoded", "JS URL title", {"origin": self.base, "value": "encoded # %", "marker": "javascript url mutation"},
                                 {"pageStarts": 0, "pageFinishes": 0, "titleCallbacks": 0}),
                "replacement": {**state("replacement", "JS replacement", {"origin": self.base, "body": "replacement body", "replacement": "replacement body", "oldMarker": None},
                                        {"pageStarts": 0, "pageFinishes": 0, "titleCallbacks": 1}), "progressTrace": [10, 100]},
                "afterReplacement": {"url": self.base + "/navigation/a", "pageStarts": 1, "pageFinishes": 1},
                "callbacks": callbacks, "directLoadOverrides": 0}

    def test_accepts_side_effect_url_retention_and_disabled_control(self):
        self.assertEqual(scenario.validate_javascript_url(self.sample(), self.base), ([], []))

    def test_rejects_missing_effect_wrong_url_and_wrong_callback_thread(self):
        result = self.sample()
        result["enabled"]["document"]["sideEffect"] = None
        result["disabled"]["url"] = "javascript:window.x=1"
        result["callbacks"][0]["onUi"] = False
        errors, _ = scenario.validate_javascript_url(result, self.base)
        self.assertIn("enabled javascript: URL side effect missing", errors)
        self.assertIn("disabled framework URL changed", errors)
        self.assertIn("invalid callback trace", errors)

    def test_candidate_must_match_stock_callback_and_dom_observations(self):
        baseline = self.sample()
        candidate = copy.deepcopy(baseline)
        self.assertEqual(scenario.validate_javascript_url(candidate, self.base, baseline), ([], []))
        candidate["enabled"]["callbackDelta"]["pageFinishes"] = 1
        errors, differences = scenario.validate_javascript_url(candidate, self.base, baseline)
        self.assertFalse(errors)
        self.assertEqual(differences[0]["field"], "enabled")

    def test_encoded_and_replacement_must_be_observed_and_match_stock(self):
        baseline = self.sample()
        for field in ("encoded", "replacement"):
            candidate = copy.deepcopy(baseline)
            del candidate[field]["document"]["origin"]
            errors, _ = scenario.validate_javascript_url(candidate, self.base, baseline)
            self.assertIn(f"missing {field} observation", errors)
            candidate = copy.deepcopy(baseline)
            candidate[field]["document"]["href"] = "different"
            _, differences = scenario.validate_javascript_url(candidate, self.base, baseline)
            self.assertTrue(any(item["field"] == field for item in differences))

    def test_progress_sequences_can_differ_but_must_complete(self):
        stock = self.sample()
        candidate = copy.deepcopy(stock)
        candidate["replacement"]["progressTrace"] = [15, 50, 100]
        self.assertEqual(scenario.validate_javascript_url(candidate, self.base, stock), ([], []))
        candidate["replacement"]["progressTrace"] = [15, 50]
        errors, _ = scenario.validate_javascript_url(candidate, self.base, stock)
        self.assertIn("string-result javascript: URL did not report completed progress", errors)

    def test_runner_writes_comparison_result(self):
        result = self.sample()
        device = mock.Mock()
        device.run_instrumentation.return_value = result
        with tempfile.TemporaryDirectory() as directory:
            output = scenario.run_javascript_url_scenario(device, {"baseUrl": self.base}, pathlib.Path(directory), "stock")
            self.assertTrue(output["passed"])
            self.assertTrue((pathlib.Path(directory) / "stock-result.json").is_file())


if __name__ == "__main__":
    unittest.main()
