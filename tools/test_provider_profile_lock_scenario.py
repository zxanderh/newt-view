import json
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import provider_profile_lock_scenario as scenario


class FakeDevice:
    def __init__(self, reference=False):
        self.reference = reference
        self.provider = "org.stock.webview" if reference else "com.android.webview"
        self.uid = 10123
        self.pid = 500
        self.live = {}
        self.results = {}
        self.launches = []
        self.stops = []
        self.next_pid = 500

    def force_stop(self, package):
        self.stops.append(package)
        self.live.clear()

    def adb(self, *args, **kwargs):
        if args[:3] == ("shell", "am", "start"):
            self.launches.append(args)
            component = args[args.index("-n") + 1]
            extras = {}
            for index, value in enumerate(args):
                if value in ("--es", "--ez"):
                    extras[args[index + 1]] = args[index + 2]
            phase, run_id = extras["phase"], extras["runId"]
            label = component.rsplit(".", 1)[-1]
            process = scenario.FRAMEWORK_PACKAGE
            if label in ("SuffixAActivity", "SuffixDuplicateAActivity"):
                process += ":suffix_a"
            if "Duplicate" in label:
                process += "_duplicate" if label == "SuffixDuplicateAActivity" else ":suffix_default_duplicate"
            if extras.get("exitProcess") == "true":
                owner_pid = next(pid for pid, name in self.live.items() if name == process)
                result = {"status": "exiting", "runId": run_id, "phase": phase,
                          "pid": owner_pid, "uid": self.uid, "process": process,
                          "provider": self.provider}
                self.live.pop(owner_pid)
            elif "Duplicate" in label:
                owner_live = any(not name.endswith("_duplicate") for name in self.live.values())
                existing_pid = next((pid for pid, name in self.live.items() if name == process), None)
                if existing_pid is not None and not owner_live and not self.reference:
                    result = self.loaded(run_id, phase, process, existing_pid)
                elif existing_pid is not None and not owner_live:
                    result = {"status": "failed", "runId": run_id, "phase": phase, "pid": existing_pid,
                              "uid": self.uid, "process": process, "error": "startup poisoned"}
                elif not owner_live:
                    self.next_pid += 1
                    self.live[self.next_pid] = process
                    result = self.loaded(run_id, phase, process, self.next_pid)
                else:
                    self.next_pid += 1
                    self.live[self.next_pid] = process
                    suffix = "suffix_a" if label == "SuffixDuplicateAActivity" else None
                    result = {"status": "failed", "runId": run_id, "phase": phase,
                              "suffix": suffix, "provider": self.provider,
                              "pid": self.next_pid, "uid": self.uid, "process": process,
                              "error": ("Using WebView from more than one process at once with the same data directory is not supported; lock owner is alive" if self.reference else "Gecko profile is already in use by another process"),
                              "errorClass": "java.lang.RuntimeException" if self.reference else "java.lang.IllegalStateException", "errorCause": [],
                              "webViewCreated": False}
            else:
                self.next_pid += 1
                self.live[self.next_pid] = process
                result = self.loaded(run_id, phase, process, self.next_pid)
            self.results[f"suffix-{run_id}-{phase}.json"] = result
            return SimpleNamespace(returncode=0, stdout="Starting: Intent\n", stderr="")
        if args[:2] == ("shell", "cat"):
            key = pathlib.PurePosixPath(args[2]).name
            value = self.results.get(key)
            return SimpleNamespace(returncode=0 if value else 1,
                                   stdout=json.dumps(value) if value else "", stderr="")
        if args[:4] == ("shell", "ps", "-A", "-o"):
            lines = ["UID PID NAME"]
            lines.extend(f"{self.uid} {pid} {name}" for pid, name in self.live.items())
            return SimpleNamespace(returncode=0, stdout="\n".join(lines), stderr="")
        if args[:2] == ("logcat", "-d"):
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        raise AssertionError(args)

    def loaded(self, run_id, phase, process, pid):
        suffix = "suffix_a" if "suffix_a" in process else None
        return {"status": "loaded", "runId": run_id, "phase": phase, "suffix": suffix,
                "provider": self.provider, "lateSuffixRejected": True,
                "webViewCreated": True, "pid": pid, "uid": self.uid, "process": process}


class Fixture:
    def __init__(self):
        self.isolation_reports = {}


def report_for(plan):
    return {"runId": plan["runId"], "host": plan["host"], "origin": "http://127.0.0.1:54321",
            "online": True, "expectedCookie": None, "cookieBefore": None,
            "writtenToken": plan["token"], "cookieAfter": plan["token"], "matches": True}


