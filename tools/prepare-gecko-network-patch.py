#!/usr/bin/env python3
"""Build a checksum-pinned GeckoView AAR with Java and embedding-script overrides."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
VERSION = "159.0.20261022150525"
SOURCE_REVISION = "5add844c26613d7e4d84c799d6e23cf987b1240d"
NATIVE_PATCH_DIR = ROOT / ".tools/gecko-native/patches"
AAR_SHA256 = "11f0dd1b030370e29e47030d1269943361f751c5220aff24dca3232e36646c90"
SOURCES_SHA256 = "6e41ab3bdadd75f0ba0daaca1b62fd39239c85be254056754e7fb9a02dba52c1"
POM_SHA256 = "760b60b556283f897c7258b04bf314f9c02cc5de26845d569c6d7a42d99d8c76"
ANNOTATIONS_SHA256 = "a83b827cc17fd6b41c7bf5e7a2a2b40a0895b00b3e30fdfdb820b49dc7b667f3"
COLLECTION_SHA256 = "839fcec147704611a222159fa84e3e062f68eee80caa549ddd1222d5210a13df"
CORE_SHA256 = "08108ea780205bd54603088a62a6dd5378f63bd25542674be24cd4cdb8191a09"
JETBRAINS_SHA256 = "7b0f19724082cbfcbc66e5abea2b9bc92cf08a1ea11e191933ed43801eb3cd05"
LIFECYCLE_COMMON_SHA256 = "e6a66e67b9f63a0fb6344f165c1d872376e5fe6d235bffb138af45122cf452a9"
LIFECYCLE_PROCESS_SHA256 = "9743f0c7baf27d34497b7e9a1cd497d8260251b03124507963abfaad66c3f552"
PATCH_DIR = ROOT / "patches/geckoview" / VERSION
NEW_OMNI_ENTRIES = frozenset({
    "actors/GeckoViewWebViewIconChild.sys.mjs",
    "actors/GeckoViewWebViewIconParent.sys.mjs",
    "modules/GeckoViewInterceptionProbe.sys.mjs",
    "modules/GeckoViewInterceptionRoutingProbe.sys.mjs",
    "modules/GeckoViewJavaBridge.sys.mjs",
    "modules/GeckoViewWebResourceInterception.sys.mjs",
    "modules/GeckoViewCookieProbe.sys.mjs",
    "modules/GeckoViewCookieFlushFaultProbe.sys.mjs",
    "modules/GeckoViewCookieManager.sys.mjs",
    "modules/GeckoViewWebViewHistory.sys.mjs",
    "actors/GeckoViewBridgeGcChild.sys.mjs",
    "actors/GeckoViewBridgeGcParent.sys.mjs",
    "modules/GeckoViewWebSettings.sys.mjs",
    "actors/GeckoViewWebSettingsChild.sys.mjs",
    "actors/GeckoViewJavaBridgeParent.sys.mjs",
    "actors/GeckoViewJavaBridgeChild.sys.mjs",
})
CAPABILITIES_CLASS = "org/mozilla/geckoview/WebViewEmbeddingCapabilities"
DOM_STORAGE_PATCH = "0005-webview-domstorage-getter.patch"
IMAGE_DEFERRAL_PATCH = "0006-webview-image-defer.patch"
REDIRECT_HEADERS_PATCH = "0009-webview-redirect-headers.patch"
EMPTY_POST_PATCH = "0010-webview-empty-post.patch"
CLEARTEXT_POLICY_PATCH = "0012-webview-cleartext-policy.patch"
TLS_POLICY_PATCH = "0013-webview-tls-policy.patch"
COOKIE_GLOBAL_POLICY_PATCH = "0014-webview-global-cookie-policy.patch"
COOKIE_THIRD_PARTY_POLICY_PATCH = "0015-webview-third-party-cookie-policy.patch"
PRIVATE_PROFILE_LOCK_PATCH = "0016-webview-private-profile-lock.patch"
LOAD_ERROR_CHANNEL_PATCH = "0017-webview-load-error-channel.patch"
VERIFIED_HOSTNAME_ERROR_PATCH = "0018-webview-verified-hostname-error.patch"
SINGLE_WINDOW_PATCH = "0019-webview-single-window.patch"
STYLE_IMAGE_DEFERRAL_PATCH = "0020-webview-deferred-style-images.patch"
INLINE_DOCUMENT_PATCH = "0021-webview-inline-documents.patch"
INLINE_FRAGMENT_HISTORY_PATCH = "0022-webview-inline-fragment-history.patch"
INLINE_FRAGMENT_TRAVERSAL_PATCH = "0023-webview-inline-fragment-traversal.patch"
INLINE_MIME_PATCH = "0024-webview-inline-mime.patch"
INLINE_COLD_HISTORY_PATCH = "0025-webview-inline-cold-history.patch"
CONTENT_URI_PATCH = "0026-webview-content-uri.patch"
CONTENT_ACCESS_PATCH = "0027-webview-content-access.patch"
CONTENT_GRANTS_PATCH = "0028-webview-content-grants.patch"
ANDROID_RESOURCES_PATCH = "0029-webview-android-resources.patch"
INLINE_HISTORY_API_PATCH = "0030-webview-inline-history-api.patch"
FILE_ACCESS_PATCH = "0031-webview-file-access.patch"
INLINE_HISTORY_COLD_URI_PATCH = "0032-webview-inline-history-cold-uri.patch"
ANDROID_ACTIVE_RESOURCES_PATCH = "0033-webview-android-active-resources.patch"
INLINE_CONTENT_IMAGE_PATCH = "0034-webview-inline-content-image.patch"
INLINE_HISTORY_CALLBACK_PATCH = "0035-webview-inline-history-callback-uri.patch"
ANDROID_RESOURCE_FRAMES_PATCH = "0036-webview-android-resource-frames.patch"
ORDINARY_FILE_ACTIVE_PATCH = "0037-webview-ordinary-file-active.patch"

def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

def capabilities_source(native_metadata: dict | None) -> str:
    """Return the generated runtime capability bridge for the validated native input."""
    patches = native_metadata.get("patches", {}) if isinstance(native_metadata, dict) else {}
    if not isinstance(patches, dict):
        patches = {}
    dom_storage = "true" if DOM_STORAGE_PATCH in patches else "false"
    image_deferral = "true" if IMAGE_DEFERRAL_PATCH in patches else "false"
    redirect_headers = "true" if REDIRECT_HEADERS_PATCH in patches else "false"
    empty_post = "true" if EMPTY_POST_PATCH in patches else "false"
    enable_network_policy = ("org.mozilla.gecko.GeckoAppShell.enableWebViewNetworkPolicy();"
                             if CLEARTEXT_POLICY_PATCH in patches else "")
    enable_tls_policy = ("org.mozilla.gecko.EnterpriseRoots.enableWebViewTlsPolicy();"
                         if TLS_POLICY_PATCH in patches else "")
    cookie_manager = "true" if {"0001-webview-cookie-flush.patch", "0003-webview-cookie-set-result.patch"}.issubset(patches) else "false"
    global_cookie_policy = "true" if COOKIE_GLOBAL_POLICY_PATCH in patches else "false"
    third_party_cookie_policy = "true" if COOKIE_THIRD_PARTY_POLICY_PATCH in patches else "false"
    single_window = "true" if SINGLE_WINDOW_PATCH in patches else "false"
    inline_documents = "true" if INLINE_DOCUMENT_PATCH in patches else "false"
    content_access = "true" if CONTENT_ACCESS_PATCH in patches else "false"
    file_access = "true" if FILE_ACCESS_PATCH in patches else "false"
    # Callers use methods, so javac cannot inline a public constant from another AAR.
    return f'''package org.mozilla.geckoview;

/** Runtime capabilities selected from the validated native patch manifest. */
public final class WebViewEmbeddingCapabilities {{
    private static final boolean nativeDomStorage = {dom_storage};
    private static final boolean nativeImageDeferral = {image_deferral};
    private static final boolean nativeCookieManager = {cookie_manager};
    private static final boolean nativeRedirectHeaders = {redirect_headers};
    private static final boolean nativeEmptyPost = {empty_post};

    private WebViewEmbeddingCapabilities() {{}}

    public static boolean hasNativeDomStorage() {{ return nativeDomStorage; }}
    public static boolean hasNativeImageDeferral() {{ return nativeImageDeferral; }}
    public static boolean hasNativeCookieManager() {{ return nativeCookieManager; }}
    public static boolean hasNativeGlobalCookiePolicy() {{ return {global_cookie_policy}; }}
    public static boolean hasNativeThirdPartyCookiePolicy() {{ return {third_party_cookie_policy}; }}
    public static boolean hasNativeSingleWindowReuse() {{ return {single_window}; }}
    public static boolean hasNativeInlineDocuments() {{ return {inline_documents}; }}
    public static boolean hasNativeContentAccessPolicy() {{ return {content_access}; }}
    public static boolean hasNativeFileAccessPolicy() {{ return {file_access}; }}
    public static boolean hasNativeRedirectHeaders() {{ return nativeRedirectHeaders; }}
    public static boolean hasNativeEmptyPost() {{ return nativeEmptyPost; }}
    public static void enableNativeNetworkPolicy() {{ {enable_network_policy} }}
    public static void enableNativeTlsPolicy() {{ {enable_tls_policy} }}
}}
'''

def native_input(manifest_path: Path) -> tuple[Path, dict]:
    """Validate the complete native build provenance before using its AAR."""
    try:
        metadata = json.loads(manifest_path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise SystemExit(f"Cannot read native build manifest {manifest_path}: {error}") from error
    if not isinstance(metadata, dict) or metadata.get("sourceRevision") != SOURCE_REVISION or metadata.get("sourceBuildId") != VERSION.split(".", 2)[-1]:
        raise SystemExit("Native build source revision/build ID does not match pinned GeckoView")
    raw_aar, expected, patches = metadata.get("aar"), metadata.get("aarSha256"), metadata.get("patches")
    if not isinstance(raw_aar, str) or not raw_aar or not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise SystemExit("Native build manifest lacks AAR path or valid SHA-256")
    if not isinstance(patches, dict) or not patches:
        raise SystemExit("Native build manifest lacks native patch hashes")
    available = {path.name: path for path in NATIVE_PATCH_DIR.glob("*.patch") if path.is_file()}
    for name in (CLEARTEXT_POLICY_PATCH, TLS_POLICY_PATCH, COOKIE_GLOBAL_POLICY_PATCH,
                 COOKIE_THIRD_PARTY_POLICY_PATCH, PRIVATE_PROFILE_LOCK_PATCH, LOAD_ERROR_CHANNEL_PATCH,
                 VERIFIED_HOSTNAME_ERROR_PATCH, SINGLE_WINDOW_PATCH, STYLE_IMAGE_DEFERRAL_PATCH,
                 INLINE_DOCUMENT_PATCH, INLINE_FRAGMENT_HISTORY_PATCH, INLINE_FRAGMENT_TRAVERSAL_PATCH,
                 INLINE_MIME_PATCH, INLINE_COLD_HISTORY_PATCH, CONTENT_URI_PATCH, CONTENT_ACCESS_PATCH,
                 CONTENT_GRANTS_PATCH, ANDROID_RESOURCES_PATCH, INLINE_HISTORY_API_PATCH,
                 FILE_ACCESS_PATCH, INLINE_HISTORY_COLD_URI_PATCH, ANDROID_ACTIVE_RESOURCES_PATCH,
                 INLINE_CONTENT_IMAGE_PATCH, INLINE_HISTORY_CALLBACK_PATCH,
                 ANDROID_RESOURCE_FRAMES_PATCH, ORDINARY_FILE_ACTIVE_PATCH):
        if name in patches:
            available[name] = ROOT / "patches/geckoview-native" / name
    if set(patches) != set(available):
        raise SystemExit("Native build patch inventory differs from current patch files")
    for name, digest in patches.items():
        if (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or not available[name].is_file() or sha256(available[name]) != digest):
            raise SystemExit(f"Native build patch hash mismatch: {name}")
    aar = Path(raw_aar)
    if not aar.is_absolute(): aar = ROOT / aar
    if not aar.is_file() or sha256(aar) != expected:
        raise SystemExit("Native build AAR missing or SHA-256 mismatch")
    try:
        with zipfile.ZipFile(aar) as archive:
            names = archive.namelist()
            required = {"classes.jar", "assets/omni.ja", "R.txt", "AndroidManifest.xml", "jni/x86_64/libxul.so"}
            if len(names) != len(set(names)) or not required.issubset(names):
                raise SystemExit("Native build AAR is incomplete or has duplicate entries")
    except (OSError, zipfile.BadZipFile) as error:
        raise SystemExit(f"Invalid native build AAR: {error}") from error
    return aar, metadata

def sdk_dir() -> Path:
    configured = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if configured:
        return Path(configured)
    local = ROOT / "local.properties"
    match = re.search(r"^sdk\.dir=(.*)$", local.read_text(), re.M)
    if not match:
        raise SystemExit("Set ANDROID_HOME or sdk.dir in local.properties")
    return Path(match.group(1).replace(r"\:", ":"))

def download_pinned(url: str, destination: Path, expected: str) -> None:
    """Download a hash-pinned file with a timeout, publishing it only when complete and valid."""
    temporary: Path | None = None
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=destination.name + ".", suffix=".part",
                dir=destination.parent, delete=False
            ) as stream:
                temporary = Path(stream.name)
                shutil.copyfileobj(response, stream)
                stream.flush()
                os.fsync(stream.fileno())
        actual = sha256(temporary)
        if actual != expected:
            raise SystemExit(f"SHA-256 mismatch for downloaded {destination.name}: {actual}")
        os.replace(temporary, destination)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()

def pinned_input(pattern: str, url: str, filename: str, expected: str) -> Path:
    matches = sorted(Path.home().glob(pattern))
    if len(matches) > 1:
        raise SystemExit(f"Expected one cached artifact matching ~/{pattern}, got {len(matches)}")
    if matches:
        artifact = matches[0]
    else:
        input_dir = ROOT / ".tools/gecko-patch-inputs"
        input_dir.mkdir(parents=True, exist_ok=True)
        artifact = input_dir / filename
        if not artifact.exists():
            print(f"Downloading pinned input {filename}")
            download_pinned(url, artifact, expected)
    actual = sha256(artifact)
    if actual != expected:
        raise SystemExit(f"SHA-256 mismatch for {artifact}: {actual}")
    return artifact

def javac_path() -> str:
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        executable = Path(java_home) / "bin" / ("javac.exe" if os.name == "nt" else "javac")
        if not executable.is_file():
            raise SystemExit(f"JAVA_HOME does not contain javac: {executable}")
        return str(executable)
    executable = shutil.which("javac")
    if not executable:
        raise SystemExit("Could not find javac; set JAVA_HOME to the build JDK")
    return executable

def add_compiled_class(archive: zipfile.ZipFile, class_file: Path, archive_name: str) -> None:
    """Write generated class files with stable ZIP metadata instead of the current timestamp."""
    info = zipfile.ZipInfo(archive_name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    archive.writestr(info, class_file.read_bytes())

def main() -> None:
    base = f"https://maven.mozilla.org/maven2/org/mozilla/geckoview/geckoview/{VERSION}/"
    native_manifest_env = os.environ.get("GECKOVIEW_NATIVE_MANIFEST")
    native_metadata = None
    native_manifest_path = None
    artifact_id = "geckoview-network-patched"
    if native_manifest_env:
        native_manifest_path = Path(native_manifest_env).expanduser().resolve()
        aar, native_metadata = native_input(native_manifest_path)
        artifact_id = "geckoview-native-patched"
    else:
        aar = pinned_input(
            f".gradle/caches/modules-2/files-2.1/org.mozilla.geckoview/geckoview/{VERSION}/*/geckoview-{VERSION}.aar",
            base + f"geckoview-{VERSION}.aar", f"geckoview-{VERSION}.aar", AAR_SHA256)
    local_sources = ROOT / ".tools/geckoview-sources.jar"
    sources = local_sources if local_sources.exists() and sha256(local_sources) == SOURCES_SHA256 else pinned_input(
        f".gradle/caches/modules-2/files-2.1/org.mozilla.geckoview/geckoview/{VERSION}/*/geckoview-{VERSION}-sources.jar",
        base + f"geckoview-{VERSION}-sources.jar", f"geckoview-{VERSION}-sources.jar", SOURCES_SHA256)
    upstream_pom = pinned_input(
        f".gradle/caches/modules-2/files-2.1/org.mozilla.geckoview/geckoview/{VERSION}/*/geckoview-{VERSION}.pom",
        base + f"geckoview-{VERSION}.pom", f"geckoview-{VERSION}.pom", POM_SHA256)
    patch_sources = sorted(PATCH_DIR.rglob("*.java"))
    omni_sources = sorted(path for path in (PATCH_DIR / "omni").rglob("*")
                          if path.is_file() and path.suffix in (".js", ".mjs"))
    expected_omni = {
        "modules/GeckoViewStartup.sys.mjs",
        "modules/GeckoViewNavigation.sys.mjs",
        "modules/GeckoViewUtils.sys.mjs",
        "modules/GeckoViewStorageController.sys.mjs",
        "modules/GeckoViewContent.sys.mjs",
        "modules/GeckoViewPrompt.sys.mjs",
        "actors/GeckoViewContentChild.sys.mjs",
        "actors/ScrollDelegateChild.sys.mjs",
        "actors/ScrollDelegateParent.sys.mjs",
        "actors/LoadURIDelegateChild.sys.mjs",
        "actors/LoadURIDelegateParent.sys.mjs",
        "chrome/geckoview/content/geckoview.js",
        *NEW_OMNI_ENTRIES,
    }
    if {path.relative_to(PATCH_DIR / "omni").as_posix() for path in omni_sources} != expected_omni:
        raise SystemExit("Unexpected GeckoView embedding module overrides")
    if not patch_sources:
        raise SystemExit(f"No patched Java sources found under {PATCH_DIR}")

    sdk = sdk_dir()
    android = sdk / "platforms/android-37.2/android.jar"
    if not android.exists():
        raise SystemExit(f"Missing compile SDK android.jar: {android}")
    annotations = pinned_input(
        ".gradle/caches/modules-2/files-2.1/androidx.annotation/annotation-jvm/1.11.0/*/annotation-jvm-1.11.0.jar",
        "https://dl.google.com/dl/android/maven2/androidx/annotation/annotation-jvm/1.11.0/annotation-jvm-1.11.0.jar",
        "annotation-jvm-1.11.0.jar", ANNOTATIONS_SHA256)
    collection = pinned_input(
        ".gradle/caches/modules-2/files-2.1/androidx.collection/collection-jvm/1.6.0/*/collection-jvm-1.6.0.jar",
        "https://dl.google.com/dl/android/maven2/androidx/collection/collection-jvm/1.6.0/collection-jvm-1.6.0.jar",
        "collection-jvm-1.6.0.jar", COLLECTION_SHA256)
    core = pinned_input(
        ".gradle/caches/modules-2/files-2.1/androidx.core/core/1.19.1/*/core-1.19.1.aar",
        "https://dl.google.com/dl/android/maven2/androidx/core/core/1.19.1/core-1.19.1.aar",
        "core-1.19.1.aar", CORE_SHA256)
    jetbrains = pinned_input(
        ".gradle/caches/modules-2/files-2.1/org.jetbrains/annotations/23.0.0/*/annotations-23.0.0.jar",
        "https://repo.maven.apache.org/maven2/org/jetbrains/annotations/23.0.0/annotations-23.0.0.jar",
        "annotations-23.0.0.jar", JETBRAINS_SHA256)
    lifecycle_common = pinned_input(
        ".gradle/caches/modules-2/files-2.1/androidx.lifecycle/lifecycle-common-jvm/2.11.0/*/lifecycle-common-jvm-2.11.0.jar",
        "https://dl.google.com/dl/android/maven2/androidx/lifecycle/lifecycle-common-jvm/2.11.0/lifecycle-common-jvm-2.11.0.jar",
        "lifecycle-common-jvm-2.11.0.jar", LIFECYCLE_COMMON_SHA256)
    lifecycle_process = pinned_input(
        ".gradle/caches/modules-2/files-2.1/androidx.lifecycle/lifecycle-process/2.11.0/*/lifecycle-process-2.11.0.aar",
        "https://dl.google.com/dl/android/maven2/androidx/lifecycle/lifecycle-process/2.11.0/lifecycle-process-2.11.0.aar",
        "lifecycle-process-2.11.0.aar", LIFECYCLE_PROCESS_SHA256)
    annotation_experimental = pinned_input(
        ".gradle/caches/modules-2/files-2.1/androidx.annotation/annotation-experimental/1.6.0/*/annotation-experimental-1.6.0.aar",
        "https://dl.google.com/dl/android/maven2/androidx/annotation/annotation-experimental/1.6.0/annotation-experimental-1.6.0.aar",
        "annotation-experimental-1.6.0.aar", "86ca66e1b758b439918140f87f6513d4d806d3d5637dfdac04495f3b1f5ed102")
    kotlin_stdlib = pinned_input(
        ".gradle/caches/modules-2/files-2.1/org.jetbrains.kotlin/kotlin-stdlib/2.2.10/*/kotlin-stdlib-2.2.10.jar",
        "https://repo.maven.apache.org/maven2/org/jetbrains/kotlin/kotlin-stdlib/2.2.10/kotlin-stdlib-2.2.10.jar",
        "kotlin-stdlib-2.2.10.jar", "9c67cc79efd6b9215b49d2a4308f5f3433537376c7c88e89bdd6729bd096e61a")
    output_repo = ROOT / ".tools/gecko-patched-maven"
    artifact_dir = output_repo / "org/mozilla/geckoview" / artifact_id / VERSION
    artifact_dir.mkdir(parents=True, exist_ok=True)
    output_aar = artifact_dir / f"{artifact_id}-{VERSION}.aar"

    with tempfile.TemporaryDirectory(prefix="gecko-netpatch-") as tmp_name:
        tmp = Path(tmp_name)
        with zipfile.ZipFile(aar) as source_aar:
            source_aar.extract("classes.jar", tmp)
            if not re.search(r"^int drawable ic_generic_file\s", source_aar.read("R.txt").decode(), re.M):
                raise SystemExit("Pinned AAR does not declare drawable ic_generic_file")
        classes_jar = tmp / "classes.jar"
        with zipfile.ZipFile(core) as core_aar:
            core_classes = tmp / "core-classes.jar"
            core_classes.write_bytes(core_aar.read("classes.jar"))
        with zipfile.ZipFile(lifecycle_process) as lifecycle_aar:
            lifecycle_process_classes = tmp / "lifecycle-process-classes.jar"
            lifecycle_process_classes.write_bytes(lifecycle_aar.read("classes.jar"))
        with zipfile.ZipFile(annotation_experimental) as annotation_aar:
            annotation_experimental_classes = tmp / "annotation-experimental-classes.jar"
            annotation_experimental_classes.write_bytes(annotation_aar.read("classes.jar"))
        # Compile against a non-final resource field, just like the upstream AAR.
        # Android's resource linker supplies the real R class; never package this stub.
        stub = tmp / "stub/org/mozilla/geckoview/R.java"
        stub.parent.mkdir(parents=True)
        stub.write_text("package org.mozilla.geckoview; public final class R { public static final class drawable { public static int ic_generic_file; } }")
        stub_classes = tmp / "stub-classes"
        stub_classes.mkdir()
        subprocess.run([javac_path(), "-d", str(stub_classes), str(stub)], check=True)
        generated_source = tmp / "generated-src/org/mozilla/geckoview/WebViewEmbeddingCapabilities.java"
        generated_source.parent.mkdir(parents=True)
        generated_source.write_text(capabilities_source(native_metadata))
        generated_source_sha256 = sha256(generated_source)
        classes = tmp / "compiled"
        classes.mkdir()
        command = [
            javac_path(), "-source", "17", "-target", "17", "-proc:none",
            "-classpath", os.pathsep.join(map(str, (classes_jar, android, annotations, collection,
                                                     core_classes, jetbrains, stub_classes, lifecycle_common,
                                                     lifecycle_process_classes, annotation_experimental_classes, kotlin_stdlib))),
            "-d", str(classes), *map(str, patch_sources), str(generated_source),
        ]
        subprocess.run(command, check=True)

        replacement_classes = sorted(classes.rglob("*.class"))
        if not replacement_classes:
            raise SystemExit("javac produced no patched class files")
        replacement_names = {entry.relative_to(classes).as_posix() for entry in replacement_classes}
        overridden_prefixes = set()
        for source in patch_sources:
            contents = source.read_text()
            package_match = re.search(r"^package\s+([\w.]+)\s*;", contents, re.M)
            class_match = re.search(r"^[ \t]*(?:/\*.*?\*/[ \t]*)?(?:public[ \t]+)?(?:(?:final|abstract)[ \t]+)*class[ \t]+(\w+)", contents, re.M)
            if not package_match or not class_match:
                raise SystemExit(f"Could not identify package/top-level class in {source}")
            prefix = package_match.group(1).replace(".", "/") + "/" + class_match.group(1)
            overridden_prefixes.add(prefix)
            if prefix + ".class" not in replacement_names:
                raise SystemExit(f"javac did not emit replacement class {prefix}.class")
        if CAPABILITIES_CLASS + ".class" not in replacement_names:
            raise SystemExit(f"javac did not emit generated class {CAPABILITIES_CLASS}.class")
        overridden_prefixes.add(CAPABILITIES_CLASS)
        rewritten_classes = tmp / "patched-classes.jar"
        with zipfile.ZipFile(classes_jar) as original, zipfile.ZipFile(rewritten_classes, "w", zipfile.ZIP_DEFLATED) as patched:
            for entry in original.infolist():
                replaced = any(
                    entry.filename == prefix + ".class" or entry.filename.startswith(prefix + "$")
                    for prefix in overridden_prefixes)
                if not replaced:
                    patched.writestr(entry, original.read(entry.filename))
            for entry in replacement_classes:
                add_compiled_class(patched, entry, entry.relative_to(classes).as_posix())

        # Rewrite the nested omni archive without appending duplicate entries.
        overrides = {source.relative_to(PATCH_DIR / "omni").as_posix(): source.read_bytes()
                     for source in omni_sources}
        with zipfile.ZipFile(aar) as original:
            source_omni = original.read("assets/omni.ja")
        rewritten_omni = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(source_omni)) as original, zipfile.ZipFile(rewritten_omni, "w") as patched:
            names = original.namelist()
            additions = set(overrides) - set(names)
            if len(names) != len(set(names)) or not additions.issubset(NEW_OMNI_ENTRIES):
                raise SystemExit("Unexpected omni archive entries")
            patched.comment = original.comment
            for entry in original.infolist():
                patched.writestr(entry, overrides.get(entry.filename, original.read(entry.filename)))
            for name in sorted(additions):
                entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                patched.writestr(entry, overrides[name])

        with zipfile.ZipFile(aar) as original, zipfile.ZipFile(output_aar, "w", zipfile.ZIP_DEFLATED) as patched:
            for entry in original.infolist():
                if entry.filename == "classes.jar":
                    content = rewritten_classes.read_bytes()
                elif entry.filename == "assets/omni.ja":
                    content = rewritten_omni.getvalue()
                else:
                    content = original.read(entry.filename)
                patched.writestr(entry, content)

    pom_path = artifact_dir / f"{artifact_id}-{VERSION}.pom"
    pom_text = upstream_pom.read_text()
    pom_text, replacements = re.subn(
        r"(<artifactId>)geckoview(</artifactId>)",
        lambda match: match.group(1) + artifact_id + match.group(2), pom_text, count=1)
    if replacements != 1:
        raise SystemExit("Could not rewrite the upstream POM's root artifactId")
    pom_path.write_text(pom_text)
    (artifact_dir / f"{artifact_id}-{VERSION}.aar.sha256").write_text(sha256(output_aar) + "  " + output_aar.name + "\n")
    manifest = artifact_dir / "patch-inputs.sha256"
    lines = [
        f"{sha256(aar)}  {'native-base' if native_metadata else 'upstream'}/{aar.name}",
        f"{SOURCES_SHA256}  upstream/geckoview-{VERSION}-sources.jar",
        f"{POM_SHA256}  upstream/geckoview-{VERSION}.pom",
        f"{ANNOTATIONS_SHA256}  compiler/annotation-jvm-1.11.0.jar",
        f"{COLLECTION_SHA256}  compiler/collection-jvm-1.6.0.jar",
        f"{CORE_SHA256}  compiler/core-1.19.1.aar",
        f"{JETBRAINS_SHA256}  compiler/annotations-23.0.0.jar",
        f"{sha256(lifecycle_common)}  compiler/lifecycle-common-jvm-2.11.0.jar",
        f"{sha256(lifecycle_process)}  compiler/lifecycle-process-2.11.0.aar",
        f"{sha256(annotation_experimental)}  compiler/annotation-experimental-1.6.0.aar",
        f"{sha256(kotlin_stdlib)}  compiler/kotlin-stdlib-2.2.10.jar",
        f"{sha256(output_aar)}  output/{output_aar.name}",
    ]
    lines.extend(f"{sha256(source)}  patch/{source.relative_to(PATCH_DIR).as_posix()}" for source in patch_sources + omni_sources)
    lines.append(f"{generated_source_sha256}  generated/{CAPABILITIES_CLASS}.java")
    manifest.write_text("\n".join(lines) + "\n")
    if native_metadata is not None:
        provenance = {"manifestPath": str(native_manifest_path), "manifestSha256": sha256(native_manifest_path),
                      "nativeBuild": native_metadata, "outputAarSha256": sha256(output_aar),
                      "patchedSourceJarSha256": SOURCES_SHA256,
                      "generatedCapabilitiesSourceSha256": generated_source_sha256}
        (artifact_dir / "native-build-metadata.json").write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n")
    print(f"Prepared patched AAR: {output_aar}")
    print(f"AAR SHA-256: {sha256(output_aar)}")
    print(f"Input and patched-source hashes: {manifest}")
    print("Upstream POM dependency metadata was preserved; the artifact id is distinct to keep stock and patched builds separate.")

if __name__ == "__main__":
    main()
