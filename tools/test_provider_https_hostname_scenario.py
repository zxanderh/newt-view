import copy
import pathlib
import unittest
import ssl
import provider_https_hostname_scenario as scenario


class HostnameMismatchTests(unittest.TestCase):
    def sample(self):
        token = "a" * 32
        def event(kind, host, suffix, code=0):
            return {"kind": kind, "url": "https://" + host + ":123/cookie-probe?token=" + token + suffix,
                    "code": code, "owner": True, "onUi": True}
        return {"token": token, "hostnameOracle": {"localhostDnsSan": True, "ipSanAbsent": True, "localhostCaTrusted": True, "ipCaTrusted": True},
                "hostnameTrusted": {"completed": True, "events": [event("finish", "localhost", "hostnametrusted")]},
                "hostnameCancel": {"completed": True, "certificateSha256": "leaf", "events": [event("sslError", "127.0.0.1", "hostnamecancel", 2)]},
                "hostnameProceed": {"completed": True, "events": [event("sslError", "127.0.0.1", "hostnameproceed", 2)]},
                "hostnameRequests": {"hostnameTrusted": [{"path": "/cookie-probe"}], "hostnameCancel": [], "hostnameProceed": []}}

    def test_cancel_proof_and_proceed_is_observational(self):
        sample = self.sample(); requests = sample["hostnameRequests"]
        self.assertEqual(scenario.validate_hostname(sample, requests, "leaf", sample), ([], []))
        alternate = copy.deepcopy(requests); alternate["hostnameProceed"] = [{"path": "/cookie-probe"}]
        errors, differences = scenario.validate_hostname(sample, alternate, "leaf", sample)
        self.assertEqual(errors, []); self.assertTrue(differences)
        for name in ("code", "fingerprint", "cancelNetwork", "trust"):
            case = copy.deepcopy(sample); rows = copy.deepcopy(requests)
            if name == "code": case["hostnameCancel"]["events"][0]["code"] = 3
            if name == "fingerprint": case["hostnameCancel"]["certificateSha256"] = "wrong"
            if name == "cancelNetwork": rows["hostnameCancel"] = [{"path": "/cookie-probe"}]
            if name == "trust": case["hostnameOracle"]["ipCaTrusted"] = False
            self.assertTrue(scenario.validate_hostname(case, rows, "leaf")[0])

    def test_leaf_has_only_localhost_dns_san(self):
        path = pathlib.Path(__file__).parent / "fixtures/cookie-policy-tls/TEST_ONLY_localhost_only.pem"
        cert = ssl._ssl._test_decode_cert(str(path))
        self.assertEqual(cert["subjectAltName"], (("DNS", "localhost"),))


if __name__ == "__main__": unittest.main()
