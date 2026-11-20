#!/usr/bin/env python3
"""Read-only inspection of a Gecko probe's process/isolated-service ownership."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys


def adb(serial: str, *args: str) -> str:
    result = subprocess.run(
        ["adb", "-s", serial, *args], capture_output=True, text=True, timeout=30
    )
    if result.returncode:
        raise RuntimeError(f"adb {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def package_uid(serial: str, package: str) -> int:
    listing = adb(serial, "shell", "pm", "list", "packages", "-U", package)
    for line in listing.splitlines():
        if line.startswith(f"package:{package} "):
            match = re.search(r"\buid:(\d+)\b", line)
            if match:
                return int(match.group(1))
    raise RuntimeError(f"Could not resolve installed package UID for {package}")


def parse_processes(text: str) -> list[dict[str, object]]:
    lines = text.splitlines()
    if not lines:
        return []
    header = lines[0].split()
    indexes = {name: header.index(name) for name in ("USER", "UID", "PID", "PPID", "NAME") if name in header}
    required = {"UID", "PID", "PPID", "NAME"}
    if not required.issubset(indexes):
        raise RuntimeError(f"Unexpected ps output header: {lines[0]}")
    processes = []
    for line in lines[1:]:
        fields = line.split(None, len(header) - 1)
        if len(fields) < len(header):
            continue
        try:
            process = {
                "uid": int(fields[indexes["UID"]]),
                "pid": int(fields[indexes["PID"]]),
                "ppid": int(fields[indexes["PPID"]]),
                "name": fields[indexes["NAME"]],
            }
            if "USER" in indexes:
                process["user"] = fields[indexes["USER"]]
            processes.append(process)
        except (ValueError, IndexError):
            continue
    return processes


def android_app_id(uid: int) -> int:
    # Android's per-user UID layout stores the app ID in the low five decimal digits.
    return uid % 100_000


def extract_isolated_services(dump: str, package: str) -> list[dict[str, object]]:
    """Read client-owned isolatedTab ServiceRecords and their hosting ProcessRecords."""
    starts = list(re.finditer(r"(?m)^\s*\* ServiceRecord\{([^\n]+)", dump))
    records = []
    service_class = "org.mozilla.gecko.process.GeckoChildProcessServices$isolatedTab0"
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(dump)
        block = dump[match.start():end]
        header = match.group(1)
        component = f"{package}/{service_class}"
        if component not in header:
            continue
        package_name = re.search(r"(?m)^\s*packageName=([^\s]+)", block)
        caller_package = re.search(r"(?m)^\s*recentCallingPackage=([^\s]+)", block)
        caller_uid = re.search(r"(?m)^\s*recentCallingUid=(\d+)", block)
        process_records = []
        for process_match in re.finditer(
            r"(?m)^\s*(?:app|isolationHostProc)=ProcessRecord\{"
            r"[0-9a-fA-F]+\s+(\d+):([^/\s]+)/([^}]+)\}", block
        ):
            process_records.append({
                "pid": int(process_match.group(1)),
                "processName": process_match.group(2),
                "uidTag": process_match.group(3),
            })
        # app and isolationHostProc often reference the same ProcessRecord.
        unique_processes = {record["pid"]: record for record in process_records}
        records.append({
            "serviceRecord": header.strip(),
            "packageName": package_name.group(1) if package_name else None,
            "recentCallingPackage": caller_package.group(1) if caller_package else None,
            "recentCallingUid": int(caller_uid.group(1)) if caller_uid else None,
            "processes": list(unique_processes.values()),
        })
    return records


def classify_processes(
    package: str,
    parent_uid: int,
    processes: list[dict[str, object]],
    service_dump: str,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    host_processes = [
        dict(process) for process in processes
        if process["name"] == package or str(process["name"]).startswith(package + ":")
    ]
    process_by_pid = {int(process["pid"]): process for process in processes}
    related_by_pid = {int(process["pid"]): process for process in host_processes}
    for process in host_processes:
        uid = int(process["uid"])
        app_id = android_app_id(uid)
        process["isolatedUidRange"] = 99_000 <= app_id <= 99_999
        process["matchesHostAppUid"] = uid == parent_uid

    isolated_children = []
    for service in extract_isolated_services(service_dump, package):
        attributed = (
            service["packageName"] == package
            and service["recentCallingPackage"] == package
            and service["recentCallingUid"] == parent_uid
        )
        for service_process in service["processes"]:
            ps_process = process_by_pid.get(int(service_process["pid"]))
            if ps_process is None:
                continue
            process = dict(ps_process)
            app_id = android_app_id(int(process["uid"]))
            process.update({
                "servicePackage": service["packageName"],
                "serviceCallerPackage": service["recentCallingPackage"],
                "serviceCallerUid": service["recentCallingUid"],
                "serviceProcessName": service_process["processName"],
                "serviceUidTag": service_process["uidTag"],
                "isolatedUidRange": 99_000 <= app_id <= 99_999,
                "matchesHostAppUid": int(process["uid"]) == parent_uid,
                "attributedToClient": attributed,
            })
            related_by_pid[int(process["pid"])] = process
            if process["isolatedUidRange"] and attributed:
                isolated_children.append(process)
    related = list(related_by_pid.values())
    return related, isolated_children


def inspect(serial: str, package: str) -> dict[str, object]:
    parent_uid = package_uid(serial, package)
    ps = adb(serial, "shell", "ps", "-A", "-o", "USER,UID,PID,PPID,NAME")
    all_processes = parse_processes(ps)
    services = adb(serial, "shell", "dumpsys", "activity", "services", package)
    related, isolated_children = classify_processes(package, parent_uid, all_processes, services)
    service_mentions = [
        line.strip() for line in services.splitlines()
        if "isolatedTab" in line or "ProcessRecord{" in line or "ServiceRecord{" in line
    ]
    return {
        "package": package,
        "parentUid": parent_uid,
        "relatedProcesses": related,
        "isolatedContentChildren": isolated_children,
        "isolatedContentChildObserved": bool(isolated_children),
        "isolatedContentChildAttributedToClient": bool(isolated_children),
        "serviceProcessEvidence": service_mentions,
        "serviceDump": services,
        "interpretation": (
            "ActivityManager links each externalhost ServiceRecord to a provider-prefixed "
            "ProcessRecord. The inspector matches that PID against ps, verifies its isolated "
            "UID, and checks the service's client package and UID attribution."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", required=True, help="Authorized Waydroid ADB serial")
    parser.add_argument("--package", action="append", required=True,
                        help="Probe package to inspect; repeat for separate held runs")
    args = parser.parse_args()
    device = adb(args.serial, "shell", "getprop", "ro.product.device").strip()
    if not device.startswith("waydroid"):
        raise RuntimeError(f"Refusing non-Waydroid device {device!r}")
    if adb(args.serial, "shell", "getprop", "sys.boot_completed").strip() != "1":
        raise RuntimeError("Android has not completed boot")
    reports = [inspect(args.serial, package) for package in args.package]
    print(json.dumps({"device": device, "reports": reports}, indent=2))
    return 0 if all(report["isolatedContentChildObserved"] for report in reports) else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(2)
