#!/usr/bin/env python3
"""Guarded, reversible trial controller for a candidate Android WebView provider APK."""
import argparse
import base64
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import pathlib
import re
import secrets
import shlex
import signal
import ssl
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import verify_provider_apk
import waydroid
import cookie_policy_tls_fixture
import provider_content_grant_scenario as content_grants
from provider_process_lifecycle import ProcessLifecycleObserver
from provider_suffix_scenario import run_suffix_scenario
from provider_profile_lock_scenario import run_profile_lock_scenario
from provider_prestart_scenario import run_prestart_scenario
from provider_thread_scenario import run_thread_scenario
from provider_lifecycle_scenario import run_lifecycle_scenario
from provider_storage_scenario import run_storage_scenario
from provider_origin_storage_scenario import run_origin_storage_scenario
from provider_interception_lifecycle_scenario import run_interception_lifecycle_scenario
from provider_history_scenario import (
    run_history_favicon_scenario,
    run_history_list_scenario,
    run_history_scenario,
    run_saved_state_presentation_scenario,
    run_saved_state_scenario,
)
from provider_javascript_url_scenario import run_javascript_url_scenario
from provider_scroll_metrics_scenario import run_scroll_metrics_scenario
from provider_settings_scenario import run_settings_scenario
from provider_cookie_core_scenario import run_cookie_core_scenario
from provider_cookie_policy_scenario import run_cookie_global_policy_scenario, run_cookie_policy_scenario
from provider_https_trust_scenario import run_cleartext_policy_scenario, run_https_trust_scenario
from provider_https_pin_scenario import run_https_pin_scenario
from provider_https_hostname_scenario import run_https_hostname_scenario
from provider_http_auth_scenario import run_http_auth_scenario
from provider_popup_scenario import run_popup_scenario
from provider_popup_reuse_scenario import run_popup_reuse_scenario
from provider_load_data_scenario import run_load_data_scenario
from provider_local_content_baseline import (
    run_android_resource_frames_scenario,
    run_android_resource_scenario,
    run_file_access_active_scenario,
    run_file_access_scenario,
    run_local_content_scenario,
)
from provider_load_headers_scenario import (
    run_header_image_redirect_scenario,
    run_header_service_worker_redirect_scenario,
    run_header_worker_redirect_scenario,
    run_load_headers_scenario,
    run_header_redirect_cancellation_scenario,
    run_redirect_header_status_scenario,
)
from provider_post_scenario import run_post_scenario
from provider_download_scenario import run_download_scenario
from provider_dom_storage_scenario import run_dom_storage_scenario
from provider_image_lifecycle_scenario import run_image_lifecycle_scenario, run_css_images_scenario

ACTIVITY_SCENARIOS = ("profiles", "profile-locks", "prestart", "threads", "lifecycle", "storage", "storage-origins")
LOCAL_CONTENT_SCENARIOS = {
    "local-content": None,
    "local-content-replay": "inlineReplay",
    "local-content-fragments": "inlineFragments",
    "local-content-activated-fragments": "activatedInlineFragments",
    "local-content-fresh-null": "freshInlineNull",
    "local-content-origin-policy": "inlineOriginPolicy",
    "local-content-history-api": "inlineHistoryApi",
    "local-content-history-api-cold": "inlineHistoryApiCold",
    "local-content-app-fragment-traversal": "appInlineFragmentTraversal",
    "local-content-mime": "inlineMime",
    "local-content-cache": "inlineCache",
    "local-content-cache-https": "inlineCacheHttps",
    "local-content-cache-null": "inlineCacheNull",
    "local-content-uri": "contentUri",
    "local-content-inline-image": "inlineContentImage",
    "local-content-access": "contentAccess",
}
LOCAL_CONTENT_TLS_SCENARIOS = {
    "local-content", "local-content-replay", "local-content-fragments",
    "local-content-activated-fragments", "local-content-origin-policy", "local-content-cache-https",
}
INSTRUMENTATION_SCENARIOS = (
    "http-lifecycle", "http-auth", "javascript", "javascript-url", "javascript-lifecycle", "java-interface",
    "interception", "interception-lifecycle", "history", "history-list", "history-favicon",
    "saved-state", "saved-state-presentation", "settings", "cookie-core",
    "cookie-policy", "cookie-global-policy", "https-trust", "https-pin-mismatch", "https-hostname-mismatch", "cleartext-policy", "load-data", "load-headers", "redirect-matrix", "post-url", "download", "dom-storage", "image-lifecycle",
    "css-images", "scroll-metrics", "popup", "popup-touch", "popup-reuse", "local-content-grants",
    "android-resources", "android-resources-active", "android-resources-frames", "file-access", "file-access-active",
    "redirect-header-status",
    "redirect-header-image", "redirect-header-worker", "redirect-header-service-worker",
    "redirect-header-cancel", "post-url-https",
    *LOCAL_CONTENT_SCENARIOS,
)

DEFAULT_BACKUP_DIR = pathlib.Path("/home/zane/waydroid-backups/20261031-095143")
DEFAULT_INVENTORY = verify_provider_apk.DEFAULT_INVENTORY
DEFAULT_FRAMEWORK_JAR = verify_provider_apk.DEFAULT_FRAMEWORK_JAR
TARGET_PACKAGE = "com.android.webview"
TARGET_VERSION = "159.0-provider-prototype"
LOADER_PACKAGE = "dev.geckowebview.providerloaderhost"
FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
LOADER_COMPONENT = LOADER_PACKAGE + "/dev.geckowebview.providerloader.ProviderLoaderInstrumentation"
NAVIGATION_COMPONENT = FRAMEWORK_PACKAGE + "/dev.geckowebview.frameworkhost.ProviderNavigationInstrumentation"
HTTP_COMPONENT = FRAMEWORK_PACKAGE + "/dev.geckowebview.frameworkhost.ProviderHttpInstrumentation"
INTERCEPTION_COMPONENT = FRAMEWORK_PACKAGE + "/dev.geckowebview.frameworkhost.ProviderInterceptionInstrumentation"
JAVASCRIPT_COMPONENT = FRAMEWORK_PACKAGE + "/dev.geckowebview.frameworkhost.ProviderJavascriptInstrumentation"
JAVASCRIPT_LIFECYCLE_COMPONENT = FRAMEWORK_PACKAGE + "/dev.geckowebview.frameworkhost.ProviderJavascriptLifecycleInstrumentation"
JAVA_INTERFACE_COMPONENT = FRAMEWORK_PACKAGE + "/dev.geckowebview.frameworkhost.ProviderJavaInterfaceInstrumentation"
WATCHDOG_SECONDS = 120


class TrialInterrupted(Exception):
    pass


def run(argv, *, timeout=60, check=True):
    result = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(argv)}\n{result.stderr.strip()}")
    return result


def parse_package_version(dump):
    match = re.search(r"\bversionName=([^\s]+)", dump)
    return match[1] if match else None


def parse_signer_digests(text):
    return sorted({digest.lower() for digest in
                   re.findall(r"Signer #\d+ certificate SHA-256 digest:\s*([0-9a-fA-F:]+)", text)})


def parse_pm_paths(output):
    return [line.split(":", 1)[1].strip() for line in output.splitlines()
            if line.startswith("package:") and ":" in line]


def parse_instrumentation(output):
    result_match = re.search(r"^INSTRUMENTATION_RESULT: result=(.*)$", output, re.M)
    result = {}
    if result_match:
        try:
            result = json.loads(result_match[1])
        except json.JSONDecodeError:
            result = {"status": "failed", "detail": "Instrumentation returned invalid result JSON"}
    status_match = re.search(r"^INSTRUMENTATION_RESULT: status=([^\r\n]+)", output, re.M)
    if not result.get("status") and status_match:
        result["status"] = status_match[1].strip()
    error_match = re.search(r"^INSTRUMENTATION_RESULT: error=(.*?)(?=^INSTRUMENTATION_|\Z)", output, re.M | re.S)
    if error_match:
        result["error"] = error_match[1].strip()
    for key in ("shortMsg", "cleanupError"):
        match = re.search(r"^INSTRUMENTATION_RESULT: " + key + r"=(.*?)(?=^INSTRUMENTATION_|\Z)",
                          output, re.M | re.S)
        if match:
            result[key] = match[1].strip()
    progress = {}
    for block in re.split(r"^INSTRUMENTATION_STATUS_CODE:.*$", output, flags=re.M):
        fields = {}
        for key in ("phase", "partialChecks", "partialEvents"):
            match = re.search(r"^INSTRUMENTATION_STATUS: " + key + r"=([^\r\n]*)", block, re.M)
            if match:
                if key == "phase":
                    fields[key] = match[1]
                else:
                    try:
                        fields[key] = json.loads(match[1])
                    except json.JSONDecodeError:
                        fields[key + "Error"] = "Invalid progress JSON"
        if fields:
            progress = fields
    if progress:
        result["lastProgress"] = progress
    checks_match = re.search(r"^INSTRUMENTATION_RESULT: checks=(.*)$", output, re.M)
    if "checks" not in result and checks_match:
        try:
            result["checks"] = json.loads(checks_match[1])
        except json.JSONDecodeError:
            result["checks"] = []
            result["detail"] = "Instrumentation returned invalid checks JSON"
    for key in ("cases", "restrictions"):
        match = re.search(r"^INSTRUMENTATION_RESULT: " + key + r"=(.*)$", output, re.M)
        if match:
            try:
                result[key] = json.loads(match[1])
            except json.JSONDecodeError:
                result["status"] = "failed"
                result["detail"] = f"Instrumentation returned invalid {key} JSON"
    events_match = re.search(r"^INSTRUMENTATION_RESULT: events=(.*)$", output, re.M)
    if events_match:
        try:
            result["events"] = json.loads(events_match[1])
        except json.JSONDecodeError:
            result["status"] = "failed"
            result["detail"] = "Instrumentation returned invalid events JSON"
    success_code = bool(re.search(r"^INSTRUMENTATION_CODE: -1\r?$", output, re.M))
    check_values = result.get("checks", [])
    checks_passed = checks_result_passed(check_values) if "checks" in result else True
    result["instrumentationCodePassed"] = success_code
    result["checksPassed"] = checks_passed
    result["passed"] = result.get("status") == "passed" and success_code and checks_passed
    return result


def checks_result_passed(checks):
    if isinstance(checks, list):
        return bool(checks) and all(checks_result_passed(check) for check in checks)
    if isinstance(checks, dict):
        if "status" in checks:
            return checks["status"] == "passed"
        return bool(checks) and all(checks_result_passed(value) for value in checks.values())
    return checks == "passed"


