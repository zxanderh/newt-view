import json
import pathlib
import tempfile
import unittest
import hashlib
from types import SimpleNamespace
from unittest import mock

import provider_suffix_scenario as scenario


class FakeDevice:
    def __init__(self):
        self.pid = 400
        self.uid = 10123
        self.process_pids = {"SuffixDefaultActivity": 401, "SuffixAActivity": 402,
                             "SuffixBActivity": 403}
        self.results = {}
        self.launches = []
        self.stops = []
        self.events = []

    def force_stop(self, package):
        self.stops.append(package)
        self.events.append(("stop", package))

    def adb(self, *args, **kwargs):
        if args[:3] == ("shell", "am", "start"):
            self.launches.append(args)
            component = args[args.index("-n") + 1]
            # Parse am's repeated --es key value pairs.
            parsed = {}
            for index, value in enumerate(args):
                if value == "--es":
                    parsed[args[index + 1]] = args[index + 2]
            label = parsed["phase"]
            self.events.append(("launch", label))
            suffix = {"SuffixDefaultActivity": None, "SuffixAActivity": "suffix_a",
                      "SuffixBActivity": "suffix_b"}[component.split("/")[-1].replace(".", "")]
            self.pid = self.process_pids[component.split("/")[-1].replace(".", "")]
            self.results[label] = {
                "runId": parsed["runId"], "phase": label, "status": "loaded",
                "provider": "com.android.webview", "process": f"{scenario.FRAMEWORK_PACKAGE}:{suffix}" if suffix else scenario.FRAMEWORK_PACKAGE,
                "pid": self.pid, "uid": self.uid, "suffix": suffix, "lateSuffixRejected": True,
                "profileConfigured": True, "staticBeforeView": True,
            }
            return SimpleNamespace(returncode=0, stdout="Starting: Intent\n", stderr="")
        if args[:2] == ("shell", "cat"):
            path = args[2]
            for result in self.results.values():
                if result["runId"] in path:
                    return SimpleNamespace(returncode=0, stdout=json.dumps(result), stderr="")
            return SimpleNamespace(returncode=1, stdout="", stderr="not found")
        if args[:4] == ("shell", "ps", "-A", "-o"):
            return SimpleNamespace(returncode=0, stdout=(
                "UID PID NAME\n"
                f"{self.uid} 401 {scenario.FRAMEWORK_PACKAGE}\n"
                f"{self.uid} 402 {scenario.FRAMEWORK_PACKAGE}:suffix_a\n"
                f"{self.uid} 403 {scenario.FRAMEWORK_PACKAGE}:suffix_b\n"), stderr="")
        if args[:3] == ("shell", "run-as", scenario.FRAMEWORK_PACKAGE):
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        raise AssertionError(args)


def browser_for(plan, *, cookie_before=None):
    return {"runId": plan["run_id"], "host": plan["host"], "origin": "http://127.0.0.1:54321",
            "online": True, "expectedCookie": plan["expected"], "cookieBefore": cookie_before,
            "writtenToken": plan["token"], "cookieAfter": plan["token"], "matches": True}


