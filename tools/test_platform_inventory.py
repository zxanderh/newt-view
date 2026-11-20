import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import platform_inventory


class PlatformInventoryTests(unittest.TestCase):
    def test_extracts_declared_method_signatures_for_requested_classes(self):
        dump = """Class #1 -
  Class descriptor  : 'Landroid/webkit/WebViewFactoryProvider;'
  Static fields     -
    #0 : (in Landroid/webkit/WebViewFactoryProvider;)
      name          : 'SOME_FIELD'
      type          : 'I'
      access        : 0x0019 (PUBLIC STATIC FINAL)
  Direct methods    -
    #0 : (in Landroid/webkit/WebViewFactoryProvider;)
      name          : 'createWebView'
      type          : '(Landroid/webkit/WebView;)Landroid/webkit/WebViewProvider;'
      access        : 0x0401 (PUBLIC ABSTRACT)
  Virtual methods  -
    #1 : (in Landroid/webkit/WebViewFactoryProvider;)
      name          : 'getStatics'
      type          : '()Landroid/webkit/WebViewFactoryProvider$Statics;'
      access        : 0x0401 (PUBLIC ABSTRACT)
  source_file_idx   : 10 (WebViewFactoryProvider.java)

Class #2 -
  Class descriptor  : 'Landroid/webkit/WebViewFactoryProvider$Statics;'
  Direct methods    -
  Virtual methods  -
    #0 : (in Landroid/webkit/WebViewFactoryProvider$Statics;)
      name          : 'setWebContentsDebuggingEnabled'
      type          : '(Z)V'
      access        : 0x0401 (PUBLIC ABSTRACT)
  source_file_idx   : 11 (WebViewFactoryProvider.java)
"""
        result = platform_inventory.extract_class_signatures(dump, (
            "android.webkit.WebViewFactoryProvider",
            "android.webkit.WebViewFactoryProvider$Statics",
            "android.webkit.NotPresent",
        ))
        self.assertEqual([method["name"] for method in result["android.webkit.WebViewFactoryProvider"]["methods"]],
                         ["createWebView", "getStatics"])
        self.assertTrue(result["android.webkit.WebViewFactoryProvider$Statics"]["present"])
        self.assertEqual(result["android.webkit.WebViewFactoryProvider$Statics"]["methods"][0]["descriptor"], "(Z)V")
        self.assertFalse(result["android.webkit.NotPresent"]["present"])

    def test_capture_refuses_non_waydroid_before_pull(self):
        with TemporaryDirectory() as temporary, mock.patch.object(
                platform_inventory, "run", return_value="pixel\n") as run:
            with self.assertRaisesRegex(RuntimeError, "Refusing non-Waydroid"):
                platform_inventory.capture("device", Path(temporary), "/unused/dexdump")
        self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
