import copy
import json
import pathlib
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock
import provider_settings_scenario as scenario


class SettingsScenarioTests(unittest.TestCase):
    def sample(self):
        default = {"getJavaScriptEnabled": False, "getUserAgentString": "native", "getTextZoom": 100, "getLoadsImagesAutomatically": True}
        changed = {**default, "getJavaScriptEnabled": True, "getUserAgentString": "ProbeAgent/42"}
        zoom = {**changed, "getUserAgentString": "native", "getTextZoom": 200, "getLoadsImagesAutomatically": False}
        def geometry(height, width):
            return json.dumps({"height": height, "frameHeight": height, "font": "20px", "frameFont": "20px", "imageComplete": True, "imageWidth": width})
        return {"status": "passed", "passed": True, "token": "abc", "observations": {
            "defaultsA": dict(default), "defaultsB": dict(default), "changedA": changed, "unchangedB": dict(default),
            "resetA": {**changed, "getUserAgentString": "native"}, "zoomAndImagesA": zoom, "zoomAndImagesB": dict(default),
            "defaultNavigatorUserAgent": '"native"', "overrideNavigatorUserAgent": '"ProbeAgent/42"', "resetNavigatorUserAgent": '"native"',
            "javascriptDefaultPage": {"title": "before"}, "javascriptEnabledPage": {"title": "script-ran"},
            "javascriptSiblingPage": {"title": "before"}, "zoom100ImagesEnabled": geometry(20, 1),
            "zoom200ImagesDisabled": geometry(40, 0), "zoom200ImagesReenabled": geometry(40, 1)}}

    def events(self):
        return [{"path": "/settings-image-a"}, {"path": "/settings-phase", "phase": "disabled-complete"},
                {"path": "/settings-phase", "phase": "reenabling"}, {"path": "/settings-image-b"},
                {"path": "/settings-image-b"}, {"path": "/settings-image-c"},
                {"path": "/settings-phase", "phase": "reenabled-complete"}]

    def test_valid_and_provider_native_ua_can_differ(self):
        stock = self.sample(); stock["fixtureCounts"] = {"/settings-image-a": 1, "/settings-image-c": 1}
        stock["fixtureEvents"] = self.events()
        candidate = self.sample()
        for key in ("defaultsA", "defaultsB", "unchangedB", "zoomAndImagesB", "resetA"):
            candidate["observations"][key]["getUserAgentString"] = "gecko"
        candidate["observations"]["defaultNavigatorUserAgent"] = '"gecko"'
        candidate["observations"]["resetNavigatorUserAgent"] = '"gecko"'
        self.assertEqual(scenario.validate_settings(candidate, stock["fixtureCounts"], stock, self.events()), ([], []))

    def test_faults_are_detected(self):
        counts = {"/settings-image-a": 1, "/settings-image-c": 1}
        for fault in ("ua", "frame", "javascript", "network", "image", "missing"):
            with self.subTest(fault=fault):
                value = self.sample(); fixture = dict(counts); obs = value["observations"]; events = self.events()
                if fault == "ua": obs["resetA"]["getUserAgentString"] = "wrong"
                if fault == "frame": obs["zoom200ImagesDisabled"] = json.dumps({"height": 40, "frameHeight": 20, "imageWidth": 0})
                if fault == "javascript": obs["javascriptSiblingPage"]["title"] = "script-ran"
                if fault == "network": events.insert(1, {"path": "/settings-image-b"})
                if fault == "image": obs["zoom200ImagesDisabled"] = json.dumps({"height": 40, "frameHeight": 40, "imageWidth": 1})
                if fault == "missing": del obs["zoomAndImagesA"]
                self.assertTrue(scenario.validate_settings(value, fixture, events=events)[0])

    def test_runner_persists_differences(self):
        stock = self.sample(); stock["fixtureCounts"] = {"/settings-image-a": 1, "/settings-image-c": 1}
        stock["fixtureEvents"] = self.events()
        candidate = self.sample(); candidate["observations"]["zoom200ImagesDisabled"] = json.dumps({"height": 34, "frameHeight": 34, "imageComplete": True, "imageWidth": 0})
        device = mock.Mock(); device.run_instrumentation.return_value = candidate
        fixture = SimpleNamespace(settings_probe_lock=threading.RLock(), settings_probe_requests={"abc": self.events()})
        with tempfile.TemporaryDirectory() as directory:
            result = scenario.run_settings_scenario(device, {}, pathlib.Path(directory), "candidate", fixture, stock)
            self.assertFalse(result["passed"])
            self.assertTrue(result["settingsDifferences"])
            self.assertEqual(json.loads(pathlib.Path(directory, "candidate-result.json").read_text())["status"], "failed")


if __name__ == "__main__": unittest.main()
