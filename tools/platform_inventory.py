#!/usr/bin/env python3
"""Capture read-only framework ABI metadata from an authorized Waydroid device."""
import argparse
import datetime
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parents[1]
REMOTE_FRAMEWORK = "/system/framework/framework.jar"
CLASSES = (
    "android.webkit.WebViewFactoryProvider",
    "android.webkit.WebViewFactoryProvider$Statics",
    "android.webkit.WebViewProvider",
    "android.webkit.WebViewProvider$ViewDelegate",
    "android.webkit.WebViewProvider$ScrollDelegate",
    "android.webkit.WebViewDelegate",
    "android.webkit.WebViewFactory",
    "android.webkit.WebView",
    "android.webkit.WebSettings",
    "android.webkit.CookieManager",
    "android.webkit.WebStorage",
    "android.webkit.GeolocationPermissions",
    "android.webkit.WebIconDatabase",
    "android.webkit.ServiceWorkerController",
    "android.webkit.TracingController",
    "android.webkit.TokenBindingService",
    "android.webkit.PacProcessor",
)


def run(argv, *, timeout=120):
    result = subprocess.run(argv, capture_output=True, timeout=timeout)
    stdout = result.stdout.decode(errors="replace")
    stderr = result.stderr.decode(errors="replace")
    if result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(argv)}\n{stderr.strip()}")
    return stdout


def resolve_dexdump(explicit=None):
    if explicit:
        candidate = pathlib.Path(explicit)
    else:
        found = shutil.which("dexdump")
        candidate = pathlib.Path(found) if found else pathlib.Path()
        if not found:
            sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
            if not sdk:
                local_properties = ROOT / "local.properties"
                if local_properties.is_file():
                    match = re.search(r"^sdk\.dir=(.*)$", local_properties.read_text(), re.M)
                    sdk = match[1].replace("\\:", ":").replace("\\\\", "\\") if match else None
            versions = sorted((pathlib.Path(sdk) / "build-tools").glob("*/dexdump"), reverse=True) if sdk else []
            candidate = versions[0] if versions else pathlib.Path()
    if not candidate.is_file():
        raise RuntimeError("Cannot find Android SDK dexdump; pass --dexdump PATH")
    return str(candidate)


def extract_class_signatures(dexdump_text, class_names=CLASSES):
    """Extract class declarations and member signatures from dexdump -f output."""
    wanted = {"L" + name.replace(".", "/") + ";": name for name in class_names}
    blocks = re.split(r"(?=^Class #\d+\s+-\s*$)", dexdump_text, flags=re.M)
    found = {}
    for block in blocks:
        match = re.search(r"^\s*Class descriptor\s+: '([^']+)'", block, re.M)
        if not match or match[1] not in wanted:
            continue
        methods = []
        method_section = re.search(r"^\s*Direct methods\s+-\s*\n(.*?)(?=^\s*source_file_idx\s*:)",
                                   block, re.M | re.S)
        method_blocks = re.split(r"(?=^\s+#\d+\s+: \(in )", method_section[1], flags=re.M) if method_section else []
        for method in method_blocks:
            name_match = re.search(r"^\s*name\s+: '([^']+)'", method, re.M)
            type_match = re.search(r"^\s*type\s+: '([^']+)'", method, re.M)
            access_match = re.search(r"^\s*access\s+: ([^\n]+)", method, re.M)
            if name_match and type_match:
                methods.append({"name": name_match[1], "descriptor": type_match[1],
                                "access": access_match[1].strip() if access_match else "unknown"})
        found[wanted[match[1]]] = methods
    return {name: {"present": name in found, "methods": found.get(name, [])} for name in class_names}


def extract_from_framework(framework_file, dexdump_path, class_names=CLASSES):
    wanted = {"L" + name.replace(".", "/") + ";": name for name in class_names}
    found = {}
    process = subprocess.Popen([dexdump_path, "-f", str(framework_file)], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, errors="replace")
    block = None
    target = None

    def finish_block():
        if block is not None and target is not None:
            extracted = extract_class_signatures("\n".join(block), (target,))
            found[target] = extracted[target]["methods"]

    for line in process.stdout:
        if re.match(r"^Class #\d+\s+-\s*$", line):
            finish_block()
            block, target = [], None
            continue
        if block is None:
            continue
        descriptor = re.match(r"^\s*Class descriptor\s+: '([^']+)'", line)
        if descriptor:
            target = wanted.get(descriptor[1])
            if target:
                block.append(line.rstrip("\n"))
            continue
        if target:
            block.append(line.rstrip("\n"))
    finish_block()
    stderr = process.stderr.read()
    code = process.wait()
    if code:
        raise RuntimeError(f"Command failed ({code}): {dexdump_path} -f {framework_file}\n{stderr.strip()}")
    return {name: {"present": name in found, "methods": found.get(name, [])} for name in class_names}