def verify_backup(manifest_path, archive_path):
    manifest_path = pathlib.Path(manifest_path)
    archive_path = pathlib.Path(archive_path)
    manifest = json.loads(manifest_path.read_text())
    if manifest.get("status") != "verified":
        raise RuntimeError("Backup manifest is not marked verified")
    if not archive_path.is_file():
        raise RuntimeError(f"Backup archive is missing: {archive_path}")
    actual_size = archive_path.stat().st_size
    if actual_size != manifest.get("archive_bytes"):
        raise RuntimeError(f"Backup archive size mismatch: expected {manifest.get('archive_bytes')}, got {actual_size}")
    sums_path = manifest_path.parent / "SHA256SUMS"
    sum_text = sums_path.read_text()
    digest_match = re.search(r"^([0-9a-fA-F]{64})\s+.*waydroid\.tar\.zst\s*$", sum_text, re.M)
    expected_digest = str(manifest.get("sha256", "")).lower()
    if not digest_match or digest_match[1].lower() != expected_digest:
        raise RuntimeError("Backup SHA256SUMS does not match the verified manifest")
    return {"status": "verified", "manifest": str(manifest_path), "archive": str(archive_path),
            "archiveBytes": actual_size, "manifestSha256": expected_digest,
            "manifestStatus": manifest["status"], "archiveRehashed": False}


def validate_device_identity(properties):
    product = properties.get("ro.product.device", "")
    sdk = properties.get("ro.build.version.sdk", "")
    abis = [abi.strip() for abi in properties.get("ro.product.cpu.abilist", "").split(",") if abi.strip()]
    uid_match = re.search(r"\buid=(\d+)\b", properties.get("id", ""))
    reasons = []
    if not product.startswith("waydroid"):
        reasons.append(f"not a Waydroid product: {product!r}")
    if sdk != "33":
        reasons.append(f"requires Android API 33, got {sdk!r}")
    if "x86_64" not in abis:
        reasons.append(f"device does not advertise x86_64 ABI: {abis}")
    if not uid_match or int(uid_match[1]) == 0:
        reasons.append("ADB shell must be a non-root Android shell identity")
    return {"passed": not reasons, "product": product, "sdk": sdk, "abis": abis,
            "shellUid": int(uid_match[1]) if uid_match else None, "reasons": reasons}


def compare_framework_capture(identity, installed_sha256, inventory_path):
    inventory = json.loads(pathlib.Path(inventory_path).read_text())
    expected_fingerprint = inventory.get("device", {}).get("fingerprint")
    expected_sha256 = inventory.get("framework", {}).get("sha256")
    actual_fingerprint = identity.get("ro.build.fingerprint")
    reasons = []
    if actual_fingerprint != expected_fingerprint:
        reasons.append("device fingerprint does not match captured framework inventory")
    if installed_sha256.lower() != str(expected_sha256).lower():
        reasons.append("installed framework.jar SHA-256 does not match captured inventory")
    return {"passed": not reasons, "fingerprint": actual_fingerprint,
            "capturedFingerprint": expected_fingerprint, "frameworkSha256": installed_sha256,
            "capturedFrameworkSha256": expected_sha256, "reasons": reasons}


def check_host_apks(loader_apk, framework_apk, aapt):
    return {"loader": check_test_apk(loader_apk, LOADER_PACKAGE, aapt, "loader"),
            "framework": check_test_apk(framework_apk, FRAMEWORK_PACKAGE, aapt, "framework")}


def check_test_apk(path, expected, aapt, label):
    path = pathlib.Path(path)
    if not path.is_file():
        raise RuntimeError(f"Missing {label} test APK: {path}")
    badging = run([aapt, "dump", "badging", str(path)]).stdout
    actual = verify_provider_apk.parse_badging_package(badging)
    if actual != expected:
        raise RuntimeError(f"Unexpected {label} APK package: expected {expected}, got {actual}")
    return {"path": str(path.resolve()), "package": actual,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def candidate_local_preflight(candidate_apk, aapt, apksigner, verification):
    candidate_apk = pathlib.Path(candidate_apk)
    if not candidate_apk.is_file():
        raise RuntimeError(f"Candidate APK does not exist: {candidate_apk}")
    if verification["status"] != "passed":
        raise RuntimeError("Candidate provider APK failed structural verification")
    badging = run([aapt, "dump", "badging", str(candidate_apk)]).stdout
    version_match = re.search(r"\bversionName='([^']*)'", badging)
    version = version_match[1] if version_match else None
    if version != TARGET_VERSION:
        raise RuntimeError(f"Candidate versionName must be {TARGET_VERSION!r}, got {version!r}")
    native = verify_provider_apk.native_inventory(candidate_apk)
    if not any(item["abi"] == "x86_64" for item in native):
        raise RuntimeError("Candidate APK does not contain x86_64 native libraries")
    signed = run([apksigner, "verify", "--print-certs", str(candidate_apk)])
    signer_output = signed.stdout + signed.stderr
    signatures = parse_signer_digests(signer_output)
    if not signatures:
        raise RuntimeError("Could not determine candidate APK signer certificate SHA-256")
    verification["candidateVersionName"] = version
    verification["candidateSignerSha256"] = signatures
    verification["x86_64NativeLibraries"] = [item for item in native if item["abi"] == "x86_64"]
    return verification


class Device:
    def __init__(self, serial=None):
        if serial is None:
            result = run(["adb", "devices"]).stdout.splitlines()[1:]
            candidates = [line.split()[0] for line in result
                          if len(line.split()) >= 2 and line.split()[1] == "device"]
            if len(candidates) != 1:
                raise RuntimeError("Supply --serial; exactly one authorized ADB device is required by default")
            serial = candidates[0]
        self.serial = serial

    def adb(self, *args, **kwargs):
        if args and args[0] == "shell":
            return run(["adb", "-s", self.serial, "shell", shlex.join(args[1:])], **kwargs)
        return run(["adb", "-s", self.serial, *args], **kwargs)

    def identity(self):
        keys = ["ro.product.device", "ro.build.version.sdk", "ro.product.cpu.abilist",
                "ro.build.fingerprint", "sys.boot_completed"]
        properties = {key: self.adb("shell", "getprop", key).stdout.strip() for key in keys}
        properties["id"] = self.adb("shell", "id").stdout.strip()
        guard = validate_device_identity(properties)
        if properties["sys.boot_completed"] != "1":
            guard["passed"] = False
            guard["reasons"].append("Android has not completed boot")
        if not guard["passed"]:
            raise RuntimeError("Device guard refused target: " + "; ".join(guard["reasons"]))
        return {"serial": self.serial, **properties, "guard": guard}

    def provider(self):
        dump = self.adb("shell", "dumpsys", "webviewupdate").stdout
        current = re.search(r"Current WebView package \(name, version\): \(([^,]+), ([^)]+)\)", dump)
        preferred = re.search(r"Preferred WebView package \(name, version\): \(([^,]+), ([^)]+)\)", dump)
        started = re.search(r"Number of relros started:\s*(\d+)", dump)
        finished = re.search(r"Number of relros finished:\s*(\d+)", dump)
        dirty = re.search(r"WebView package dirty:\s*(true|false)\b", dump)
        if not all((current, preferred, started, finished, dirty)):
            raise RuntimeError("Cannot determine complete WebView provider state")
        return {"package": current[1], "version": current[2], "preferredPackage": preferred[1],
                "preferredVersion": preferred[2], "relrosStarted": int(started[1]),
                "relrosFinished": int(finished[1]), "dirty": dirty[1] == "true", "dump": dump}

    def framework_sha256(self):
        output = self.adb("shell", "toybox", "sha256sum", "/system/framework/framework.jar").stdout
        match = re.search(r"\b([0-9a-fA-F]{64})\b", output)
        if not match:
            raise RuntimeError("Could not read installed framework.jar SHA-256")
        return match[1].lower()

    def installed_version(self, package):
        return parse_package_version(self.adb("shell", "dumpsys", "package", package).stdout)

    def package_paths(self, package):
        return parse_pm_paths(self.adb("shell", "pm", "path", package, check=False).stdout)

    def install(self, apk, out, label):
        packages = {"provider": TARGET_PACKAGE, "loader": LOADER_PACKAGE, "framework": FRAMEWORK_PACKAGE}
        package = packages.get(label)
        if package:
            paths = self.package_paths(package)
            if len(paths) == 1:
                digest = self.adb("shell", "toybox", "sha256sum", paths[0], check=False, timeout=15)
                match = re.match(r"([0-9a-fA-F]{64})\s", digest.stdout)
                local_digest = hashlib.sha256(pathlib.Path(apk).read_bytes()).hexdigest()
                if digest.returncode == 0 and match and match[1].lower() == local_digest:
                    (out / f"install-{label}.txt").write_text("Skipped reinstall: installed APK SHA-256 matches candidate\n")
                    return {"apk": str(pathlib.Path(apk).resolve()), "output": "Identical APK already installed",
                            "skippedIdentical": True, "sha256": local_digest}
        result = self.adb("install", "--no-streaming", "-r", "-t", str(apk), timeout=180, check=False)
        (out / f"install-{label}.txt").write_text(result.stdout + result.stderr)
        if result.returncode != 0 or "Success" not in result.stdout:
            raise RuntimeError(f"Install of {label} APK failed: {(result.stdout + result.stderr).strip()}")
        return {"apk": str(pathlib.Path(apk).resolve()), "output": result.stdout.strip()}

    def force_stop(self, package):
        try:
            self.adb("shell", "am", "force-stop", package, check=False, timeout=10)
        except (RuntimeError, subprocess.TimeoutExpired, OSError):
            pass

    def set_provider(self, package):
        self.adb("shell", "cmd", "webviewupdate", "set-webview-implementation", package, timeout=30)

    def wait_provider(self, package, timeout=20):
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            last = self.provider()
            if provider_settled(last, package):
                return last
            time.sleep(0.25)
        raise RuntimeError(f"Provider selection did not become {package}; last={last}")

    def run_instrumentation(self, target_package, component, extras, out, label, timeout):
        self.force_stop(target_package)
        uid_info = self.adb("shell", "pm", "list", "packages", "-U", target_package).stdout
        match = re.search(r"uid:(\d+)", uid_info)
        if not match:
            raise RuntimeError(f"Cannot identify {target_package} UID for scoped logs")
        log_path = out / f"{label}-logcat.txt"
        log_file = log_path.open("w")
        logger = subprocess.Popen(["adb", "-s", self.serial, "logcat", "-T", "1", "-v", "threadtime",
                                   "--uid=" + match[1]], stdout=log_file, stderr=subprocess.STDOUT)
        logger_stopped = False

        def stop_logger():
            nonlocal logger_stopped
            if logger_stopped:
                return
            logger.terminate()
            try:
                logger.wait(timeout=5)
            except subprocess.TimeoutExpired:
                logger.kill()
                logger.wait()
            logger_stopped = True

        args = ["shell", "am", "instrument", "-w", "-r"]
        for key, value in extras.items():
            args += ["-e", key, str(value)]
        args.append(component)
        timed_out = False
        try:
            try:
                completed = self.adb(*args, timeout=timeout)
                output = completed.stdout + completed.stderr
            except subprocess.TimeoutExpired as error:
                timed_out = True
                values = (error.stdout, error.stderr)
                output = "".join(v.decode(errors="replace") if isinstance(v, bytes) else (v or "") for v in values)
            (out / f"{label}-instrumentation.txt").write_text(output)
            stop_logger()
            report = parse_instrumentation(output)
            if timed_out:
                report.update(status="failed", passed=False, detail=f"Instrumentation timed out after {timeout}s")
            report["timedOut"] = timed_out
            (out / f"{label}-result.json").write_text(json.dumps(report, indent=2) + "\n")
            return report
        finally:
            stop_logger()
            log_file.close()
            self.force_stop(target_package)


# The expected case inventory is fixed so matching two truncated runs cannot pass.
JAVASCRIPT_CASES = set("""number string array object keyOrder unicode null undefined nan infinity negativeZero function bigint cyclic throw syntaxError promise domElement date dateNonZero dateInvalid intBoundary uintBoundary negativeIntBoundary fraction largeExponent largerExponent smallExponent maxNumber minNumber largeInteger negativeZeroNested nonFiniteNested arrayBuffer nestedTypedArray repeatedObject nonEnumerable numericKeys htmlEscapes loneHighSurrogate loneLowSurrogate unicodeKeys toJSONGetter arrayGetter symbol nestedBigint boxedNumber boxedBoolean boxedString toJSON objectUnsupported arrayHoles typedArray getterThrow regexp nestedCyclic pageJSONOverrideSetup pageJSONOverride pageJSONOverrideRestore globalWrite globalRead fixture pageGlobal pageOnly lexicalFixture frameGlobal cspFixture cspPageGlobal cspPageOnly cspLexicalFixture cspFrameGlobal cspEvalBlocked cspWrite cspRead disabledSideEffect nullCallbackSideEffect""".split())
JAVASCRIPT_RESTRICTIONS = {"fixture", "pageGlobal", "pageOnly", "lexicalFixture", "frameGlobal", "evalBlocked", "write", "read", "ordering", "javascriptDisabled"}


def javascript_contract(result, baseline=None):
    """Validate observations and compare unmodified raw callbacks with control."""
    errors = []
    cases, restrictions = result.get("cases"), result.get("restrictions")
    if not isinstance(cases, dict) or set(cases) != JAVASCRIPT_CASES:
        errors.append("case inventory mismatch")
        cases = cases if isinstance(cases, dict) else {}
    if not isinstance(restrictions, dict) or set(restrictions) != JAVASCRIPT_RESTRICTIONS:
        errors.append("restriction inventory mismatch")
        restrictions = restrictions if isinstance(restrictions, dict) else {}
    def check_observation(name, item):
        if not isinstance(item, dict) or not isinstance(item.get("script"), str) or not isinstance(item.get("value"), str) or item.get("callbackCount") != 1 or item.get("callbackReceived") is not True or item.get("javaNull") is not False or item.get("creatorLooper") is not True or item.get("creatorThread") is not True or item.get("callbackThread") != "main":
            errors.append(f"invalid callback: {name}")
    for name, item in cases.items():
        check_observation(name, item)
    for name, item in restrictions.items():
        if name != "ordering":
            check_observation("restrictions." + name, item)
    ordering = restrictions.get("ordering")
    if not isinstance(ordering, list) or len(ordering) != 100:
        errors.append("ordering must contain 100 callbacks")
    else:
        for index, item in enumerate(ordering, 1):
            check_observation(f"ordering.{index}", item)
            if not isinstance(item, dict) or item.get("value") != str(index):
                errors.append(f"ordering value mismatch: {index}")
    for name, expected in {"evalBlocked": "true", "write": "456", "read": "456", "javascriptDisabled": "null"}.items():
        item = restrictions.get(name)
        if not isinstance(item, dict) or item.get("value") != expected:
            errors.append(f"restriction value mismatch: {name}")
    for name, expected in {"disabledSideEffect": '"undefined"', "nullCallbackSideEffect": "732"}.items():
        item = cases.get(name)
        if not isinstance(item, dict) or item.get("value") != expected:
            errors.append(f"case value mismatch: {name}")
    if baseline is not None:
        for key in ("cases", "restrictions"):
            if result.get(key) != baseline.get(key):
                errors.append(f"raw {key} differ from baseline")
    return errors


def run_javascript_scenario(device, extras, out, label, baseline=None):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, JAVASCRIPT_COMPONENT, extras, out, label, timeout=90)
    errors = javascript_contract(result, baseline)
    result["checks"] = {"javascriptContract": {"passed": not errors, "errors": errors}}
    result["checksPassed"] = not errors
    result["passed"] = bool(result.get("passed")) and not errors
    if not result["passed"]:
        result["status"] = "failed"
    write_report(out / f"{label}-result.json", result)
    return result