class ProviderSuffixScenarioTests(unittest.TestCase):
    def test_plan_uses_same_nonce_cookie_and_expected_a_b_a_states(self):
        plan = scenario.suffix_plan("http://127.0.0.1:54321", "freshnonce")
        self.assertEqual([item["suffix"] for item in plan],
                         ["default", "suffixone", "suffixtwo", "suffixone", "default"])
        self.assertEqual([item["expected"] for item in plan],
                         [None, None, None, "freshnonce-A", "freshnonce-default"])
        self.assertEqual(len({item["cookie_name"] for item in plan}), 1)
        self.assertTrue(all("/profile-cookie?" in item["url"] for item in plan))

    def test_cookie_evidence_requires_expected_partition_state(self):
        plan = scenario.suffix_plan("http://127.0.0.1:54321", "freshnonce")[3]
        instrumentation = {"status": "loaded", "provider": "com.android.webview", "suffix": "suffix_a",
                           "lateSuffixRejected": True, "profileConfigured": True, "staticBeforeView": True}
        self.assertEqual(scenario._validate_phase(plan, instrumentation, browser_for(plan, cookie_before="freshnonce-A"),
                                                  "com.android.webview")["status"], "passed")
        failed = scenario._validate_phase(plan, instrumentation, browser_for(plan, cookie_before="freshnonce-B"),
                                          "com.android.webview")
        self.assertEqual(failed["status"], "failed")
        self.assertTrue(any("cookie" in problem for problem in failed["problems"]))

    def test_runner_collects_fixture_and_process_evidence_for_all_five_launches(self):
        device = FakeDevice()
        plan = scenario.suffix_plan("http://127.0.0.1:54321", "freshnonce")
        observations = {item["run_id"]: browser_for(item, cookie_before=item["expected"]) for item in plan}
        def wait_for_report(_server, run_id, timeout):
            device.events.append(("fixture", run_id))
            return observations.get(run_id)
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(
                scenario.waydroid, "wait_for_fixture_report",
                side_effect=wait_for_report):
            report = scenario.run_suffix_scenario(device, temporary, object(), "http://127.0.0.1:54321",
                                                  expected_provider="com.android.webview", timeout=20,
                                                  nonce="freshnonce")
            artifact = json.loads((pathlib.Path(temporary) / "suffix-scenario-result.json").read_text())
        self.assertEqual(report["status"], "passed")
        self.assertEqual(artifact["scenario"], "framework-data-suffix-A-B-A-cookie-only")
        self.assertEqual(len(report["phases"]), 5)
        self.assertTrue(report["processChecks"]["sameAppUid"])
        self.assertTrue(report["processChecks"]["distinctSequentialProcesses"])
        self.assertTrue(report["processChecks"]["sameAProcess"])
        self.assertTrue(report["processChecks"]["sameDefaultProcess"])
        self.assertEqual(report["concurrentProcessChecks"]["status"], "passed")
        self.assertEqual(len(device.launches), 5)
        self.assertTrue(all(args[args.index("-f") + 1] == "0x18000000" for args in device.launches))
        self.assertEqual(len(device.stops), 2)
        for item in plan:
            self.assertLess(device.events.index(("launch", item["label"])),
                            device.events.index(("fixture", item["run_id"])))
            fixture_index = device.events.index(("fixture", item["run_id"]))
            next_stop = next(index for index in range(fixture_index + 1, len(device.events))
                             if device.events[index] == ("stop", scenario.FRAMEWORK_PACKAGE))
            self.assertLess(fixture_index, next_stop)

    def test_repeated_profile_phase_requires_original_live_process_pid(self):
        phases = []
        for label, pid, process in (
                ("default-first", 1, scenario.FRAMEWORK_PACKAGE),
                ("A-first", 2, scenario.FRAMEWORK_PACKAGE + ":suffix_a"),
                ("B", 3, scenario.FRAMEWORK_PACKAGE + ":suffix_b"),
                ("A-again", 4, scenario.FRAMEWORK_PACKAGE + ":suffix_a"),
                ("default-again", 1, scenario.FRAMEWORK_PACKAGE)):
            phases.append({"label": label, "instrumentation": {"pid": pid, "uid": 10000,
                                                                  "process": process}})
        report = scenario.validate_process_identity(phases)
        self.assertEqual(report["status"], "failed")
        self.assertTrue(any("suffix A repeat" in problem for problem in report["problems"]))
    def test_live_process_check_is_mandatory_without_extra_launches(self):
        device = FakeDevice()
        plan = scenario.suffix_plan("http://127.0.0.1:54321", "freshnonce")
        observations = {item["run_id"]: browser_for(item, cookie_before=item["expected"]) for item in plan}
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(
                scenario.waydroid, "wait_for_fixture_report",
                side_effect=lambda _server, run_id, timeout: observations.get(run_id)):
            report = scenario.run_suffix_scenario(
                device, temporary, object(), "http://127.0.0.1:54321",
                expected_provider="com.android.webview", timeout=20, nonce="freshnonce",
                require_concurrent=True)
        self.assertEqual(report["status"], "passed")
        self.assertTrue(report["concurrentRequired"])
        self.assertEqual(report["concurrentProcessChecks"]["status"], "passed")
        self.assertEqual(len(device.launches), 5)

    def test_outer_runner_stops_host_when_inner_scenario_raises(self):
        device = FakeDevice()
        with mock.patch.object(scenario, "_run_suffix_scenario", side_effect=RuntimeError("failure")):
            with self.assertRaisesRegex(RuntimeError, "failure"):
                scenario.run_suffix_scenario(device, "/tmp/suffix-failure", object(),
                                             "http://127.0.0.1:54321",
                                             expected_provider="com.android.webview")
        self.assertEqual(device.stops, [scenario.FRAMEWORK_PACKAGE, scenario.FRAMEWORK_PACKAGE])

    def test_native_fd_hash_matches_are_used_when_external_run_as_is_denied(self):
        hashes = {"A-first": hashlib.sha256(b"suffix_a").hexdigest(),
                  "B": hashlib.sha256(b"suffix_b").hexdigest()}
        phases = []
        for label, pid, suffix in (("default-first", 401, "default"),
                                   ("A-first", 402, "suffix_a"), ("B", 403, "suffix_b")):
            path = f"/data/user/0/{scenario.FRAMEWORK_PACKAGE}/app_geckoview_profiles/{hashes[label]}/cookies.sqlite" if label in hashes else f"/data/user/0/{scenario.FRAMEWORK_PACKAGE}/default/cookies.sqlite"
            phases.append({"label": label, "instrumentation": {
                "pid": pid, "appDataDir": f"/data/user/0/{scenario.FRAMEWORK_PACKAGE}",
                "fdAuditStatus": "captured", "nativeFdPaths": [path]}})

        class DeniedRunAs:
            def adb(self, *args, **kwargs):
                if "-laR" in args:
                    return SimpleNamespace(returncode=1, stdout="", stderr="permission denied")
                return SimpleNamespace(returncode=1, stdout="", stderr="run-as: setegid operation not permitted")

        with tempfile.TemporaryDirectory() as temporary:
            report = scenario._audit_native_profile_fds(DeniedRunAs(), pathlib.Path(temporary), phases)
        self.assertEqual(report["status"], "captured")
        self.assertEqual(report["actualProfileFileOpenEvidence"], {"A-first": True, "B": True})
        self.assertTrue(all(item["externalAuditStatus"] == "unavailable" for item in report["processes"]))

    def test_coordination_lock_fd_is_not_profile_open_evidence(self):
        phases = [{"label": label, "instrumentation": {
            "pid": index, "appDataDir": f"/data/user/0/{scenario.FRAMEWORK_PACKAGE}",
            "fdAuditStatus": "captured", "nativeFdPaths": [
                f"/data/user/0/{scenario.FRAMEWORK_PACKAGE}/app_geckoview_profile_locks/"
                f"suffix-{hashlib.sha256(suffix.encode()).hexdigest()}.lock"]}}
            for index, (label, suffix) in enumerate((("A-first", "suffix_a"), ("B", "suffix_b")), 1)]

        class Device:
            def adb(self, *args, **kwargs):
                return SimpleNamespace(returncode=0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as temporary:
            report = scenario._audit_native_profile_fds(Device(), pathlib.Path(temporary), phases)
        self.assertEqual(report["actualProfileFileOpenEvidence"], {"A-first": False, "B": False})
        self.assertTrue(all(not item["fdPathsMatchingExpectedProfile"] for item in report["processes"]))

    def test_native_profile_directory_presence_alone_is_not_open_fd_evidence(self):
        hashes = {"A-first": hashlib.sha256(b"suffix_a").hexdigest(),
                  "B": hashlib.sha256(b"suffix_b").hexdigest()}
        phases = [{"label": label, "instrumentation": {
            "pid": index, "appDataDir": f"/data/user/0/{scenario.FRAMEWORK_PACKAGE}",
            "fdAuditStatus": "captured", "nativeFdPaths": []}}
            for index, label in enumerate(("default-first", "A-first", "B"), 1)]

        class DirectoryOnly:
            def adb(self, *args, **kwargs):
                if "-laR" in args:
                    listing = "\n".join(hashes.values())
                    return SimpleNamespace(returncode=0, stdout=listing, stderr="")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as temporary:
            report = scenario._audit_native_profile_fds(DirectoryOnly(), pathlib.Path(temporary), phases)
        self.assertEqual(report["actualProfileFileOpenEvidence"], {"A-first": False, "B": False})


if __name__ == "__main__":
    unittest.main()
