import json
import hashlib
import pathlib
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

import verify_provider_apk as verifier


DEXDUMP = """Class #1 -
  Class descriptor  : 'Lcom/android/webview/chromium/WebViewChromiumFactoryProviderForT;'
  Direct methods    -
    #0 : (in Lcom/android/webview/chromium/WebViewChromiumFactoryProviderForT;)
      name          : 'create'
      type          : '(Landroid/webkit/WebViewDelegate;)Landroid/webkit/WebViewFactoryProvider;'
      access        : 0x0009 (PUBLIC STATIC)
  Virtual methods  -
  source_file_idx   : 1 (Factory.java)
"""


class VerifyProviderApkTests(unittest.TestCase):
    def test_parses_manifest_package_and_library_metadata(self):
        badging = "package: name='com.android.webview' versionCode='1' versionName='0.1'\n"
        manifest = """E: manifest
  E: application
    E: meta-data
      A: android:name(0x01010003)="com.android.webview.WebViewLibrary" (Raw: "com.android.webview.WebViewLibrary")
      A: android:value(0x01010024)="libmozglue.so" (Raw: "libmozglue.so")
"""
        self.assertEqual(verifier.parse_badging_package(badging), "com.android.webview")
        self.assertEqual(verifier.parse_webview_library_metadata(manifest), "libmozglue.so")

    def test_dexdump_parser_extracts_factory_method_descriptor_and_flags(self):
        descriptor = "Lcom/android/webview/chromium/WebViewChromiumFactoryProviderForT;"
        parsed = verifier.parse_dexdump_class_blocks(DEXDUMP)
        self.assertEqual(parsed[descriptor][0], {
            "name": "create",
            "descriptor": verifier.FACTORY_DESCRIPTOR,
            "access": "0x0009 (PUBLIC STATIC)",
        })

    def test_streaming_dexdump_extraction_finds_factory_and_rejects_framework_stub_classes(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = pathlib.Path(temporary)
            fake_dexdump = directory / "dexdump-fixture"
            text = DEXDUMP + """\nClass #2 -
  Class descriptor  : 'Landroid/webkit/WebView;'
  Direct methods    -
  source_file_idx   : 2 (WebView.java)
"""
            fake_dexdump.write_text(f"#!{sys.executable}\nimport sys\nsys.stdout.write({text!r})\n")
            fake_dexdump.chmod(0o755)
            apk = directory / "probe.apk"
            apk.touch()
            classes, webkit = verifier.extract_dex_classes(
                apk, str(fake_dexdump), verifier.DEFAULT_FACTORY)
            self.assertIn("Lcom/android/webview/chromium/WebViewChromiumFactoryProviderForT;", classes)
            self.assertEqual(webkit, ["Landroid/webkit/WebView;"])

    def test_verifier_accepts_matching_library_and_rejects_framework_stubs(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = pathlib.Path(temporary)
            apk = directory / "provider.apk"
            with zipfile.ZipFile(apk, "w") as archive:
                archive.writestr("lib/x86_64/libmozglue.so", b"native")
            inventory_path = directory / "inventory.json"
            framework_jar = directory / "framework.jar"
            framework_jar.write_bytes(b"captured framework")
            inventory_path.write_text(json.dumps({
                "device": {"fingerprint": "waydroid/test"},
                "framework": {"sha256": hashlib.sha256(framework_jar.read_bytes()).hexdigest()},
                "extraction": {"classes": {
                    "android.webkit.WebViewDelegate": {"present": True},
                    "android.webkit.WebViewFactoryProvider": {"present": True},
                }},
            }))
            badging = "package: name='com.android.webview' versionCode='1'\n"
            manifest = """E: meta-data
  A: android:name(0x01010003)="com.android.webview.WebViewLibrary"
  A: android:value(0x01010024)="libmozglue.so"
"""
            with mock.patch.object(verifier, "run", side_effect=[badging, manifest]), mock.patch.object(
                    verifier, "extract_dex_classes", return_value=(
                        verifier.parse_dexdump_class_blocks(DEXDUMP), [])), mock.patch.object(
                    verifier, "framework_factory_string_present", return_value=True):
                result = verifier.verify(apk, aapt="aapt", dexdump="dexdump", framework_inventory=inventory_path,
                                         framework_jar=framework_jar)
            self.assertEqual(result["status"], "passed")
            self.assertTrue(result["checks"]["webview_library_metadata_matches_native"]["passed"])

            with mock.patch.object(verifier, "run", side_effect=[badging, manifest]), mock.patch.object(
                    verifier, "extract_dex_classes", return_value=(
                        verifier.parse_dexdump_class_blocks(DEXDUMP), ["Landroid/webkit/WebView;"])), mock.patch.object(
                    verifier, "framework_factory_string_present", return_value=True):
                result = verifier.verify(apk, aapt="aapt", dexdump="dexdump", framework_inventory=inventory_path,
                                         framework_jar=framework_jar)
            self.assertEqual(result["status"], "failed")
            self.assertFalse(result["checks"]["no_android_webkit_dex_stubs"]["passed"])


if __name__ == "__main__":
    unittest.main()
