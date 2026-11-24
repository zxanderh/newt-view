#!/usr/bin/env python3
"""Generate compile-only WebView provider ABI stubs from a captured framework inventory."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INVENTORY = ROOT / "artifacts/platform-inventory-20261031-111308-644139/inventory.json"
DEFAULT_FRAMEWORK = DEFAULT_INVENTORY.parent / "framework.jar"
DEFAULT_OUTPUT = ROOT / "platform-api/build/generated/webview-provider-api33.jar"
PHONE_API37_OUTPUT = ROOT / "platform-api/build/generated-phone/webview-provider-api37.jar"
PHONE_FRAMEWORK_SHA256 = "3f43f2189486bbf65d81ce7d913b1531e2343e768b3e511a7cf4e189616a6f9d"
CORE_ABIS = (
    "android.webkit.WebViewFactoryProvider",
    "android.webkit.WebViewFactoryProvider$Statics",
    "android.webkit.WebViewProvider",
    "android.webkit.WebViewProvider$ViewDelegate",
    "android.webkit.WebViewProvider$ScrollDelegate",
    "android.webkit.WebViewDelegate",
)
DEX_ONLY_TYPES = (
    "Landroid/webkit/WebResourceError;",
    "Landroid/webkit/SslErrorHandler;",
    "Landroid/webkit/HttpAuthHandler;",
    "Landroid/webkit/WebStorage;",
    "Landroid/webkit/WebStorage$Origin;",
    "Landroid/webkit/WebView$PrivateAccess;",
    "Landroid/webkit/WebViewDelegate$OnTraceEnabledChangeListener;",
    "Landroid/webkit/WebViewFactory$StartupTimestamps;",
)
PHONE_API37_DEX_ONLY_TYPES = ("Landroid/webkit/SelectionActionMenuClient;",)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize_inventory(inventory: dict) -> dict:
    """Normalize the original Waydroid capture and the separately captured phone ABI."""
    def checked_classes(classes: object) -> dict:
        if not isinstance(classes, dict):
            raise ValueError("Inventory classes must be an object")
        missing = [name for name in CORE_ABIS if name not in classes
                   or not isinstance(classes[name], dict) or not classes[name].get("present")]
        if missing:
            raise ValueError(f"Inventory is missing required provider ABI classes: {missing}")
        return classes

    if not isinstance(inventory, dict):
        raise ValueError("Inventory root must be an object")
    if "framework" in inventory and "extraction" in inventory:
        framework = inventory["framework"]
        device = inventory.get("device", {})
        extraction = inventory["extraction"]
        if not isinstance(framework, dict) or not isinstance(extraction, dict):
            raise ValueError("API33 inventory has invalid framework or extraction metadata")
        if framework.get("hashes_match") is not True:
            raise ValueError("API33 framework capture hashes do not match")
        if str(device.get("api_level", "")) != "33":
            raise ValueError("The legacy Waydroid inventory must describe API 33")
        return {
            "kind": "api33",
            "api_level": str(device.get("api_level", "")),
            "fingerprint": device.get("fingerprint", ""),
            "framework_sha256": framework.get("sha256", ""),
            "classes": checked_classes(extraction.get("classes")),
            "dexdump": extraction.get("tool"),
            "capture_scope": inventory.get("notes", ""),
        }
    if "frameworkSha256" in inventory and "hashesMatch" in inventory and "classes" in inventory:
        device = inventory.get("device", {})
        if not isinstance(device, dict):
            raise ValueError("Phone inventory has invalid device or classes metadata")
        if inventory.get("hashesMatch") is not True:
            raise ValueError("Phone framework capture hashes do not match")
        api_level = str(device.get("ro.build.version.sdk", ""))
        if api_level != "37":
            raise ValueError(f"Phone inventory must describe API 37, got {api_level or 'missing'}")
        framework_sha = inventory.get("frameworkSha256")
        if framework_sha != PHONE_FRAMEWORK_SHA256:
            raise ValueError(f"Phone inventory framework SHA-256 is not the pinned API37 capture: {framework_sha}")
        return {
            "kind": "phone-api37",
            "api_level": api_level,
            "fingerprint": device.get("ro.build.fingerprint", ""),
            "framework_sha256": framework_sha,
            "classes": checked_classes(inventory["classes"]),
            "dexdump": None,
            "capture_scope": inventory.get("scope", ""),
        }
    raise ValueError("Unrecognized platform inventory schema")


def validate_android_jar_api(android_jar: Path, api_level: str, inventory_kind: str) -> None:
    expected = f"android-{api_level}"
    parent = android_jar.parent.name
    if inventory_kind == "phone-api37":
        matched = re.fullmatch(r"android-(37)(?:\.\d+)?", parent) is not None
    else:
        matched = parent == expected
    if not matched:
        raise SystemExit(f"Expected API {api_level} android.jar under {expected}, got {android_jar}")


def validate_phone_api37_invocation(inventory_kind: str, inventory_arg: Path | None,
                                   framework_arg: Path | None, output_arg: Path | None) -> None:
    if inventory_kind != "phone-api37":
        return
    if inventory_arg is None or framework_arg is None or output_arg is None:
        raise SystemExit("API37 generation requires explicit --inventory, --framework-jar, and --output")
    if output_arg.resolve() != PHONE_API37_OUTPUT.resolve():
        raise SystemExit(f"API37 stubs must be written to {PHONE_API37_OUTPUT}")

def javac_executable() -> Path:
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        candidate = Path(java_home) / "bin" / ("javac.exe" if os.name == "nt" else "javac")
        if not candidate.is_file():
            raise SystemExit(f"JAVA_HOME does not contain javac: {candidate}")
        return candidate
    executable = shutil.which("javac")
    if not executable:
        raise SystemExit("Could not find javac; set JAVA_HOME to the repository build JDK")
    return Path(executable)


def parse_method_descriptor(descriptor: str) -> tuple[list[str], str]:
    if not descriptor.startswith("(") or ")" not in descriptor:
        raise ValueError(f"Invalid method descriptor: {descriptor}")
    close = descriptor.index(")")
    args: list[str] = []
    cursor = 1
    while cursor < close:
        typename, cursor = parse_type_descriptor(descriptor, cursor)
        args.append(typename)
    result, end = parse_type_descriptor(descriptor, close + 1)
    if end != len(descriptor):
        raise ValueError(f"Trailing text in descriptor: {descriptor}")
    return args, result


def parse_type_descriptor(descriptor: str, cursor: int) -> tuple[str, int]:
    arrays = 0
    while descriptor[cursor] == "[":
        arrays += 1
        cursor += 1
    code = descriptor[cursor]
    primitive = {
        "V": "void", "Z": "boolean", "B": "byte", "C": "char", "S": "short",
        "I": "int", "J": "long", "F": "float", "D": "double",
    }
    if code in primitive:
        result, cursor = primitive[code], cursor + 1
    elif code == "L":
        end = descriptor.index(";", cursor)
        result = descriptor[cursor + 1:end].replace("/", ".").replace("$", ".")
        cursor = end + 1
    else:
        raise ValueError(f"Unsupported type descriptor: {descriptor[cursor:]}")
    if arrays:
        if result == "void":
            raise ValueError("Array of void in descriptor")
        result += "[]" * arrays
    return result, cursor


def default_return(java_type: str) -> str:
    if java_type == "void":
        return "return;"
    if java_type == "boolean":
        return "return false;"
    if java_type == "char":
        return "return '\0';"
    if java_type in ("byte", "short", "int"):
        return "return 0;"
    if java_type == "long":
        return "return 0L;"
    if java_type == "float":
        return "return 0f;"
    if java_type == "double":
        return "return 0d;"
    return "return null;"


def visibility(access: str) -> str:
    if "PUBLIC" in access:
        return "public "
    if "PROTECTED" in access:
        return "protected "
    if "PRIVATE" in access:
        return "private "
    return ""


def method_source(method: dict, *, owner: str, interface: bool) -> str | None:
    name = method["name"]
    access = method.get("access", "")
    if name == "<clinit>" or name.startswith("access$"):
        return None
    args, result = parse_method_descriptor(method["descriptor"])
    params = ", ".join(f"{kind} arg{index}" for index, kind in enumerate(args))
    flags = access
    if name == "<init>":
        return f"    {visibility(flags)}{owner}({params}) {{}}"
    modifiers = visibility(flags)
    if "STATIC" in flags:
        modifiers += "static "
    if "FINAL" in flags and not interface:
        modifiers += "final "
    method_name = name
    if interface and "ABSTRACT" not in flags:
        default_mod = "static " if "STATIC" in flags else "default "
        return (
            f"    {visibility(flags)}{default_mod}{result} {method_name}({params}) "
            f"{{ {default_return(result)} }}"
        )
    if interface or "ABSTRACT" in flags:
        if not interface:
            modifiers += "abstract "
        return f"    {modifiers}{result} {method_name}({params});"
    return f"    {modifiers}{result} {method_name}({params}) {{ {default_return(result)} }}"


def dex_class_methods(dexdump: Path, framework: Path, wanted: set[str]) -> dict[str, dict]:
    command = [str(dexdump), "-f", str(framework)]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="latin1")
    assert process.stdout is not None
    found: dict[str, dict] = {}
    current: dict | None = None
    methods_started = False
    method: dict | None = None

    def finish_method() -> None:
        nonlocal method
        if current is not None and method and {"name", "descriptor", "access"} <= method.keys():
            current["methods"].append(method)
        method = None

    try:
        for line in process.stdout:
            match = re.search(r"Class descriptor\s*:\s*'([^']+)'", line)
            if match:
                finish_method()
                if current is not None and wanted <= found.keys():
                    break
                descriptor = match.group(1)
                if descriptor in wanted:
                    current = {"methods": [], "access": ""}
                    found[descriptor] = current
                    methods_started = False
                else:
                    current = None
                continue
            if current is None:
                continue
            if "Access flags" in line and not current["access"]:
                current["access"] = line.split(":", 1)[1].strip()
            if "Direct methods" in line or "Virtual methods" in line:
                methods_started = True
                continue
            if not methods_started:
                continue
            if re.search(r"#\d+\s*:\s*\(in ", line):
                finish_method()
                method = {}
                continue
            if method is None:
                continue
            field = re.search(r"^\s*(name|type)\s*:\s*'([^']*)'", line)
            if field:
                key = {"name": "name", "type": "descriptor"}[field.group(1)]
                method[key] = field.group(2)
            access = re.search(r"^\s*access\s*:\s*(0x[0-9a-fA-F]+(?:\s+\([^)]*\))?)", line)
            if access:
                method["access"] = access.group(1)
        finish_method()
        if process.poll() is None:
            process.terminate()
        stderr = process.stderr.read() if process.stderr else ""
        code = process.wait()
        if code not in (0, -15) and not wanted <= found.keys():
            raise RuntimeError(f"dexdump failed ({code}): {stderr[-2000:]}")
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait()
    missing = wanted - found.keys()
    if missing:
        raise ValueError(f"Captured framework DEX lacks required hidden types: {sorted(missing)}")
    return found


def render_interface(top: dict, nested: list[tuple[str, dict]]) -> str:
    parts = ["package android.webkit;", "", f"public interface {top['simple_name']} {{"]
    for method in top["methods"]:
        rendered = method_source(method, owner=top["simple_name"], interface=True)
        if rendered:
            parts.append(rendered)
    for nested_name, nested_class in nested:
        parts.append("")
        parts.append(f"    interface {nested_name} {{")
        for method in nested_class["methods"]:
            rendered = method_source(method, owner=nested_name, interface=True)
            if rendered:
                parts.append(rendered)
        parts.append("    }")
    parts.append("}")
    return "\n".join(parts) + "\n"


def render_class(top: dict, nested: list[tuple[str, dict, bool]]) -> str:
    abstract_modifier = "abstract " if "ABSTRACT" in top.get("class_access", "") else ""
    parts = ["package android.webkit;", "", f"public {abstract_modifier}class {top['simple_name']} {{"]
    for method in top["methods"]:
        rendered = method_source(method, owner=top["simple_name"], interface=False)
        if rendered:
            parts.append(rendered)
    for nested_name, nested_class, is_interface in nested:
        parts.append("")
        kind = "interface" if is_interface else "class"
        modifier = "static " if not is_interface else ""
        parts.append(f"    public {modifier}{kind} {nested_name} {{")
        for method in nested_class["methods"]:
            rendered = method_source(method, owner=nested_name, interface=is_interface)
            if rendered:
                parts.append(rendered)
        parts.append("    }")
    parts.append("}")
    return "\n".join(parts) + "\n"


def render_private_access(methods: list[dict]) -> str:
    name = "WebView$PrivateAccess"
    parts = ["package android.webkit;", "", f"public class {name} {{"]
    for method in methods:
        if method["name"] == "<init>":
            rendered = method_source(method, owner=name, interface=False)
        else:
            rendered = method_source(method, owner=name, interface=False)
        if rendered:
            parts.append(rendered)
    parts.append("}")
    return "\n".join(parts) + "\n"


def add_utf8(cp: list, text: str, indexes: dict[str, int]) -> int:
    if text in indexes:
        return indexes[text]
    encoded = text.encode("utf-8")
    cp.append(b"\x01" + struct.pack(">H", len(encoded)) + encoded)
    index = len(cp)
    indexes[text] = index
    return index


def add_class(cp: list, name: str, indexes: dict[str, int]) -> int:
    if name in indexes:
        return indexes[name]
    name_index = add_utf8(cp, name, indexes)
    cp.append(b"\x07" + struct.pack(">H", name_index))
    index = len(cp)
    indexes[name] = index
    return index


def patch_inner_class_attribute(class_bytes: bytes, inner_binary_name: str, inner_name: str, access: int) -> bytes:
    if class_bytes[:4] != b"\xca\xfe\xba\xbe":
        raise ValueError("Input is not a Java class file")
    original_cp_count = struct.unpack_from(">H", class_bytes, 8)[0]
    cp_end = 10
    utf8_indexes: dict[str, int] = {}
    class_name_indexes: dict[int, str] = {}
    class_indexes: dict[str, int] = {}
    index = 1
    while index < original_cp_count:
        start = cp_end
        tag = class_bytes[cp_end]
        cp_end += 1
        if tag == 1:
            size = struct.unpack_from(">H", class_bytes, cp_end)[0]
            cp_end += 2
            raw = class_bytes[cp_end:cp_end + size]
            cp_end += size
            value = raw.decode("utf-8", errors="replace")
            utf8_indexes[value] = index
        elif tag in (3, 4):
            cp_end += 4
        elif tag in (5, 6):
            cp_end += 8
            index += 2
            continue
        elif tag in (7, 8, 16, 19, 20):
            ref = struct.unpack_from(">H", class_bytes, cp_end)[0]
            cp_end += 2
            if tag == 7:
                class_name_indexes[index] = ref
        elif tag in (9, 10, 11, 12, 17, 18):
            cp_end += 4
        elif tag == 15:
            cp_end += 3
        else:
            raise ValueError(f"Unknown class constant pool tag {tag}")
        index += 1

    for class_index, name_index in class_name_indexes.items():
        class_name = next((name for name, cp_index in utf8_indexes.items() if cp_index == name_index), None)
        if class_name is not None:
            class_indexes[class_name] = class_index

    additions: list[bytes] = []
    next_index = original_cp_count

    def add_utf8(value: str) -> int:
        nonlocal next_index
        if value in utf8_indexes:
            return utf8_indexes[value]
        encoded = value.encode("utf-8")
        additions.append(b"\x01" + struct.pack(">H", len(encoded)) + encoded)
        utf8_indexes[value] = next_index
        next_index += 1
        return utf8_indexes[value]

    def add_class(name: str) -> int:
        nonlocal next_index
        if name in class_indexes:
            return class_indexes[name]
        name_index = add_utf8(name)
        additions.append(b"\x07" + struct.pack(">H", name_index))
        class_indexes[name] = next_index
        next_index += 1
        return class_indexes[name]

    access_offset = cp_end
    this_class_index = struct.unpack_from(">H", class_bytes, access_offset + 2)[0]
    outer_name = next((name for name, cp_index in class_indexes.items() if cp_index == this_class_index), None)
    if outer_name != "android/webkit/WebView":
        raise ValueError(f"Expected android/webkit/WebView class, got {outer_name}")

    inner_class_index = add_class(inner_binary_name)
    inner_name_index = add_utf8(inner_name)
    attr_name_index = add_utf8("InnerClasses")
    inner_record = struct.pack(">HHHH", inner_class_index, this_class_index, inner_name_index, access)

    # Locate class-level attributes after fields and methods.
    cursor = cp_end + 6
    interfaces = struct.unpack_from(">H", class_bytes, cursor)[0]
    cursor += 2 + 2 * interfaces

    def skip_members(offset: int) -> int:
        count = struct.unpack_from(">H", class_bytes, offset)[0]
        offset += 2
        for _ in range(count):
            offset += 6
            attr_count = struct.unpack_from(">H", class_bytes, offset)[0]
            offset += 2
            for _ in range(attr_count):
                length = struct.unpack_from(">I", class_bytes, offset + 2)[0]
                offset += 6 + length
        return offset

    cursor = skip_members(cursor)
    cursor = skip_members(cursor)
    attr_count_offset = cursor
    attr_count = struct.unpack_from(">H", class_bytes, cursor)[0]
    cursor += 2
    attributes: list[tuple[int, bytes]] = []
    for _ in range(attr_count):
        name_index, length = struct.unpack_from(">HI", class_bytes, cursor)
        data = class_bytes[cursor + 6:cursor + 6 + length]
        attributes.append((name_index, data))
        cursor += 6 + length
    if cursor != len(class_bytes):
        raise ValueError("Could not parse class-level attributes")

    updated = False
    rebuilt_attrs: list[tuple[int, bytes]] = []
    for name_index, data in attributes:
        if name_index == attr_name_index:
            count = struct.unpack_from(">H", data, 0)[0]
            entries = [data[2 + i * 8:2 + (i + 1) * 8] for i in range(count)]
            if any(entry[:2] == struct.pack(">H", inner_class_index) for entry in entries):
                return class_bytes
            rebuilt_attrs.append((name_index, struct.pack(">H", count + 1) + b"".join(entries) + inner_record))
            updated = True
        else:
            rebuilt_attrs.append((name_index, data))
    if not updated:
        rebuilt_attrs.append((attr_name_index, struct.pack(">H", 1) + inner_record))

    original_cp = class_bytes[10:cp_end]
    original_rest = class_bytes[cp_end:attr_count_offset]
    result = (
        class_bytes[:8]
        + struct.pack(">H", next_index)
        + original_cp
        + b"".join(additions)
        + original_rest
        + struct.pack(">H", len(rebuilt_attrs))
    )
    for name_index, data in rebuilt_attrs:
        result += struct.pack(">HI", name_index, len(data)) + data
    return result

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--framework-jar", type=Path)
    parser.add_argument("--android-jar", type=Path, required=True, help="Public SDK android.jar used for compilation")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--dexdump", type=Path, help="Defaults to the tool recorded by the inventory")
    args = parser.parse_args()

    inventory_path = args.inventory or DEFAULT_INVENTORY
    framework_path = args.framework_jar or DEFAULT_FRAMEWORK
    inventory = json.loads(inventory_path.read_text())
    try:
        normalized = normalize_inventory(inventory)
    except ValueError as error:
        raise SystemExit(f"Invalid platform inventory: {error}") from error
    if normalized["kind"] == "phone-api37":
        validate_phone_api37_invocation(normalized["kind"], args.inventory, args.framework_jar, args.output)
        output_path = args.output
    else:
        output_path = args.output or DEFAULT_OUTPUT
    expected_framework_sha = normalized["framework_sha256"]
    actual_framework_sha = sha256(framework_path)
    if actual_framework_sha != expected_framework_sha:
        raise SystemExit(f"Framework capture SHA-256 mismatch: expected {expected_framework_sha}, got {actual_framework_sha}")
    if not args.android_jar.is_file():
        raise SystemExit(f"Missing public Android SDK JAR: {args.android_jar}")
    validate_android_jar_api(args.android_jar, normalized["api_level"], normalized["kind"])
    recorded_dexdump = normalized["dexdump"]
    dexdump = args.dexdump or (Path(recorded_dexdump) if recorded_dexdump else None)
    if dexdump is None:
        raise SystemExit("This inventory has no recorded dexdump path; pass --dexdump explicitly")
    if not dexdump.is_file():
        raise SystemExit(f"Missing dexdump: {dexdump}")

    classes = normalized["classes"]
    missing = [name for name in CORE_ABIS if name not in classes or not classes[name].get("present")]
    if missing:
        raise SystemExit(f"Inventory is missing required provider ABI classes: {missing}")
    with zipfile.ZipFile(args.android_jar) as android_zip:
        android_entries = set(android_zip.namelist())
    missing_inventory_types = set()
    dex_only_descriptors = set(DEX_ONLY_TYPES)
    if normalized["kind"] == "phone-api37":
        dex_only_descriptors.update(PHONE_API37_DEX_ONLY_TYPES)
    dex_only_names = {item.removeprefix("L").removesuffix(";") for item in dex_only_descriptors}
    for abi_name in CORE_ABIS:
        for method in classes[abi_name]["methods"]:
            for descriptor_type in re.findall(r"L([^;]+);", method["descriptor"]):
                if descriptor_type.startswith("android/webkit/") and "$" not in descriptor_type and descriptor_type + ".class" not in android_entries:
                    if descriptor_type in dex_only_names:
                        continue
                    qualified = descriptor_type.replace("/", ".")
                    if qualified not in classes:
                        raise SystemExit(f"Missing stub metadata for referenced hidden type {qualified}")
                    if qualified not in CORE_ABIS:
                        missing_inventory_types.add(descriptor_type)
    target_dex = dex_only_descriptors | {f"L{name};" for name in missing_inventory_types}
    dex_types = dex_class_methods(dexdump, framework_path, target_dex)

    with tempfile.TemporaryDirectory(prefix="webview-platform-stubs-") as temp:
        temp_path = Path(temp)
        sources = temp_path / "src"
        classes_out = temp_path / "classes"
        source_package = sources / "android/webkit"
        source_package.mkdir(parents=True)
        classes_out.mkdir()
        by_name = {name: classes[name] for name in CORE_ABIS}
        for name, clazz in by_name.items():
            clazz["simple_name"] = name.rsplit(".", 1)[-1]
        (source_package / "WebViewFactoryProvider.java").write_text(render_interface(
            by_name["android.webkit.WebViewFactoryProvider"],
            [("Statics", by_name["android.webkit.WebViewFactoryProvider$Statics"]) ]))
        (source_package / "WebViewProvider.java").write_text(render_interface(
            by_name["android.webkit.WebViewProvider"],
            [("ViewDelegate", by_name["android.webkit.WebViewProvider$ViewDelegate"]),
             ("ScrollDelegate", by_name["android.webkit.WebViewProvider$ScrollDelegate"]) ]))
        delegate = by_name["android.webkit.WebViewDelegate"]
        listener_methods = dex_types["Landroid/webkit/WebViewDelegate$OnTraceEnabledChangeListener;"]["methods"]
        # The listener is an interface nested in the captured WebViewDelegate class.
        listener = {"methods": listener_methods}
        (source_package / "WebViewDelegate.java").write_text(render_class(delegate, [("OnTraceEnabledChangeListener", listener, True)]))
        factory_timestamps = dex_types["Landroid/webkit/WebViewFactory$StartupTimestamps;"]
        (source_package / "WebViewFactory.java").write_text(render_class(
            {"simple_name": "WebViewFactory", "methods": []},
            [("StartupTimestamps", factory_timestamps, False)]))
        (source_package / "WebView$PrivateAccess.java").write_text(render_private_access(
            dex_types["Landroid/webkit/WebView$PrivateAccess;"]["methods"]))
        resource_error = dex_types["Landroid/webkit/WebResourceError;"]
        (source_package / "WebResourceError.java").write_text(render_class({
            "simple_name": "WebResourceError", "class_access": resource_error["access"],
            "methods": resource_error["methods"],
        }, []))
        for name in ("SslErrorHandler", "HttpAuthHandler"):
            handler = dex_types[f"Landroid/webkit/{name};"]
            methods = "\n".join(
                rendered for method in handler["methods"]
                if (rendered := method_source(method, owner=name, interface=False))
            )
            (source_package / f"{name}.java").write_text(
                "package android.webkit;\n\n"
                f"public class {name} extends android.os.Handler {{\n"
                f"{methods}\n"
                "}\n"
            )
        storage = dex_types["Landroid/webkit/WebStorage;"]
        storage_origin = dex_types["Landroid/webkit/WebStorage$Origin;"]
        (source_package / "WebStorage.java").write_text(render_class({
            "simple_name": "WebStorage", "class_access": storage["access"],
            "methods": storage["methods"],
        }, [("Origin", storage_origin, False)]))
        if normalized["kind"] == "phone-api37":
            selection_client = dex_types["Landroid/webkit/SelectionActionMenuClient;"]
            selection_class = {"simple_name": "SelectionActionMenuClient",
                               "class_access": selection_client["access"],
                               "methods": selection_client["methods"]}
            if "INTERFACE" in selection_client["access"]:
                selection_source = render_interface(selection_class, [])
            else:
                selection_source = render_class(selection_class, [])
            (source_package / "SelectionActionMenuClient.java").write_text(selection_source)
        for descriptor_type in sorted(missing_inventory_types):
            qualified_name = descriptor_type.replace("/", ".").replace("$", ".")
            if "$" in descriptor_type:
                # Nested types from the inventory are supplied by their generated parent source.
                continue
            clazz = classes[qualified_name]
            simple_name = qualified_name.rsplit(".", 1)[-1]
            clazz["simple_name"] = simple_name
            clazz["class_access"] = dex_types[f"L{descriptor_type};"]["access"]
            is_interface = "INTERFACE" in dex_types[f"L{descriptor_type};"]["access"]
            if is_interface:
                source = render_interface(clazz, [])
            else:
                source = render_class(clazz, [])
            (source_package / f"{simple_name}.java").write_text(source)

        with zipfile.ZipFile(args.android_jar) as android_zip:
            webview_class_name = "android/webkit/WebView.class"
            webview_bytes = android_zip.read(webview_class_name)
        patched_webview = patch_inner_class_attribute(
            webview_bytes, "android/webkit/WebView$PrivateAccess", "PrivateAccess", 0x0001)
        webview_compile_jar = temp_path / "android-webview-compile.jar"
        with zipfile.ZipFile(webview_compile_jar, "w", zipfile.ZIP_DEFLATED) as archive:
            info = zipfile.ZipInfo(webview_class_name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, patched_webview)

        javac = javac_executable()
        compiler_version = subprocess.run([str(javac), "-version"], capture_output=True, text=True, check=True)
        javac_version = (compiler_version.stdout + compiler_version.stderr).strip()
        classpath = os.pathsep.join((str(webview_compile_jar), str(args.android_jar)))
        private_access_source = source_package / "WebView$PrivateAccess.java"
        subprocess.run([str(javac), "-source", "17", "-target", "17", "-proc:none", "-classpath", classpath,
                        "-d", str(classes_out), str(private_access_source)], check=True)
        classpath = os.pathsep.join((str(classes_out), str(webview_compile_jar), str(args.android_jar)))
        compile_order = [
            "WebResourceError.java", "SslErrorHandler.java", "HttpAuthHandler.java", "WebStorage.java", "SelectionActionMenuClient.java", "WebViewProvider.java", "PacProcessor.java", "TokenBindingService.java",
            "WebViewFactory.java", "WebViewDelegate.java", "WebViewFactoryProvider.java",
        ]
        for source_name in compile_order:
            source_file = source_package / source_name
            if source_file.exists():
                subprocess.run([str(javac), "-source", "17", "-target", "17", "-proc:none", "-classpath", classpath,
                                "-d", str(classes_out), str(source_file)], check=True)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for class_file in sorted(classes_out.rglob("*.class")):
                info = zipfile.ZipInfo(class_file.relative_to(classes_out).as_posix(), (1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, class_file.read_bytes())
            info = zipfile.ZipInfo(webview_class_name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, patched_webview)
        probe = ROOT / "platform-api/compile-probe/ProviderAbiCompileProbe.java"
        probe_out = temp_path / "probe-classes"
        probe_out.mkdir()
        subprocess.run([str(javac), "-source", "17", "-target", "17", "-proc:none", "-classpath",
                        os.pathsep.join((str(output_path), str(args.android_jar))), "-d", str(probe_out), str(probe)], check=True)

    manifest = {
        "purpose": "compile-only hidden WebView provider ABI stubs; never package at runtime",
        "source": "captured framework DEX method descriptors; not claimed to be exact AOSP source",
        "device_fingerprint": normalized["fingerprint"],
        "api_level": normalized["api_level"],
        "inventory_schema": normalized["kind"],
        "capture_scope": normalized["capture_scope"],
        "inventory_path": str(inventory_path),
        "inventory_sha256": sha256(inventory_path),
        "javac": javac_version,
        "framework_sha256": actual_framework_sha,
        "android_sdk_jar": str(args.android_jar),
        "android_sdk_jar_sha256": sha256(args.android_jar),
        "stub_jar": output_path.relative_to(ROOT).as_posix() if output_path.is_relative_to(ROOT) else str(output_path),
        "stub_jar_sha256": sha256(output_path),
        "captured_abi_types": list(CORE_ABIS) + [item.removeprefix("L").removesuffix(";").replace("/", ".")
            for item in DEX_ONLY_TYPES + (PHONE_API37_DEX_ONLY_TYPES if normalized["kind"] == "phone-api37" else ())],
        "additional_error_abi": dex_types["Landroid/webkit/WebResourceError;"],
        "additional_ssl_error_handler_abi": dex_types["Landroid/webkit/SslErrorHandler;"],
        "additional_http_auth_handler_abi": dex_types["Landroid/webkit/HttpAuthHandler;"],
        "additional_storage_abi": {
            "android.webkit.WebStorage": dex_types["Landroid/webkit/WebStorage;"],
            "android.webkit.WebStorage$Origin": dex_types["Landroid/webkit/WebStorage$Origin;"],
        },
        "compile_support_classes": [
            "android.webkit.PacProcessor",
            "android.webkit.TokenBindingService",
            "android.webkit.WebViewFactory",
            "android.webkit.WebView",
        ],
    }
    if normalized["kind"] == "phone-api37":
        manifest["additional_phone_abi"] = {
            "android.webkit.SelectionActionMenuClient": dex_types["Landroid/webkit/SelectionActionMenuClient;"]
        }
    output_path.with_suffix(output_path.suffix + ".json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Generated compile-only ABI stubs: {output_path}")
    print(f"SHA-256: {sha256(output_path)}")

if __name__ == "__main__":
    main()