# Keep this inventory in sync with ProviderJavaInterfaceInstrumentation: two
# equally truncated observations must never be accepted as a match.
JAVA_INTERFACE_METHODS = set("""visibility inherited add addString addMissing echoString echoNull echoNumber boolString null void throws overloadNumber overloadString intFraction intLarge intNan intInfinity intBool longLarge doubleNan doubleInfinity charNumber charString intArray intArrayCoercion typedIntArray nullArray stringArray returnedArray returnedObject selfIdentity boxedNumber boxedString enumeration uiRoundTrip slow""".split())
JAVA_INTERFACE_STATES = {
    "initial": "first", "afterRemoveBeforeReload": "first", "afterRemoveReload": None,
    "afterAddBeforeReload": None, "afterAddReload": "second", "afterReplaceBeforeReload": "second",
    "afterReplaceReload": "replacement", "strictCsp": "replacement",
    "dataFirst": "replacement", "dataSecond": "replacement", "afterDataHttp": "replacement",
}
JAVA_INTERFACE_OBSERVATIONS = set(JAVA_INTERFACE_STATES) | {"methods", "frames", "strictCspFrames", "slowEvidence"}


def normalize_java_interface_observations(observations):
    """Remove fixture-only frame identity and canonicalize loopback ports/order."""
    normalized = json.loads(json.dumps(observations))
    evidence = normalized.get("slowEvidence")
    if isinstance(evidence, dict):
        normalized["slowEvidence"] = {"durationAtLeastFiveSeconds": type(evidence.get("durationMs")) is int and evidence["durationMs"] >= 5000,
                                      "uiHeartbeatObserved": type(evidence.get("uiHeartbeatTicks")) is int and evidence["uiHeartbeatTicks"] > 0}
    for key in ("frames", "strictCspFrames"):
        frames = normalized.get(key)
        if not isinstance(frames, list):
            continue
        for frame in frames:
            if isinstance(frame, dict):
                frame.pop("token", None)
                if isinstance(frame.get("origin"), str):
                    frame["origin"] = re.sub(r"^(http://(?:127\.0\.0\.1|localhost)):[0-9]+$", r"\1:<port>", frame["origin"])
        frames.sort(key=lambda frame: str(frame.get("label", "")) if isinstance(frame, dict) else "")
    return normalized


def java_interface_contract(result, baseline=None):
    errors, differences = [], []
    observations = result.get("observations")
    if not isinstance(observations, dict) or set(observations) != JAVA_INTERFACE_OBSERVATIONS:
        errors.append("observation inventory mismatch")
        observations = observations if isinstance(observations, dict) else {}
    methods = observations.get("methods")
    if not isinstance(methods, dict) or set(methods) != JAVA_INTERFACE_METHODS:
        errors.append("method inventory mismatch")
    if isinstance(methods, dict):
        for name, value in (("uiRoundTrip", "ui-roundtrip-ok"), ("slow", "slow-return-ok")):
            if methods.get(name) != {"type": "string", "value": value}:
                errors.append(f"bridge synchronous return mismatch: {name}")
    evidence = observations.get("slowEvidence")
    if (not isinstance(evidence, dict) or type(evidence.get("durationMs")) is not int or evidence["durationMs"] < 5000
            or type(evidence.get("uiHeartbeatTicks")) is not int or evidence["uiHeartbeatTicks"] <= 0):
        errors.append("slow bridge duration or UI heartbeat missing")
    for name, identity in JAVA_INTERFACE_STATES.items():
        state = observations.get(name)
        first = state.get("first") if isinstance(state, dict) else None
        expected_type = "undefined" if identity is None else "object"
        if (not isinstance(state, dict) or state.get("type") != expected_type or state.get("identity") != identity
                or not isinstance(first, dict) or first.get("type") != expected_type
                or first.get("value") != (None if identity is None else 42)):
            errors.append(f"registration state mismatch: {name}")
    for name, labels in (("frames", {"same", "cross", "dynamic"}), ("strictCspFrames", {"same", "cross"})):
        frames = observations.get(name)
        if (not isinstance(frames, list) or len(frames) != len(labels)
                or any(not isinstance(frame, dict) for frame in frames)
                or {frame.get("label") for frame in frames} != labels):
            errors.append(f"frame inventory mismatch: {name}")
        elif any(frame.get("kind") != "javaInterfaceFrame" or frame.get("type") != "object"
                 or frame.get("value") != 42 or not isinstance(frame.get("token"), str)
                 or not re.fullmatch(r"http://(?:127\.0\.0\.1|localhost):[0-9]+", str(frame.get("origin"))) for frame in frames):
            errors.append(f"invalid frame result: {name}")
    events = result.get("events")
    java_events = [item for item in events if isinstance(item, dict) and str(item.get("kind", "")).startswith("java:")] if isinstance(events, list) else []
    if not java_events or not any(item.get("kind") == "java:first:add" for item in java_events):
        errors.append("missing Java invocation events")
    if any(item.get("mainThread") is not False or not isinstance(item.get("value"), str) or not item.get("value") for item in java_events):
        errors.append("Java invocation did not run off UI thread")
    if not all(any(item.get("kind") == "java:first:" + name for item in java_events) for name in ("uiRoundTrip", "slow")):
        errors.append("missing blocking Java method invocation evidence")
    if not isinstance(events, list) or not any(isinstance(item, dict) and item.get("kind") == "ui:roundTrip" and item.get("mainThread") is True for item in events):
        errors.append("missing UI round-trip evidence")
    if baseline is not None:
        control = baseline.get("observations")
        if isinstance(control, dict):
            actual = normalize_java_interface_observations(observations)
            expected = normalize_java_interface_observations(control)
            for key in sorted(JAVA_INTERFACE_OBSERVATIONS):
                if actual.get(key) != expected.get(key):
                    differences.append({"observation": key, "baseline": expected.get(key), "candidate": actual.get(key)})
        else:
            errors.append("baseline observations missing")
    return errors, differences