class ProfileLockScenarioTests(unittest.TestCase):
    def test_fresh_cookie_plan_does_not_assert_prior_profile_state(self):
        plan = scenario._cookie_url("http://127.0.0.1:54321", "nonce", "suffix-a", "recovery")
        self.assertEqual(plan["host"], "suffix_a")
        self.assertIn("expectedCookie=__null__", plan["url"])
        self.assertIn("cookieName=pl_nonce_suffix_a_recovery", plan["url"])
        self.assertEqual(scenario._validate_fixture(plan, report_for(plan)), [])

    def test_conflict_requires_reported_java_profile_exception_before_webview(self):
        valid = {"status": "failed", "errorClass": "java.lang.IllegalStateException",
                 "error": "Gecko profile is already in use by another process",
                 "webViewCreated": False, "suffix": "suffix_a"}
        self.assertEqual(scenario._validate_conflict(valid, "suffix_a"), [])
        native_death = scenario._validate_conflict(None, "suffix_a")
        self.assertTrue(any("native crash" in problem for problem in native_death))
        self.assertTrue(scenario._validate_conflict({**valid, "webViewCreated": True}, "suffix_a"))

    def test_detects_replacement_process_after_self_exit(self):
        device = FakeDevice()
        device.live[501] = scenario.FRAMEWORK_PACKAGE + ":suffix_a"
        gone, reason = scenario._wait_process_gone(device, {"uid": device.uid, "pid": 500,
                                                    "process": scenario.FRAMEWORK_PACKAGE + ":suffix_a"})
        self.assertFalse(gone)
        self.assertIn("respawned", reason)

    def test_reference_conflict_requires_observed_runtime_exception(self):
        result = {"status": "failed", "errorClass": "java.lang.RuntimeException",
                  "error": "Using WebView from more than one process at once with the same data directory is not supported; lock owner is alive",
                  "webViewCreated": False, "suffix": None}
        self.assertEqual(scenario._validate_conflict(result, None, "org.stock.webview"), [])
        self.assertTrue(scenario._validate_conflict(result, None, "com.android.webview"))
        self.assertTrue(scenario._validate_conflict({**result, "error": "unrelated"}, None, "org.stock.webview"))

    def test_reference_records_poisoned_process_then_recovers_after_restart(self):
        device, fixture = FakeDevice(reference=True), Fixture()
        plans = [scenario._cookie_url("http://127.0.0.1:54321", "fresh", profile["label"], phase)
                 for profile in scenario.PROFILES for phase in ("owner", "recovery", "fresh-recovery")]
        def wait_for_report(_server, run_id, _timeout):
            plan = next(item for item in plans if item["runId"] == run_id)
            return None if plan["phase"] == "recovery" else report_for(plan)
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(
                scenario.waydroid, "wait_for_fixture_report", side_effect=wait_for_report):
            result = scenario.run_profile_lock_scenario(device, temporary, fixture,
                "http://127.0.0.1:54321", expected_provider=device.provider, nonce="fresh")
        self.assertEqual(result["status"], "passed", result["problems"])
        for profile in result["profiles"]:
            phases = {phase["phase"]: phase for phase in profile["phases"]}
            self.assertEqual(phases["recovery"]["status"], "observed")
            self.assertEqual(phases["recovery"]["referenceObservation"], "in-place recovery failed")
            self.assertEqual(phases["fresh-recovery"]["status"], "passed")

    def test_runner_checks_conflict_exit_and_recovery_for_both_profiles(self):
        device, fixture = FakeDevice(), Fixture()
        plans = {}
        for profile in scenario.PROFILES:
            plans[(profile["label"], "owner")] = scenario._cookie_url(
                "http://127.0.0.1:54321", "fresh", profile["label"], "owner")
            plans[(profile["label"], "recovery")] = scenario._cookie_url(
                "http://127.0.0.1:54321", "fresh", profile["label"], "recovery")

        def wait_for_report(_server, run_id, _timeout):
            plan = next(item for item in plans.values() if item["runId"] == run_id)
            return report_for(plan)

        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(
                scenario.waydroid, "wait_for_fixture_report", side_effect=wait_for_report):
            result = scenario.run_profile_lock_scenario(
                device, temporary, fixture, "http://127.0.0.1:54321",
                expected_provider="com.android.webview", nonce="fresh")
            artifact = json.loads((pathlib.Path(temporary) / "profile-lock-scenario-result.json").read_text())
        self.assertEqual(result["status"], "passed", result["problems"])
        self.assertEqual(artifact["scenario"], "same-app-uid-profile-lock-conflict-and-recovery")
        self.assertEqual([profile["profile"] for profile in result["profiles"]], ["suffix-a", "default"])
        for profile in result["profiles"]:
            self.assertEqual([phase["phase"] for phase in profile["phases"]],
                             ["owner", "conflict", "owner-exit", "recovery"])
            conflict = profile["phases"][1]
            self.assertEqual(conflict["status"], "passed")
            self.assertIsNone(conflict["fixtureReport"])
        self.assertEqual(len(device.launches), 8)
        self.assertEqual(device.stops, [scenario.FRAMEWORK_PACKAGE, scenario.FRAMEWORK_PACKAGE])
        self.assertTrue(all(args[args.index("-f") + 1] == "0x18000000" for args in device.launches))


if __name__ == "__main__":
    unittest.main()
