import copy
import unittest
import provider_cookie_core_scenario as core

class CookieCoreTests(unittest.TestCase):
    def sample(self):
        token = "a" * 32; name = "core_" + token
        cookies = name + "_http=secret; " + name + "_persistent=keep"
        result = {"token": token, "checks": {"managerCore":"passed", "viewLoaded":"passed", "removal":"passed"},
                  "observations": {"managerBeforeView":True, "suffix":"core-"+token, "cookieName":name,
                     "beforeViewCookies":cookies, "hasBefore":True, "syncFlushReturned":True,
                     "afterSession":name+"_persistent=keep", "domCookies":name+"_persistent=keep",
                     "hasAfter":False, "afterAll":None},
                  "callbacks":[{"name":n, "result":True, "creatorLooper":True, "count":1} for n in core.CALLBACKS]}
        return result, [{"path":"/cookie-probe", "cookie":cookies}]
    def test_paired_and_callback_difference(self):
        result, events = self.sample(); self.assertEqual(core.validate_cookie_core(result, events, result), ([], []))
        candidate = copy.deepcopy(result); candidate["callbacks"][0]["result"] = False
        self.assertEqual(len(core.validate_cookie_core(candidate, events, result)[1]), 1)
    def test_rejects_bad_evidence(self):
        for kind in ("looper", "null", "duplicate", "network", "dom", "persistent", "suffix", "has"):
            with self.subTest(kind=kind):
                result, events = self.sample()
                if kind == "looper": result["callbacks"][0]["creatorLooper"] = False
                if kind == "null": result["callbacks"][0]["result"] = None
                if kind == "duplicate": result["callbacks"].append(result["callbacks"][0])
                if kind == "network": events = []
                if kind == "dom": result["observations"]["domCookies"] = result["observations"]["beforeViewCookies"]
                if kind == "persistent": result["observations"]["afterSession"] = ""
                if kind == "suffix": result["observations"]["suffix"] = "default"
                if kind == "has": result["observations"]["hasAfter"] = True
                self.assertTrue(core.validate_cookie_core(result, events)[0])
if __name__ == "__main__": unittest.main()
