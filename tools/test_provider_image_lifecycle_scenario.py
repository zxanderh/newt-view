import copy
import json
import pathlib
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock
import provider_image_lifecycle_scenario as scenario


class ImageLifecycleTests(unittest.TestCase):
    base = "http://127.0.0.1:1234"
    def sample(self):
        def state(enabled):
            result = {name: {"complete": enabled, "width": int(enabled)} for name in scenario.IMAGES}
            result["adopted"]["ownerIsFrame"] = True
            result.update(pageLoaded=True, ready=True, events=["document-load"] + ([name + ":load" for name in sorted(scenario.IMAGES)] if enabled else []))
            return result
        result = {"status": "passed", "passed": True, "token": "abc", "baseUrl": self.base,
                  "documentUrl": self.base + "/image-lifecycle?token=abc", "observations": {"disabled": state(False), "reenabled": state(True)},
                  "callbacks": [{"phase": "startup", "kind": "pageFinished", "url": self.base + "/image-lifecycle?token=abc", "owner": True, "onUi": True}] +
                      [{"phase": phase, "kind": "eval", "onUi": True} for phase in ("setup", "disabled", "reenabling", "reenabled")]}
        entries = [{"path": "/image-lifecycle", "case": None}, {"path": "/image-lifecycle-phase", "case": "disabled-complete"}]
        entries += [{"path": "/image-lifecycle-image", "case": name} for name in sorted(scenario.REQUEST_CASES)]
        entries += [{"path": "/image-lifecycle-phase", "case": "reenabled"}]
        return result, entries

    def test_event_order_ignored_but_counts_and_state_compared(self):
        stock, entries = self.sample(); stock["fixtureEvents"] = copy.deepcopy(entries)
        candidate = copy.deepcopy(stock); candidate["observations"]["reenabled"]["events"].reverse()
        self.assertEqual(scenario.validate_image_lifecycle(candidate, self.base, entries, stock), ([], []))
        candidate["observations"]["reenabled"]["events"].append("top:load")
        self.assertTrue(scenario.validate_image_lifecycle(candidate, self.base, entries, stock)[1])

    def test_preload_before_marker_and_incomplete_evidence_fail(self):
        for fault in ("preload", "case", "callback", "state", "marker"):
            with self.subTest(fault=fault):
                result, entries = self.sample()
                if fault == "preload": entries.insert(1, {"path": "/image-lifecycle-image", "case": "preload"})
                if fault == "case": entries = [e for e in entries if e.get("case") != "detached"]
                if fault == "callback": result["callbacks"][0]["owner"] = False
                if fault == "state": result["observations"]["disabled"]["top"]["complete"] = "false"
                if fault == "marker": entries = [e for e in entries if e.get("case") != "reenabled"]
                self.assertTrue(scenario.validate_image_lifecycle(result, self.base, entries)[0])

    def test_css_counts_compare_by_phase_not_interleaving(self):
        result, entries = self.sample()
        result["cssProbe"] = True
        result["documentUrl"] += "&css=1"
        result["callbacks"][0]["url"] += "&css=1"
        entries.insert(1, {"path": "/image-lifecycle-image", "case": "css-initial"})
        entries.insert(2, {"path": "/image-lifecycle-phase", "case": "css-created"})
        index = next(i for i, row in enumerate(entries) if row.get("case") == "disabled-complete")
        entries.insert(index + 1, {"path": "/image-lifecycle-phase", "case": "css-before-enable"})
        entries.extend([{"path": "/image-lifecycle-image", "case": "css-dynamic"},
                        {"path": "/image-lifecycle-image", "case": "css-frame"},
                        {"path": "/image-lifecycle-phase", "case": "css-settled"}])
        stock = copy.deepcopy(result); stock["fixtureEvents"] = copy.deepcopy(entries)
        candidate = copy.deepcopy(entries)
        a, b = len(candidate) - 3, len(candidate) - 2
        candidate[a], candidate[b] = candidate[b], candidate[a]
        errors, differences, _, counts = scenario.validate_css_images(result, self.base, candidate, stock)
        self.assertEqual((errors, differences), ([], []))
        self.assertEqual(counts["disabled"], {"css-initial": 1})
        moved = candidate.pop(-2)
        candidate.insert(1, moved)
        self.assertTrue(scenario.validate_css_images(result, self.base, candidate, stock)[1])
        candidate = copy.deepcopy(entries)
        candidate = [entry for entry in candidate if entry.get("case") != "css-before-enable"]
        self.assertTrue(scenario.validate_css_images(result, self.base, candidate, stock)[0])

    def test_runner_records_failure(self):
        stock, old = self.sample(); stock["fixtureEvents"] = old
        candidate, entries = self.sample(); entries.insert(1, {"path": "/image-lifecycle-image", "case": "preload"})
        fixture = SimpleNamespace(image_lifecycle_lock=threading.Lock(), image_lifecycle_events={"abc": entries})
        device = mock.Mock(); device.run_instrumentation.return_value = candidate
        with tempfile.TemporaryDirectory() as directory:
            result = scenario.run_image_lifecycle_scenario(device, {"baseUrl": self.base}, pathlib.Path(directory), "candidate", fixture, stock)
            self.assertFalse(result["passed"])
            self.assertTrue(any("before disabled" in e for e in result["checks"]["imageLifecycle"]["errors"]))
            self.assertEqual(json.loads(pathlib.Path(directory, "candidate-result.json").read_text())["status"], "failed")


if __name__ == "__main__": unittest.main()
