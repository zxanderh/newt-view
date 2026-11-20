#!/usr/bin/env python3
"""Read-only structural verifier for a candidate Android WebView provider APK."""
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
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_INVENTORY = ROOT / "artifacts/platform-inventory-20261031-111308-644139/inventory.json"
DEFAULT_FRAMEWORK_JAR = DEFAULT_INVENTORY.parent / "framework.jar"
DEFAULT_FACTORY = "com.android.webview.chromium.WebViewChromiumFactoryProviderForT"
FACTORY_METHOD = "create"
FACTORY_DESCRIPTOR = "(Landroid/webkit/WebViewDelegate;)Landroid/webkit/WebViewFactoryProvider;"
WEBVIEW_LIBRARY_META = "com.android.webview.WebViewLibrary"


def resolve_tool(name, explicit=None):
    if explicit:
        path = pathlib.Path(explicit)
        if path.is_file():
            return str(path)
        raise RuntimeError(f"Tool does not exist: {path}")
    found = shutil.which(name)
    if found:
        return found
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if not sdk:
        properties = ROOT / "local.properties"
        if properties.is_file():
            match = re.search(r"^sdk\.dir=(.*)$", properties.read_text(), re.M)
            sdk = match[1].replace("\\:", ":").replace("\\\\", "\\") if match else None
    if sdk:
        candidates = sorted((pathlib.Path(sdk) / "build-tools").glob(f"*/{name}"), reverse=True)
        if candidates:
            return str(candidates[0])
    raise RuntimeError(f"Cannot find Android SDK tool {name}; pass its path explicitly")


def run(argv, *, timeout=180):
    result = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(argv)}\n{result.stderr.strip()}")
    return result.stdout


def parse_badging_package(text):
    match = re.search(r"^package: name='([^']+)'", text, re.M)
    return match[1] if match else None


def parse_webview_library_metadata(xmltree, key=WEBVIEW_LIBRARY_META):
    blocks = re.split(r"(?=^\s*E: )", xmltree, flags=re.M)
    for block in blocks:
        if not re.search(r"^\s*E: meta-data\b", block, re.M):
            continue
        name = re.search(r"\bA: android:name\b[^=]*=\"([^\"]+)\"", block)
        value = re.search(r"\bA: android:value\b[^=]*=\"([^\"]+)\"", block)
        if name and name[1] == key:
            return value[1] if value else None
    return None


def parse_dexdump_class_blocks(text):
    classes = {}
    blocks = re.split(r"(?=^Class #\d+\s+-\s*$)", text, flags=re.M)
    for block in blocks:
        descriptor = re.search(r"^\s*Class descriptor\s+: '([^']+)'", block, re.M)
        if not descriptor:
            continue
        methods = []
        section = re.search(r"^\s*Direct methods\s+-\s*\n(.*?)(?=^\s*source_file_idx\s*:)",
                            block, re.M | re.S)
        method_blocks = re.split(r"(?=^\s+#\d+\s+: \(in )", section[1], flags=re.M) if section else []
        for method in method_blocks:
            name = re.search(r"^\s*name\s+: '([^']+)'", method, re.M)
            signature = re.search(r"^\s*type\s+: '([^']+)'", method, re.M)
            access = re.search(r"^\s*access\s+: ([^\n]+)", method, re.M)
            if name and signature:
                methods.append({"name": name[1], "descriptor": signature[1],
                                "access": access[1].strip() if access else "unknown"})
        classes[descriptor[1]] = methods
    return classes


def extract_dex_classes(apk, dexdump_path, factory_class):
    target = "L" + factory_class.replace(".", "/") + ";"
    classes = {}
    webkit_classes = []
    process = subprocess.Popen([dexdump_path, "-f", str(apk)], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, errors="replace")
    current = None
    block = None

    def finish():
        if block is None or current is None:
            return
        if current == target:
            parsed = parse_dexdump_class_blocks("\n".join(block))
            classes.update(parsed)

    for line in process.stdout:
        if re.match(r"^Class #\d+\s+-\s*$", line):
            finish()
            current = None
            block = []
            continue
        if block is None:
            continue
        descriptor = re.match(r"^\s*Class descriptor\s+: '([^']+)'", line)
        if descriptor:
            current = descriptor[1]
            if current.startswith("Landroid/webkit/"):
                webkit_classes.append(current)
            if current == target:
                block.append(line.rstrip("\n"))
            continue
        if current == target:
            block.append(line.rstrip("\n"))
    finish()
    stderr = process.stderr.read()
    code = process.wait()
    process.stdout.close()
    process.stderr.close()
    if code:
        raise RuntimeError(f"dexdump failed ({code}): {stderr.strip()}")
    return classes, sorted(set(webkit_classes))


def native_inventory(apk):
    with zipfile.ZipFile(apk) as archive:
        libraries = []
        for entry in archive.infolist():
            match = re.fullmatch(r"lib/([^/]+)/([^/]+\.so)", entry.filename)
            if match:
                libraries.append({"abi": match[1], "filename": match[2],
                                  "zipEntry": entry.filename, "stored": entry.compress_type == zipfile.ZIP_STORED})
    return libraries


