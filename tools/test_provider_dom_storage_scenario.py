import copy
import json
import pathlib
import tempfile
import unittest
from unittest import mock
import provider_dom_storage_scenario as scenario


class DomStorageTests(unittest.TestCase):
    def sample(self, base="http://127.0.0.1:1234", token="first"):
        observations = {"defaultA": False, "defaultB": False}
        events = []
        for view in ("A", "B"):
            events.append({"phase": "startup", "kind": "pageFinished", "view": view, "correctThread": True,
                           "correctView": True, "url": f"{base}/history?token={token}&entry={view}"})
        for phase, view in scenario.PHASE_VIEWS.items():
            sample = {key: {"ok": True, "type": "string", "value": "stored"} for key in scenario.STORAGE_FIELDS}
            sample.update(href=f"{base}/history?token={token}&entry={view}", origin=base,
                          cookieSet={"ok": True, "type": "string", "value": "domprobe=" + token},
                          indexedDB={"ok": True}, indexedDBType="object")
            observations[phase] = sample
            events.append({"phase": phase, "kind": "eval", "view": view, "correctThread": True})
        observations["disabledLiveHeldA"] = {"localStorage": {"exists": True, "value": "stored", "after": "held"},
                                              "sessionStorage": {"exists": True, "value": "stored", "after": "held"}}
        for phase, view in scenario.BLANK_PHASES.items():
            observations[phase] = {"url": "about:blank", "href": "about:blank"}
            events.append({"phase": phase, "kind": "pageFinished", "view": view, "correctThread": True,
                           "correctView": True, "url": "about:blank"})
            events.append({"phase": phase, "kind": "eval", "view": view, "correctThread": True})
        events.append({"phase": "disabledReloadA", "kind": "pageFinished", "view": "A", "correctThread": True,
                       "correctView": True, "url": f"{base}/history?token={token}&entry=A"})
        return {"status": "passed", "passed": True, "token": token, "baseUrl": base, "observations": observations, "events": events}

    def test_fixture_identity_normalized_but_semantics_compared(self):
        stock = self.sample()
        candidate = self.sample("http://127.0.0.1:4321", "second")
        self.assertEqual(scenario.validate_dom_storage(candidate, candidate["baseUrl"], stock), ([], []))
        candidate["observations"]["disabledLiveHeldA"]["localStorage"]["after"] = "changed"
        errors, differences = scenario.validate_dom_storage(candidate, candidate["baseUrl"], stock)
        self.assertEqual(errors, [])
        self.assertEqual(differences[0]["field"], "disabledLiveHeldA")

    def test_missing_or_untrustworthy_evidence_fails(self):
        for kind in ("missing", "pending", "identity", "thread", "view", "held", "phase", "cookie"):
            with self.subTest(kind=kind):
                result = self.sample()
                if kind == "missing": result["observations"].pop("enabledB")
                if kind == "pending": result["observations"]["enabledA"]["indexedDB"] = {"pending": True}
                if kind == "identity": result["observations"]["disabledA"]["origin"] = "http://other"
                if kind == "thread": result["events"][0]["correctThread"] = False
                if kind == "view": result["events"][0]["correctView"] = False
                if kind == "held": result["observations"]["disabledLiveHeldA"].pop("sessionStorage")
                if kind == "phase": result["events"] = [e for e in result["events"] if e["phase"] != "enabledB"]
                if kind == "cookie": result["observations"]["disabledA"]["cookieSet"]["value"] = "unrelated=prior-run"
                self.assertTrue(scenario.validate_dom_storage(result, result["baseUrl"])[0])

    def test_baseline_must_be_valid_and_runner_fails_differences(self):
        stock = self.sample(); candidate = copy.deepcopy(stock)
        candidate["observations"]["disabledA"]["indexedDB"] = {"ok": False, "name": "SecurityError"}
        device = mock.Mock(); device.run_instrumentation.return_value = candidate
        with tempfile.TemporaryDirectory() as temporary:
            output = scenario.run_dom_storage_scenario(device, {"baseUrl": candidate["baseUrl"]}, pathlib.Path(temporary), "candidate", stock)
            self.assertFalse(output["passed"])
            self.assertEqual(output["domStorageDifferences"][0]["field"], "disabledA")
            self.assertEqual(json.loads(pathlib.Path(temporary, "candidate-result.json").read_text())["status"], "failed")
        stock["observations"].pop("defaultA")
        self.assertTrue(any("invalid stock baseline" in error for error in scenario.validate_dom_storage(candidate, candidate["baseUrl"], stock)[0]))

    def test_exception_prose_is_ignored_but_error_name_is_compared(self):
        stock = self.sample()
        stock["observations"]["disabledA"]["localStorageRead"] = {"ok": False, "name": "TypeError", "message": "stock wording"}
        candidate = copy.deepcopy(stock)
        candidate["observations"]["disabledA"]["localStorageRead"]["message"] = "engine wording"
        self.assertEqual(scenario.validate_dom_storage(candidate, candidate["baseUrl"], stock), ([], []))
        candidate["observations"]["disabledA"]["localStorageRead"]["name"] = "SecurityError"
        errors, differences = scenario.validate_dom_storage(candidate, candidate["baseUrl"], stock)
        self.assertEqual(errors, [])
        self.assertEqual([difference["field"] for difference in differences], ["disabledA"])

    def test_extra_startup_blank_remains_a_strict_difference(self):
        stock = self.sample()
        candidate = copy.deepcopy(stock)
        blank = {"phase": "startup", "kind": "pageFinished", "view": "A", "url": "about:blank",
                 "correctThread": True, "correctView": True}
        candidate["events"].insert(0, blank)
        errors, differences = scenario.validate_dom_storage(candidate, candidate["baseUrl"], stock)
        self.assertEqual(errors, [])
        self.assertEqual(differences, [{"field": "startupAboutBlankCallbacks", "baseline": [], "candidate": ["A"]}])
        blank["phase"] = "disabledReloadA"
        self.assertIn("invalid page callback identity", scenario.validate_dom_storage(candidate, candidate["baseUrl"], stock)[0])

    def test_explicit_blank_needs_its_own_callback_and_document(self):
        stock = self.sample()
        for phase in scenario.BLANK_PHASES:
            with self.subTest(phase=phase):
                candidate = copy.deepcopy(stock)
                candidate["events"] = [event for event in candidate["events"]
                                       if not (event["phase"] == phase and event["kind"] == "pageFinished")]
                self.assertIn("callback phase inventory incomplete", scenario.validate_dom_storage(candidate, candidate["baseUrl"], stock)[0])
                candidate = copy.deepcopy(stock)
                candidate["observations"][phase]["href"] = "about:other"
                self.assertTrue(scenario.validate_dom_storage(candidate, candidate["baseUrl"], stock)[0])
        candidate = copy.deepcopy(stock)
        duplicate = next(event for event in candidate["events"] if event["phase"] == "firstBlankC" and event["kind"] == "pageFinished")
        candidate["events"].append(copy.deepcopy(duplicate))
        errors, differences = scenario.validate_dom_storage(candidate, candidate["baseUrl"], stock)
        self.assertEqual(errors, [])
        self.assertEqual(differences[0]["field"], "explicitAboutBlankCallbackCounts")


if __name__ == "__main__": unittest.main()
