import contextlib
import json
import pathlib
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import provider_trial as trial


class FakeDevice:
    def __init__(self, serial=None, navigation_pass=True, raise_after_select=False, auto_select_on_install=False,
                 original_package="com.google.android.webview", fail_restore=False, baseline_pass=True):
        self.serial = serial or "waydroid-test"
        version = trial.TARGET_VERSION if original_package == trial.TARGET_PACKAGE else "156.0.0"
        self.current = {"package": original_package, "version": version, "dump": "before dump"}
        self.installs = []
        self.selections = []
        self.instrumentation = []
        self.navigation_pass = navigation_pass
        self.raise_after_select = raise_after_select
        self.auto_select_on_install = auto_select_on_install
        self.fail_restore = fail_restore
        self.baseline_pass = baseline_pass

    def identity(self):
        return {"serial": self.serial, "guard": {"passed": True},
                "ro.build.fingerprint": "waydroid/test"}

    def framework_sha256(self):
        return "a" * 64

    def provider(self):
        return {**self.current, "preferredPackage": self.current["package"], "preferredVersion": self.current["version"],
                "dirty": False, "relrosStarted": 2, "relrosFinished": 2}

    def install(self, apk, out, label):
        self.installs.append(label)
        if label == "provider" and self.auto_select_on_install:
            self.current = {"package": trial.TARGET_PACKAGE,
                            "version": trial.TARGET_VERSION, "dump": "auto selected"}
        return {"apk": str(apk), "output": "Success"}

    def run_instrumentation(self, target_package, component, extras, out, label, timeout):
        self.instrumentation.append((target_package, component, extras, timeout))
        if label == "provider-loader":
            return {"status": "passed", "passed": True, "checks": []}
        if label == "baseline-http":
            return {"status": "passed" if self.baseline_pass else "failed", "passed": self.baseline_pass,
                    "checks": {"status": "passed" if self.baseline_pass else "failed"}}
        return {"status": "passed" if self.navigation_pass else "failed",
                "passed": self.navigation_pass, "checks": [{"status": "passed"}]
                if self.navigation_pass else [{"status": "failed"}]}

    def set_provider(self, package):
        self.selections.append(package)
        if self.fail_restore and package == "com.google.android.webview":
            raise RuntimeError("simulated rollback failure")
        self.current = {"package": package,
                        "version": "159.0-provider-prototype" if package == trial.TARGET_PACKAGE else "156.0.0",
                        "dump": "selection changed"}
        if self.raise_after_select and package == trial.TARGET_PACKAGE:
            raise trial.TrialInterrupted("simulated SIGTERM")

    def wait_provider(self, package, timeout=20):
        if self.current["package"] != package:
            raise RuntimeError("wrong provider")
        return self.provider()


class FakeWatchdog:
    instances = []

    def __init__(self, *args, **kwargs):
        self.cancelled = False
        FakeWatchdog.instances.append(self)

    def start(self):
        return {"pid": 99, "deadlineSeconds": 120, "startNewSession": True}

    def cancel_after_verified_restore(self):
        self.cancelled = True
        return {"cancelled": True, "exitCode": 0}


class FakeProcessObserver:
    def __init__(self, *args):
        self.report = {"status": "cleaned_up", "observedProcesses": [], "residualProcesses": []}
    def __enter__(self): return self
    def __exit__(self, *args): return False


def candidate_report():
    return {"status": "passed", "apk": {"sha256": "candidate-hash"},
            "candidateVersionName": trial.TARGET_VERSION, "candidateSignerSha256": ["abc123"]}


def args_for(out, *, install=False, navigation=False):
    return SimpleNamespace(
        output=pathlib.Path(out), backup_manifest=pathlib.Path("backup-manifest"),
        backup_archive=pathlib.Path("backup-archive"), aapt="aapt", dexdump="dexdump",
        apksigner="apksigner", candidate_apk=pathlib.Path("candidate.apk"),
        framework_inventory=pathlib.Path("inventory.json"), framework_jar=pathlib.Path("framework.jar"),
        serial="waydroid-test", install_and_link=install, navigation_trial=navigation,
        loader_apk=pathlib.Path("loader.apk") if install or navigation else None,
        framework_apk=pathlib.Path("framework-host.apk") if install or navigation else None,
    )


class ProviderStateTests(unittest.TestCase):
    def test_parses_pending_candidate_and_does_not_accept_it(self):
        dump = """Current WebView package (name, version): (com.google.android.webview, 156)
Number of relros started: 2
Number of relros finished: 1
WebView package dirty: true
Preferred WebView package (name, version): (com.android.webview, 159)
"""
        device = trial.Device("test")
        device.adb = mock.Mock(return_value=SimpleNamespace(stdout=dump))
        state = device.provider()
        self.assertEqual(state["preferredPackage"], "com.android.webview")
        self.assertTrue(state["dirty"])
        self.assertFalse(trial.provider_settled(state, "com.google.android.webview"))
        with self.assertRaisesRegex(RuntimeError, "did not become"):
            device.wait_provider("com.google.android.webview", timeout=0.001)

    def test_restore_always_sets_and_rejects_unsettled_state(self):
        device = mock.Mock()
        device.wait_provider.return_value = {"package": "stock", "version": "1", "preferredPackage": "candidate",
                                             "dirty": True, "relrosStarted": 2, "relrosFinished": 1}
        with self.assertRaisesRegex(RuntimeError, "unsettled"):
            trial.restore_provider(device, "stock")
        device.set_provider.assert_called_once_with("stock")


