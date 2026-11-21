import copy
import unittest
import provider_https_trust_scenario as scenario


class HttpsTrustTests(unittest.TestCase):
    def sample(self):
        return {"token": "a" * 32,
                "trusted": {"starts": 1, "finishes": 1, "sslErrors": 0, "sslPrimary": -1,
                            "mainErrors": 0, "mainErrorCode": 0, "completed": True},
                "rejected": {"starts": 0, "finishes": 1, "sslErrors": 1, "sslPrimary": 3,
                             "mainErrors": 0, "mainErrorCode": 0, "completed": True}}

    def test_validates_and_compares_complete_result(self):
        baseline = self.sample()
        self.assertEqual(scenario.validate(baseline, [{"path": "/cookie-probe"}], [], baseline), ([], []))
        candidate = copy.deepcopy(baseline)
        candidate["rejected"]["sslPrimary"] = 4
        self.assertTrue(scenario.validate(candidate, [{"path": "/cookie-probe"}], [], baseline)[1])

    def test_rejects_missing_or_unsafe_evidence(self):
        for case in ("missing", "no_trusted_request", "rejected_request", "ssl_proceeded"):
            with self.subTest(case=case):
                result = self.sample(); trusted = [{"path": "/cookie-probe"}]; rejected = []
                if case == "missing": del result["rejected"]
                if case == "no_trusted_request": trusted = []
                if case == "rejected_request": rejected = [{"path": "/cookie-probe"}]
                if case == "ssl_proceeded": result["rejected"]["sslErrors"] = 0
                self.assertTrue(scenario.validate(result, trusted, rejected)[0])


if __name__ == "__main__": unittest.main()
