import json
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import provider_prestart_scenario as scenario


class Device:
    def __init__(self, result):
        self.result = result
        self.stops = []
        self.commands = []

    def force_stop(self, package):
        self.stops.append(package)

    def adb(self, *args, **kwargs):
        self.commands.append(args)
        if args[:3] == ("shell", "am", "start"):
            return SimpleNamespace(stdout="Starting", stderr="", returncode=0)
        if args[:2] == ("shell", "cat"):
            return SimpleNamespace(stdout=json.dumps(self.result), stderr="", returncode=0)
        raise AssertionError(args)


def activity(provider="com.android.webview"):
    candidate = provider == "com.android.webview"
    return {"status": "loaded", "runId": "abc", "suffix": "prestart-abc", "provider": provider,
            "pid": 42, "uid": 10042, "process": scenario.FRAMEWORK_PACKAGE + ":prestart_failure",
            "injectionApplicable": candidate, "failureCaught": candidate,
            "failureClass": "java.lang.IllegalStateException" if candidate else None,
            "failureStack": "Cannot create Gecko profile directory" if candidate else None,
            "repairedOnlyOwnFile": candidate, "secondViewCreated": candidate,
            "firstAttemptPid": 42 if candidate else 0, "retryPid": 42 if candidate else 0,
            "webViewCreated": True, "callbackOnUiThread": True, "callbackHostIdentity": True}


def browser():
    return {"runId": "abc", "host": "prestart", "origin": "http://fixture:1234",
            "expectedCookie": None, "cookieBefore": None, "writtenToken": "abc-prestart",
            "cookieAfter": "abc-prestart", "matches": True, "online": True}


class PrestartScenarioTests(unittest.TestCase):
    def test_candidate_requires_failure_repair_and_same_process(self):
        plan = scenario._plan("http://fixture:1234", "abc")
        self.assertEqual(scenario._validate(plan, activity(), browser(), "com.android.webview")["status"], "passed")
        for change in ({"failureCaught": False}, {"repairedOnlyOwnFile": False},
                       {"retryPid": 43}, {"provider": "other"}):
            with self.subTest(change=change):
                self.assertEqual(scenario._validate(plan, {**activity(), **change}, browser(),
                                                    "com.android.webview")["status"], "failed")
        self.assertEqual(scenario._validate(plan, activity(), None, "com.android.webview")["status"], "failed")

    def test_stock_control_is_not_candidate_recovery_evidence(self):
        plan = scenario._plan("http://fixture:1234", "abc")
        result = scenario._validate(plan, activity("stock"), browser(), "stock")
        self.assertEqual(result["status"], "passed")
        self.assertFalse(result["injectionApplicable"])
        self.assertEqual(scenario._validate(plan, activity("stock"), browser(),
                                            "com.android.webview")["status"], "failed")

    def test_runner_collects_before_final_stop(self):
        device = Device(activity())
        with tempfile.TemporaryDirectory() as out, mock.patch.object(scenario.waydroid, "wait_for_fixture_report", return_value=browser()) as wait:
            result = scenario.run_prestart_scenario(device, out, object(), "http://fixture:1234",
                                                    expected_provider="com.android.webview", nonce="abc")
            self.assertEqual(result["status"], "passed")
            self.assertTrue(pathlib.Path(out, "prestart-scenario-result.json").exists())
            self.assertEqual(device.stops, [scenario.FRAMEWORK_PACKAGE] * 2)
            self.assertIn("0x18000000", device.commands[0])
            wait.assert_called_once()


if __name__ == "__main__":
    unittest.main()
