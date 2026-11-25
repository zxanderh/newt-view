import copy
import unittest

from tools.provider_popup_scenario import validate_popup


class PopupValidationTest(unittest.TestCase):
    def setUp(self):
        token = "a" * 32
        self.result = {
            "token": token, "status": "passed",
            "rejected": {
                "mainUrl": "http://127.0.0.1:1234/popup-main?token=" + token + "&phase=reject",
                "createCount": 1, "isUserGesture": True, "createOwner": True,
                "createOnUi": True, "defaultJsAutoOpen": False, "transportSent": 0,
                "popupStarts": 0, "popupFinishes": 0, "closeCallbacks": 0,
                "page": {"href": "http://127.0.0.1:1234/popup-main?token=" + token + "&phase=reject",
                         "origin": "http://127.0.0.1:1234", "trusted": True,
                         "activation": True, "openResult": "null", "message": None,
                         "sourceOk": False},
            },
            "accepted": {
                "mainUrl": "http://127.0.0.1:1234/popup-main?token=" + token + "&phase=accept",
                "createCount": 1, "isUserGesture": True, "createOwner": True,
                "createOnUi": True, "defaultJsAutoOpen": False, "transportSent": 1,
                "popupStarts": 1, "popupFinishes": 1, "closeCallbacks": 1,
                "closeOwner": True, "closeOnUi": True,
                "targetUrl": "http://127.0.0.1:1234/popup-target?token=" + token + "&phase=accept",
                "page": {"href": "http://127.0.0.1:1234/popup-main?token=" + token + "&phase=accept",
                         "origin": "http://127.0.0.1:1234", "trusted": True,
                         "activation": True, "openResult": "opened",
                         "message": {"token": token, "storage": True,
                             "href": "http://127.0.0.1:1234/popup-target?token=" + token + "&phase=accept"},
                         "sourceOk": True},
            },
        }
        self.requests = [
            {"phase": "reject", "path": "/popup-main"},
            {"phase": "accept", "path": "/popup-main"},
            {"phase": "accept", "path": "/popup-target"},
        ]

    def test_valid_popup_transport(self):
        errors, differences = validate_popup(self.result, self.requests)
        self.assertEqual([], errors)
        self.assertEqual([], differences)

    def test_rejected_popup_must_not_reach_target(self):
        self.requests.insert(1, {"phase": "reject", "path": "/popup-target"})
        errors, _ = validate_popup(self.result, self.requests)
        self.assertTrue(any("request sequence" in error for error in errors))

    def test_untrusted_gesture_is_rejected(self):
        self.result["accepted"]["isUserGesture"] = False
        errors, _ = validate_popup(self.result, self.requests)
        self.assertTrue(any("callback evidence" in error for error in errors))

    def test_rejected_window_return_value_is_compared(self):
        baseline = copy.deepcopy(self.result)
        baseline["rejected"]["page"]["openResult"] = "opened"
        errors, differences = validate_popup(self.result, self.requests, baseline)
        self.assertEqual([], errors)
        self.assertEqual(["rejected"], [difference["field"] for difference in differences])


if __name__ == "__main__":
    unittest.main()
