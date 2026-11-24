import unittest

from tools.provider_http_auth_scenario import validate_http_auth


class HttpAuthValidationTest(unittest.TestCase):
    def setUp(self):
        self.result = {"token": "a" * 32, "observations": {}}
        for name, realm, count in (("retry", "fixture-retry", 2),
                                   ("accept", "fixture-accept", 1),
                                   ("cancel", "fixture-cancel", 1),
                                   ("replace", "fixture-replace", 1)):
            callbacks = []
            for index in range(1, count + 1):
                callbacks.append({"host": "127.0.0.1", "realm": realm, "call": index,
                                  "inputClass": "wrong" if name == "retry" and index == 1 else "correct",
                                  "useStoredCredentials": True, "owner": True, "onUi": True})
            self.result["observations"][name] = {
                "authCallbacksCompleted": True, "terminalObserved": True,
                "callbackCount": count, "callbacks": callbacks,
                "finishes": 1, "mainErrors": 0,
                "staleProceedInvoked": name == "replace",
            }
        self.result["observations"]["cancel"]["callbacks"][0]["inputClass"] = "cancel"
        self.rows = {
            "retry": [{"credentialClass": "none", "accepted": False},
                      {"credentialClass": "other", "accepted": False},
                      {"credentialClass": "correct", "accepted": True}],
            "accept": [{"credentialClass": "none", "accepted": False},
                       {"credentialClass": "correct", "accepted": True}],
            "cancel": [{"credentialClass": "none", "accepted": False}],
            "replace": [{"credentialClass": "none", "accepted": False}],
        }

    def test_valid_summary_contains_no_raw_credentials(self):
        errors, differences = validate_http_auth(self.result, "http://127.0.0.1:1234", self.rows)
        self.assertEqual([], errors)
        self.assertEqual([], differences)

    def test_missing_retry_callback_is_rejected(self):
        retry = self.result["observations"]["retry"]
        retry.update(authCallbacksCompleted=False, callbackCount=0, callbacks=[])
        self.rows["retry"] = [{"credentialClass": "none", "accepted": False}]
        errors, _ = validate_http_auth(self.result, "http://127.0.0.1:1234", self.rows)
        self.assertTrue(any("retry" in error for error in errors))

    def test_raw_credential_fields_are_rejected(self):
        self.rows["accept"][0]["authorization"] = "Basic do-not-record"
        errors, _ = validate_http_auth(self.result, "http://127.0.0.1:1234", self.rows)
        self.assertTrue(any("raw credential" in error for error in errors))

    def test_stale_credentials_are_rejected(self):
        self.rows["replace"].append({"credentialClass": "correct", "accepted": True})
        errors, _ = validate_http_auth(self.result, "http://127.0.0.1:1234", self.rows)
        self.assertTrue(any("replace" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
