import copy
import unittest
from engine_settings_images_contract import validate_settings_images

class SettingsImagesContractTests(unittest.TestCase):
    def sample(self):
        result = {"status": "recorded", "instrumentationCodePassed": True, "imagesBlocked": True,
                  "observations": {"enabledA": {"complete": True, "width": 1},
                    "disabledB": {"complete": False, "width": 0},
                    "pendingBAfterReenable": {"complete": True, "width": 1},
                    "enabledC": {"complete": True, "width": 1}},
                  "events": [{"name": name, "value": value} for name, value in
                    [("updateAcknowledged", False), ("navigate", "b"), ("sample", "disabledB"),
                     ("updateAcknowledged", True), ("sample", "pendingBAfterReenable")]]}
        requests = [{"path": "/settings-image-" + suffix} for suffix in ("a", "b", "c")]
        return result, requests
    def test_valid(self):
        result, requests = self.sample()
        self.assertEqual(validate_settings_images(result, requests), [])
    def test_rejects_incomplete_evidence(self):
        for kind in ("status", "exit", "a", "disabled", "pending", "c", "missing", "duplicate", "order", "nan"):
            with self.subTest(kind=kind):
                result, requests = self.sample()
                if kind == "status": result["status"] = "failed"
                if kind == "exit": result["instrumentationCodePassed"] = False
                if kind == "a": result["observations"]["enabledA"]["complete"] = False
                if kind == "disabled": result["observations"]["disabledB"]["complete"] = True
                if kind == "pending": result["observations"]["pendingBAfterReenable"]["width"] = 0
                if kind == "c": result["observations"]["enabledC"]["width"] = 0
                if kind == "missing": requests.pop()
                if kind == "duplicate": requests.append(copy.deepcopy(requests[1]))
                if kind == "order": result["events"][2], result["events"][3] = result["events"][3], result["events"][2]
                if kind == "nan": result["observations"]["enabledC"]["width"] = float('nan')
                self.assertTrue(validate_settings_images(result, requests))
if __name__ == "__main__": unittest.main()