def run_java_interface_scenario(device, extras, out, label, baseline=None):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, JAVA_INTERFACE_COMPONENT, extras, out, label, timeout=90)
    errors, differences = java_interface_contract(result, baseline)
    result["javaInterfaceDifferences"] = differences
    result["checks"] = {"javaInterface": {"passed": not errors and not differences, "errors": errors}}
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    write_report(out / f"{label}-result.json", result)
    return result


JAVASCRIPT_LIFECYCLE_EVENTS = {
    "enabledBefore": ("first", '"A"'), "disabled": ("first", "null"),
    "enabledAfter": ("first", '"AC"'), "settingsState": ("first", '"AC"'),
    "isolationWriteFirst": ("first", '"first"'), "isolationReadFirst": ("first", '"first"'),
    "isolationWriteSecond": ("second", '"second"'), "isolationReadSecond": ("second", '"second"'),
    "surrogateSourceCallback": ("first", '"\ufffd"'),
}
JAVASCRIPT_LIFECYCLE_RACE_OBSERVATIONS = ("navigationBothCallbacks", "navigationStateCallback", "destroyCallbackWithinTimeout")
JAVASCRIPT_LIFECYCLE_RACE_EVENTS = ("pendingNavigation", "navigationFinished", "navigationState", "pendingDestroy")


def javascript_lifecycle_contract(result, baseline=None):
    errors, differences = [], []
    observations = result.get("observations")
    events = result.get("events")
    if not isinstance(observations, dict):
        errors.append("missing observations")
        observations = {}
    for name in ("settingsCallbacksComplete", "settingsStateCallback", "isolationCallbacksComplete", "surrogateSourceCallback"):
        if observations.get(name) is not True:
            errors.append(f"observation failed: {name}")
    if "nullSourceException" not in observations or observations["nullSourceException"] is not None:
        errors.append("null source raised an exception or observation missing")
    if observations.get("nullSourceCallbackWithinTimeout") is not False:
        errors.append("null source callback unexpected or observation missing")
    for name in JAVASCRIPT_LIFECYCLE_RACE_OBSERVATIONS:
        if type(observations.get(name)) is not bool:
            errors.append(f"missing race observation: {name}")
    if not isinstance(events, list):
        errors.append("missing event list")
        events = []
    by_name = {}
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            errors.append(f"invalid event at {index}")
            continue
        name = event.get("name")
        by_name.setdefault(name, []).append((index, event))
        if event.get("thread") != "main" or event.get("creatorLooper") is not True:
            errors.append(f"wrong callback thread: {name}")
    if by_name.get("nullSourceCallback"):
        errors.append("unexpected null source callback")
    for name, (view, value) in JAVASCRIPT_LIFECYCLE_EVENTS.items():
        matching = by_name.get(name, [])
        if len(matching) != 1:
            errors.append(f"expected one event: {name}")
        elif (matching[0][1].get("view"), matching[0][1].get("value"), matching[0][1].get("javaNull")) != (view, value, False):
            errors.append(f"event mismatch: {name}")
    ordered = [by_name.get(name, []) for name in ("enabledBefore", "disabled", "enabledAfter")]
    if all(len(items) == 1 for items in ordered) and not (ordered[0][0][0] < ordered[1][0][0] < ordered[2][0][0]):
        errors.append("settings callback ordering mismatch")
    if baseline is not None:
        control_observations = baseline.get("observations", {})
        if not isinstance(control_observations, dict):
            control_observations = {}
        for name in JAVASCRIPT_LIFECYCLE_RACE_OBSERVATIONS:
            if name not in observations or name not in control_observations or observations.get(name) != control_observations.get(name):
                differences.append({"observation": name, "baseline": control_observations.get(name), "candidate": observations.get(name)})
        def race_events(source, name):
            entries = source.get("events", [])
            if not isinstance(entries, list):
                return []
            result_events = []
            for event in entries:
                if not isinstance(event, dict) or event.get("name") != name:
                    continue
                normalized = {key: event.get(key) for key in ("name", "view", "value", "javaNull", "thread", "creatorLooper")}
                if name == "navigationFinished" and isinstance(normalized["value"], str):
                    normalized["value"] = re.sub(r"^(http://127\.0\.0\.1):[0-9]+", r"\1:<port>", normalized["value"])
                result_events.append(normalized)
            return result_events
        for name in JAVASCRIPT_LIFECYCLE_RACE_EVENTS:
            expected, actual = race_events(baseline, name), race_events(result, name)
            if expected != actual:
                differences.append({"event": name, "baseline": expected, "candidate": actual})
    return errors, differences


def run_javascript_lifecycle_scenario(device, extras, out, label, baseline=None):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, JAVASCRIPT_LIFECYCLE_COMPONENT, extras, out, label, timeout=90)
    errors, differences = javascript_lifecycle_contract(result, baseline)
    result["lifecycleDifferences"] = differences
    result["checks"] = {"javascriptLifecycle": {"passed": not errors and not differences, "errors": errors}}
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    write_report(out / f"{label}-result.json", result)
    return result


INTERCEPTION_CHECKS = {"subresourceAndFallthrough", "mainOrigin", "binaryIncremental", "streamClose", "metadataAndThreads"}
INTERCEPTION_SYNTHETIC_PATHS = {"/probe-intercepted.js", "/probe-synthetic-main", "/probe-binary", "/probe-binary-cancel", "/probe-metadata"}


def interception_contract(result, base_url, network, baseline=None):
    errors = []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing or invalid token")
    checks = result.get("checks")
    if not isinstance(checks, dict) or set(checks) != INTERCEPTION_CHECKS or not checks_result_passed(checks):
        errors.append("instrumentation checks missing or failed")
    def obj(name):
        value = result.get(name)
        if not isinstance(value, dict):
            errors.append(f"missing {name} observations")
            return {}
        return value
    first, main, binary, abort, metadata = (obj(name) for name in ("first", "main", "binary", "abort", "metadata"))
    def exact_url(path):
        return base_url.rstrip("/") + path + "?token=" + str(token)
    if (first.get("script"), first.get("fallthrough"), first.get("href"), first.get("origin")) != (73, 91, exact_url("/interception-probe"), base_url.rstrip("/")):
        errors.append("subresource or page origin mismatch")
    if (main.get("marker"), main.get("fallthrough"), main.get("href"), main.get("origin")) != ("synthetic-main", 91, exact_url("/probe-synthetic-main"), base_url.rstrip("/")):
        errors.append("synthetic main document mismatch")
    if binary.get("received") != 262144 or binary.get("bad") != 0 or binary.get("done") is not True or binary.get("error") is not None:
        errors.append("binary response mismatch")
    if abort.get("done") is not True or type(abort.get("received")) is not int or not 0 < abort["received"] < 262144:
        errors.append("abort response mismatch")
    if (metadata.get("status"), metadata.get("header"), metadata.get("body")) != (203, "framework-value", "metadata-body"):
        errors.append("response metadata mismatch")
    if result.get("allOffUi") is not True:
        errors.append("interception callback ran on UI or thread evidence missing")
    for name in ("binaryCloses", "cancelCloses", "scriptCloses", "mainCloses"):
        if result.get(name) != 1:
            errors.append(f"stream close count mismatch: {name}")
    for name in ("binaryReads", "cancelReads"):
        if type(result.get(name)) is not int or result[name] < 1:
            errors.append(f"stream read missing: {name}")
    requests = result.get("requests")
    if not isinstance(requests, list):
        errors.append("missing request callbacks")
        requests = []
    required = {"/probe-intercepted.js": False, "/probe-fallthrough.js": False, "/probe-synthetic-main": True,
                "/probe-binary": False, "/probe-binary-cancel": False, "/probe-metadata": False}
    for path, main_frame in required.items():
        matches = [r for r in requests if isinstance(r, dict) and r.get("url") == exact_url(path)]
        if not matches or not all(r.get("mainFrame") is main_frame and r.get("method") == "GET" and r.get("offUi") is True and isinstance(r.get("headers"), dict) for r in matches):
            errors.append(f"request callback metadata mismatch: {path}")
    if not isinstance(network, dict) or any(type(count) is not int or count < 0 for count in network.values()):
        errors.append("invalid fixture counters")
        network = {}
    for path in INTERCEPTION_SYNTHETIC_PATHS:
        if network.get(path, 0) != 0:
            errors.append(f"synthetic request reached network: {path}")
    if network.get("/interception-probe") != 1 or network.get("/probe-fallthrough.js", 0) < 1:
        errors.append("missing fixture page or null fallthrough network request")
    if baseline is not None and network != baseline.get("fixtureCounts"):
        errors.append("fixture counters differ from baseline")
    return errors


def run_interception_scenario(device, extras, out, label, fixture_server, baseline=None):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, INTERCEPTION_COMPONENT, extras, out, label, timeout=90)
    token = result.get("token")
    with fixture_server.interception_probe_lock:
        entries = list(fixture_server.interception_probe_requests.get(token, []))
    counts = {}
    for entry in entries:
        path = entry.get("path")
        counts[path] = counts.get(path, 0) + 1
    errors = interception_contract(result, extras["baseUrl"], counts, baseline)
    result["instrumentationChecks"] = result.get("checks")
    result["checks"] = {"interceptionContract": {"passed": not errors, "errors": errors}}
    result["fixtureCounts"] = counts
    result["fixtureEvents"] = entries
    result["checksPassed"] = not errors
    result["passed"] = bool(result.get("passed")) and not errors
    if not result["passed"]: result["status"] = "failed"
    write_report(out / f"{label}-result.json", result)
    return result


