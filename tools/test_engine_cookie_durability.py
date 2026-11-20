import copy
import unittest

from engine_feasibility import cookie_restart_contract


class CookieDurabilityContractTest(unittest.TestCase):
    def fixture(self):
        seed = {"passed": True, "token": "unique", "profile": "/app/profile",
                "synthetic": {"flushCompleted": True}}
        verify = {"passed": True, "token": "unique", "profile": "/app/profile", "phase": "verify",
                  "synthetic": {"readOnly": True, "phase": "verify", "channelOpened": False,
                                "before": "gvHttpOnly=unique", "after": "gvHttpOnly=unique"},
                  "page": {"documentCookie": "", "echo": {"cookie": "gvHttpOnly=unique"}}}
        return seed, verify

    def test_persistent_cookie_does_not_require_session_cookie(self):
        self.assertTrue(cookie_restart_contract(*self.fixture()))

    def test_rejects_reseed_wrong_profile_and_missing_barrier(self):
        seed, verify = self.fixture()
        for key, value in (("readOnly", False), ("phase", "seed"), ("before", ""), ("channelOpened", True)):
            changed = copy.deepcopy(verify)
            changed["synthetic"][key] = value
            self.assertFalse(cookie_restart_contract(seed, changed), key)
        verify["profile"] = "/app/other-profile"
        self.assertFalse(cookie_restart_contract(seed, verify))
        seed, verify = self.fixture()
        seed["synthetic"]["flushCompleted"] = False
        self.assertFalse(cookie_restart_contract(seed, verify))

    def test_requires_network_and_httponly_isolation(self):
        seed, verify = self.fixture()
        verify["page"]["echo"]["cookie"] = "gvHttpOnly=another-run"
        self.assertFalse(cookie_restart_contract(seed, verify))
        seed, verify = self.fixture()
        verify["page"]["documentCookie"] = "gvHttpOnly=unique"
        self.assertFalse(cookie_restart_contract(seed, verify))


if __name__ == "__main__":
    unittest.main()
