import copy
import unittest

from tools.provider_popup_reuse_scenario import BODY, CASES, validate_popup_reuse


class PopupReuseValidationTest(unittest.TestCase):
    def setUp(self):
        self.result = {"token": "a" * 32, "status": "passed", "cases": {
            name: {"defaultMultipleWindows": False, "createCount": 0,
                   "targetLoaded": True, "sameView": True, "gesture": {"trusted": True, "active": True}}
            for name in CASES}}
        self.result["cases"]["script"]["windowOpenReturn"] = "same"
        self.result["cases"]["script-noopener"]["windowOpenReturn"] = "null"
        self.requests = [
            {"path": "/popup-reuse-main", "case": "link", "method": "GET", "body": ""},
            {"path": "/popup-reuse-target", "case": "link", "method": "GET", "body": ""},
            {"path": "/popup-reuse-main", "case": "form", "method": "GET", "body": ""},
            {"path": "/popup-reuse-target", "case": "form", "method": "POST", "body": BODY},
            {"path": "/popup-reuse-main", "case": "script", "method": "GET", "body": ""},
            {"path": "/popup-reuse-target", "case": "script", "method": "GET", "body": ""},
            {"path": "/popup-reuse-main", "case": "script-noopener", "method": "GET", "body": ""},
            {"path": "/popup-reuse-target", "case": "script-noopener", "method": "GET", "body": ""},
        ]

    def test_valid_reuse(self):
        self.assertEqual(([], []), validate_popup_reuse(self.result, self.requests))

    def test_post_body_and_method_required(self):
        self.requests[3]["body"] = ""
        self.assertTrue(validate_popup_reuse(self.result, self.requests)[0])

    def test_script_outcome_compared_to_stock(self):
        baseline = copy.deepcopy(self.result)
        baseline["fixtureRequests"] = copy.deepcopy(self.requests)
        self.result["cases"]["script"]["targetLoaded"] = False
        self.assertIn("script", validate_popup_reuse(self.result, self.requests, baseline)[1])

    def test_reuse_and_default_setting_required(self):
        self.result["cases"]["link"]["sameView"] = False
        self.result["cases"]["form"]["defaultMultipleWindows"] = True
        self.assertEqual(2, len(validate_popup_reuse(self.result, self.requests)[0]))


if __name__ == "__main__":
    unittest.main()