def redirect_matrix_differences(baseline, candidate):
    """Compare supplied-header behavior per hop while allowing browser defaults to differ."""
    errors = []
    left = {(r["route"], r["case"], r["hop"]): r for r in baseline["fixtureEvents"]}
    right = {(r["route"], r["case"], r["hop"]): r for r in candidate["fixtureEvents"]}
    if left.keys() != right.keys():
        return ["redirect fixture inventories differ"]
    observations = {(r["route"], r["case"]): r for r in baseline["observations"]}
    candidate_observations = {(r["route"], r["case"]): r for r in candidate["observations"]}
    def normalize(value, result):
        return value.replace(result["token"], "<token>") if isinstance(value, str) else value

    def values(row, name, result):
        return [normalize(value, result) for key, value in row["headers"] if key.lower() == name.lower()]

    for key in sorted(left):
        supplied = observations[key[:2]]["suppliedHeaders"]
        candidate_supplied = candidate_observations[key[:2]]["suppliedHeaders"]
        for name, value in supplied.items():
            a, b = values(left[key], name, baseline), values(right[key], name, candidate)
            if name.lower() in ("cookie", "user-agent", "accept"):
                # Each engine supplies its own default for these fields.
                a = any(normalize(value, baseline) in item for item in a)
                b = any(normalize(candidate_supplied[name], candidate) in item for item in b)
            elif name.lower() == "accept-language" and normalize(value, baseline) not in a:
                a = []
                b = [item for item in b if normalize(candidate_supplied[name], candidate) in item]
            if a != b:
                errors.append(f"{key[0]}/{key[1]}/{key[2]} {name}: baseline={a!r}, candidate={b!r}")
    for key, row in observations.items():
        a = normalize(row.get("originalUrl"), baseline)
        b = normalize(candidate_observations[key].get("originalUrl"), candidate)
        if a != b:
            errors.append(f"{key[0]}/{key[1]} originalUrl differs")
    return errors


def run_redirect_matrix(device, extras, out, label, fixture_server, baseline=None):
    # Import lazily: the standalone stock study imports this module for Device.
    import provider_header_redirect_baseline as study
    result = device.run_instrumentation(FRAMEWORK_PACKAGE,
        FRAMEWORK_PACKAGE + "/.ProviderHeaderRedirectInstrumentation", extras, out, label, 125)
    with fixture_server.header_redirect_study_lock:
        events = list(fixture_server.header_redirect_study_requests.get(result.get("token"), []))
    errors = study.validate_observation(result, extras["baseUrl"], events)
    if "httpsBaseUrl" in extras and (
            result.get("studyVersion") != 5
            or any(result.get(key) != extras[key] for key in ("httpsBaseUrl", "httpsAltBaseUrl"))):
        errors.append("HTTPS redirect fixture origins were not exercised")
    result["fixtureEvents"] = events
    if not errors and baseline is not None:
        errors.extend(redirect_matrix_differences(baseline, result))
    result["checks"] = {"redirectMatrix": {"passed": not errors, "errors": errors}}
    interception_errors = study.validate_initial_interception_evidence(result)
    if result.get("studyVersion") == 5:
        result["checks"]["redirectInterception"] = {"passed": not interception_errors, "errors": interception_errors}
    result["passed"] = bool(result.get("passed")) and not errors and not interception_errors
    if not result["passed"]: result["status"] = "failed"
    write_report(out / f"{label}-result.json", result)
    return result


def run_http_scenario(device, component, extras, out, label, timeout, fixture_server):
    with ProcessLifecycleObserver(device, fixture_server, out, label) as observer:
        result = device.run_instrumentation(FRAMEWORK_PACKAGE, component, extras, out, label, timeout)
    result["processLifecycle"] = observer.report
    if observer.report["status"] == "residual":
        result.update(status="failed", passed=False, detail="Observed host or attributed renderer survived host force-stop")
    write_report(out / f"{label}-result.json", result)
    return result


def run_activity_scenario(device, out, label, fixture_server, base_url, expected_provider, *, scenario="profiles",
                          creator_mode="background", mixed_probe=False):
    scenario_out = out / label
    scenario_out.mkdir(exist_ok=True)
    listing = device.adb("shell", "pm", "list", "packages", "-U", FRAMEWORK_PACKAGE).stdout
    match = re.search(r"uid:(\d+)", listing)
    if not match:
        raise RuntimeError("Cannot identify framework-host UID for profile logs")
    with (scenario_out / "logcat.txt").open("w") as logfile:
        logger = subprocess.Popen(["adb", "-s", device.serial, "logcat", "-T", "1", "-v", "threadtime",
                                   "--uid=" + match[1]], stdout=logfile, stderr=subprocess.STDOUT)
        try:
            if scenario == "profile-locks":
                result = run_profile_lock_scenario(device, scenario_out, fixture_server, base_url,
                    expected_provider=expected_provider, timeout=85)
            elif scenario == "prestart":
                result = run_prestart_scenario(device, scenario_out, fixture_server, base_url,
                    expected_provider=expected_provider, timeout=55)
            elif scenario == "storage":
                result = run_storage_scenario(device, scenario_out, fixture_server, base_url,
                    expected_provider=expected_provider, timeout=85)
            elif scenario == "storage-origins":
                result = run_origin_storage_scenario(device, scenario_out, fixture_server, base_url,
                    expected_provider=expected_provider, timeout=85, mode="full")
            elif scenario == "threads":
                result = run_thread_scenario(device, scenario_out,
                    expected_provider=expected_provider, timeout=40, creator_mode=creator_mode, mixed_probe=mixed_probe)
            elif scenario == "lifecycle":
                result = run_lifecycle_scenario(device, scenario_out, fixture_server, base_url,
                    expected_provider=expected_provider, timeout=70, creator_mode=creator_mode)
            else:
                result = run_suffix_scenario(device, scenario_out, fixture_server, base_url,
                    expected_provider=expected_provider, timeout=85, require_concurrent=True)
        finally:
            device.force_stop(FRAMEWORK_PACKAGE)
            logger.terminate()
            try:
                logger.wait(timeout=5)
            except subprocess.TimeoutExpired:
                logger.kill()
                logger.wait()
    result["passed"] = result["status"] == "passed"
    result.setdefault("checks", {"status": result["status"]})
    filename = {"profile-locks": "profile-lock-scenario-result.json", "prestart": "prestart-scenario-result.json",
                "threads": "thread-scenario-result.json", "lifecycle": "lifecycle-scenario-result.json",
                "storage": "storage-scenario-result.json", "storage-origins": "storage-origin-scenario-result.json"}.get(scenario, "suffix-scenario-result.json")
    write_report(scenario_out / filename, result)
    return result


def installed_candidate_preflight(device, out, candidate_signers, apksigner):
    paths = device.package_paths(TARGET_PACKAGE)
    if not paths:
        return {"installed": False, "allowed": True}
    version = device.installed_version(TARGET_PACKAGE)
    if version != TARGET_VERSION:
        raise RuntimeError(f"Refusing existing {TARGET_PACKAGE} version {version!r}; expected {TARGET_VERSION!r}")
    base = next((path for path in paths if path.endswith("/base.apk")), paths[0])
    pulled = out / "installed-target-base.apk"
    device.adb("pull", base, str(pulled), timeout=180)
    signed_result = run([apksigner, "verify", "--print-certs", str(pulled)])
    signed = signed_result.stdout + signed_result.stderr
    installed_signers = parse_signer_digests(signed)
    if not installed_signers or installed_signers != candidate_signers:
        raise RuntimeError("Refusing existing com.android.webview: installed signer does not match candidate")
    return {"installed": True, "allowed": True, "versionName": version, "paths": paths,
            "baseApk": str(pulled), "signerSha256": installed_signers,
            "matchesCandidateSigner": True}


@contextlib.contextmanager
def watchdog_lock(state_dir):
    lock_path = pathlib.Path(state_dir) / "watchdog.lock"
    lock_path.touch(exist_ok=True)
    with lock_path.open("r+") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


class Watchdog:
    def __init__(self, serial, restore_package, state_dir, out, deadline=WATCHDOG_SECONDS, grant_token=None):
        self.serial = serial
        self.restore_package = restore_package
        self.state_dir = pathlib.Path(state_dir)
        self.out = pathlib.Path(out)
        self.deadline = deadline
        self.grant_token = grant_token
        self.process = None

    @property
    def cancel_file(self):
        return self.state_dir / "cancel-watchdog"

    def start(self, startup_timeout=5):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.cancel_file.unlink(missing_ok=True)
        ready_file = self.state_dir / "watchdog.ready"
        ready_file.unlink(missing_ok=True)
        logfile = (self.out / "watchdog.log").open("w")
        command = [
            sys.executable, str(pathlib.Path(__file__).resolve()), "--_watchdog",
            "--serial", self.serial, "--restore-package", self.restore_package,
            "--state-dir", str(self.state_dir), "--deadline-seconds", str(self.deadline),
            "--watchdog-ready", str(ready_file),
            "--watchdog-report", str(self.out / "watchdog-result.json"),
        ]
        if self.grant_token is not None:
            command.extend(["--watchdog-grant-token", self.grant_token])
        self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=logfile,
                                        stderr=subprocess.STDOUT, start_new_session=True)
        logfile.close()
        ready_deadline = time.monotonic() + startup_timeout
        while time.monotonic() < ready_deadline:
            if ready_file.is_file():
                if self.process.poll() is not None:
                    raise RuntimeError(f"Rollback watchdog exited after signaling readiness: {self.process.returncode}")
                return {"pid": self.process.pid, "deadlineSeconds": self.deadline,
                        "startNewSession": True, "cancelFile": str(self.cancel_file),
                        "readyFile": str(ready_file), "ready": True}
            if self.process.poll() is not None:
                raise RuntimeError(f"Rollback watchdog exited during startup: {self.process.returncode}")
            time.sleep(0.05)
        self.process.terminate()
        self.process.wait(timeout=5)
        raise RuntimeError("Rollback watchdog did not become ready before provider selection")

    def cancel_after_verified_restore(self):
        if self.process is None:
            return {"cancelled": False, "reason": "watchdog was not started"}
        with watchdog_lock(self.state_dir):
            self.cancel_file.write_text("provider restore verified\n")
        try:
            self.process.wait(timeout=5)
            return {"cancelled": True, "exitCode": self.process.returncode}
        except subprocess.TimeoutExpired:
            return {"cancelled": False, "reason": "watchdog did not acknowledge cancellation"}


