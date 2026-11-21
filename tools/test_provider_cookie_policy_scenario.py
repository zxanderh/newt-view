import copy
import pathlib
import tempfile
import unittest
from unittest import mock

import provider_cookie_policy_scenario as scenario
from test_provider_cookie_policy_baseline import CookiePolicyBaselineValidationTests


class PolicyComparisonTests(unittest.TestCase):
    def test_normalizes_tokens_and_ports_but_detects_live_policy_changes(self):
        base = CookiePolicyBaselineValidationTests().sample()
        candidate = copy.deepcopy(base)
        candidate["token"] = "def"
        candidate["cookieName"] = "pdef"
        def replace(value):
            if isinstance(value, dict): return {k: replace(v) for k, v in value.items()}
            if isinstance(value, str): return value.replace("abc", "def").replace(":123", ":456")
            return value
        candidate["observations"] = replace(candidate["observations"])
        base["fixtureEvents"] = [{"path": "/cookie-probe", "cookie": "pabc_http=secret"},
                                 {"path": "/cookie-probe", "cookie": ""}]
        candidate["fixtureEvents"] = [{"path": "/cookie-probe", "cookie": "pdef_http=secret"},
                                      {"path": "/cookie-probe", "cookie": ""}]
        self.assertEqual(scenario.compare(candidate, base), [])
        candidate["fixtureEvents"][1]["cookie"] = "pdef_http=secret"
        self.assertEqual(scenario.compare(candidate, base)[0]["field"], "navigationRequestCookies")
        candidate["fixtureEvents"][1]["cookie"] = ""
        candidate["observations"]["thirdPartyBlockedLive"]["network"] = "pdef_third_seed=seed"
        self.assertEqual(scenario.compare(candidate, base)[0]["field"], "thirdPartyBlockedLive")

    def test_incomplete_candidate_cannot_pass(self):
        result = {"passed": False, "error": "policy unsupported", "checks": {}}
        server = mock.MagicMock()
        server.cookie_probe_requests.get.return_value = []
        server.cookie_policy_events.get.return_value = []
        device = mock.Mock()
        device.run_instrumentation.return_value = result
        with tempfile.TemporaryDirectory() as out:
            actual = scenario.run_cookie_policy_scenario(device, {}, out, "candidate", server, server,
                                                         CookiePolicyBaselineValidationTests().sample())
            self.assertFalse(actual["passed"])
            self.assertTrue(actual["checks"]["cookiePolicy"]["errors"])
            self.assertTrue(actual["cookieDifferences"])
            self.assertTrue(pathlib.Path(out, "candidate-result.json").exists())


if __name__ == "__main__": unittest.main()
