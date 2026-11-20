import json
import tempfile
import unittest
from types import SimpleNamespace

import provider_thread_scenario as scenario


def proof():
    return {"status": "passed", "runId": "abc", "provider": "stock", "expectedProvider": "stock",
            "creatorMode": "background", "constructorThread": "webview-creator", "createdOnRequestedLooper": True,
            "finished": True, "titleReceived": True, "pid": 101,
            "process": scenario.FRAMEWORK_PACKAGE + ":thread_probe",
            "callbacks": [{"event": "onPageFinished", "onCreatorLooper": True, "sameView": True}]}


class Device:
    def __init__(self, result):
        self.result = result
        self.stops = []
        self.commands = []

    def force_stop(self, package):
        self.stops.append(package)

    def adb(self, *args, **kwargs):
        self.commands.append(args)
        output = json.dumps(self.result) if args[:2] == ("shell", "cat") else "Starting"
        return SimpleNamespace(stdout=output, stderr="", returncode=0)


class ThreadScenarioTests(unittest.TestCase):
    def test_success_and_controlled_failures(self):
        self.assertEqual(scenario._validate(proof(), "stock", "abc")["status"], "passed")
        for changes in ({"status": "failed", "error": "constructor exception"},
                        {"finished": False}, {"callbacks": [{"event": "finish", "onCreatorLooper": False, "sameView": True}]}):
            with self.subTest(changes=changes):
                self.assertEqual(scenario._validate({**proof(), **changes}, "stock", "abc")["status"], "failed")

    def test_main_and_mixed_rejection_remain_separate(self):
        main = {**proof(), "creatorMode": "main", "constructorThread": "main",
                "mixedRequested": True, "mixedStatus": "rejected", "mixedException": "wrong thread",
                "mixedWebViewLooper": None, "mixedCallbacks": [],
                "mixedFinished": False, "mixedTitleReceived": False}
        device = Device(main)
        with tempfile.TemporaryDirectory() as out:
            report = scenario.run_thread_scenario(device, out, expected_provider="stock", nonce="abc",
                                                  creator_mode="main", mixed_probe=True)
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["mixedOutcome"]["status"], "rejected")
        self.assertEqual(report["mixedOutcome"]["exception"], "wrong thread")
        self.assertTrue(report["mixedOutcome"]["requested"])
        self.assertIn("creatorMode", device.commands[0])
        self.assertIn("mixedProbe", device.commands[0])
        self.assertEqual(scenario._validate(main, "stock", "abc", "background")["status"], "failed")

    def test_failure_preserves_actual_exception_and_stops(self):
        result = {**proof(), "status": "failed", "error": "constructor exception"}
        device = Device(result)
        with tempfile.TemporaryDirectory() as out:
            report = scenario.run_thread_scenario(device, out, expected_provider="stock", nonce="abc")
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["activityProof"]["error"], "constructor exception")
        self.assertEqual(device.stops, [scenario.FRAMEWORK_PACKAGE] * 2)
        self.assertIn("0x18000000", device.commands[0])


if __name__ == "__main__":
    unittest.main()
