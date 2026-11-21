import copy
import pathlib
import tempfile
import unittest
from unittest import mock

import provider_scroll_metrics_scenario as scenario


class ScrollMetricsScenarioTests(unittest.TestCase):
    base = "http://127.0.0.1:4444"
    url = base + "/javascript-page"

    def sample(self):
        def point(label, x, y, ox, oy):
            return {"label": label, "url": self.url,
                    "document": {"href": self.url, "origin": self.base, "scrollX": x, "scrollY": y,
                                 "scrollMaxX": 2200, "scrollMaxY": 3700, "width": 3000, "height": 4500,
                                 "visualWidth": 400, "visualHeight": 700, "visualScale": 1.0,
                                 "devicePixelRatio": 2.0, "innerWidth": 400, "innerHeight": 700},
                    "metrics": {"rangeX": 6000, "rangeY": 9000, "extentX": 400, "extentY": 700,
                                "offsetX": ox, "offsetY": oy, "viewWidth": 400, "viewHeight": 700,
                                "viewScrollX": ox, "viewScrollY": oy}}
        return {"status": "passed", "passed": True,
                "top": point("top", 0, 0, 0, 0), "far": point("far", 0, 1500, 0, 3000),
                "returnedTop": point("returnedTop", 0, 0, 0, 0),
                "callbacks": [{"kind": "pageStarted", "owner": True, "onUi": True},
                              {"kind": "pageFinished", "owner": True, "onUi": True}]}

    def test_accepts_real_overflow_and_scroll_observation(self):
        self.assertEqual(scenario.validate_scroll_metrics(self.sample(), self.base), ([], []))

    def test_rejects_fake_range_and_nonmoving_offsets(self):
        result = self.sample()
        result["top"]["metrics"]["rangeY"] = 700
        result["far"]["metrics"]["offsetY"] = 0
        errors, _ = scenario.validate_scroll_metrics(result, self.base)
        self.assertIn("framework ranges do not exceed viewport extents", errors)
        self.assertIn("framework offsets did not follow real scrolling", errors)

    def test_requires_same_stock_and_candidate_metrics(self):
        stock = self.sample()
        candidate = copy.deepcopy(stock)
        self.assertEqual(scenario.validate_scroll_metrics(candidate, self.base, stock), ([], []))
        candidate["far"]["metrics"]["offsetY"] -= 1
        errors, differences = scenario.validate_scroll_metrics(candidate, self.base, stock)
        self.assertFalse(errors)
        self.assertEqual(differences[0]["field"], "far")

    def test_runner_writes_result(self):
        device = mock.Mock()
        device.run_instrumentation.return_value = self.sample()
        with tempfile.TemporaryDirectory() as directory:
            result = scenario.run_scroll_metrics_scenario(device, {"baseUrl": self.base}, pathlib.Path(directory), "stock")
            self.assertTrue(result["passed"])
            self.assertTrue((pathlib.Path(directory) / "stock-result.json").is_file())


if __name__ == "__main__":
    unittest.main()
