import json
import pathlib
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import provider_interception_lifecycle_scenario as scenario


class InterceptionLifecycleTests(unittest.TestCase):
    base = "http://127.0.0.1:8123"
    token = "probe-token"

    def sample(self, worker_callback=False):
        events = []
        for path, label, main_frame in [("/interception-shared", "first", False),
                ("/interception-shared", "second", False), ("/interception-fail", "first", False),
                ("/interception-pending", "first", True), ("/interception-pending", "second", True),
                ("/sw-app-override", "first", False)]:
            events.append({"url": f"{self.base}{path}?token={self.token}", "client": label,
                           "offUi": True, "ownerMatches": True, "mainFrame": main_frame, "method": "GET"})
        if worker_callback:
            events.append({"url": f"{self.base}/sw-synthetic?token={self.token}", "client": "first",
                           "offUi": True, "ownerMatches": True, "mainFrame": False, "method": "GET"})
        return {"status": "passed", "passed": True, "token": self.token,
                "checks": {name: "passed" for name in scenario.CHECKS}, "requests": events,
                "observations": {"sharedFirst": {"done": True, "value": "first"},
                    "sharedSecond": {"done": True, "value": "second"},
                    "streamFailure": {"done": True, "rejected": True},
                    "serviceWorker": {"done": True, "controlled": True, "value": "service-worker-marker"},
                    "serviceWorkerCleanup": {"done": True, "unregistered": True},
                    "serviceWorkerFallback": {"done": True, "value": "network-fallback-marker"},
                    "serviceWorkerFallbackCallbackObserved": False,
                    "serviceWorkerAppOverride": {"done": True, "controlled": True, "value": "app-fallback-marker", "status": 203, "header": "app", "url": f"{self.base}/sw-app-override?token={self.token}", "origin": self.base},
                    "serviceWorkerAppOverrideCallbacks": 1, "serviceWorkerAppOverrideCloses": 1,
                    "serviceWorkerCallbackObserved": worker_callback, "failureReads": 1, "failureCloses": 1,
                    "stopLateCloses": 1, "destroyLateCloses": 1, "wrongThread": False, "wrongHost": False}}

    def test_stock_worker_can_bypass_callback_but_candidate_must_match(self):
        counts = {"/interception-lifecycle": 3, "/interception-sw.js": 1, "/sw-network-fallback": 1}
        baseline = self.sample(False); baseline["fixtureCounts"] = counts
        self.assertEqual(scenario.validate_interception_lifecycle(baseline, self.base, counts), ([], []))
        candidate = self.sample(True)
        errors, differences = scenario.validate_interception_lifecycle(candidate, self.base, counts, baseline)
        self.assertEqual(errors, [])
        self.assertEqual(differences[0]["field"], "serviceWorkerCallbackObserved")
        self.assertEqual(scenario.validate_interception_lifecycle(self.sample(False), self.base, counts, baseline), ([], []))
        fallback = self.sample(False)
        fallback["observations"]["serviceWorkerFallbackCallbackObserved"] = True
        fallback["requests"].append({"url": f"{self.base}/sw-network-fallback?token={self.token}", "client": "first", "offUi": True, "ownerMatches": True, "mainFrame": False, "method": "GET"})
        errors, differences = scenario.validate_interception_lifecycle(fallback, self.base, counts, baseline)
        self.assertEqual(errors, [])
        self.assertEqual(differences[0]["field"], "serviceWorkerFallbackCallbackObserved")

    def test_fails_wrong_host_thread_stream_close_and_network(self):
        counts = {"/interception-lifecycle": 3, "/interception-sw.js": 1, "/sw-network-fallback": 1}
        for kind in ("host", "thread", "failure", "close", "network", "missing", "cleanup", "contradiction", "override_body", "override_close", "override_loop", "override_network", "override_header"):
            with self.subTest(kind=kind):
                result = self.sample(); network = dict(counts)
                if kind == "host": result["requests"][0]["ownerMatches"] = False
                if kind == "thread": result["requests"][1]["offUi"] = False
                if kind == "failure": result["observations"]["streamFailure"]["rejected"] = False
                if kind == "close": result["observations"]["destroyLateCloses"] = 2
                if kind == "network": network["/interception-pending"] = 1
                if kind == "missing": result["checks"].pop("pendingStopClose")
                if kind == "cleanup": result["observations"]["serviceWorkerCleanup"]["unregistered"] = False
                if kind == "contradiction": result["observations"]["serviceWorkerCallbackObserved"] = True
                if kind == "override_body": result["observations"]["serviceWorkerAppOverride"]["value"] = "bad"
                if kind == "override_close": result["observations"]["serviceWorkerAppOverrideCloses"] = 2
                if kind == "override_loop": result["requests"].append(dict(result["requests"][-1]))
                if kind == "override_network": network["/sw-app-override"] = 1
                if kind == "override_header": result["observations"]["serviceWorkerAppOverride"]["header"] = None
                self.assertTrue(scenario.validate_interception_lifecycle(result, self.base, network)[0])

    def test_runner_captures_fixture_and_fails_differences(self):
        device = mock.Mock(); device.run_instrumentation.return_value = self.sample(True)
        entries = [{"path": "/interception-lifecycle"}] * 3 + [{"path": "/interception-sw.js"}, {"path": "/sw-network-fallback"}]
        fixture = SimpleNamespace(interception_probe_lock=threading.RLock(), interception_probe_requests={self.token: entries})
        baseline = self.sample(False); baseline["fixtureCounts"] = {"/interception-lifecycle": 3, "/interception-sw.js": 1, "/sw-network-fallback": 1}
        with tempfile.TemporaryDirectory() as temporary:
            result = scenario.run_interception_lifecycle_scenario(device, {"baseUrl": self.base}, pathlib.Path(temporary), "candidate", fixture, baseline)
            self.assertFalse(result["passed"])
            self.assertEqual(result["lifecycleDifferences"][0]["field"], "serviceWorkerCallbackObserved")
            self.assertEqual(json.loads(pathlib.Path(temporary, "candidate-result.json").read_text())["status"], "failed")


if __name__ == "__main__": unittest.main()
