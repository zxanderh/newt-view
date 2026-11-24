import copy
import unittest
import provider_https_trust_scenario as scenario


class HttpsTrustTests(unittest.TestCase):
    token = "a" * 32

    def policy(self, blocked):
        url = "http://localhost:123/cookie-probe?token=" + self.token + "cleartext"
        events = ([{"kind": "error", "url": url, "code": -1}] if blocked else [])
        return {"completed": True, "events": events + [{"kind": "finish", "url": url, "code": 0}]}

    def sample(self):
        return {"token": self.token,
                "platformTlsPolicy": {"trustedHostAccepted": True, "configuredAnchorUsed": True, "ipHostRejected": True},
                "ipTrustFailure": [{"class": "java.security.cert.CertificateException", "message": "fixture", "reason": None}],
                "trusted": {"starts": 1, "finishes": 1, "sslErrors": 0, "sslPrimary": -1,
                            "mainErrors": 0, "mainErrorCode": 0, "completed": True},
                "rejected": {"starts": 0, "finishes": 1, "sslErrors": 1, "sslPrimary": 3,
                             "mainErrors": 0, "mainErrorCode": 0, "completed": True},
                "cleartext": self.policy(True), "redirect": self.policy(True)}

    def validate(self, result, baseline=None, **changes):
        args = {"cleartext_requests": [], "redirect_requests": [{"path": "redirect"}], "redirect_target_requests": []}
        args.update(changes)
        return scenario.validate(result, [{"path": "/cookie-probe"}], [], baseline, **args)

    def test_validates_and_compares_complete_result(self):
        baseline = self.sample()
        self.assertEqual(self.validate(baseline, baseline), ([], []))
        candidate = copy.deepcopy(baseline)
        candidate["rejected"]["sslPrimary"] = 4
        self.assertTrue(self.validate(candidate, baseline)[1])

    def test_tls_oracle_rejects_each_missing_or_failed_check(self):
        for key in ("trustedHostAccepted", "configuredAnchorUsed", "ipHostRejected"):
            with self.subTest(key=key):
                candidate = self.sample(); candidate["platformTlsPolicy"][key] = False
                self.assertIn("Android host TLS trust oracle mismatch", self.validate(candidate)[0])
        candidate = self.sample(); del candidate["platformTlsPolicy"]
        self.assertIn("Android host TLS trust oracle mismatch", self.validate(candidate)[0])

    def test_rejects_missing_or_unsafe_evidence(self):
        for name, kwargs in (("cleartext", {"cleartext_requests": [{}]}),
                             ("redirect", {"redirect_target_requests": [{}]}),
                             ("redirect source", {"redirect_requests": []})):
            with self.subTest(name=name): self.assertTrue(self.validate(self.sample(), **kwargs)[0])
        missing = self.sample(); del missing["rejected"]
        self.assertTrue(self.validate(missing)[0])

    def test_ssl_decision_collection_compares_stock_without_assuming_proceed(self):
        result = self.sample()
        digest = "a" * 64
        def sample(name):
            url = "https://127.0.0.1:123/cookie-probe?token=" + self.token + name
            return {"completed": True, "certificateSha256": digest,
                    "events": [{"kind": "sslError", "url": url, "code": 3, "owner": True, "onUi": True},
                               {"kind": "finish", "url": url, "code": 0, "owner": True, "onUi": True}]}
        result["sslCancel"] = sample("sslcancel")
        result["sslProceed"] = sample("sslproceed")
        for proceed in ([], [{"path": "/cookie-probe", "cookie": ""}]):
            with self.subTest(proceed=proceed):
                requests = {"sslCancel": [], "sslProceed": proceed}
                result["sslDecisionRequests"] = copy.deepcopy(requests)
                self.assertEqual(scenario.validate_ssl_decisions(result, requests, digest, result), ([], []))
                candidate = copy.deepcopy(result); candidate["sslProceed"]["events"][0]["owner"] = False
                self.assertTrue(scenario.validate_ssl_decisions(candidate, requests, digest, result)[0])
                bad = {"sslCancel": [{"path": "/cookie-probe"}], "sslProceed": proceed}
                self.assertTrue(scenario.validate_ssl_decisions(result, bad, digest)[0])
                candidate = copy.deepcopy(result); candidate["sslProceed"]["certificateSha256"] = "wrong"
                self.assertTrue(scenario.validate_ssl_decisions(candidate, requests, digest)[0])
                changed = {"sslCancel": [], "sslProceed": [] if proceed else [{"path": "/cookie-probe"}]}
                self.assertTrue(scenario.validate_ssl_decisions(result, changed, digest, result)[1])

    def test_https_network_gate_rejects_partial_and_wrong_path_evidence(self):
        result = self.sample()
        evidence = [[{"path": "/cookie-probe"}], [], [], [{"path": "/https-trust-redirect"}], []]
        self.assertEqual(scenario.https_network_trust_errors(result, *evidence), [])
        for index in range(len(evidence)):
            with self.subTest(index=index):
                changed = copy.deepcopy(evidence)
                changed[index] = ([{"path": "/wrong"}] if not changed[index] else [])
                self.assertTrue(scenario.https_network_trust_errors(result, *changed))
        changed = copy.deepcopy(evidence); changed[0].append({"path": "/other"})
        self.assertTrue(scenario.https_network_trust_errors(result, *changed))
        changed_result = copy.deepcopy(result); changed_result["platformTlsPolicy"]["ipHostRejected"] = False
        self.assertTrue(scenario.https_network_trust_errors(changed_result, *evidence))
        changed_result = copy.deepcopy(result); changed_result["rejected"]["sslPrimary"] = 4
        self.assertEqual(scenario.https_network_trust_errors(changed_result, *evidence), [])
        self.assertTrue(self.validate(changed_result, result)[1])

    def test_late_ssl_decision_capture_and_parity(self):
        token = self.token
        old = "https://127.0.0.1:443/cookie-probe?token=" + token + "ssllateold"
        new = "https://localhost:443/cookie-probe?token=" + token + "ssllatereplacement"
        result = {"token": token, "lateSslDecision": {"handlerCaptured": True,
                  "replacementFinishedBeforeProceed": True, "staleProceedInvoked": True,
                  "events": [{"kind": "sslError", "url": old, "code": 3, "owner": True, "onUi": True},
                             {"kind": "finish", "url": new, "code": 0, "owner": True, "onUi": True}]},
                  "lateSslRequests": {"old": [], "replacement": [{"path": "/cookie-probe"}]}}
        requests = result["lateSslRequests"]
        self.assertEqual(scenario.validate_late_ssl_decision(result, requests, result), ([], []))
        alternate = copy.deepcopy(requests); alternate["old"] = [{"path": "/cookie-probe"}]
        errors, differences = scenario.validate_late_ssl_decision(result, alternate, result)
        self.assertEqual(errors, []); self.assertTrue(differences)
        for kind in ("nohandler", "noreplacement", "wrongowner", "wrongpath"):
            value = copy.deepcopy(result); traffic = copy.deepcopy(requests)
            if kind == "nohandler": value["lateSslDecision"]["handlerCaptured"] = False
            if kind == "noreplacement": value["lateSslDecision"]["replacementFinishedBeforeProceed"] = False
            if kind == "wrongowner": value["lateSslDecision"]["events"][0]["owner"] = False
            if kind == "wrongpath": traffic["replacement"][0]["path"] = "/wrong"
            self.assertTrue(scenario.validate_late_ssl_decision(value, traffic)[0])

    def test_cleartext_scope_checks_allow_block_redirect_and_subresource(self):
        result = {"token": self.token, "targetSdk": 33, "networkSecurityPolicy": {"127.0.0.1": True, "localhost": False},
                  "allowed": self.policy(False), "cleartext": self.policy(True),
                  "httpRedirect": self.policy(True), "page": self.policy(False), "workerResult": "loaded,blocked"}
        requests = {key: [{"path": path}] for key, path in scenario.ALLOWED_HTTP_PATHS.items()}
        requests.update({key: [] for key in scenario.BLOCKED_HTTP_CASES})
        self.assertEqual(scenario.validate_cleartext(result, requests, result), ([], []))
        for key in requests:
            changed = copy.deepcopy(requests); changed[key] = [] if changed[key] else [{}]
            self.assertTrue(scenario.validate_cleartext(result, changed)[0], key)
        changed = copy.deepcopy(result); changed["cleartext"] = self.policy(False)
        self.assertTrue(scenario.validate_cleartext(changed, requests)[0])
        self.assertEqual(scenario.cleartext_network_errors(changed["workerResult"], requests), [])
        changed = copy.deepcopy(result); changed["workerResult"] = "loaded,loaded"
        self.assertTrue(scenario.validate_cleartext(changed, requests)[0])
        changed = copy.deepcopy(result); changed["networkSecurityPolicy"]["localhost"] = True
        self.assertTrue(scenario.validate_cleartext(changed, requests)[0])

    def test_legacy_target_requires_all_exact_allowed_paths(self):
        result = {"token": self.token, "targetSdk": 25, "networkSecurityPolicy": {"127.0.0.1": True, "localhost": False},
                  "allowed": self.policy(False), "cleartext": self.policy(False), "httpRedirect": self.policy(False),
                  "page": self.policy(False), "workerResult": "loaded,loaded"}
        requests = {key: [{"path": path}] for key, path in {**scenario.ALLOWED_HTTP_PATHS, **scenario.BLOCKED_HTTP_PATHS}.items()}
        self.assertEqual(scenario.validate_cleartext(result, requests, result), ([], []))
        for name in scenario.BLOCKED_HTTP_PATHS:
            with self.subTest(name=name):
                changed = copy.deepcopy(requests); changed[name] = [{"path": "/incorrect"}]
                self.assertTrue(scenario.validate_cleartext(result, changed)[0])
        changed = copy.deepcopy(result); changed["targetSdk"] = 33
        self.assertTrue(scenario.validate_cleartext(changed, requests)[0])


if __name__ == "__main__": unittest.main()
