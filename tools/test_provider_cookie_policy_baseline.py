import copy
import unittest
import provider_cookie_policy_baseline as baseline


class CookiePolicyBaselineValidationTests(unittest.TestCase):
    def sample(self):
        callback = lambda name: {"name": name, "result": True, "thread": "main", "creatorLooper": True, "callbackCount": 1}
        live = {"done": True, "before": "", "after": "x=1", "network": "x=1", "nativeGet": "x=1"}
        return {"token": "abc", "cookieName": "pabc", "checks": {"setCallbacksRecorded": "passed", "livePolicyRecorded": "passed", "thirdPartyPolicyRecorded": "passed", "chipsPolicyRecorded": "passed"},
                "callbacks": [callback(name) for name in baseline.CALLBACKS],
                "observations": {"managerBeforeView": True, "originalAccept": True,
                    "acceptEnabled": True, "acceptDisabled": False, "acceptReenabled": True,
                    "responseEnabled": {"done": True, "status": 200, "before": "", "after": "pabc_response_enabled=written", "network": "pabc_response_enabled=written", "nativeGet": "pabc_response_enabled=written"},
                    "responseDisabled": {"done": True, "status": 200, "before": "", "after": "", "network": "", "nativeGet": None},
                    "responseReenabled": {"done": True, "status": 200, "before": "", "after": "", "network": "", "nativeGet": None},
                    "enabled": dict(live), "disabled": dict(live), "disabledNewDocument": dict(live), "disabledManagerNative": None, "reenabled": dict(live),
                    "targetSdk": 33, "thirdPartyDefaultFirst": False, "thirdPartyDefaultSecond": False,
                    "chipsAllowed": {"done": True, "token": "abc", "view": "allow", "step": "initial", "origin": "https://localhost:123", "before": "pabc_chips_allow=server", "after": "pabc_chips_allow=server; pabc_chips_js_allow_initial=written", "network": "pabc_chips_allow=server; pabc_chips_js_allow_initial=written", "error": None},
                    "chipsBlocked": {"done": True, "token": "abc", "view": "block", "step": "initial", "origin": "https://localhost:123", "before": "pabc_chips_block=server", "after": "pabc_chips_block=server; pabc_chips_js_block_initial=written", "network": "pabc_chips_block=server; pabc_chips_js_block_initial=written", "error": None},
                    "chipsBlockedToAllowed": {"done": True, "token": "abc", "view": "block", "step": "reenabledLive", "origin": "https://localhost:123", "before": "", "after": "pabc_chips_js_block_reenabledLive=written", "network": "pabc_chips_js_block_reenabledLive=written", "error": None},
                    "chipsSecondReblocked": {"done": True, "token": "abc", "view": "block", "step": "blockedLive", "origin": "https://localhost:123", "before": "", "after": "pabc_chips_js_block_blockedLive=written", "network": "pabc_chips_js_block_blockedLive=written", "error": None},
                    "thirdPartySeedNative": "pabc_third_seed=seed", "thirdPartyAllowSetting": True, "thirdPartyBlockSetting": False,
                    "thirdPartyAllowed": {"done": True, "token": "abc", "view": "allow", "origin": "https://localhost:123", "before": "pabc_third_seed=seed; pabc_set_allow=written", "after": "", "network": "pabc_third_seed=seed", "error": None},
                    "thirdPartyBlockedLive": {"done": True, "token": "abc", "view": "allow", "step": "blockedLive", "origin": "https://localhost:123", "before": "pabc_third_seed=seed", "after": "pabc_js_allow_blockedLive=written", "network": "", "error": None},
                    "thirdPartyReenabledLive": {"done": True, "token": "abc", "view": "allow", "step": "reenabledLive", "origin": "https://localhost:123", "before": "", "after": "", "network": "pabc_third_seed=seed; pabc_js_allow_blockedLive=written", "error": None},
                    "thirdPartyTransitionFirstSetting": True, "thirdPartyTransitionSecondSetting": True,
                    "thirdPartyConcurrentAllowed": {"done": True, "token": "abc", "view": "allow", "step": "reenabledLive", "origin": "https://localhost:123", "before": "", "after": "", "network": "pabc_third_seed=seed; pabc_js_allow_blockedLive=written", "error": None},
                    "thirdPartyBlockedToAllowed": {"done": True, "token": "abc", "view": "block", "step": "reenabledLive", "origin": "https://localhost:123", "before": "", "after": "", "network": "pabc_third_seed=seed", "error": None},
                    "thirdPartySecondReblocked": {"done": True, "token": "abc", "view": "block", "step": "blockedLive", "origin": "https://localhost:123", "before": "", "after": "", "network": "", "error": None},
                    "thirdPartyBlocked": {"done": True, "token": "abc", "view": "block", "origin": "https://localhost:123", "before": "", "after": "", "network": "", "error": None}}}

    def policy_events(self):
        return ([{"path": path, "view": view, "host": ("127.0.0.1:123" if path.endswith("-top") else "localhost:123")}
                for view in ("allow", "block") for path in ("/cookie-policy-top", "/cookie-policy-frame", "/cookie-policy-echo") for _ in range((4 if view == "allow" else 3) if path == "/cookie-policy-echo" else 1)]
                + [{"path": path, "view": view, "host": ("127.0.0.1:123" if path.endswith("-top") else "localhost:123")}
                   for view in ("allow", "block") for path in ("/cookie-chips-top", "/cookie-chips-frame", "/cookie-chips-echo")
                   for _ in range(3 if view == "block" and path == "/cookie-chips-echo" else 1)])

    def test_recorded_values_are_not_predetermined(self):
        result = self.sample(); events = [{"path": "/cookie-probe"}] * 2 + [{"path": "/cookie-echo"}] * 5 + [{"path": "/cookie-policy-set-response", "phase": p} for p in ("enabled", "disabled", "reenabled")]
        for item in result["callbacks"]: item["result"] = False
        result["observations"]["disabled"].update(after="", network="", nativeGet=None)
        self.assertEqual(baseline.validate(result, events, self.policy_events()), [])

    def test_missing_or_malformed_evidence_fails(self):
        events = [{"path": "/cookie-probe"}] * 2 + [{"path": "/cookie-echo"}] * 5 + [{"path": "/cookie-policy-set-response", "phase": p} for p in ("enabled", "disabled", "reenabled")]
        for kind in ("callbacks", "phase", "network", "cleanup", "thread", "initial", "acceptReadback", "newDocument", "managerRead", "reload", "liveToggle", "response", "responseEvent"):
            with self.subTest(kind=kind):
                result = copy.deepcopy(self.sample()); fixture = list(events)
                if kind == "callbacks": result["callbacks"].pop()
                if kind == "phase": del result["observations"]["disabled"]
                if kind == "network": fixture.pop(2)
                if kind == "cleanup": result["cleanupError"] = "failure"
                if kind == "thread": result["callbacks"][0]["creatorLooper"] = None
                if kind == "initial": result["observations"]["managerBeforeView"] = False
                if kind == "acceptReadback": result["observations"]["acceptDisabled"] = True
                if kind == "newDocument": del result["observations"]["disabledNewDocument"]
                if kind == "managerRead": del result["observations"]["disabledManagerNative"]
                if kind == "reload": fixture.pop(0)
                if kind == "liveToggle": result["observations"]["thirdPartyBlockedLive"]["step"] = "wrong"
                if kind == "response": result["observations"]["responseEnabled"]["after"] = ""
                if kind == "responseEvent": fixture.pop()
                self.assertTrue(baseline.validate(result, fixture, self.policy_events()))


    def test_second_view_live_transitions_are_required(self):
        events = ([{"path": "/cookie-probe"}] * 2 + [{"path": "/cookie-echo"}] * 5
                  + [{"path": "/cookie-policy-set-response", "phase": p} for p in ("enabled", "disabled", "reenabled")])
        for key in ("thirdPartyConcurrentAllowed", "thirdPartyBlockedToAllowed", "thirdPartySecondReblocked"):
            value = self.sample(); del value["observations"][key]
            self.assertTrue(baseline.validate(value, events, self.policy_events()))
        value = self.sample(); value["observations"]["thirdPartyTransitionSecondSetting"] = False
        self.assertTrue(baseline.validate(value, events, self.policy_events()))

    def test_creation_snapshot_and_live_network_rules(self):
        events = ([{"path": "/cookie-probe"}] * 2 + [{"path": "/cookie-echo"}] * 5
                  + [{"path": "/cookie-policy-set-response", "phase": p} for p in ("enabled", "disabled", "reenabled")])
        value = self.sample()
        self.assertEqual(baseline.validate(value, events, self.policy_events()), [])
        value["observations"]["thirdPartyBlockedToAllowed"]["before"] = "pabc_third_seed=seed"
        self.assertIn("initially blocked document cookie visibility mismatch: thirdPartyBlockedToAllowed",
                      baseline.validate(value, events, self.policy_events()))
        value = self.sample(); value["observations"]["thirdPartyBlockedLive"]["network"] = "pabc_third_seed=seed"
        self.assertIn("blocked third-party network cookie present: thirdPartyBlockedLive",
                      baseline.validate(value, events, self.policy_events()))
        value = self.sample()
        for key in ("thirdPartyBlocked", "thirdPartyBlockedToAllowed", "thirdPartySecondReblocked"):
            value["observations"][key]["before"] = "pabc_third_seed=seed"
            value["observations"][key]["network"] = "pabc_third_seed=seed"
        self.assertEqual(baseline.validate(value, events, self.policy_events(), same_site=True), [])

    def test_chips_defaults_and_allowed_control_are_required(self):
        events = ([{"path": "/cookie-probe"}] * 2 + [{"path": "/cookie-echo"}] * 5
                  + [{"path": "/cookie-policy-set-response", "phase": p} for p in ("enabled", "disabled", "reenabled")])
        for key in ("thirdPartyDefaultFirst", "thirdPartyDefaultSecond", "targetSdk"):
            value = self.sample(); del value["observations"][key]
            self.assertIn("unmodified per-view third-party defaults missing", baseline.validate(value, events, self.policy_events()))
        value = self.sample(); value["observations"]["chipsAllowed"]["network"] = ""
        self.assertIn("CHIPS response cookie missing: chipsAllowed", baseline.validate(value, events, self.policy_events()))
        value = self.sample(); value["observations"]["chipsBlocked"]["done"] = False
        self.assertIn("CHIPS observation missing: chipsBlocked", baseline.validate(value, events, self.policy_events()))
        self.assertTrue(baseline.validate(self.sample(), events, self.policy_events()[:-1]))
        value = self.sample(); del value["observations"]["chipsBlockedToAllowed"]
        self.assertIn("live CHIPS observation missing: chipsBlockedToAllowed", baseline.validate(value, events, self.policy_events()))
        value = self.sample(); value["observations"]["chipsBlocked"]["before"] = ""
        self.assertIn("CHIPS response cookie missing: chipsBlocked", baseline.validate(value, events, self.policy_events()))
        value = self.sample(); value["observations"]["chipsSecondReblocked"]["network"] = ""
        self.assertIn("CHIPS script cookie missing: chipsSecondReblocked", baseline.validate(value, events, self.policy_events()))

    def test_global_only_excludes_third_party_but_requires_response_evidence(self):
        result = self.sample()
        del result["checks"]["thirdPartyPolicyRecorded"]
        del result["checks"]["chipsPolicyRecorded"]
        result["callbacks"] = [c for c in result["callbacks"] if c["name"] != "thirdPartySeed"]
        events = ([{"path": "/cookie-probe"}] * 2 + [{"path": "/cookie-echo"}] * 5
                  + [{"path": "/cookie-policy-set-response", "phase": p} for p in ("enabled", "disabled", "reenabled")])
        self.assertEqual(baseline.validate(result, events, global_only=True), [])
        del result["observations"]["responseDisabled"]
        self.assertIn("missing response cookie observation: responseDisabled", baseline.validate(result, events, global_only=True))


if __name__ == "__main__": unittest.main()
