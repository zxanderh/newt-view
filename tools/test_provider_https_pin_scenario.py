import copy
import unittest
import tempfile
import threading
from types import SimpleNamespace
from unittest import mock
import provider_https_pin_scenario as scenario


class PinMismatchTests(unittest.TestCase):
    def sample(self):
        return {"token": "a" * 32,
                "pinOracle": {"controlAccepted": True, "pinUnmatched": True, "appRejected": True},
                "pinTrustFailure": [{"class": "java.security.cert.CertificateException", "message": "fixture", "reason": None}],
                "pinRequests": [], "pinProceed": {"completed": True, "events": [{"kind": "sslError", "owner": True, "onUi": True, "url": "https://localhost:443/cookie-probe?token=" + "a" * 32 + "pin", "code": 3}]}}

    def test_rejects_unproven_or_successful_request(self):
        good = self.sample()
        self.assertEqual(scenario.validate_pin(good, [], good), ([], []))
        for key in good["pinOracle"]:
            bad = copy.deepcopy(good); bad["pinOracle"][key] = False
            self.assertTrue(scenario.validate_pin(bad, [])[0])
        bad = copy.deepcopy(good); bad["pinProceed"]["events"] = [{"kind": "error", "owner": True, "onUi": True}]
        self.assertEqual(scenario.validate_pin(bad, [])[0], [])
        bad["pinProceed"]["events"].append({"kind": "error", "owner": True, "onUi": True})
        self.assertTrue(scenario.validate_pin(bad, [])[0])
        bad = copy.deepcopy(good); del bad["pinTrustFailure"]
        self.assertTrue(scenario.validate_pin(bad, [])[0])
        self.assertEqual(scenario.validate_pin(good, [{"path": "/cookie-probe"}])[0], [])
        self.assertTrue(scenario.validate_pin(good, [{"path": "/cookie-probe"}] * 2)[0])
        self.assertTrue(scenario.validate_pin(good, [{"path": "/wrong"}])[0])
        bad = copy.deepcopy(good); bad["pinProceed"]["events"] = [{"kind": "error", "owner": True, "onUi": True}]
        self.assertTrue(scenario.validate_pin(bad, [{"path": "/cookie-probe"}])[0])
        bad = copy.deepcopy(good); bad["pinProceed"]["events"][0]["url"] = "https://wrong/"
        self.assertTrue(scenario.validate_pin(bad, [{"path": "/cookie-probe"}])[0])
        self.assertTrue(scenario.validate_pin(good, None)[0])


    def test_strict_stock_parity_and_network_gate_are_independent(self):
        stock = self.sample(); stock["pinRequests"] = [{"path": "/cookie-probe"}]; stock["passed"] = True
        device = mock.Mock(); device.run_instrumentation.return_value = copy.deepcopy(stock)
        server = SimpleNamespace(cookie_probe_lock=threading.Lock(), cookie_probe_requests={stock["token"] + "pin": stock["pinRequests"]})
        with tempfile.TemporaryDirectory() as out:
            result = scenario.run_https_pin_scenario(device, {}, out, "candidate", server, stock)
        self.assertTrue(result["checks"]["httpsPinMismatch"]["passed"])
        self.assertFalse(result["checks"]["httpsPinNetworkEnforcement"]["passed"])
        actual = copy.deepcopy(stock); actual["pinProceed"]["events"] = [{"kind": "error", "owner": True, "onUi": True}]
        errors, differences = scenario.validate_pin(actual, [], stock)
        self.assertEqual(errors, [])
        self.assertEqual({d["field"] for d in differences}, {"pinProceed", "pinRequests"})


if __name__ == "__main__": unittest.main()