def provider_settled(state, package):
    return (state.get("package") == package and state.get("preferredPackage") == package
            and state.get("dirty") is False
            and isinstance(state.get("relrosStarted"), int) and not isinstance(state.get("relrosStarted"), bool)
            and isinstance(state.get("relrosFinished"), int) and not isinstance(state.get("relrosFinished"), bool)
            and state["relrosFinished"] >= state["relrosStarted"])


def restore_provider(device, package, expected_version=None, timeout=20):
    device.set_provider(package)
    restored = device.wait_provider(package, timeout=timeout)
    if not provider_settled(restored, package):
        raise RuntimeError(f"Restored provider state is unsettled: {restored}")
    if expected_version is not None and restored["version"] != expected_version:
        raise RuntimeError(f"Restored package {package} but version is {restored['version']}, expected {expected_version}")
    return {"verified": True, "package": restored["package"], "version": restored["version"]}


def watchdog_main(args):
    state_dir = pathlib.Path(args.state_dir)
    cancel = state_dir / "cancel-watchdog"
    state_dir.mkdir(parents=True, exist_ok=True)
    pathlib.Path(args.watchdog_ready).write_text(f"ready pid={os.getpid()}\n")
    end_time = time.monotonic() + args.deadline_seconds
    while time.monotonic() < end_time:
        if cancel.exists():
            write_report(args.watchdog_report, {"status": "cancelled", "reason": cancel.read_text().strip()})
            return 0
        time.sleep(min(0.5, max(0, end_time - time.monotonic())))
    try:
        with watchdog_lock(state_dir):
            if cancel.exists():
                write_report(args.watchdog_report, {"status": "cancelled", "reason": cancel.read_text().strip()})
                return 0
            device = Device(args.serial)
            identity = device.identity()
            before = device.provider()
            report = {"status": "restored", "device": identity,
                      "providerBefore": {"package": before["package"], "version": before["version"]}}
            try:
                report["restore"] = restore_provider(device, args.restore_package)
            except Exception as error:
                report.update(status="failed", error=str(error))
            grant_token = getattr(args, "watchdog_grant_token", None)
            if grant_token is not None:
                report["contentGrantCleanup"] = cleanup_content_grants(
                    device, grant_token, pathlib.Path(args.watchdog_report).parent, "watchdog-content-grant-cleanup")
                if not report["contentGrantCleanup"]["verified"]:
                    report["status"] = "failed"
            write_report(args.watchdog_report, report)
        return int(report["status"] == "failed")
    except Exception as error:
        write_report(args.watchdog_report, {"status": "failed", "error": str(error)})
        return 1


def write_report(path, report):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")


def cleanup_content_grants(device, token, out, label):
    try:
        result = content_grants.revoke(device, token, out, label)
        return {"verified": True, "operations": result["attempted"]}
    except Exception as error:
        return {"verified": False, "error": str(error)}


