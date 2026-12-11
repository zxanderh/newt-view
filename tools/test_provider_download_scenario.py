import unittest

import provider_download_scenario as scenario


class DownloadScenarioTests(unittest.TestCase):
    def setUp(self):
        self.base = "http://127.0.0.1:19001"
        self.token = "download_fixture_token"
        self.url = f"{self.base}/download-probe?token={self.token}"
        self.result = {"status": "passed", "baseUrl": self.base, "token": self.token,
            "callbackCount": 1, "callbacks": [{"url": self.url, "userAgent": "FixtureAgent/1",
                "contentDisposition": scenario.CONTENT_DISPOSITION, "mimeType": scenario.MIME_TYPE,
                "contentLength": len(scenario.BODY), "owner": True, "onUi": True}]}
        self.requests = [{"method": "GET", "url": self.url, "userAgent": "FixtureAgent/1"}]

    def test_accepts_complete_single_download_observation(self):
        self.assertEqual(scenario.validate(self.result, self.requests, self.base), [])

    def test_rejects_changed_content_disposition_and_duplicate_callbacks(self):
        self.result["callbacks"][0]["contentDisposition"] = "download-contract.txt"
        errors = scenario.validate(self.result, self.requests, self.base)
        self.assertTrue(any("contentDisposition mismatch" in error for error in errors))
        self.result["callbackCount"] = 2
        self.result["callbacks"].append(dict(self.result["callbacks"][0]))
        self.assertTrue(any("exactly one" in error
            for error in scenario.validate(self.result, self.requests, self.base)))

    def test_rejects_missing_or_wrong_thread_identity(self):
        self.result["callbacks"][0]["onUi"] = False
        self.assertTrue(any("onUi mismatch" in error
            for error in scenario.validate(self.result, self.requests, self.base)))


if __name__ == "__main__":
    unittest.main()
