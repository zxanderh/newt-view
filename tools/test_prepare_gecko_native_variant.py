import importlib.util
import json
import pathlib
import tempfile
import unittest
import zipfile
from unittest import mock

PATH = pathlib.Path(__file__).with_name("prepare-gecko-network-patch.py")
SPEC = importlib.util.spec_from_file_location("gecko_native_prepare", PATH)
prepare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(prepare)


class NativeVariantProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.patches = self.root / "patches"
        self.patches.mkdir()
        self.patch = self.patches / "0001-test.patch"
        self.patch.write_text("native patch")
        self.aar = self.root / "native.aar"
        with zipfile.ZipFile(self.aar, "w") as archive:
            for name in ("classes.jar", "assets/omni.ja", "R.txt", "AndroidManifest.xml", "jni/x86_64/libxul.so"):
                archive.writestr(name, b"example")
        self.metadata = {"sourceRevision": prepare.SOURCE_REVISION, "sourceBuildId": "20261022150525",
                         "aar": "native.aar", "aarSha256": prepare.sha256(self.aar),
                         "patches": {self.patch.name: prepare.sha256(self.patch)}}
        self.manifest = self.root / "manifest.json"
        self.root_patch = mock.patch.object(prepare, "ROOT", self.root)
        self.patch_dir = mock.patch.object(prepare, "NATIVE_PATCH_DIR", self.patches)
        self.root_patch.start(); self.patch_dir.start()
        self.addCleanup(self.root_patch.stop); self.addCleanup(self.patch_dir.stop)

    def validate(self):
        self.manifest.write_text(json.dumps(self.metadata))
        return prepare.native_input(self.manifest)

    def test_valid_snapshot_returns_exact_base(self):
        aar, metadata = self.validate()
        self.assertEqual(aar, self.aar)
        self.assertEqual(metadata, self.metadata)

    def test_capabilities_require_their_native_patches(self):
        directory = self.root / "patches/geckoview-native"
        directory.mkdir()
        for name, method in (
            (prepare.COOKIE_GLOBAL_POLICY_PATCH, "hasNativeGlobalCookiePolicy"),
            (prepare.COOKIE_THIRD_PARTY_POLICY_PATCH, "hasNativeThirdPartyCookiePolicy"),
            (prepare.SINGLE_WINDOW_PATCH, "hasNativeSingleWindowReuse"),
        ):
            with self.subTest(name=name):
                signature = method + "() { return "
                self.assertIn(signature + "false", prepare.capabilities_source(self.validate()[1]))
                path = directory / name
                path.write_text("cookie policy")
                self.metadata["patches"][name] = prepare.sha256(path)
                self.assertIn(signature + "true", prepare.capabilities_source(self.validate()[1]))
                path.unlink()
                with self.assertRaises(SystemExit):
                    self.validate()
                del self.metadata["patches"][name]

    def test_policy_opt_ins_require_the_exact_tracked_patches(self):
        directory = self.root / "patches/geckoview-native"
        directory.mkdir()
        for name, enable_call in (
            (prepare.CLEARTEXT_POLICY_PATCH, "GeckoAppShell.enableWebViewNetworkPolicy()"),
            (prepare.TLS_POLICY_PATCH, "EnterpriseRoots.enableWebViewTlsPolicy()"),
        ):
            with self.subTest(name=name):
                path = directory / name
                path.write_text("host network policy patch")
                self.assertNotIn(enable_call, prepare.capabilities_source(self.validate()[1]))
                self.metadata["patches"][name] = prepare.sha256(path)
                self.assertIn(enable_call, prepare.capabilities_source(self.validate()[1]))
                path.write_text("different patch")
                with self.assertRaises(SystemExit):
                    self.validate()
                del self.metadata["patches"][name]

    def test_rejects_wrong_revision_build_and_hashes(self):
        for field, value in (("sourceRevision", "wrong"), ("sourceBuildId", "wrong"), ("aarSha256", "0" * 64)):
            with self.subTest(field=field):
                old = self.metadata[field]; self.metadata[field] = value
                with self.assertRaises(SystemExit): self.validate()
                self.metadata[field] = old
        self.patch.write_text("changed")
        with self.assertRaises(SystemExit): self.validate()

    def test_rejects_missing_or_extra_patch_and_incomplete_archive(self):
        self.metadata["patches"] = {}
        with self.assertRaises(SystemExit): self.validate()
        self.metadata["patches"] = {self.patch.name: prepare.sha256(self.patch)}
        (self.patches / "new.patch").write_text("not in build")
        with self.assertRaises(SystemExit): self.validate()
        (self.patches / "new.patch").unlink()
        with zipfile.ZipFile(self.aar, "w") as archive: archive.writestr("classes.jar", b"example")
        self.metadata["aarSha256"] = prepare.sha256(self.aar)
        with self.assertRaises(SystemExit): self.validate()