def choose_serial(serial):
    if serial:
        return serial
    output = run(["adb", "devices"])
    candidates = [line.split()[0] for line in output.splitlines()[1:]
                  if len(line.split()) >= 2 and line.split()[1] == "device"]
    if len(candidates) != 1:
        raise RuntimeError("Supply --serial; exactly one authorized ADB device is required by default")
    return candidates[0]


def capture(serial, out, dexdump_path):
    adb = ["adb", "-s", serial]
    device = run(adb + ["shell", "getprop", "ro.product.device"]).strip()
    if not device.startswith("waydroid"):
        raise RuntimeError(f"Refusing non-Waydroid device {device!r}")
    if run(adb + ["shell", "getprop", "sys.boot_completed"]).strip() != "1":
        raise RuntimeError("Android has not completed boot")
    fingerprint = run(adb + ["shell", "getprop", "ro.build.fingerprint"]).strip()
    sdk = run(adb + ["shell", "getprop", "ro.build.version.sdk"]).strip()
    provider_dump = run(adb + ["shell", "dumpsys", "webviewupdate"])
    provider_match = re.search(r"Current WebView package \(name, version\): \(([^,]+), ([^)]+)\)", provider_dump)
    if not provider_match:
        raise RuntimeError("Cannot determine current WebView provider")
    framework_file = out / "framework.jar"
    run(adb + ["pull", REMOTE_FRAMEWORK, str(framework_file)], timeout=180)
    local_digest = hashlib.sha256(framework_file.read_bytes()).hexdigest()
    remote_output = run(adb + ["shell", "toybox", "sha256sum", REMOTE_FRAMEWORK])
    remote_match = re.search(r"\b([0-9a-fA-F]{64})\b", remote_output)
    remote_digest = remote_match[1].lower() if remote_match else None
    extracted = extract_from_framework(framework_file, dexdump_path)
    report = {
        "schema_version": 1,
        "device": {"serial": serial, "product": device, "fingerprint": fingerprint, "api_level": sdk},
        "provider_at_capture": {"package": provider_match[1], "version": provider_match[2]},
        "framework": {
            "remote_path": REMOTE_FRAMEWORK,
            "local_file": "framework.jar",
            "size_bytes": framework_file.stat().st_size,
            "sha256": local_digest,
            "remote_sha256": remote_digest,
            "hashes_match": remote_digest == local_digest if remote_digest else None,
        },
        "extraction": {"tool": dexdump_path, "source": "installed device framework.jar; dexdump -f",
                       "classes": extracted},
        "notes": [
            "This inventory describes the captured device build; it does not establish an exact AOSP tag match.",
            "Only signatures declared in the captured framework.jar are listed; absent classes may reside in another boot JAR.",
            "No device settings, provider selection, packages, or files were modified.",
        ],
    }
    if remote_digest and remote_digest != local_digest:
        raise RuntimeError("Pulled framework.jar SHA-256 does not match the device hash")
    (out / "inventory.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial")
    parser.add_argument("--output", type=pathlib.Path)
    parser.add_argument("--dexdump", help="Path to Android SDK dexdump")
    args = parser.parse_args()
    stamp = datetime.datetime.now(ZoneInfo("America/Phoenix")).strftime("%Y%m%d-%H%M%S-%f")
    out = args.output or ROOT / "artifacts" / f"platform-inventory-{stamp}"
    out.mkdir(parents=True, exist_ok=False)
    print(f"Artifacts: {out}", flush=True)
    try:
        report = capture(choose_serial(args.serial), out, resolve_dexdump(args.dexdump))
        print(f"Framework SHA-256: {report['framework']['sha256']}", flush=True)
        print(f"Device: {report['device']['fingerprint']}", flush=True)
        print(f"Inventory: {out / 'inventory.json'}", flush=True)
        return 0
    except (RuntimeError, subprocess.TimeoutExpired, OSError) as error:
        (out / "error.txt").write_text(str(error) + "\n")
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
