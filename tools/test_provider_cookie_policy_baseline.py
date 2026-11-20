import copy
import unittest
import provider_cookie_policy_baseline as baseline


class CookiePolicyBaselineValidationTests(unittest.TestCase):
    def sample(self):
        callback = lambda name: {"name": name, "result": True, "thread": "main", "creatorLooper": True, "callbackCount": 1}
        live = {"done": True, "before": "", "after": "x=1", "network": "x=1", "nativeGet": "x=1"}
        return {"token": "abc", "cookieName": "pabc", "checks": {"setCallbacksRecorded": "passed", "livePolicyRecorded": "passed", "thirdPartyPolicyRecorded": "passed"},
                "callbacks": [callback(name) for name in baseline.CALLBACKS],
                "observations": {"managerBeforeView": True, "originalAccept": True,
                    "enabled": dict(live), "disabled": dict(live), "disabledNewDocument": dict(live), "disabledManagerNative": None, "reenabled": dict(live),
                    "thirdPartySeedNative": "pabc_third_seed=seed", "thirdPartyAllowSetting": True, "thirdPartyBlockSetting": False,
                    "thirdPartyAllowed": {"done": True, "token": "abc", "view": "allow", "origin": "https://localhost:123", "before": "pabc_third_seed=seed", "after": "", "network": "pabc_third_seed=seed", "error": None},
                    "thirdPartyBlockedLive": {"done": True, "token": "abc", "view": "allow", "step": "blockedLive", "origin": "https://localhost:123", "before": "", "after": "", "network": "", "error": None},
                    "thirdPartyReenabledLive": {"done": True, "token": "abc", "view": "allow", "step": "reenabledLive", "origin": "https://localhost:123", "before": "", "after": "", "network": "", "error": None},
                    "thirdPartyBlocked": {"done": True, "token": "abc", "view": "block", "origin": "https://localhost:123", "before": "", "after": "", "network": "", "error": None}}}

    def policy_events(self):
        return [{"path": path, "view": view, "host": ("127.0.0.1:123" if path.endswith("-top") else "localhost:123")}
                for view in ("allow", "block") for path in ("/cookie-policy-top", "/cookie-policy-frame", "/cookie-policy-echo") for _ in range(3 if view == "allow" and path == "/cookie-policy-echo" else 1)]

    def test_recorded_values_are_not_predetermined(self):
        result = self.sample(); events = [{"path": "/cookie-probe"}] * 2 + [{"path": "/cookie-echo"}] * 5
        for item in result["callbacks"]: item["result"] = False
        result["observations"]["disabled"].update(after="", network="", nativeGet=None)
        self.assertEqual(baseline.validate(result, events, self.policy_events()), [])

    def test_missing_or_malformed_evidence_fails(self):
        events = [{"path": "/cookie-probe"}] * 2 + [{"path": "/cookie-echo"}] * 5
        for kind in ("callbacks", "phase", "network", "cleanup", "thread", "initial", "newDocument", "managerRead", "reload", "liveToggle"):
            with self.subTest(kind=kind):
                result = copy.deepcopy(self.sample()); fixture = list(events)
                if kind == "callbacks": result["callbacks"].pop()
                if kind == "phase": del result["observations"]["disabled"]
                if kind == "network": fixture.pop()
                if kind == "cleanup": result["cleanupError"] = "failure"
                if kind == "thread": result["callbacks"][0]["creatorLooper"] = None
                if kind == "initial": result["observations"]["managerBeforeView"] = False
                if kind == "newDocument": del result["observations"]["disabledNewDocument"]
                if kind == "managerRead": del result["observations"]["disabledManagerNative"]
                if kind == "reload": fixture.pop(0)
                if kind == "liveToggle": result["observations"]["thirdPartyBlockedLive"]["step"] = "wrong"
                self.assertTrue(baseline.validate(result, fixture, self.policy_events()))


if __name__ == "__main__": unittest.main()