class ProviderTrialTests(unittest.TestCase):
    def test_residual_renderer_fails_otherwise_successful_http_scenario(self):
        device = FakeDevice()
        observer = FakeProcessObserver()
        observer.report = {"status": "residual", "observedProcesses": [{"pid": 12}],
                           "residualProcesses": [{"pid": 12}]}
        with tempfile.TemporaryDirectory() as temporary:
            out = pathlib.Path(temporary)
            with mock.patch.object(trial, "ProcessLifecycleObserver", return_value=observer):
                result = trial.run_http_scenario(device, trial.HTTP_COMPONENT, {}, out, "http", 70, object())
            self.assertFalse(result["passed"])
            self.assertEqual(result["status"], "failed")
            self.assertEqual(json.loads((out / "http-result.json").read_text())["processLifecycle"]["status"], "residual")

    def test_identical_apk_is_not_reinstalled(self):
        import hashlib
        with tempfile.TemporaryDirectory() as temporary:
            out = pathlib.Path(temporary)
            apk = out / "test.apk"
            apk.write_bytes(b"identical APK")
            digest = hashlib.sha256(apk.read_bytes()).hexdigest()
            device = trial.Device("waydroid-test")
            completed = SimpleNamespace(returncode=0, stdout=digest + "  /data/app/base.apk\n")
            with mock.patch.object(device, "package_paths", return_value=["/data/app/base.apk"]), mock.patch.object(device, "adb", return_value=completed) as adb:
                result = device.install(apk, out, "loader")
            self.assertTrue(result["skippedIdentical"])
            self.assertEqual(adb.call_args.args[0], "shell")

    def test_navigation_measurements_with_explicit_check_status_pass(self):
        output = 'INSTRUMENTATION_RESULT: checks={"status":"passed","progress":100,"paintPixelsMatched":true}\nINSTRUMENTATION_RESULT: status=passed\nINSTRUMENTATION_CODE: -1\n'
        self.assertTrue(trial.parse_instrumentation(output)["passed"])
        failed = 'INSTRUMENTATION_RESULT: checks={"progress":100,"paintPixelsMatched":false}\nINSTRUMENTATION_RESULT: error=Paint missing\n  stack\nINSTRUMENTATION_RESULT: status=failed\nINSTRUMENTATION_CODE: 0\n'
        result = trial.parse_instrumentation(failed)
        self.assertFalse(result["passed"])
        self.assertIn("Paint missing", result["error"])

    def test_callback_trace_is_retained_and_corruption_fails_report(self):
        trace = [{"event": "finished", "mainThread": True, "view": "abc", "value": "http://fixture/a"}]
        output = ('INSTRUMENTATION_RESULT: events=' + json.dumps(trace)
                  + '\nINSTRUMENTATION_RESULT: checks={"status":"passed"}'
                  + '\nINSTRUMENTATION_RESULT: status=passed\nINSTRUMENTATION_CODE: -1\n')
        result = trial.parse_instrumentation(output)
        self.assertTrue(result["passed"])
        self.assertEqual(result["events"], trace)
        self.assertFalse(trial.parse_instrumentation(output.replace(json.dumps(trace), "malformed"))["passed"])

    def test_native_crash_preserves_last_completed_phase_without_passing(self):
        output = ('INSTRUMENTATION_STATUS: phase=pageA\n'
                  'INSTRUMENTATION_STATUS: partialChecks={}\nINSTRUMENTATION_STATUS_CODE: 0\n'
                  'INSTRUMENTATION_STATUS: phase=destroyFirst\n'
                  'INSTRUMENTATION_STATUS: partialChecks={"pageA":"passed","siblingLoad":"passed"}\n'
                  'INSTRUMENTATION_STATUS: partialEvents=[{"event":"finished"}]\n'
                  'INSTRUMENTATION_STATUS_CODE: 0\n'
                  'INSTRUMENTATION_RESULT: shortMsg=Process crashed.\nINSTRUMENTATION_CODE: 0\n')
        result = trial.parse_instrumentation(output)
        self.assertFalse(result["passed"])
        self.assertEqual(result["shortMsg"], "Process crashed.")
        self.assertEqual(result["lastProgress"]["phase"], "destroyFirst")
        self.assertEqual(result["lastProgress"]["partialChecks"]["siblingLoad"], "passed")

    def test_backup_requires_verified_manifest_size_and_checksum_record(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = pathlib.Path(temporary)
            archive = directory / "waydroid.tar.zst"
            archive.write_bytes(b"backup")
            manifest = directory / "manifest.json"
            manifest.write_text(json.dumps({"status": "verified", "archive_bytes": 6,
                                            "sha256": "a" * 64}))
            (directory / "SHA256SUMS").write_text("a" * 64 + "  waydroid.tar.zst\n")
            report = trial.verify_backup(manifest, archive)
            self.assertEqual(report["status"], "verified")
            self.assertFalse(report["archiveRehashed"])
            archive.write_bytes(b"bad")
            with self.assertRaisesRegex(RuntimeError, "size mismatch"):
                trial.verify_backup(manifest, archive)

    def test_device_guard_requires_waydroid_api33_x86_64_nonroot(self):
        valid = {"ro.product.device": "waydroid_x86_64", "ro.build.version.sdk": "33",
                 "ro.product.cpu.abilist": "x86_64,x86", "id": "uid=2000(shell) gid=2000(shell)"}
        self.assertTrue(trial.validate_device_identity(valid)["passed"])
        for key, value in (("ro.product.device", "pixel"), ("ro.build.version.sdk", "34"),
                           ("ro.product.cpu.abilist", "arm64-v8a"), ("id", "uid=0(root)")):
            changed = dict(valid, **{key: value})
            self.assertFalse(trial.validate_device_identity(changed)["passed"], key)

    def test_installed_framework_must_match_inventory_fingerprint_and_hash(self):
        with tempfile.TemporaryDirectory() as temporary:
            inventory = pathlib.Path(temporary) / "inventory.json"
            inventory.write_text(json.dumps({"device": {"fingerprint": "waydroid/test"},
                                             "framework": {"sha256": "a" * 64}}))
            identity = {"ro.build.fingerprint": "waydroid/test"}
            self.assertTrue(trial.compare_framework_capture(identity, "a" * 64, inventory)["passed"])
            mismatch = trial.compare_framework_capture({"ro.build.fingerprint": "different"}, "b" * 64, inventory)
            self.assertFalse(mismatch["passed"])
            self.assertEqual(len(mismatch["reasons"]), 2)

    def test_watchdog_internal_command_does_not_require_candidate_argument(self):
        parsed = trial.build_parser().parse_args([
            "--_watchdog", "--serial", "waydroid-test", "--restore-package", "com.google.android.webview",
            "--state-dir", "/tmp/state", "--watchdog-report", "/tmp/report.json",
            "--watchdog-ready", "/tmp/ready", "--deadline-seconds", "120",
        ])
        self.assertTrue(parsed._watchdog)
        self.assertIsNone(parsed.candidate_apk)

    def test_watchdog_must_be_ready_before_it_can_be_armed(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = pathlib.Path(temporary)
            launch_calls = []
            class FakeProcess:
                pid = 987
                returncode = None
                def poll(self): return None
                def wait(self, timeout=None): return 0

            def launch(argv, **kwargs):
                ready = pathlib.Path(argv[argv.index("--watchdog-ready") + 1])
                ready.parent.mkdir(parents=True, exist_ok=True)
                ready.write_text("ready\n")
                launch_calls.append((argv, kwargs))
                return FakeProcess()

            with mock.patch.object(trial.subprocess, "Popen", side_effect=launch):
                watchdog = trial.Watchdog("waydroid-test", "com.google.android.webview",
                                          directory / "state", directory)
                started = watchdog.start()
            self.assertTrue(started["ready"])
            self.assertTrue(launch_calls[0][1]["start_new_session"])
            watchdog_args = trial.build_parser().parse_args(launch_calls[0][0][2:])
            self.assertTrue(watchdog_args._watchdog)
            self.assertIsNone(watchdog_args.candidate_apk)

    def test_watchdog_that_exits_after_readiness_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = pathlib.Path(temporary)
            class ExitedProcess:
                pid = 123
                returncode = 2
                def poll(self): return 2
                def terminate(self): pass
                def wait(self, timeout=None): return 2

            def exited(argv, **kwargs):
                ready = pathlib.Path(argv[argv.index("--watchdog-ready") + 1])
                ready.parent.mkdir(parents=True, exist_ok=True)
                ready.write_text("ready\n")
                return ExitedProcess()

            with mock.patch.object(trial.subprocess, "Popen", side_effect=exited):
                watchdog = trial.Watchdog("waydroid-test", "com.google.android.webview",
                                          directory / "state", directory)
                with self.assertRaisesRegex(RuntimeError, "exited after signaling readiness"):
                    watchdog.start()

    def test_watchdog_deadline_restores_previous_package_without_controller(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = pathlib.Path(temporary)
            device = FakeDevice()
            device.current = {"package": trial.TARGET_PACKAGE, "version": trial.TARGET_VERSION, "dump": "candidate"}
            args = SimpleNamespace(state_dir=directory / "state", deadline_seconds=0,
                                   serial="waydroid-test", restore_package="com.google.android.webview",
                                   watchdog_ready=directory / "ready", watchdog_report=directory / "report.json")
            with mock.patch.object(trial, "Device", return_value=device):
                self.assertEqual(trial.watchdog_main(args), 0)
            result = json.loads(args.watchdog_report.read_text())
            self.assertEqual(result["status"], "restored")
            self.assertEqual(device.current["package"], "com.google.android.webview")
            self.assertTrue(args.watchdog_ready.is_file())

    def test_watchdog_retries_grant_cleanup_even_if_provider_restore_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = pathlib.Path(temporary)
            device = FakeDevice(fail_restore=True)
            args = SimpleNamespace(state_dir=directory / "state", deadline_seconds=0,
                                   serial=device.serial, restore_package="com.google.android.webview",
                                   watchdog_ready=directory / "ready", watchdog_report=directory / "report.json",
                                   watchdog_grant_token="0" * 32)
            with (mock.patch.object(trial, "Device", return_value=device),
                  mock.patch.object(trial, "cleanup_content_grants", return_value={"verified": True}) as cleanup):
                self.assertEqual(trial.watchdog_main(args), 1)
            cleanup.assert_called_once_with(device, args.watchdog_grant_token, directory,
                                            "watchdog-content-grant-cleanup")
            result = json.loads(args.watchdog_report.read_text())
            self.assertEqual(result["error"], "simulated rollback failure")
            self.assertTrue(result["contentGrantCleanup"]["verified"])

    def test_signer_and_installed_path_parsers_are_strict(self):
        output = "Signer #1 certificate SHA-256 digest: AA:bb:01\nSigner #2 certificate SHA-256 digest: 00:22\n"
        self.assertEqual(trial.parse_signer_digests(output), ["00:22", "aa:bb:01"])
        self.assertEqual(trial.parse_pm_paths("package:/data/app/pkg/base.apk\n"), ["/data/app/pkg/base.apk"])

    def test_existing_unknown_provider_package_is_refused_before_pull(self):
        device = mock.Mock()
        device.package_paths.return_value = ["/data/app/com.android.webview/base.apk"]
        device.installed_version.return_value = "unrelated-version"
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(RuntimeError, "Refusing existing"):
                trial.installed_candidate_preflight(device, pathlib.Path(temporary), ["abc"], "apksigner")
        device.adb.assert_not_called()

    def test_existing_prototype_requires_matching_installed_signer(self):
        with tempfile.TemporaryDirectory() as temporary:
            device = mock.Mock()
            device.package_paths.return_value = ["/data/app/com.android.webview/base.apk"]
            device.installed_version.return_value = trial.TARGET_VERSION
            device.adb.return_value.stdout = "pulled APK\n"
            matching = SimpleNamespace(stdout="Signer #1 certificate SHA-256 digest: AA\n", stderr="")
            with mock.patch.object(trial, "run", return_value=matching):
                result = trial.installed_candidate_preflight(device, pathlib.Path(temporary), ["aa"], "apksigner")
            self.assertTrue(result["allowed"])
            self.assertTrue(result["matchesCandidateSigner"])
            mismatch = SimpleNamespace(stdout="Signer #1 certificate SHA-256 digest: bb\n", stderr="")
            with mock.patch.object(trial, "run", return_value=mismatch):
                with self.assertRaisesRegex(RuntimeError, "signer does not match"):
                    trial.installed_candidate_preflight(device, pathlib.Path(temporary), ["aa"], "apksigner")

    def test_failed_candidate_verification_never_constructs_device(self):
        with tempfile.TemporaryDirectory() as temporary:
            args = args_for(temporary + "/verify")
            device_factory = mock.Mock(side_effect=AssertionError("device access must not occur"))
            with mock.patch.object(trial, "verify_backup", return_value={"status": "verified"}), \
                 mock.patch.object(trial.verify_provider_apk, "resolve_tool", side_effect=lambda _name, explicit: explicit), \
                 mock.patch.object(trial.verify_provider_apk, "verify", return_value={
                     "status": "failed", "checks": {"package_name": {"passed": False}}}):
                code, report, out = trial.execute(args, device_factory=device_factory)
            self.assertEqual(code, 1)
            self.assertEqual(report["status"], "failed")
            self.assertEqual(json.loads((out / "candidate-verification.json").read_text())["status"], "failed")
            device_factory.assert_not_called()

    def _execute(self, out, *, navigation_pass=True, navigation=False, install=True,
                 raise_after_select=False, auto_select_on_install=False, fail_restore=False,
                 original_package="com.google.android.webview", scenario="data", baseline_pass=True):
        device = FakeDevice(navigation_pass=navigation_pass, raise_after_select=raise_after_select,
                            auto_select_on_install=auto_select_on_install, fail_restore=fail_restore,
                            original_package=original_package, baseline_pass=baseline_pass)
        FakeWatchdog.instances.clear()
        args = args_for(out, install=install, navigation=navigation)
        args.scenario = scenario
        inventory_path = pathlib.Path(out).parent / "framework-inventory.json"
        inventory_path.write_text(json.dumps({"device": {"fingerprint": "waydroid/test"},
                                              "framework": {"sha256": "a" * 64}}))
        args.framework_inventory = inventory_path
        def fake_profiles(device_arg, out_arg, label, server_arg, base_url, expected_provider, *, scenario="profiles", **options):
            passed = baseline_pass if label.startswith("baseline") else navigation_pass
            device.instrumentation.append((trial.FRAMEWORK_PACKAGE, scenario, {"expectedProvider": expected_provider}, 85))
            return {"status": "passed" if passed else "failed", "passed": passed,
                    "checks": {"status": "passed" if passed else "failed"}}
        with mock.patch.object(trial, "verify_backup", return_value={"status": "verified"}), \
             mock.patch.object(trial.verify_provider_apk, "resolve_tool", side_effect=lambda _name, explicit: explicit), \
             mock.patch.object(trial.verify_provider_apk, "verify", return_value=candidate_report()), \
             mock.patch.object(trial, "candidate_local_preflight", return_value=candidate_report()), \
             mock.patch.object(trial, "check_host_apks", return_value={"loader": {}, "framework": {}}), \
             mock.patch.object(trial, "installed_candidate_preflight", return_value={"installed": False, "allowed": True}), \
             mock.patch.object(trial, "Watchdog", FakeWatchdog), \
             mock.patch.object(trial, "ProcessLifecycleObserver", FakeProcessObserver), \
             mock.patch.object(trial, "run_activity_scenario", side_effect=fake_profiles), \
             mock.patch.object(trial.waydroid, "fixtures", side_effect=lambda _device:
                               contextlib.nullcontext(("http://127.0.0.1:12345", SimpleNamespace(
                                   navigation_gate_lock=threading.RLock(), navigation_gates={},
                                   navigation_gate_events=[], navigation_disconnects={})))):
            outcome = trial.execute(args, device_factory=lambda _serial: device)
        return outcome, device

    def test_unsettled_preflight_refuses_installation(self):
        pending = {"package": "com.google.android.webview", "version": "156", "dump": "pending",
                   "preferredPackage": trial.TARGET_PACKAGE, "dirty": True,
                   "relrosStarted": 2, "relrosFinished": 1}
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(FakeDevice, "provider", return_value=pending):
            (code, report, _out), device = self._execute(temporary + "/trial", navigation=True, scenario="lifecycle")
        self.assertEqual(code, 1)
        self.assertIn("unsettled", report["error"])
        self.assertEqual(device.installs, [])
        self.assertEqual(device.selections, [])

    def test_profile_trial_runs_baseline_and_restores_provider(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="profiles")
        self.assertEqual(code, 0)
        self.assertEqual([entry[2]["expectedProvider"] for entry in device.instrumentation[1:]],
                         ["com.google.android.webview", trial.TARGET_PACKAGE])
        self.assertTrue(report["providerRestoration"]["verified"])
        self.assertTrue(report["watchdogCancellation"]["cancelled"])

    def test_profile_baseline_failure_does_not_select_candidate(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="profiles", baseline_pass=False)
        self.assertEqual(code, 1)
        self.assertFalse(report["providerSelectionAttempted"])
        self.assertEqual(device.selections, [])

    def test_profile_lock_trial_routes_to_lock_scenario_and_restores(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="profile-locks")
        self.assertEqual(code, 0)
        self.assertTrue(all(entry[1] == "profile-locks" for entry in device.instrumentation[1:]))
        self.assertTrue(report["providerRestoration"]["verified"])

    def test_profile_lock_recovery_failure_keeps_trial_failed_after_restore(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="profile-locks", navigation_pass=False)
        self.assertEqual(code, 1)
        self.assertTrue(report["baselineTest"]["passed"])
        self.assertTrue(report["providerRestoration"]["verified"])

    def test_prestart_scenario_uses_control_then_candidate_and_restores(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="prestart")
        self.assertEqual(code, 0)
        self.assertTrue(all(entry[1] == "prestart" for entry in device.instrumentation[1:]))
        self.assertTrue(report["providerRestoration"]["verified"])

    def test_storage_baseline_gates_candidate_and_restores(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="storage")
        self.assertEqual(code, 0)
        self.assertEqual([entry[1] for entry in device.instrumentation[1:]], ["storage", "storage"])
        self.assertTrue(report["providerRestoration"]["verified"])
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="storage", baseline_pass=False)
        self.assertEqual(code, 1)
        self.assertFalse(report["providerSelectionAttempted"])

    def test_storage_origins_trial_runs_baseline_and_candidate_and_restores(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="storage-origins")
        self.assertEqual(code, 0)
        self.assertEqual([entry[1] for entry in device.instrumentation[1:]], ["storage-origins", "storage-origins"])
        self.assertTrue(report["providerRestoration"]["verified"])

    def test_storage_origins_activity_routes_and_preserves_checks(self):
        with tempfile.TemporaryDirectory() as temporary:
            device = mock.Mock(serial="serial")
            device.adb.return_value.stdout = "package:host uid:12345"
            checks = {"status": "failed", "problems": ["callback trace absent"]}
            with mock.patch.object(trial.subprocess, "Popen", return_value=mock.Mock()), \
                 mock.patch.object(trial, "run_origin_storage_scenario", return_value={"status": "failed", "checks": checks}) as runner:
                result = trial.run_activity_scenario(device, pathlib.Path(temporary), "probe", None, "http://fixture",
                                                     "stock", scenario="storage-origins")
            runner.assert_called_once_with(device, pathlib.Path(temporary) / "probe", None, "http://fixture",
                                           expected_provider="stock", timeout=85, mode="full")
            self.assertEqual(result["checks"], checks)
            self.assertFalse(result["passed"])

    def test_storage_activity_preserves_checks(self):
        with tempfile.TemporaryDirectory() as temporary:
            device = mock.Mock(serial="serial")
            device.adb.return_value.stdout = "package:host uid:12345"
            checks = {"status": "failed", "problems": ["missing persisted IndexedDB"]}
            with mock.patch.object(trial.subprocess, "Popen", return_value=mock.Mock()), \
                 mock.patch.object(trial, "run_storage_scenario", return_value={"status": "failed", "checks": checks}) as runner:
                result = trial.run_activity_scenario(device, pathlib.Path(temporary), "probe", None, "http://fixture",
                                                     "stock", scenario="storage")
            runner.assert_called_once_with(device, pathlib.Path(temporary) / "probe", None, "http://fixture",
                                           expected_provider="stock", timeout=85)
            self.assertEqual(result["checks"], checks)
            self.assertFalse(result["passed"])
            saved = json.loads((pathlib.Path(temporary) / "probe" / "storage-scenario-result.json").read_text())
            self.assertEqual(saved["checks"], checks)

    def test_lifecycle_runs_baseline_and_candidate_and_restores(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="lifecycle")
        self.assertEqual(code, 0)
        self.assertEqual([entry[1] for entry in device.instrumentation[1:]], ["lifecycle", "lifecycle"])
        self.assertTrue(report["providerRestoration"]["verified"])

    def test_lifecycle_activity_routes_and_preserves_checks(self):
        with tempfile.TemporaryDirectory() as temporary:
            device = mock.Mock(serial="serial")
            device.adb.return_value.stdout = "package:host uid:12345"
            logger = mock.Mock()
            checks = {"status": "failed", "problems": ["missing background"]}
            with mock.patch.object(trial.subprocess, "Popen", return_value=logger) as popen, \
                 mock.patch.object(trial, "run_lifecycle_scenario", return_value={"status": "failed", "checks": checks}) as runner:
                result = trial.run_activity_scenario(device, pathlib.Path(temporary), "probe", None, None,
                                                     "stock", scenario="lifecycle", creator_mode="main")
            runner.assert_called_once_with(device, pathlib.Path(temporary) / "probe", None, None,
                                           expected_provider="stock", timeout=70, creator_mode="main")
            self.assertIn("--uid=12345", popen.call_args.args[0])
            self.assertEqual(result["checks"], checks)
            self.assertFalse(result["passed"])
            saved = json.loads((pathlib.Path(temporary) / "probe" / "lifecycle-scenario-result.json").read_text())
            self.assertEqual(saved["checks"], checks)

    def test_thread_probe_failure_is_preserved_and_restores_provider(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="threads", navigation_pass=False)
        self.assertEqual(code, 1)
        self.assertEqual(device.instrumentation[-1][1], "threads")
        self.assertTrue(report["baselineTest"]["passed"])
        self.assertTrue(report["providerRestoration"]["verified"])

    def test_thread_baseline_failure_prevents_selection(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="threads", baseline_pass=False)
        self.assertEqual(code, 1)
        self.assertFalse(report["providerSelectionAttempted"])
        self.assertEqual(device.selections, [])

    def test_profile_candidate_failure_restores_original(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="profiles", navigation_pass=False)
        self.assertEqual(code, 1)
        self.assertTrue(report["baselineTest"]["passed"])
        self.assertTrue(report["providerRestoration"]["verified"])

    def test_http_trial_runs_same_origin_baseline_before_candidate(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="http-lifecycle")
        self.assertEqual(code, 0)
        baseline, candidate = device.instrumentation[1:]
        self.assertEqual(baseline[1], trial.HTTP_COMPONENT)
        self.assertEqual(candidate[1], trial.HTTP_COMPONENT)
        self.assertEqual(baseline[2]["expectedProvider"], "com.google.android.webview")
        self.assertEqual(candidate[2]["expectedProvider"], trial.TARGET_PACKAGE)
        self.assertEqual(baseline[2]["baseUrl"], candidate[2]["baseUrl"])
        self.assertTrue(report["baselineTest"]["passed"])
        self.assertTrue(report["providerRestoration"]["verified"])

    def test_http_baseline_failure_does_not_select_candidate(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="http-lifecycle", baseline_pass=False)
        self.assertEqual(code, 1)
        self.assertEqual(device.selections, [])
        self.assertEqual(FakeWatchdog.instances, [])
        self.assertIn("baseline failed", report["error"])

    def test_http_candidate_failure_restores_original_provider(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, scenario="http-lifecycle", navigation_pass=False)
        self.assertEqual(code, 1)
        self.assertTrue(report["baselineTest"]["passed"])
        self.assertTrue(report["providerRestoration"]["verified"])
        self.assertTrue(report["watchdogCancellation"]["cancelled"])

    def test_http_scenario_requires_explicit_navigation_mode(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", install=True, scenario="http-lifecycle")
        self.assertEqual(code, 1)
        self.assertIn("requires --navigation-trial", report["error"])
        self.assertEqual(device.installs, [])
        self.assertEqual(device.selections, [])

    def test_navigation_failure_still_restores_provider_and_cancels_watchdog(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), _device = self._execute(
                temporary + "/trial", navigation=True, navigation_pass=False)
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "failed")
        self.assertTrue(report["providerRestoration"]["verified"])
        self.assertTrue(report["watchdogCancellation"]["cancelled"])
        device = FakeWatchdog.instances
        self.assertTrue(device[0].cancelled)

    def test_successful_navigation_trial_restores_original_and_remains_passed(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), _device = self._execute(
                temporary + "/trial", navigation=True, navigation_pass=True)
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["providerRestoration"]["package"], "com.google.android.webview")
        self.assertEqual(report["providerRestoration"]["version"], "156.0.0")

    def test_install_and_link_never_selects_provider(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", install=True, navigation=False)
        self.assertEqual(code, 0)
        self.assertFalse(report["providerSelectionAttempted"])
        self.assertEqual(report["providerRestoration"]["required"], False)
        self.assertEqual(device.selections, [])
        self.assertEqual(report["mode"], "install-and-link-only")

    def test_default_mode_is_read_only_verify_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", install=False, navigation=False)
        self.assertEqual(code, 0)
        self.assertEqual(report["mode"], "verify-only")
        self.assertEqual(device.installs, [])
        self.assertEqual(device.instrumentation, [])
        self.assertEqual(device.selections, [])

    def test_navigation_trial_refuses_when_candidate_is_already_selected(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, original_package=trial.TARGET_PACKAGE)
        self.assertEqual(code, 1)
        self.assertIn("no safe fallback", report["error"])
        self.assertEqual(device.installs, [])
        self.assertEqual(device.selections, [])

    def test_sigterm_during_selection_restores_previous_provider(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, raise_after_select=True)
        self.assertEqual(code, 1)
        self.assertTrue(report["interrupted"])
        self.assertTrue(report["providerRestoration"]["verified"])
        self.assertEqual(device.current["package"], "com.google.android.webview")

    def test_rollback_failure_remains_nonzero_and_is_reported_separately(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", navigation=True, navigation_pass=False, fail_restore=True)
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "failed")
        self.assertFalse(report["providerRestoration"]["verified"])
        self.assertIn("simulated rollback failure", report["providerRestoration"]["error"])
        self.assertEqual(device.current["package"], trial.TARGET_PACKAGE)

    def test_unexpected_automatic_selection_during_install_is_rolled_back(self):
        with tempfile.TemporaryDirectory() as temporary:
            (code, report, _out), device = self._execute(
                temporary + "/trial", install=True, auto_select_on_install=True)
        self.assertEqual(code, 1)
        self.assertTrue(report["providerRestoration"]["verified"])
        self.assertEqual(device.current["package"], "com.google.android.webview")



    def test_javascript_baseline_failure_prevents_selection(self):
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(trial, "run_javascript_scenario", return_value={
                "status": "failed", "passed": False, "checks": {"contract": {"passed": False}}}):
            (code, report, _out), device = self._execute(temporary + "/trial", navigation=True, scenario="javascript")
        self.assertEqual(code, 1)
        self.assertFalse(report["providerSelectionAttempted"])
        self.assertEqual(device.selections, [])

    def test_javascript_candidate_failure_restores_original_provider(self):
        baseline = {"status": "passed", "passed": True, "checks": {"contract": {"passed": True}}}
        candidate = {"status": "failed", "passed": False, "checks": {"contract": {"passed": False}}}
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(trial, "run_javascript_scenario", side_effect=[baseline, candidate]) as scenario:
            (code, report, _out), device = self._execute(temporary + "/trial", navigation=True, scenario="javascript")
        self.assertEqual(code, 1)
        self.assertTrue(report["providerRestoration"]["verified"])
        self.assertEqual(device.current["package"], "com.google.android.webview")
        self.assertIs(scenario.call_args_list[1].args[4], baseline)



    def test_java_interface_guard_baseline_and_restoration(self):
        failed = {"status": "failed", "passed": False, "checks": {"javaInterface": {"passed": False}}}
        passed = {"status": "passed", "passed": True, "checks": {"javaInterface": {"passed": True}}}
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(trial, "run_java_interface_scenario", return_value=failed):
            (code, report, _out), device = self._execute(temporary + "/trial", navigation=True, scenario="java-interface")
            self.assertEqual(code, 1)
            self.assertFalse(report.get("providerSelectionAttempted", False))
            self.assertEqual(device.current["package"], "com.google.android.webview")
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(trial, "run_java_interface_scenario", side_effect=[passed, failed]) as scenario:
            (code, report, _out), device = self._execute(temporary + "/trial", navigation=True, scenario="java-interface")
            self.assertEqual(code, 1)
            self.assertTrue(report["providerRestoration"]["verified"])
            self.assertEqual(device.current["package"], "com.google.android.webview")
            self.assertIs(scenario.call_args_list[1].args[4], passed)

    def test_javascript_lifecycle_guard_baseline_and_restoration(self):
        failed = {"status": "failed", "passed": False, "checks": {"contract": {"passed": False}}}
        passed = {"status": "passed", "passed": True, "checks": {"contract": {"passed": True}}}
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(trial, "run_javascript_lifecycle_scenario", return_value=failed):
            (code, report, _out), device = self._execute(temporary + "/trial", navigation=True, scenario="javascript-lifecycle")
            self.assertEqual(code, 1)
            self.assertFalse(report["providerSelectionAttempted"])
            self.assertEqual(device.selections, [])
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(trial, "run_javascript_lifecycle_scenario", side_effect=[passed, failed]) as scenario:
            (code, report, _out), device = self._execute(temporary + "/trial", navigation=True, scenario="javascript-lifecycle")
            self.assertEqual(code, 1)
            self.assertTrue(report["providerRestoration"]["verified"])
            self.assertEqual(device.current["package"], "com.google.android.webview")
            self.assertIs(scenario.call_args_list[1].args[4], passed)


    def test_interception_guard_rejects_baseline_and_restores_after_candidate_failure(self):
        failed = {"status": "failed", "passed": False, "checks": {"contract": {"passed": False}}}
        passed = {"status": "passed", "passed": True, "checks": {"contract": {"passed": True}}}
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(trial, "run_interception_scenario", return_value=failed):
            (code, report, _out), device = self._execute(temporary + "/trial", navigation=True, scenario="interception")
            self.assertEqual(code, 1)
            self.assertFalse(report["providerSelectionAttempted"])
            self.assertEqual(device.selections, [])
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(trial, "run_interception_scenario", side_effect=[passed, failed]) as scenario:
            (code, report, _out), device = self._execute(temporary + "/trial", navigation=True, scenario="interception")
            self.assertEqual(code, 1)
            self.assertTrue(report["providerRestoration"]["verified"])
            self.assertEqual(device.current["package"], "com.google.android.webview")
            self.assertIs(scenario.call_args_list[1].args[5], passed)

    def test_interception_lifecycle_guard_rejects_baseline_and_restores_candidate(self):
        failed = {"status": "failed", "passed": False, "checks": {"contract": {"passed": False}}}
        passed = {"status": "passed", "passed": True, "checks": {"contract": {"passed": True}}}
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(trial, "run_interception_lifecycle_scenario", return_value=failed):
            (code, report, _out), device = self._execute(temporary + "/trial", navigation=True, scenario="interception-lifecycle")
            self.assertEqual(code, 1)
            self.assertFalse(report["providerSelectionAttempted"])
            self.assertEqual(device.selections, [])
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(trial, "run_interception_lifecycle_scenario", side_effect=[passed, failed]) as scenario:
            (code, report, _out), device = self._execute(temporary + "/trial", navigation=True, scenario="interception-lifecycle")
            self.assertEqual(code, 1)
            self.assertTrue(report["providerRestoration"]["verified"])
            self.assertEqual(device.current["package"], "com.google.android.webview")
            self.assertIs(scenario.call_args_list[1].args[5], passed)

    def test_paired_scenarios_guard_baselines_and_restore_failures(self):
        failed = {"status": "failed", "passed": False, "checks": {"contract": {"passed": False}}}
        passed = {"status": "passed", "passed": True, "checks": {"contract": {"passed": True}}}
        for name, function, baseline_index in (("settings", "run_settings_scenario", 5), ("history", "run_history_scenario", 4), ("cookie-core", "run_cookie_core_scenario", 5), ("load-headers", "run_load_headers_scenario", 5), ("dom-storage", "run_dom_storage_scenario", 4), ("image-lifecycle", "run_image_lifecycle_scenario", 5)):
            with self.subTest(scenario=name), tempfile.TemporaryDirectory() as temporary:
                with mock.patch.object(trial, function, return_value=failed):
                    (code, report, _out), device = self._execute(temporary + "/baseline", navigation=True, scenario=name)
                    self.assertEqual(code, 1)
                    self.assertFalse(report["providerSelectionAttempted"])
                    self.assertEqual(device.selections, [])
                with mock.patch.object(trial, function, side_effect=[passed, failed]) as runner:
                    (code, report, _out), device = self._execute(temporary + "/candidate", navigation=True, scenario=name)
                    self.assertEqual(code, 1)
                    self.assertTrue(report["providerRestoration"]["verified"])
                    self.assertEqual(device.current["package"], "com.google.android.webview")
                    self.assertIs(runner.call_args_list[1].args[baseline_index], passed)


class JavascriptContractTests(unittest.TestCase):
    @staticmethod
    def observation(value="null"):
        return {"script": "test", "value": value, "callbackCount": 1, "callbackReceived": True,
                "javaNull": False, "callbackThread": "main", "creatorLooper": True, "creatorThread": True}

    def sample(self):
        cases = {name: self.observation() for name in trial.JAVASCRIPT_CASES}
        cases["disabledSideEffect"]["value"] = '"undefined"'
        cases["nullCallbackSideEffect"]["value"] = "732"
        restrictions = {name: self.observation() for name in trial.JAVASCRIPT_RESTRICTIONS if name != "ordering"}
        for name, value in {"evalBlocked": "true", "write": "456", "read": "456", "javascriptDisabled": "null"}.items():
            restrictions[name]["value"] = value
        restrictions["ordering"] = [self.observation(str(i)) for i in range(1, 101)]
        return {"status": "passed", "passed": True, "cases": cases, "restrictions": restrictions}

    def test_contract_checks_raw_values_and_callback_metadata(self):
        baseline = self.sample()
        self.assertEqual(trial.javascript_contract(baseline), [])
        for section, key, field, bad in [("cases", "number", "value", "different"),
                                         ("cases", "disabledSideEffect", "value", "987"),
                                         ("cases", "nullCallbackSideEffect", "value", "null"),
                                         ("cases", "string", "callbackCount", 2),
                                         ("cases", "object", "creatorLooper", False),
                                         ("cases", "null", "callbackThread", "worker"),
                                         ("restrictions", "evalBlocked", "value", "false"),
                                         ("restrictions", "javascriptDisabled", "value", "987")]:
            with self.subTest(section=section, key=key, field=field):
                candidate = json.loads(json.dumps(baseline))
                candidate[section][key][field] = bad
                self.assertTrue(trial.javascript_contract(candidate, baseline))
        candidate = json.loads(json.dumps(baseline))
        candidate["restrictions"]["ordering"][49]["value"] = "51"
        self.assertTrue(trial.javascript_contract(candidate, baseline))
        candidate["restrictions"]["ordering"].pop()
        self.assertTrue(trial.javascript_contract(candidate, baseline))
        del candidate["cases"]["number"]
        self.assertTrue(trial.javascript_contract(candidate, baseline))

    def test_instrumentation_bundle_fields_are_parsed_and_malformed_fails(self):
        sample = self.sample()
        output = "INSTRUMENTATION_RESULT: status=passed\nINSTRUMENTATION_RESULT: cases=" + json.dumps(sample["cases"]) + "\nINSTRUMENTATION_RESULT: restrictions=" + json.dumps(sample["restrictions"]) + "\nINSTRUMENTATION_CODE: -1\n"
        parsed = trial.parse_instrumentation(output)
        self.assertEqual(trial.javascript_contract(parsed), [])
        self.assertTrue(parsed["passed"])
        bad = trial.parse_instrumentation("INSTRUMENTATION_RESULT: status=passed\nINSTRUMENTATION_RESULT: cases={\nINSTRUMENTATION_CODE: -1\n")
        self.assertFalse(bad["passed"])

    def test_scenario_rejects_failed_result_and_writes_report(self):
        baseline = self.sample()
        candidate = json.loads(json.dumps(baseline))
        candidate["cases"]["number"]["value"] = "mismatch"
        device = mock.Mock()
        device.run_instrumentation.return_value = candidate
        with tempfile.TemporaryDirectory() as temporary:
            result = trial.run_javascript_scenario(device, {}, pathlib.Path(temporary), "candidate", baseline)
            self.assertFalse(result["passed"])
            self.assertIn("raw cases differ from baseline", result["checks"]["javascriptContract"]["errors"])
            self.assertEqual(json.loads((pathlib.Path(temporary) / "candidate-result.json").read_text())["status"], "failed")



class JavascriptLifecycleContractTests(unittest.TestCase):
    def sample(self):
        events = [{"name": name, "view": view, "value": value, "javaNull": False,
                   "thread": "main", "creatorLooper": True, "elapsedMs": i}
                  for i, (name, (view, value)) in enumerate(trial.JAVASCRIPT_LIFECYCLE_EVENTS.items())]
        events.extend({"name": name, "view": view, "value": value, "javaNull": False,
                       "thread": "main", "creatorLooper": True, "elapsedMs": 10}
                      for name, view, value in [("pendingNavigation", "first", '"old"'),
                                                ("navigationFinished", "first", "http://127.0.0.1:1234/javascript-page?csp=1"),
                                                ("navigationState", "first", "null"), ("pendingDestroy", "second", "1")])
        return {"status": "passed", "passed": True, "events": events,
                "observations": {"settingsCallbacksComplete": True, "settingsStateCallback": True,
                    "isolationCallbacksComplete": True, "surrogateSourceCallback": True,
                    "nullSourceException": None, "nullSourceCallbackWithinTimeout": False,
                    "navigationBothCallbacks": True, "navigationStateCallback": True, "destroyCallbackWithinTimeout": True}}

    def test_deterministic_values_threads_duplicates_missing_and_order(self):
        baseline = self.sample()
        self.assertEqual(trial.javascript_lifecycle_contract(baseline, baseline), ([], []))
        for name, field, value in [("disabled", "value", "unexpected"), ("enabledAfter", "thread", "worker"),
                                    ("isolationReadSecond", "creatorLooper", False), ("surrogateSourceCallback", "javaNull", True)]:
            with self.subTest(name=name, field=field):
                candidate = json.loads(json.dumps(baseline))
                next(e for e in candidate["events"] if e["name"] == name)[field] = value
                self.assertTrue(trial.javascript_lifecycle_contract(candidate, baseline)[0])
        for operation in ("duplicate", "missing", "reorder", "null"):
            candidate = json.loads(json.dumps(baseline))
            if operation == "duplicate": candidate["events"].append(dict(candidate["events"][0]))
            if operation == "missing": candidate["events"].pop(0)
            if operation == "reorder": candidate["events"][0], candidate["events"][1] = candidate["events"][1], candidate["events"][0]
            if operation == "null": candidate["observations"]["nullSourceException"] = "IllegalArgumentException"
            self.assertTrue(trial.javascript_lifecycle_contract(candidate, baseline)[0], operation)

    def test_races_are_compared_but_elapsed_and_port_and_interleaving_are_ignored(self):
        baseline = self.sample()
        candidate = json.loads(json.dumps(baseline))
        next(e for e in candidate["events"] if e["name"] == "navigationFinished")["value"] = "http://127.0.0.1:9999/javascript-page?csp=1"
        candidate["events"][5], candidate["events"][6] = candidate["events"][6], candidate["events"][5]
        candidate["events"][0]["elapsedMs"] = 9999
        self.assertEqual(trial.javascript_lifecycle_contract(candidate, baseline), ([], []))
        candidate["events"] = [e for e in candidate["events"] if e["name"] != "pendingDestroy"]
        candidate["observations"]["destroyCallbackWithinTimeout"] = False
        errors, differences = trial.javascript_lifecycle_contract(candidate, baseline)
        self.assertEqual(errors, [])
        self.assertEqual({d.get("event", d.get("observation")) for d in differences}, {"pendingDestroy", "destroyCallbackWithinTimeout"})
        device = mock.Mock()
        device.run_instrumentation.return_value = candidate
        with tempfile.TemporaryDirectory() as temporary:
            result = trial.run_javascript_lifecycle_scenario(device, {}, pathlib.Path(temporary), "candidate", baseline)
            self.assertFalse(result["passed"])
            self.assertFalse(result["checks"]["javascriptLifecycle"]["passed"])
            self.assertEqual(result["lifecycleDifferences"], differences)


class JavaInterfaceContractTests(unittest.TestCase):
    def sample(self):
        observations = {}
        for name, identity in trial.JAVA_INTERFACE_STATES.items():
            kind = "undefined" if identity is None else "object"
            observations[name] = {"type": kind, "identity": identity,
                                  "first": {"type": kind, "value": None if identity is None else 42}}
        observations["methods"] = {name: {"type": "number", "value": 42} for name in trial.JAVA_INTERFACE_METHODS}
        observations["methods"]["uiRoundTrip"] = {"type": "string", "value": "ui-roundtrip-ok"}
        observations["methods"]["slow"] = {"type": "string", "value": "slow-return-ok"}
        observations["slowEvidence"] = {"durationMs": 5600, "uiHeartbeatTicks": 50}
        def frame(label):
            return {"kind": "javaInterfaceFrame", "label": label, "token": "first-token", "type": "object",
                    "value": 42, "origin": "http://localhost:1000" if label == "cross" else "http://127.0.0.1:1000"}
        observations["frames"] = [frame(label) for label in ("same", "cross", "dynamic")]
        observations["strictCspFrames"] = [frame(label) for label in ("same", "cross")]
        return {"status": "passed", "passed": True, "observations": observations,
                "events": [{"kind": "java:first:add", "value": "JavaBridge", "mainThread": False},
                           {"kind": "java:first:uiRoundTrip", "value": "JavaBridge", "mainThread": False},
                           {"kind": "ui:roundTrip", "value": "main", "mainThread": True},
                           {"kind": "java:first:slow", "value": "JavaBridge", "mainThread": False}]}

    def test_fixture_variation_normalized_and_methods_compared(self):
        baseline = self.sample()
        candidate = json.loads(json.dumps(baseline))
        for name in ("frames", "strictCspFrames"):
            for frame in candidate["observations"][name]:
                frame["token"] = "second-token"
                frame["origin"] = frame["origin"].replace(":1000", ":9000")
            candidate["observations"][name].reverse()
        candidate["observations"]["slowEvidence"] = {"durationMs": 5750, "uiHeartbeatTicks": 25}
        self.assertEqual(trial.java_interface_contract(candidate, baseline), ([], []))
        candidate["observations"]["methods"]["add"]["value"] = 99
        errors, differences = trial.java_interface_contract(candidate, baseline)
        self.assertEqual(errors, [])
        self.assertEqual([item["observation"] for item in differences], ["methods"])

    def test_incomplete_or_invalid_observations_cannot_pass(self):
        for mutation in ("missingMethod", "missingFrame", "wrongState", "uiThread", "missingEvents", "shortSlow", "noHeartbeat", "noRoundTrip", "badSlowReturn", "missingData", "wrongDataFirst", "wrongDataSecond", "wrongHttpReturn"):
            candidate = self.sample()
            if mutation == "missingMethod": candidate["observations"]["methods"].pop("add")
            if mutation == "missingFrame": candidate["observations"]["frames"].pop()
            if mutation == "wrongState": candidate["observations"]["afterRemoveReload"]["type"] = "object"
            if mutation == "uiThread": candidate["events"][0]["mainThread"] = True
            if mutation == "missingEvents": candidate["events"] = []
            if mutation == "shortSlow": candidate["observations"]["slowEvidence"]["durationMs"] = 4999
            if mutation == "noHeartbeat": candidate["observations"]["slowEvidence"]["uiHeartbeatTicks"] = 0
            if mutation == "noRoundTrip": candidate["events"] = [event for event in candidate["events"] if event["kind"] != "ui:roundTrip"]
            if mutation == "badSlowReturn": candidate["observations"]["methods"]["slow"]["value"] = "wrong"
            if mutation == "missingData": candidate["observations"].pop("dataFirst")
            if mutation == "wrongDataFirst": candidate["observations"]["dataFirst"]["first"]["value"] = None
            if mutation == "wrongDataSecond": candidate["observations"]["dataSecond"]["type"] = "undefined"
            if mutation == "wrongHttpReturn": candidate["observations"]["afterDataHttp"]["identity"] = "first"
            self.assertTrue(trial.java_interface_contract(candidate)[0], mutation)

    def test_failed_comparison_writes_failed_report(self):
        baseline = self.sample()
        candidate = self.sample()
        candidate["observations"]["methods"]["add"]["value"] = 1
        device = mock.Mock()
        device.run_instrumentation.return_value = candidate
        with tempfile.TemporaryDirectory() as temporary:
            result = trial.run_java_interface_scenario(device, {}, pathlib.Path(temporary), "candidate", baseline)
            self.assertFalse(result["passed"])
            self.assertFalse(result["checks"]["javaInterface"]["passed"])
            self.assertTrue((pathlib.Path(temporary) / "candidate-result.json").exists())



class InterceptionContractTests(unittest.TestCase):
    base = "http://127.0.0.1:12345"
    token = "test-token"
    def sample(self):
        url = lambda path: self.base + path + "?token=" + self.token
        paths = {"/probe-intercepted.js": False, "/probe-fallthrough.js": False,
                 "/probe-synthetic-main": True, "/probe-binary": False,
                 "/probe-binary-cancel": False, "/probe-metadata": False}
        return {"status": "passed", "passed": True, "token": self.token,
            "checks": {name: "passed" for name in trial.INTERCEPTION_CHECKS},
            "first": {"script": 73, "fallthrough": 91, "href": url("/interception-probe"), "origin": self.base},
            "main": {"marker": "synthetic-main", "fallthrough": 91, "href": url("/probe-synthetic-main"), "origin": self.base},
            "binary": {"received": 262144, "bad": 0, "done": True}, "abort": {"done": True, "received": 4096},
            "metadata": {"status": 203, "header": "framework-value", "body": "metadata-body"},
            "allOffUi": True, "binaryReads": 3, "cancelReads": 1, "binaryCloses": 1, "cancelCloses": 1, "scriptCloses": 1, "mainCloses": 1,
            "requests": [{"url": url(path), "mainFrame": frame, "method": "GET", "offUi": True, "headers": {}} for path, frame in paths.items()]}

    def test_valid_and_negative_evidence(self):
        result = self.sample(); network = {"/interception-probe": 1, "/probe-fallthrough.js": 2}
        self.assertEqual(trial.interception_contract(result, self.base, network), [])
        for change in ("binary", "abort", "status", "thread", "close", "frame", "check", "missing", "network"):
            with self.subTest(change=change):
                data = json.loads(json.dumps(result)); counts = dict(network)
                if change == "binary": data["binary"]["bad"] = 1
                if change == "abort": data["abort"]["received"] = 262144
                if change == "status": data["metadata"]["status"] = 200
                if change == "thread": data["allOffUi"] = False
                if change == "close": data["binaryCloses"] = 2
                if change == "frame": data["requests"][0]["mainFrame"] = True
                if change == "check": data["checks"]["streamClose"] = "failed"
                if change == "missing": data["requests"].pop()
                if change == "network": counts["/probe-binary"] = 1
                self.assertTrue(trial.interception_contract(data, self.base, counts))
        self.assertTrue(trial.interception_contract(result, self.base, {"/interception-probe": 1, "/probe-fallthrough.js": 1}, {"fixtureCounts": network}))

    def test_runner_requires_real_network_counts(self):
        device = mock.Mock(); device.run_instrumentation.return_value = self.sample()
        server = SimpleNamespace(interception_probe_lock=threading.RLock(), interception_probe_requests={self.token: [
            {"path": "/interception-probe"}, {"path": "/probe-fallthrough.js"}, {"path": "/probe-binary"}]})
        with tempfile.TemporaryDirectory() as temporary:
            result = trial.run_interception_scenario(device, {"baseUrl": self.base}, pathlib.Path(temporary), "candidate", server)
            self.assertFalse(result["passed"])
            self.assertIn("synthetic request reached network: /probe-binary", result["checks"]["interceptionContract"]["errors"])


if __name__ == "__main__":
    unittest.main()
