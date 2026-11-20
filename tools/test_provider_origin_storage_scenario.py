import unittest

import provider_origin_storage_scenario as scenario


def browser(plan, step):
    token = plan["tokenA"] if step.endswith("A") else plan["tokenB"]
    origin = plan["originA"] if step.endswith("A") else plan["originB"]
    before = plan["tokenB"] if step == "verifyB" else None
    after = None if step == "verifyA" else token
    cookie_before = token if step in ("verifyA", "verifyB", "rewriteA") else None
    return {"runId": plan["runId"] + "-" + step, "step": step, "origin": origin,
            "idbBefore": before, "idbAfter": after, "cookieBefore": cookie_before,
            "cookieAfter": token, "matches": True}


def activity(plan):
    return {"runId": plan["runId"], "profileSuffix": plan["profileSuffix"], "status": "passed",
            "provider": "stock", "expectedProvider": "stock", "pid": 44,
            "process": scenario.FRAMEWORK_PACKAGE + ":origin_storage",
            "calls": [{"method": name, "invoked": True, "delivered": True,
                       "callbackOnMainLooper": True} for name in ("getOrigins", "getUsageForOrigin", "getQuotaForOrigin")]}


def getter_calls(plan, *, retain_deleted_a=True):
    calls = []
    for stage, usage_a, usage_b in (("afterSeed", 1200, 1300), ("afterQuota", 1200, 1300),
                                    ("afterDelete", 0, 1300)):
        entries = {
            plan["originA"] + "/": {"origin": plan["originA"] + "/", "usage": usage_a, "quota": 4000},
            plan["originB"] + "/": {"origin": plan["originB"] + "/", "usage": usage_b, "quota": 5000},
        }
        if stage == "afterDelete" and not retain_deleted_a:
            del entries[plan["originA"] + "/"]
        values = [entries, usage_a, 4000, usage_b, 5000]
        for index, (method, origin, value) in enumerate(zip(
                scenario.GETTER_METHODS,
                (None, plan["originA"], plan["originA"], plan["originB"], plan["originB"]), values)):
            calls.append({"stage": stage, "method": method, "origin": origin, "value": value,
                          "invoked": True, "invocationOnMainLooper": True, "delivered": True,
                          "timedOut": False, "callbackOnMainLooper": True})
    return calls


class OriginStorageValidationTests(unittest.TestCase):
    def setUp(self):
        self.plan = scenario._plan("http://same.test:1001", "http://same.test:1002", "nonce")
        self.reports = {step: browser(self.plan, step) for step in scenario.STEPS}

    def test_validates_two_distinct_origins_and_real_fixture_observations(self):
        report = scenario._validate(self.plan, activity(self.plan), self.reports, "stock", baseline=True)
        self.assertEqual(report["status"], "passed")
        self.assertTrue(report["deletionIsolationObserved"])
        self.assertNotEqual(self.plan["originA"], self.plan["originB"])

    def test_rejects_wrong_provider_missing_callback_and_wrong_origin_state(self):
        bad_activity = {**activity(self.plan), "provider": "candidate", "process": "forged"}
        bad_reports = {**self.reports, "verifyB": {**self.reports["verifyB"], "idbBefore": None}}
        report = scenario._validate(self.plan, bad_activity, bad_reports, "stock")
        self.assertEqual(report["status"], "failed")
        self.assertTrue(any("provider" in problem for problem in report["problems"]))
        self.assertTrue(any("process" in problem for problem in report["problems"]))
        self.assertTrue(any("verifyB" in problem for problem in report["problems"]))

    def test_callback_diagnostics_do_not_infer_deletion_isolation(self):
        report = scenario._validate(self.plan, activity(self.plan), self.reports, "stock")
        self.assertFalse(report["deletionIsolationObserved"])

    def test_full_observation_requires_proven_deletion_semantics(self):
        reports = {**self.reports, "verifyA": {**self.reports["verifyA"],
                                                  "idbBefore": self.plan["tokenA"],
                                                  "idbAfter": self.plan["tokenA"]}}
        report = scenario._validate(self.plan, activity(self.plan), reports, "stock")
        self.assertEqual(report["status"], "failed")

    def test_full_getter_trace_accepts_retained_zero_usage_or_absent_deleted_origin(self):
        self.assertEqual(scenario._validate_getter_calls(self.plan, getter_calls(self.plan)), [])
        self.assertEqual(scenario._validate_getter_values(self.plan, getter_calls(self.plan)), [])
        self.assertEqual(scenario._validate_getter_values(
            self.plan, getter_calls(self.plan, retain_deleted_a=False)), [])

    def test_getter_trace_rejects_extra_missing_duplicate_and_off_main_invocations(self):
        valid = getter_calls(self.plan)
        cases = []
        cases.append((valid[:-1], "wrong length"))
        cases.append((valid + [valid[-1]], "wrong length"))
        duplicate = [dict(item) for item in valid]
        duplicate[6]["method"] = duplicate[5]["method"]
        cases.append((duplicate, "order or origin"))
        off_main = [dict(item) for item in valid]
        off_main[4]["invocationOnMainLooper"] = False
        cases.append((off_main, "invoked on main"))
        for calls, message in cases:
            with self.subTest(message=message):
                self.assertTrue(any(message in problem for problem in scenario._validate_getter_calls(self.plan, calls)))

    def test_getter_values_reject_invalid_maps_origins_and_byte_types(self):
        mutations = []
        wrong_inner_origin = getter_calls(self.plan)
        wrong_inner_origin[0]["value"][self.plan["originA"] + "/"]["origin"] = self.plan["originB"]
        mutations.append((wrong_inner_origin, "misidentifies"))
        null_map = getter_calls(self.plan)
        null_map[5]["value"] = None
        mutations.append((null_map, "not a map"))
        non_string_key = getter_calls(self.plan)
        valid_a = non_string_key[0]["value"].pop(self.plan["originA"] + "/")
        non_string_key[0]["value"][None] = valid_a
        mutations.append((non_string_key, "map omits or misidentifies originA"))
        zero_b = getter_calls(self.plan)
        zero_b[3]["value"] = 0
        zero_b[0]["value"][self.plan["originB"] + "/"]["usage"] = 0
        mutations.append((zero_b, "originB usage is not positive"))
        nan_usage = getter_calls(self.plan)
        nan_usage[1]["value"] = float("nan")
        mutations.append((nan_usage, "nonnegative integer"))
        boolean_quota = getter_calls(self.plan)
        boolean_quota[2]["value"] = True
        mutations.append((boolean_quota, "nonnegative integer"))
        for calls, message in mutations:
            with self.subTest(message=message):
                self.assertTrue(any(message in problem for problem in scenario._validate_getter_values(self.plan, calls)))


if __name__ == "__main__":
    unittest.main()
