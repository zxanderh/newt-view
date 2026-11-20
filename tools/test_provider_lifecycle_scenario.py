import copy
import unittest

import provider_lifecycle_scenario as scenario


class LifecycleValidationTest(unittest.TestCase):
    def setUp(self):
        common = dict(runId="fresh", pid=123, process=scenario.FRAMEWORK_PACKAGE + ":lifecycle_probe",
                      provider=scenario.CANDIDATE_PROVIDER, expectedProvider=scenario.CANDIDATE_PROVIDER,
                      creatorMode="main", createdOnRequestedLooper=True, loaded=True, titleReceived=True,
                      initialLoaded=True, initialTitleReceived=True,
                      callbacks=[dict(event="finished", value=scenario._document_url("Lifecycle probe"), onCreatorLooper=True),
                                 dict(event="title", value="Lifecycle probe", onCreatorLooper=True)], status="running")
        self.stages = {key: copy.deepcopy(common) for key in ("initial", "companion", "background", "resumed")}
        self.stages["initial"]["events"] = []
        self.stages["companion"]["events"] = [dict(event="companionOpened")]
        self.stages["background"].update(events=[dict(event="stopped", activity="ProcessLifecycleActivity", startedCount=0), dict(event="backgroundSettled")], stopped=True)
        self.stages["resumed"].update(events=[dict(event="foregroundSettled")], resumedAfterStop=True, foregroundSettled=True, resumedLoaded=True, resumedTitleReceived=True, status="passed")
        self.stages["resumed"]["callbacks"].extend([
            dict(event="finished", value=scenario._document_url("Lifecycle resumed"), onCreatorLooper=True),
            dict(event="title", value="Lifecycle resumed", onCreatorLooper=True)])
        self.fg = "11-02 12:00:00.000  123  123 I GeckoRuntime: Embedding lifecycle: foreground\n"
        self.bg = "11-02 12:00:01.000  123  123 I GeckoRuntime: Embedding lifecycle: background\n"
        self.logs = dict(initial=self.fg, companion=self.fg, background=self.fg + self.bg,
                         resumed=self.fg + self.bg + self.fg)

    def validate(self):
        return scenario._validate(self.stages, self.logs, scenario.CANDIDATE_PROVIDER, "fresh", "main")

    def test_valid(self):
        self.assertEqual("passed", self.validate()["status"])

    def test_missing_pause(self):
        self.logs["background"] = self.fg
        self.assertEqual("failed", self.validate()["status"])

    def test_duplicate_internal_pause(self):
        self.logs["companion"] += self.bg
        self.assertEqual("failed", self.validate()["status"])

    def test_changed_pid(self):
        self.stages["resumed"]["pid"] = 456
        self.assertEqual("failed", self.validate()["status"])

    def test_wrong_provider(self):
        self.stages["initial"]["provider"] = "wrong"
        self.assertEqual("failed", self.validate()["status"])

    def test_callback_looper(self):
        self.stages["resumed"]["callbacks"][0]["onCreatorLooper"] = False
        self.assertEqual("failed", self.validate()["status"])

    def test_initial_about_blank_is_not_document_load(self):
        self.stages["initial"]["callbacks"][0]["value"] = "about:blank"
        self.assertEqual("failed", self.validate()["status"])

    def test_initial_empty_title_is_not_document_title(self):
        self.stages["initial"]["callbacks"][1]["value"] = ""
        self.assertEqual("failed", self.validate()["status"])

    def test_missing_resumed_document_load(self):
        self.stages["resumed"]["resumedLoaded"] = False
        self.assertEqual("failed", self.validate()["status"])

    def test_resumed_wrong_title(self):
        self.stages["resumed"]["callbacks"][-1]["value"] = ""
        self.assertEqual("failed", self.validate()["status"])

    def test_other_pid_does_not_count(self):
        self.logs["background"] = self.fg + self.bg.replace("  123  123", "  456  123")
        self.assertEqual("failed", self.validate()["status"])

    def test_stock_requires_no_engine_logs(self):
        for stage in self.stages.values():
            stage["provider"] = stage["expectedProvider"] = "stock"
        self.assertEqual("passed", scenario._validate(self.stages, {}, "stock", "fresh", "main")["status"])


if __name__ == "__main__":
    unittest.main()
