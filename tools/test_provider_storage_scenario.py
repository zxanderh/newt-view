import json
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import provider_storage_scenario as scenario


def activity(phase, pid):
    return {"runId": "abc", "profileSuffix": "storage_abc", "phase": phase, "status": "passed", "pid": pid,
            "process": scenario.FRAMEWORK_PACKAGE + ":storage_probe", "provider": "stock",
            "expectedProvider": "stock", "webViewCreated": True, "probeFinished": True, "phasePassed": True,
            "singleton": phase == "clear", "deletedBeforeView": phase == "clear", "deletedAfterView": phase == "clear",
            "usablePassed": phase == "clear", "usableFinished": phase == "clear", "callbacks": [{"onMainLooper": True}]}


def browser(phase):
    before = "abc-storage" if phase == "verify" else None
    after = "abc-storage"
    return {"runId": "abc-" + phase, "phase": phase, "origin": "http://fixture:1234",
            "idbBefore": before, "idbAfter": after, "cookieBefore": "abc-storage" if phase == "usable" else None,
            "cookieAfter": "abc-storage" if phase in ("clear", "usable") else None,
            "matches": True}


class Device:
    def __init__(self):
        self.events = []
        self.phase = None
    def force_stop(self, package):
        self.events.append(("stop", package))
    def adb(self, *args, **kwargs):
        self.events.append(args)
        if args[:3] == ("shell", "am", "start"):
            self.phase = args[args.index("phase") + 1]
            return SimpleNamespace(stdout="Starting", stderr="", returncode=0)
        if args[:2] == ("shell", "cat"):
            return SimpleNamespace(stdout=json.dumps(activity(self.phase, {"seed": 11, "verify": 12, "clear": 13}[self.phase])), stderr="", returncode=0)
        return SimpleNamespace(stdout="", stderr="", returncode=0)


class StorageTests(unittest.TestCase):
    def test_requires_persistence_clear_and_distinct_processes(self):
        plan = scenario._plan("http://fixture:1234", "abc")
        phases = {p: activity(p, i) for i, p in enumerate(("seed", "verify", "clear"), 1)}
        browsers = {p: browser(p) for p in ("seed", "verify", "clear", "usable")}
        self.assertEqual(scenario._validate(plan, phases, browsers, "stock")["status"], "passed")
        for phase, field, value in (("verify", "idbBefore", None), ("clear", "idbBefore", "abc-storage"),
                                    ("usable", "idbAfter", None)):
            modified = {**browsers, phase: {**browsers[phase], field: value}}
            self.assertEqual(scenario._validate(plan, phases, modified, "stock")["status"], "failed")
        phases["verify"]["pid"] = phases["seed"]["pid"]
        self.assertEqual(scenario._validate(plan, phases, browsers, "stock")["status"], "failed")

    def test_rejects_missing_malformed_and_forged_evidence(self):
        plan = scenario._plan("http://fixture:1234", "abc")
        phases = {p: activity(p, i) for i, p in enumerate(("seed", "verify", "clear"), 1)}
        browsers = {p: browser(p) for p in ("seed", "verify", "clear", "usable")}
        for phase, field in (("seed", "cookieBefore"), ("verify", "idbBefore"),
                             ("clear", "cookieAfter"), ("usable", "idbAfter")):
            altered = {**browsers, phase: dict(browsers[phase])}
            del altered[phase][field]
            with self.subTest(missing=(phase, field)):
                self.assertEqual(scenario._validate(plan, phases, altered, "stock")["status"], "failed")
        for phase, field, value in (("verify", "cookieBefore", "abc-storage"), ("clear", "cookieBefore", "abc-storage"),
                                     ("usable", "cookieAfter", None), ("seed", "matches", 1)):
            altered = {**browsers, phase: {**browsers[phase], field: value}}
            with self.subTest(forged=(phase, field)):
                self.assertEqual(scenario._validate(plan, phases, altered, "stock")["status"], "failed")
        for phase, changes in (("seed", {"probeFinished": False}), ("clear", {"usableFinished": False}), ("clear", {"deletedAfterView": False}),
                               ("verify", {"callbacks": [{"onMainLooper": False}]}),
                               ("seed", {"callbacks": [None]}), ("clear", {"phasePassed": 1}),
                               ("seed", {"pid": True}), ("verify", {"pid": 1})):
            altered = {**phases, phase: {**phases[phase], **changes}}
            with self.subTest(activity=(phase, changes)):
                self.assertEqual(scenario._validate(plan, altered, browsers, "stock")["status"], "failed")
        for bad in (None, [], "invalid"):
            self.assertEqual(scenario._validate(plan, {**phases, "seed": bad}, browsers, "stock")["status"], "failed")
            self.assertEqual(scenario._validate(plan, phases, {**browsers, "seed": bad}, "stock")["status"], "failed")

    def test_runner_collects_phases_and_cleans_up(self):
        device = Device()
        with tempfile.TemporaryDirectory() as out, mock.patch.object(scenario.waydroid, "wait_for_storage_report", create=True, side_effect=lambda server, run_id, timeout: browser(run_id.split("-")[-1])):
            report = scenario.run_storage_scenario(device, out, object(), "http://fixture:1234", expected_provider="stock", nonce="abc")
            self.assertEqual(report["status"], "passed")
            self.assertTrue(pathlib.Path(out, "storage-scenario-result.json").exists())
            self.assertEqual(sum(event[0] == "stop" for event in device.events), 4)
            self.assertEqual(sum(event[:3] == ("shell", "rm", "-f") for event in device.events), 3)

if __name__ == "__main__":
    unittest.main()