class GeneratedCapabilityRuntimeTests(unittest.TestCase):
    def test_precompiled_consumer_reads_current_artifact_capabilities(self):
        import os
        import shutil
        import subprocess
        if not shutil.which("javac") or not shutil.which("java"):
            self.skipTest("Java toolchain unavailable")
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            variants = (
                ("wrapper", None, "false,false,false,false,false"),
                ("native", {"patches": {prepare.DOM_STORAGE_PATCH: "0" * 64,
                                        prepare.IMAGE_DEFERRAL_PATCH: "0" * 64,
                                        prepare.REDIRECT_HEADERS_PATCH: "0" * 64,
                                        prepare.EMPTY_POST_PATCH: "0" * 64,
                                        "0001-webview-cookie-flush.patch": "0" * 64,
                                        "0003-webview-cookie-set-result.patch": "0" * 64}}, "true,true,true,true,true"),
                ("spoof", {"patches": {"x" + prepare.DOM_STORAGE_PATCH: "0" * 64,
                                       "x" + prepare.REDIRECT_HEADERS_PATCH: "0" * 64,
                                       "x" + prepare.EMPTY_POST_PATCH: "0" * 64}}, "false,false,false,false,false"),
            )
            for name, metadata, _expected in variants:
                folder = root / name
                source = folder / "org/mozilla/geckoview/WebViewEmbeddingCapabilities.java"
                source.parent.mkdir(parents=True)
                source.write_text(prepare.capabilities_source(metadata))
                subprocess.run(["javac", "-d", str(folder), str(source)], check=True, capture_output=True)
            consumer = root / "Consumer.java"
            consumer.write_text("public class Consumer { public static void main(String[] args) { "
                "System.out.print(org.mozilla.geckoview.WebViewEmbeddingCapabilities.hasNativeDomStorage() + \",\" + "
                "org.mozilla.geckoview.WebViewEmbeddingCapabilities.hasNativeImageDeferral() + \",\" + "
                "org.mozilla.geckoview.WebViewEmbeddingCapabilities.hasNativeCookieManager() + \",\" + "
                "org.mozilla.geckoview.WebViewEmbeddingCapabilities.hasNativeRedirectHeaders() + \",\" + "
                "org.mozilla.geckoview.WebViewEmbeddingCapabilities.hasNativeEmptyPost()); } }")
            output = root / "consumer"
            subprocess.run(["javac", "-cp", str(root / "wrapper"), "-d", str(output), str(consumer)],
                           check=True, capture_output=True)
            # Compile the consumer once against the wrapper, then swap the AAR
            # class on its runtime path. Constant inlining would break this.
            for name, _metadata, expected in variants:
                with self.subTest(variant=name):
                    run = subprocess.run(["java", "-cp", os.pathsep.join((str(output), str(root / name))), "Consumer"],
                                         check=True, capture_output=True, text=True)
                    self.assertEqual(run.stdout, expected)


if __name__ == "__main__": unittest.main()