def framework_factory_string_present(framework_jar, dexdump, factory_class):
    process = subprocess.Popen([dexdump, "-s", str(framework_jar)], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, errors="replace")
    present = False
    needle = "'" + factory_class + "'"
    for line in process.stdout:
        if needle in line:
            present = True
            break
    # Drain remaining output so the child cannot block on a full pipe.
    if process.stdout:
        for _line in process.stdout:
            pass
    stderr = process.stderr.read()
    code = process.wait()
    process.stdout.close()
    process.stderr.close()
    if code:
        raise RuntimeError(f"dexdump framework string scan failed ({code}): {stderr.strip()}")
    return present


def verify(apk, *, aapt, dexdump, expected_package="com.android.webview",
           factory_class=DEFAULT_FACTORY, framework_inventory=DEFAULT_INVENTORY,
           framework_jar=DEFAULT_FRAMEWORK_JAR):
    apk = pathlib.Path(apk).resolve()
    inventory_file = pathlib.Path(framework_inventory)
    inventory = json.loads(inventory_file.read_text())
    badging = run([aapt, "dump", "badging", str(apk)])
    package = parse_badging_package(badging)
    manifest = run([aapt, "dump", "xmltree", str(apk), "AndroidManifest.xml"])
    library_meta = parse_webview_library_metadata(manifest)
    dex_classes, webkit_classes = extract_dex_classes(apk, dexdump, factory_class)
    factory_descriptor = "L" + factory_class.replace(".", "/") + ";"
    factory_methods = dex_classes.get(factory_descriptor, [])
    factory_methods = [method for method in factory_methods if method["name"] == FACTORY_METHOD]
    exact_factory = [method for method in factory_methods
                     if method["descriptor"] == FACTORY_DESCRIPTOR
                     and "PUBLIC" in method["access"] and "STATIC" in method["access"]]
    libraries = native_inventory(apk)
    matching_libraries = [library for library in libraries if library["filename"] == library_meta]
    framework = inventory.get("framework", {})
    framework_file = pathlib.Path(framework_jar)
    framework_hash = hashlib.sha256(framework_file.read_bytes()).hexdigest() if framework_file.is_file() else None
    factory_in_framework = framework_factory_string_present(framework_file, dexdump, factory_class)
    framework_classes = inventory.get("extraction", {}).get("classes", {})
    api_present = ("android.webkit.WebViewDelegate" in framework_classes
                   and "android.webkit.WebViewFactoryProvider" in framework_classes)
    checks = {
        "package_name": {"passed": package == expected_package, "expected": expected_package, "actual": package},
        "factory_class_present": {"passed": bool(factory_methods), "class": factory_class},
        "factory_method_signature": {"passed": bool(exact_factory), "name": FACTORY_METHOD,
                                     "descriptor": FACTORY_DESCRIPTOR, "methods": factory_methods},
        "webview_library_metadata_present": {"passed": bool(library_meta), "key": WEBVIEW_LIBRARY_META,
                                               "value": library_meta},
        "webview_library_metadata_matches_native": {"passed": bool(library_meta and matching_libraries),
                                                     "matchingLibraries": matching_libraries,
                                                     "nativeLibraries": libraries},
        "no_android_webkit_dex_stubs": {"passed": not webkit_classes, "classes": webkit_classes},
        "factory_class_matches_framework_dex": {"passed": factory_in_framework,
                                                   "class": factory_class,
                                                   "source": "captured framework DEX string table via dexdump -s"},
        "framework_inventory_provenance": {"passed": api_present and framework_hash == framework.get("sha256"),
                                             "fingerprint": inventory.get("device", {}).get("fingerprint"),
                                             "frameworkSha256": framework.get("sha256"),
                                             "pulledFrameworkSha256": framework_hash,
                                             "apiInterfacesPresent": api_present},
    }
    return {"schemaVersion": 1, "status": "passed" if all(check["passed"] for check in checks.values()) else "failed",
            "apk": {"path": str(apk), "sha256": hashlib.sha256(apk.read_bytes()).hexdigest()},
            "frameworkInventory": str(inventory_file), "expectedFactoryClass": factory_class,
            "factoryContract": {"method": FACTORY_METHOD, "descriptor": FACTORY_DESCRIPTOR},
            "capability": "APK structure and factory ABI check only; does not instantiate or select a provider",
            "checks": checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=pathlib.Path)
    parser.add_argument("--package", default="com.android.webview")
    parser.add_argument("--factory-class", default=DEFAULT_FACTORY,
                        help="Framework factory class name; default is from captured API 33 framework")
    parser.add_argument("--framework-inventory", type=pathlib.Path, default=DEFAULT_INVENTORY)
    parser.add_argument("--framework-jar", type=pathlib.Path, default=DEFAULT_FRAMEWORK_JAR,
                        help="Pulled framework.jar whose hash and DEX strings are verified")
    parser.add_argument("--aapt")
    parser.add_argument("--dexdump")
    parser.add_argument("--report", type=pathlib.Path, help="Also write JSON report to this path")
    args = parser.parse_args()
    try:
        report = verify(args.apk, aapt=resolve_tool("aapt", args.aapt),
                        dexdump=resolve_tool("dexdump", args.dexdump), expected_package=args.package,
                        factory_class=args.factory_class, framework_inventory=args.framework_inventory,
                        framework_jar=args.framework_jar)
    except (OSError, RuntimeError, subprocess.TimeoutExpired, zipfile.BadZipFile, json.JSONDecodeError) as error:
        report = {"schemaVersion": 1, "status": "failed", "error": str(error),
                  "apk": str(args.apk), "capability": "APK structure verification did not complete"}
    serialized = json.dumps(report, indent=2)
    print(serialized)
    if args.report:
        args.report.write_text(serialized + "\n")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
