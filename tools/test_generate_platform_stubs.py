import unittest
from pathlib import Path

import generate_platform_stubs as stubs


class StorageOverlayTests(unittest.TestCase):
    def test_storage_render_preserves_captured_constructor_and_methods(self):
        top = {"simple_name": "WebStorage", "class_access": "0x0001 (PUBLIC)", "methods": [
            {"name": "<init>", "descriptor": "()V", "access": "0x10001 (PUBLIC CONSTRUCTOR)"},
            {"name": "getInstance", "descriptor": "()Landroid/webkit/WebStorage;", "access": "0x0009 (PUBLIC STATIC)"},
            {"name": "deleteAllData", "descriptor": "()V", "access": "0x0001 (PUBLIC)"},
            {"name": "getOrigins", "descriptor": "(Landroid/webkit/ValueCallback;)V", "access": "0x0001 (PUBLIC)"},
        ]}
        origin = {"methods": [
            {"name": "<init>", "descriptor": "(Ljava/lang/String;JJ)V", "access": "0x10004 (PROTECTED CONSTRUCTOR)"},
            {"name": "getUsage", "descriptor": "()J", "access": "0x0001 (PUBLIC)"},
        ]}
        source = stubs.render_class(top, [("Origin", origin, False)])
        self.assertIn("public WebStorage() {}", source)
        self.assertIn("public static android.webkit.WebStorage getInstance()", source)
        self.assertIn("public void deleteAllData()", source)
        self.assertIn("public void getOrigins(android.webkit.ValueCallback arg0)", source)
        self.assertIn("protected Origin(java.lang.String arg0, long arg1, long arg2) {}", source)
        self.assertIn("public long getUsage()", source)

    def test_constructor_visibility_is_not_invented(self):
        source = stubs.render_class({"simple_name": "WebStorage", "methods": [
            {"name": "<init>", "descriptor": "()V", "access": "0x10000 (CONSTRUCTOR)"},
        ]}, [])
        self.assertIn("    WebStorage() {}", source)
        self.assertNotIn("public WebStorage()", source)


class InventoryNormalizationTests(unittest.TestCase):
    def setUp(self):
        self.classes = {name: {"present": True, "methods": []} for name in stubs.CORE_ABIS}

    def test_normalizes_legacy_api33_shape_without_changing_its_identity(self):
        inventory = {
            "device": {"api_level": "33", "fingerprint": "captured-api33"},
            "framework": {"sha256": "a" * 64, "hashes_match": True},
            "extraction": {"tool": "/tools/dexdump", "classes": self.classes},
        }
        normalized = stubs.normalize_inventory(inventory)
        self.assertEqual(normalized["kind"], "api33")
        self.assertEqual(normalized["api_level"], "33")
        self.assertEqual(normalized["framework_sha256"], "a" * 64)
        self.assertEqual(normalized["dexdump"], "/tools/dexdump")
        self.assertEqual(stubs.DEFAULT_OUTPUT.name, "webview-provider-api33.jar")

    def test_normalizes_phone_shape_and_keeps_capture_scope_without_fingerprint_gate(self):
        inventory = {
            "status": "captured",
            "device": {"ro.build.version.sdk": "37", "ro.build.fingerprint": "phone-build"},
            "frameworkSha256": stubs.PHONE_FRAMEWORK_SHA256,
            "hashesMatch": True,
            "scope": "nightly API 37 source capture; not runtime evidence",
            "classes": self.classes,
        }
        normalized = stubs.normalize_inventory(inventory)
        self.assertEqual(normalized["kind"], "phone-api37")
        self.assertEqual(normalized["fingerprint"], "phone-build")
        self.assertEqual(normalized["capture_scope"], inventory["scope"])
        self.assertEqual(stubs.PHONE_API37_OUTPUT.name, "webview-provider-api37.jar")

    def test_rejects_phone_hash_api_and_required_class_mismatches(self):
        base = {
            "device": {"ro.build.version.sdk": "37", "ro.build.fingerprint": "any-fingerprint"},
            "frameworkSha256": stubs.PHONE_FRAMEWORK_SHA256,
            "hashesMatch": True,
            "classes": self.classes,
        }
        wrong_hash = dict(base, frameworkSha256="0" * 64)
        with self.assertRaisesRegex(ValueError, "pinned API37"):
            stubs.normalize_inventory(wrong_hash)
        wrong_api = dict(base, device={"ro.build.version.sdk": "36"})
        with self.assertRaisesRegex(ValueError, "must describe API 37"):
            stubs.normalize_inventory(wrong_api)
        absent = dict(base, classes={})
        with self.assertRaisesRegex(ValueError, "missing required provider ABI classes"):
            stubs.normalize_inventory(absent)
        mismatched = dict(base, hashesMatch=False)
        with self.assertRaisesRegex(ValueError, "hashes do not match"):
            stubs.normalize_inventory(mismatched)

    def test_android_jar_api_accepts_minor_api37_sdk_directory_only_for_phone_capture(self):
        jar = Path("/sdk/platforms/android-37.2/android.jar")
        stubs.validate_android_jar_api(jar, "37", "phone-api37")
        with self.assertRaises(SystemExit):
            stubs.validate_android_jar_api(jar, "37", "api33")
        with self.assertRaises(SystemExit):
            stubs.validate_android_jar_api(Path("/sdk/platforms/android-37-preview/android.jar"), "37", "phone-api37")

    def test_phone_generation_requires_explicit_paths_and_cannot_overwrite_api33_output(self):
        inventory = Path("artifacts/phone-inventory-20261109-194433/inventory.json")
        framework = inventory.parent / "framework.jar"
        with self.assertRaisesRegex(SystemExit, "requires explicit"):
            stubs.validate_phone_api37_invocation("phone-api37", inventory, framework, None)
        with self.assertRaisesRegex(SystemExit, "must be written"):
            stubs.validate_phone_api37_invocation("phone-api37", inventory, framework, stubs.DEFAULT_OUTPUT)
        stubs.validate_phone_api37_invocation("phone-api37", inventory, framework, stubs.PHONE_API37_OUTPUT)
        stubs.validate_phone_api37_invocation("api33", None, None, None)


if __name__ == "__main__":
    unittest.main()
