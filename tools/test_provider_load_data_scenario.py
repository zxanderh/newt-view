import copy
import unittest
import provider_load_data_scenario as scenario


class LoadDataTests(unittest.TestCase):
    def sample(self):
        doc = {"text": "% # +", "origin": "null", "hash": "", "characterSet": "UTF-8", "href": "data:text/html,x"}
        return {"targetSdk": 33, "cases": {name: {"url": "data:text/html,x", "originalUrl": None, "document": dict(doc)} for name in scenario.CASES},
                "callbacks": [{"phase": name, "kind": kind, "url": "data:text/html,x", "onUi": True}
                              for name in sorted(scenario.CASES) for kind in ("start", "finish")]}

    def test_stock_values_are_observed_and_compared(self):
        stock = self.sample(); candidate = copy.deepcopy(stock)
        self.assertEqual(scenario.validate(stock, stock), ([], []))
        candidate["cases"]["fragment"]["document"]["hash"] = "#fragment"
        self.assertTrue(scenario.validate(candidate, stock)[1])

    def test_incomplete_evidence_fails(self):
        for field in ("targetSdk", "cases", "callbacks"):
            with self.subTest(field=field):
                result = self.sample(); del result[field]
                self.assertTrue(scenario.validate(result)[0])

    def test_only_mime_charset_whitespace_is_normalized(self):
        stock = self.sample(); candidate = copy.deepcopy(stock)
        stock["cases"]["base64"]["document"]["href"] = "data:text/html; charset=utf-8,x; charset=y"
        candidate["cases"]["base64"]["document"]["href"] = "data:text/html;charset=utf-8,x; charset=y"
        self.assertEqual(scenario.validate(candidate, stock), ([], []))
        candidate["cases"]["base64"]["document"]["href"] = "data:text/html;charset=utf-8,x;charset=y"
        self.assertTrue(scenario.validate(candidate, stock)[1])

    def test_compares_the_same_framework_target(self):
        stock = self.sample()
        candidate = copy.deepcopy(stock)
        candidate["targetSdk"] = 28
        errors, differences = scenario.validate(candidate, stock)
        self.assertFalse(errors)
        self.assertEqual([item["field"] for item in differences], ["targetSdk"])


if __name__ == "__main__": unittest.main()
