import unittest

import provider_local_content_baseline as baseline


class LocalContentBaselineValidationTest(unittest.TestCase):
    def result(self):
        document = {"href": "http://127.0.0.1/base/history", "origin": "http://127.0.0.1",
                    "baseURI": "http://127.0.0.1/base/", "url": "http://127.0.0.1/base/history",
                    "text": "café 世界", "imageComplete": True, "imageNaturalWidth": 1}
        return {"status": "passed", "token": "token1",
                "withBase": {"callbackUrl": "http://127.0.0.1/history", "url": "http://127.0.0.1/history",
                             "originalUrl": "http://127.0.0.1/history", "document": document},
                "nullBase": {"callbackUrl": None, "url": None, "originalUrl": None,
                             "document": {**document, "text": "null base 世界"}},
                "callbacks": [{"kind": "pageFinished"}, {"kind": "pageFinished"}]}

    def test_accepts_complete_observation_and_relative_resource(self):
        events = [{"path": "/local-content/token1/base/relative.png"}]
        self.assertEqual(baseline.validate(self.result(), events), [])

    def test_rejects_missing_relative_resource(self):
        errors = baseline.validate(self.result(), [])
        self.assertIn("relative base-URL image did not make exactly one fixture request", errors)

    def test_rejects_history_fetch_and_broken_image(self):
        result = self.result()
        result["withBase"]["document"]["imageNaturalWidth"] = 0
        events = [{"path": "/local-content/token1/base/relative.png"},
                  {"path": "/local-content/token1/history-entry"}]
        self.assertEqual(baseline.validate(result, events),
                         ["relative image did not decode", "history URL was fetched"])

    def test_rejects_incomplete_document_observation(self):
        result = self.result()
        del result["withBase"]["document"]["origin"]
        errors = baseline.validate(result, [{"path": "/local-content/token1/base/relative.png"}])
        self.assertIn("missing withBase document field: origin", errors)


if __name__ == "__main__":
    unittest.main()