def execute(args, *, device_factory=Device):
    out = pathlib.Path(args.output) if args.output else ROOT / "artifacts" / (
        "provider-trial-" + datetime.datetime.now(ZoneInfo("America/Phoenix")).strftime("%Y%m%d-%H%M%S-%f"))
    out.mkdir(parents=True, exist_ok=False)
    print(f"Artifacts: {out}", flush=True)
    report = {"schemaVersion": 1, "status": "failed", "mode": "verify-only",
              "providerSelectionAttempted": False, "providerRestoration": {"required": False}}
    watchdog = None
    grant_token = None
    device = None
    previous_handler = None
    trial_active = False
    provider_guard_active = False
    restore_verified = False
    return_code = 1
    fixture_stack = contextlib.ExitStack()
    fixture_server = None

    def on_term(_signum, _frame):
        raise TrialInterrupted("received SIGTERM during provider trial")

    try:
        backup = verify_backup(args.backup_manifest, args.backup_archive)
        aapt = verify_provider_apk.resolve_tool("aapt", args.aapt)
        dexdump = verify_provider_apk.resolve_tool("dexdump", args.dexdump)
        apksigner = verify_provider_apk.resolve_tool("apksigner", args.apksigner)
        candidate_verification = verify_provider_apk.verify(args.candidate_apk, aapt=aapt, dexdump=dexdump,
            expected_package=TARGET_PACKAGE, framework_inventory=args.framework_inventory,
            framework_jar=args.framework_jar)
        write_report(out / "candidate-verification.json", candidate_verification)
        candidate = candidate_local_preflight(args.candidate_apk, aapt, apksigner, candidate_verification)
        report["backup"] = backup
        report["candidate"] = {"apk": str(pathlib.Path(args.candidate_apk).resolve()),
                                "sha256": candidate["apk"]["sha256"],
                                "package": TARGET_PACKAGE, "versionName": candidate["candidateVersionName"],
                                "signerSha256": candidate["candidateSignerSha256"]}
        mode = "navigation-trial" if args.navigation_trial else "install-and-link-only" if args.install_and_link else "verify-only"
        report["mode"] = mode
        scenario = getattr(args, "scenario", "data")
        if scenario != "data" and not args.navigation_trial:
            raise RuntimeError("--scenario requires --navigation-trial")
        report["scenario"] = scenario
        creator_mode = getattr(args, "thread_mode", "background")
        mixed_probe = getattr(args, "mixed_thread_probe", False)
        if (scenario not in ("threads", "lifecycle") and creator_mode != "background") or (scenario != "threads" and mixed_probe):
            raise RuntimeError("Thread mode requires --scenario threads or lifecycle; mixed probe requires threads")
        if scenario == "threads":
            report["threadProbe"] = {"creatorMode": creator_mode, "mixedProbe": mixed_probe}

        device = device_factory(args.serial)
        identity = device.identity()
        framework_capture = compare_framework_capture(identity, device.framework_sha256(), args.framework_inventory)
        report["frameworkCapture"] = framework_capture
        if not framework_capture["passed"]:
            raise RuntimeError("Target framework does not match captured inventory: "
                               + "; ".join(framework_capture["reasons"]))
        provider_before = device.provider()
        (out / "provider-before.txt").write_text(provider_before["dump"])
        if not provider_settled(provider_before, provider_before["package"]):
            raise RuntimeError(f"Initial WebView provider state is unsettled: {provider_before}")
        existing = installed_candidate_preflight(device, out, candidate["candidateSignerSha256"], apksigner)
        report.update(device=identity, providerBefore={key: value for key, value in provider_before.items() if key != "dump"},
                      existingCandidate=existing)
        preflight_report = dict(report)
        preflight_report["status"] = "preflight_passed"
        write_report(out / "preflight.json", preflight_report)
        if args.navigation_trial and provider_before["package"] == TARGET_PACKAGE:
            raise RuntimeError("Refusing navigation trial: candidate is already selected and no safe fallback provider is captured")
        if mode == "verify-only":
            report["status"] = "passed"
            return_code = 0
        else:
            if not args.loader_apk or not args.framework_apk:
                raise RuntimeError("Install modes require --loader-apk and --framework-apk")
            host_apks = check_host_apks(args.loader_apk, args.framework_apk, aapt)
            if scenario == "local-content-grants":
                host_apks["externalContent"] = check_test_apk(
                    args.external_content_apk, content_grants.OWNER, aapt, "external content")
            report["testApks"] = host_apks
            install_records = {}
            provider_guard_active = True
            install_records["provider"] = device.install(args.candidate_apk, out, "provider")
            install_records["loader"] = device.install(args.loader_apk, out, "loader")
            if "externalContent" in host_apks:
                install_records["externalContent"] = device.install(args.external_content_apk, out, "external-content")
            install_records["framework"] = device.install(args.framework_apk, out, "framework")
            report["installs"] = install_records

            loader_result = device.run_instrumentation(LOADER_PACKAGE, LOADER_COMPONENT,
                {"providerPackage": TARGET_PACKAGE,
                 "factoryClass": verify_provider_apk.DEFAULT_FACTORY}, out, "provider-loader", timeout=45)
            report["loaderLinkTest"] = loader_result
            if not loader_result.get("passed"):
                raise RuntimeError("Provider loader/link smoke failed")

            provider_after_link = device.provider()
            (out / "provider-after-link.txt").write_text(provider_after_link["dump"])
            if not provider_settled(provider_after_link, provider_before["package"]) or (provider_after_link["package"], provider_after_link["version"]) != (
                    provider_before["package"], provider_before["version"]):
                raise RuntimeError("Provider selection changed during install-and-link phase")
            report["providerAfterLink"] = {key: value for key, value in provider_after_link.items() if key != "dump"}
            if mode == "install-and-link-only":
                report["status"] = "passed"
                return_code = 0
            else:
                component = NAVIGATION_COMPONENT
                extras = {}
                navigation_timeout = 60
                if scenario in INSTRUMENTATION_SCENARIOS or scenario in ACTIVITY_SCENARIOS:
                    base_url = None
                    if scenario not in ("threads", "lifecycle", "local-content-grants", "android-resources",
                                        "file-access", "file-access-active"):
                        fixtures = cookie_policy_tls_fixture.fixtures if scenario == "post-url-https" else waydroid.fixtures
                        base_url, fixture_server = fixture_stack.enter_context(fixtures(device))
                        extras["baseUrl"] = base_url
                        report["fixtureOrigin"] = base_url
                    if scenario == "popup-touch":
                        extras["popupInput"] = "touch"
                    if scenario == "android-resources-active":
                        extras["packagedActiveResources"] = "true"
                    if scenario == "android-resources-frames":
                        extras["packagedResourceFrames"] = "true"
                    if scenario in LOCAL_CONTENT_SCENARIOS:
                        scenario_option = LOCAL_CONTENT_SCENARIOS[scenario]
                        if scenario_option:
                            extras[scenario_option] = "true"
                        https_server = None
                        if scenario in LOCAL_CONTENT_TLS_SCENARIOS:
                            https_base, https_server = fixture_stack.enter_context(cookie_policy_tls_fixture.fixtures(device))
                            extras["httpsBaseUrl"] = https_base
                    elif scenario == "redirect-matrix":
                        https_base, https_server = fixture_stack.enter_context(cookie_policy_tls_fixture.fixtures(device))
                        https_alt_base, https_alt_server = fixture_stack.enter_context(cookie_policy_tls_fixture.fixtures(device))
                        extras.update(httpsBaseUrl=https_base, httpsAltBaseUrl=https_alt_base)
                        # Collect both TLS origins and the HTTP origin in one ordered trace.
                        for server in (fixture_server, https_server, https_alt_server):
                            server.header_redirect_study_lock = fixture_server.header_redirect_study_lock
                            server.header_redirect_study_requests = fixture_server.header_redirect_study_requests
                            server.header_redirect_http_port = fixture_server.server_port
                            server.header_redirect_https_port = https_server.server_port
                            server.header_redirect_https_alt_port = https_alt_server.server_port
                    elif scenario in ("cookie-policy", "https-trust", "https-pin-mismatch", "https-hostname-mismatch"):
                        certificate = (cookie_policy_tls_fixture.LOCALHOST_ONLY_CERTIFICATE
                                       if scenario == "https-hostname-mismatch" else cookie_policy_tls_fixture.CERTIFICATE)
                        https_base, https_server = fixture_stack.enter_context(cookie_policy_tls_fixture.fixtures(device, certificate))
                        fixture_server.cookie_policy_https_port = https_server.server_port
                        https_server.https_trust_http_port = fixture_server.server_port
                        extras["httpsBaseUrl"] = https_base
                        if scenario == "cookie-policy":
                            topology = getattr(args, "cookie_third_party_topology", "cross-site")
                            top_base, top_server = cookie_policy_tls_fixture.configure_topology(
                                fixture_stack, device, base_url, fixture_server, https_server, topology)
                            extras["thirdPartyTopBase"] = top_base
                            report["cookieThirdPartyTopology"] = topology
                            report["cookieThirdPartyTopOrigin"] = top_base
                        if scenario != "cookie-policy":
                            fixture_leaf = ssl.PEM_cert_to_DER_cert(certificate.read_text())
                            extras["tlsFixtureLeaf"] = base64.b64encode(fixture_leaf).decode("ascii")
                            if getattr(args, "ssl_callback_probe", False):
                                extras["sslCallbackProbe"] = "true"
                            if getattr(args, "late_ssl_decision_probe", False):
                                extras["lateSslDecisionProbe"] = "true"
                    activity_label = "profiles" if scenario in ("profiles", "profile-locks") else scenario
                    if scenario in ACTIVITY_SCENARIOS:
                        baseline_result = run_activity_scenario(device, out, "baseline-" + activity_label, fixture_server,
                            base_url, provider_before["package"], scenario=scenario,
                            creator_mode=creator_mode, mixed_probe=mixed_probe)
                    elif scenario == "java-interface":
                        baseline_result = run_java_interface_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-java-interface")
                    elif scenario == "interception":
                        baseline_result = run_interception_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-interception", fixture_server)
                    elif scenario == "interception-lifecycle":
                        baseline_result = run_interception_lifecycle_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-interception-lifecycle", fixture_server)
                    elif scenario == "history-list":
                        baseline_result = run_history_list_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-history-list")
                    elif scenario == "history-favicon":
                        baseline_result = run_history_favicon_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-history-favicon")
                    elif scenario == "history":
                        baseline_result = run_history_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-history")
                    elif scenario == "saved-state":
                        baseline_result = run_saved_state_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-saved-state")
                    elif scenario == "saved-state-presentation":
                        baseline_result = run_saved_state_presentation_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out,
                            "baseline-saved-state-presentation")
                    elif scenario == "settings":
                        baseline_result = run_settings_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-settings", fixture_server)
                    elif scenario == "cookie-core":
                        baseline_result = run_cookie_core_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-cookie-core", fixture_server)
                    elif scenario == "load-data":
                        baseline_result = run_load_data_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-load-data")
                    elif scenario in LOCAL_CONTENT_SCENARIOS:
                        baseline_result = run_local_content_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out,
                            "baseline-local-content", fixture_server, https_server)
                    elif scenario == "local-content-grants":
                        previous_handler = signal.signal(signal.SIGTERM, on_term)
                        grant_token = secrets.token_hex(16)
                        watchdog = Watchdog(device.serial, provider_before["package"], out / "watchdog-state",
                                            out, deadline=180, grant_token=grant_token)
                        report["watchdog"] = watchdog.start()
                        baseline_result = content_grants.run(device, grant_token,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-local-content")
                    elif scenario in ("android-resources", "android-resources-active"):
                        baseline_result = run_android_resource_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-android-resources")
                    elif scenario == "android-resources-frames":
                        baseline_result = run_android_resource_frames_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out,
                            "baseline-android-resources-frames")
                    elif scenario == "file-access":
                        baseline_result = run_file_access_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-file-access")
                    elif scenario == "file-access-active":
                        baseline_result = run_file_access_active_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out,
                            "baseline-file-access-active")
                    elif scenario == "https-trust":
                        baseline_result = run_https_trust_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-https-trust", https_server,
                            http_server=fixture_server)
                    elif scenario == "https-pin-mismatch":
                        baseline_result = run_https_pin_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out,
                            "baseline-https-pin-mismatch", https_server)
                    elif scenario == "https-hostname-mismatch":
                        baseline_result = run_https_hostname_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out,
                            "baseline-https-hostname-mismatch", https_server)
                    elif scenario == "http-auth":
                        baseline_result = run_http_auth_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out,
                            "baseline-http-auth", fixture_server)
                    elif scenario == "popup-reuse":
                        baseline_result = run_popup_reuse_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out,
                            "baseline-popup-reuse", fixture_server)
                    elif scenario in ("popup", "popup-touch"):
                        baseline_result = run_popup_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out,
                            "baseline-popup", fixture_server)
                    elif scenario == "cleartext-policy":
                        baseline_result = run_cleartext_policy_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-cleartext-policy", fixture_server)
                    elif scenario == "cookie-policy":
                        baseline_result = run_cookie_policy_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-cookie-policy",
                            fixture_server, https_server, top_server=top_server, topology=topology)
                    elif scenario == "cookie-global-policy":
                        baseline_result = run_cookie_global_policy_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-cookie-global-policy", fixture_server)
                    elif scenario == "load-headers":
                        baseline_result = run_load_headers_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-load-headers", fixture_server)
                    elif scenario == "redirect-header-status":
                        baseline_result = run_redirect_header_status_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-redirect-header-status", fixture_server)
                    elif scenario == "redirect-header-image":
                        baseline_result = run_header_image_redirect_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-redirect-header-image", fixture_server)
                    elif scenario == "redirect-header-worker":
                        baseline_result = run_header_worker_redirect_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-redirect-header-worker", fixture_server)
                    elif scenario == "redirect-header-service-worker":
                        baseline_result = run_header_service_worker_redirect_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out,
                            "baseline-redirect-header-service-worker", fixture_server)
                    elif scenario == "redirect-header-cancel":
                        baseline_result = run_header_redirect_cancellation_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-redirect-header-cancel", fixture_server)
                    elif scenario in ("post-url", "post-url-https"):
                        baseline_result = run_post_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-post-url", fixture_server)
                    elif scenario == "download":
                        baseline_result = run_download_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-download", fixture_server)
                    elif scenario == "redirect-matrix":
                        if provider_before["package"] != "com.google.android.webview":
                            raise RuntimeError("Redirect matrix requires settled Google WebView baseline")
                        baseline_result = run_redirect_matrix(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-redirect-matrix", fixture_server)
                    elif scenario == "dom-storage":
                        baseline_result = run_dom_storage_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-dom-storage")
                    elif scenario == "css-images":
                        if provider_before["package"] != "com.google.android.webview":
                            raise RuntimeError("CSS image comparison requires settled Google WebView baseline")
                        baseline_result = run_css_images_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-css-images", fixture_server)
                    elif scenario == "image-lifecycle":
                        baseline_result = run_image_lifecycle_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-image-lifecycle", fixture_server)
                    elif scenario == "javascript-lifecycle":
                        baseline_result = run_javascript_lifecycle_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-javascript-lifecycle")
                    elif scenario == "javascript-url":
                        baseline_result = run_javascript_url_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-javascript-url")
                    elif scenario == "scroll-metrics":
                        baseline_result = run_scroll_metrics_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-scroll-metrics")
                    elif scenario == "javascript":
                        baseline_result = run_javascript_scenario(device,
                            {**extras, "expectedProvider": provider_before["package"]}, out, "baseline-javascript")
                    else:
                        component = HTTP_COMPONENT
                        navigation_timeout = 70
                        baseline_result = run_http_scenario(device, component,
                            {**extras, "expectedProvider": provider_before["package"]}, out,
                            "baseline-http", navigation_timeout, fixture_server)
                    report["baselineTest"] = baseline_result
                    if fixture_server is not None:
                        report["baselineGates"] = waydroid.Fixtures.gate_evidence(fixture_server)
                    if not baseline_result.get("checks") or not baseline_result.get("passed"):
                        raise RuntimeError("Original-provider scenario baseline failed; candidate not selected")

                if previous_handler is None:
                    previous_handler = signal.signal(signal.SIGTERM, on_term)
                trial_active = True
                if watchdog is None:
                    watchdog = Watchdog(device.serial, provider_before["package"], out / "watchdog-state", out)
                    report["watchdog"] = watchdog.start()
                report["providerSelectionAttempted"] = True
                device.set_provider(TARGET_PACKAGE)
                selected = device.wait_provider(TARGET_PACKAGE)
                if not provider_settled(selected, TARGET_PACKAGE):
                    raise RuntimeError(f"Selected provider state is unsettled: {selected}")
                report["providerDuringTrial"] = {"package": selected["package"], "version": selected["version"]}
                if scenario in ACTIVITY_SCENARIOS:
                    navigation_result = run_activity_scenario(device, out, "provider-" + activity_label, fixture_server,
                        base_url, TARGET_PACKAGE, scenario=scenario, creator_mode=creator_mode, mixed_probe=mixed_probe)
                elif scenario == "java-interface":
                    navigation_result = run_java_interface_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", baseline_result)
                elif scenario == "interception":
                    navigation_result = run_interception_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "interception-lifecycle":
                    navigation_result = run_interception_lifecycle_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "history-list":
                    navigation_result = run_history_list_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", baseline_result)
                elif scenario == "history-favicon":
                    navigation_result = run_history_favicon_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-history-favicon", baseline_result)
                elif scenario == "history":
                    navigation_result = run_history_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", baseline_result)
                elif scenario == "saved-state":
                    navigation_result = run_saved_state_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation")
                elif scenario == "saved-state-presentation":
                    navigation_result = run_saved_state_presentation_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", baseline_result)
                elif scenario == "settings":
                    navigation_result = run_settings_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "cookie-core":
                    navigation_result = run_cookie_core_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "load-data":
                    navigation_result = run_load_data_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", baseline_result)
                elif scenario in LOCAL_CONTENT_SCENARIOS:
                    navigation_result = run_local_content_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation",
                        fixture_server, https_server, baseline_result)
                elif scenario == "local-content-grants":
                    navigation_result = content_grants.run(device, grant_token,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation")
                elif scenario in ("android-resources", "android-resources-active"):
                    navigation_result = run_android_resource_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", baseline_result)
                elif scenario == "android-resources-frames":
                    navigation_result = run_android_resource_frames_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out,
                        "provider-android-resources-frames")
                elif scenario == "file-access":
                    navigation_result = run_file_access_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", baseline_result)
                elif scenario == "file-access-active":
                    navigation_result = run_file_access_active_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", baseline_result)
                elif scenario == "https-trust":
                    navigation_result = run_https_trust_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", https_server, baseline_result,
                        http_server=fixture_server)
                elif scenario == "https-pin-mismatch":
                    navigation_result = run_https_pin_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out,
                        "provider-navigation", https_server, baseline_result)
                elif scenario == "https-hostname-mismatch":
                    navigation_result = run_https_hostname_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out,
                        "provider-navigation", https_server, baseline_result)
                elif scenario == "http-auth":
                    navigation_result = run_http_auth_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out,
                        "provider-navigation", fixture_server, baseline_result)
                elif scenario == "popup-reuse":
                    navigation_result = run_popup_reuse_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out,
                        "provider-navigation", fixture_server, baseline_result)
                elif scenario in ("popup", "popup-touch"):
                    navigation_result = run_popup_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out,
                        "provider-navigation", fixture_server, baseline_result)
                elif scenario == "cleartext-policy":
                    navigation_result = run_cleartext_policy_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "cookie-policy":
                    navigation_result = run_cookie_policy_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation",
                        fixture_server, https_server, baseline_result, top_server=top_server, topology=topology)
                elif scenario == "cookie-global-policy":
                    navigation_result = run_cookie_global_policy_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "load-headers":
                    navigation_result = run_load_headers_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "redirect-header-status":
                    navigation_result = run_redirect_header_status_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "redirect-header-image":
                    navigation_result = run_header_image_redirect_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "redirect-header-worker":
                    navigation_result = run_header_worker_redirect_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "redirect-header-service-worker":
                    navigation_result = run_header_service_worker_redirect_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "redirect-header-cancel":
                    navigation_result = run_header_redirect_cancellation_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario in ("post-url", "post-url-https"):
                    navigation_result = run_post_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "download":
                    navigation_result = run_download_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "redirect-matrix":
                    navigation_result = run_redirect_matrix(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "dom-storage":
                    navigation_result = run_dom_storage_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", baseline_result)
                elif scenario == "css-images":
                    navigation_result = run_css_images_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "image-lifecycle":
                    navigation_result = run_image_lifecycle_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", fixture_server, baseline_result)
                elif scenario == "javascript-lifecycle":
                    navigation_result = run_javascript_lifecycle_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", baseline_result)
                elif scenario == "javascript-url":
                    navigation_result = run_javascript_url_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", baseline_result)
                elif scenario == "scroll-metrics":
                    navigation_result = run_scroll_metrics_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", baseline_result)
                elif scenario == "javascript":
                    navigation_result = run_javascript_scenario(device,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation", baseline_result)
                elif scenario == "http-lifecycle":
                    navigation_result = run_http_scenario(device, component,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation",
                        navigation_timeout, fixture_server)
                else:
                    navigation_result = device.run_instrumentation(FRAMEWORK_PACKAGE, component,
                        {**extras, "expectedProvider": TARGET_PACKAGE}, out, "provider-navigation",
                        timeout=navigation_timeout)
                report["navigationTest"] = navigation_result
                if not navigation_result.get("checks") or not navigation_result.get("passed"):
                    raise RuntimeError("Framework navigation trial failed")
                report["navigationPassed"] = True
                report["status"] = "passed"
                return_code = 0
    except BaseException as error:
        report["status"] = "failed"
        report["error"] = str(error) or error.__class__.__name__
        return_code = 1
        if isinstance(error, KeyboardInterrupt):
            report["error"] = "interrupted by keyboard"
        if isinstance(error, TrialInterrupted):
            report["interrupted"] = True
    finally:
        cleanup_verified = grant_token is None
        if grant_token is not None:
            try:
                report["contentGrantCleanup"] = cleanup_content_grants(device, grant_token, out, "content-grant-cleanup")
            except (KeyboardInterrupt, TrialInterrupted):
                report["contentGrantCleanup"] = {"verified": False, "error": "interrupted during grant cleanup"}
            cleanup_verified = report["contentGrantCleanup"]["verified"]
            if not cleanup_verified:
                report["status"] = "failed"
        should_restore = trial_active or provider_guard_active
        if should_restore and device is not None and "providerBefore" in report:
            try:
                original = report["providerBefore"]
                if trial_active:
                    restored = restore_provider(device, original["package"], original["version"])
                    report["providerRestoration"] = {"required": True, **restored}
                    restore_verified = True
                else:
                    current = device.provider()
                    changed = (not provider_settled(current, original["package"]) or
                               (current["package"], current["version"]) != (original["package"], original["version"]))
                    if changed:
                        restored = restore_provider(device, original["package"], original["version"])
                        report["providerRestoration"] = {"required": True, **restored,
                                                          "reason": "provider changed during install/link phase"}
                    else:
                        report["providerRestoration"] = {"required": False, "verified": True,
                                                          "package": current["package"], "version": current["version"]}
                    restore_verified = True
                (out / "provider-after-restore.txt").write_text(device.provider()["dump"])
                if watchdog is not None and restore_verified and cleanup_verified:
                    try:
                        report["watchdogCancellation"] = watchdog.cancel_after_verified_restore()
                        if not report["watchdogCancellation"].get("cancelled"):
                            report["status"] = "failed"
                    except Exception as error:
                        report["watchdogCancellation"] = {"cancelled": False, "error": str(error)}
                        report["status"] = "failed"
            except BaseException as error:
                report["providerRestoration"] = {"required": True, "verified": False, "error": str(error)}
                report["status"] = "failed"
            finally:
                if previous_handler is not None:
                    signal.signal(signal.SIGTERM, previous_handler)
        elif previous_handler is not None:
            signal.signal(signal.SIGTERM, previous_handler)
        try:
            fixture_stack.close()
        except Exception as error:
            report["fixtureCleanupError"] = str(error)
            report["status"] = "failed"
        if fixture_server is not None:
            report["fixtureGates"] = waydroid.Fixtures.gate_evidence(fixture_server)
            report["fixtureDisconnects"] = waydroid.Fixtures.disconnect_evidence(fixture_server)
        if "providerRestoration" not in report:
            report["providerRestoration"] = {"required": trial_active, "verified": not trial_active}
        if report.get("status") != "passed":
            report["status"] = "failed"
        if report.get("status") == "passed" and trial_active and not restore_verified:
            report["status"] = "failed"
        if report.get("status") != "passed":
            return_code = 1
        write_report(out / "provider-trial-result.json", report)
    return return_code, report, out


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--install-and-link", action="store_true",
                       help="Install the verified candidate and test APKs, then run loader-only linkage smoke")
    modes.add_argument("--navigation-trial", action="store_true",
                       help="Explicitly select the candidate, run framework navigation smoke, and restore provider")
    parser.add_argument("--scenario", choices=("data", *INSTRUMENTATION_SCENARIOS, *ACTIVITY_SCENARIOS), default="data",
                        help="Navigation scenario; HTTP/lifecycle and profiles first run the original provider as baseline")
    parser.add_argument("--thread-mode", choices=("background", "main"), default="background")
    parser.add_argument("--cookie-third-party-topology", choices=cookie_policy_tls_fixture.THIRD_PARTY_TOPOLOGIES,
                        default="cross-site", help="Top document origin for --scenario cookie-policy")
    ssl_probes = parser.add_mutually_exclusive_group()
    ssl_probes.add_argument("--ssl-callback-probe", action="store_true",
                        help="Record app cancel and proceed decisions for --scenario https-trust")
    ssl_probes.add_argument("--late-ssl-decision-probe", action="store_true",
                        help="Exercise an SSL error handler after its view navigates elsewhere")
    parser.add_argument("--mixed-thread-probe", action="store_true",
                        help="Also observe a second view on the main Looper after background-first initialization")
    parser.add_argument("--candidate-apk", type=pathlib.Path)
    parser.add_argument("--loader-apk", type=pathlib.Path)
    parser.add_argument("--framework-apk", type=pathlib.Path)
    parser.add_argument("--external-content-apk", type=pathlib.Path,
        default=ROOT / "external-host-b/build/outputs/apk/debug/external-host-b-debug.apk")
    parser.add_argument("--serial")
    parser.add_argument("--output", type=pathlib.Path)
    parser.add_argument("--backup-manifest", type=pathlib.Path,
                        default=DEFAULT_BACKUP_DIR / "manifest.json")
    parser.add_argument("--backup-archive", type=pathlib.Path,
                        default=DEFAULT_BACKUP_DIR / "waydroid.tar.zst")
    parser.add_argument("--framework-inventory", type=pathlib.Path, default=DEFAULT_INVENTORY)
    parser.add_argument("--framework-jar", type=pathlib.Path, default=DEFAULT_FRAMEWORK_JAR)
    parser.add_argument("--aapt")
    parser.add_argument("--dexdump")
    parser.add_argument("--apksigner")
    parser.add_argument("--_watchdog", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--restore-package", help=argparse.SUPPRESS)
    parser.add_argument("--state-dir", type=pathlib.Path, help=argparse.SUPPRESS)
    parser.add_argument("--deadline-seconds", type=float, default=WATCHDOG_SECONDS, help=argparse.SUPPRESS)
    parser.add_argument("--watchdog-report", type=pathlib.Path, help=argparse.SUPPRESS)
    parser.add_argument("--watchdog-ready", type=pathlib.Path, help=argparse.SUPPRESS)
    parser.add_argument("--watchdog-grant-token", help=argparse.SUPPRESS)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args._watchdog:
        if not all((args.serial, args.restore_package, args.state_dir, args.watchdog_report, args.watchdog_ready)):
            print("watchdog missing required internal arguments", file=sys.stderr)
            return 2
        return watchdog_main(args)
    if args.candidate_apk is None:
        build_parser().error("--candidate-apk is required")
    try:
        code, report, out = execute(args)
    except Exception as error:
        print(str(error), file=sys.stderr)
        return 1
    print(f"Provider controller: {report['status']} ({report['mode']})", flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
