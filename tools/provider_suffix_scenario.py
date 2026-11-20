#!/usr/bin/env python3
"""Run a framework-host WebView data-suffix A/B/A storage isolation scenario."""
from __future__ import annotations

import json
import hashlib
import pathlib
import secrets
import time
import urllib.parse

import waydroid

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
DEFAULT_COMPONENT = FRAMEWORK_PACKAGE + "/.SuffixDefaultActivity"
SUFFIX_A_COMPONENT = FRAMEWORK_PACKAGE + "/.SuffixAActivity"
SUFFIX_B_COMPONENT = FRAMEWORK_PACKAGE + "/.SuffixBActivity"
SCENARIO_TIMEOUT_SECONDS = 110
PHASE_TIMEOUT_SECONDS = 30
FIXTURE_REPORT_TIMEOUT_SECONDS = 8


def suffix_plan(base_url: str, nonce: str):
    """Build A(first), B, A(again) pages using fresh per-run storage names."""
    cookie_name = f"gps_{nonce}"
    token_a, token_b = f"{nonce}-A", f"{nonce}-B"
    token_default = f"{nonce}-default"
    phases = (
        ("default-first", "default", token_default, None, DEFAULT_COMPONENT),
        ("A-first", "suffixone", token_a, None, SUFFIX_A_COMPONENT),
        ("B", "suffixtwo", token_b, None, SUFFIX_B_COMPONENT),
        ("A-again", "suffixone", token_a, token_a, SUFFIX_A_COMPONENT),
        ("default-again", "default", token_default, token_default, DEFAULT_COMPONENT),
    )
    result = []
    for label, suffix, token, expected, component in phases:
        run_id = f"{nonce}-{label}"
        query = urllib.parse.urlencode({
            "runId": run_id,
            "host": suffix,
            "cookieName": cookie_name,
            "token": token,
            "expectedCookie": "__null__" if expected is None else expected,
        })
        activity_suffix = {"default": None, "suffixone": "suffix_a", "suffixtwo": "suffix_b"}[suffix]
        result.append({"label": label, "suffix": suffix, "activity_suffix": activity_suffix,
                       "host": suffix, "component": component, "token": token,
                       "expected": expected, "cookie_name": cookie_name, "run_id": run_id,
                       "url": f"{base_url}/profile-cookie?{query}"})
    return result


def _validate_phase(plan, instrumentation, browser, expected_provider):
    problems = []
    if instrumentation.get("status") != "loaded":
        problems.append("framework suffix activity did not report loaded")
    if instrumentation.get("provider") != expected_provider:
        problems.append("instrumentation did not verify the expected WebView provider")
    if instrumentation.get("suffix") != plan["activity_suffix"]:
        problems.append("activity result suffix mismatch")
    if instrumentation.get("lateSuffixRejected") is not True:
        problems.append("activity did not confirm that late suffix changes are rejected")
    if instrumentation.get("profileConfigured") is not True:
        problems.append("activity did not confirm process-wide suffix configuration")
    if instrumentation.get("staticBeforeView") is not True:
        problems.append("activity did not confirm the static WebView call ran before construction")
    if not isinstance(browser, dict):
        problems.append("fixture received no browser state report")
    else:
        expected = plan["expected"]
        expected_origin = urllib.parse.urlsplit(plan["url"]).scheme + "://" + urllib.parse.urlsplit(plan["url"]).netloc
        if browser.get("runId") != plan["run_id"]:
            problems.append("browser report runId mismatch")
        if browser.get("host") != plan["host"]:
            problems.append("browser report host mismatch")
        if browser.get("origin") != expected_origin:
            problems.append("browser report origin mismatch")
        if browser.get("expectedCookie") != expected:
            problems.append("browser report expected-state mismatch")
        if browser.get("cookieBefore") != expected:
            problems.append("cookie does not match this suffix's expected state")
        if browser.get("writtenToken") != plan["token"] or browser.get("cookieAfter") != plan["token"]:
            problems.append("page did not write the phase token to its cookie")
        if browser.get("matches") is not True:
            problems.append("browser-side state assertion failed")
        if browser.get("online") is not True:
            problems.append("browser report did not confirm online fixture access")
    javascript_executed = (isinstance(browser, dict)
                           and browser.get("writtenToken") == plan["token"]
                           and browser.get("cookieAfter") == plan["token"])
    return {"label": plan["label"], "suffix": plan["suffix"],
            "status": "passed" if not problems else "failed", "problems": problems,
            "javascriptExecuted": javascript_executed,
            "instrumentation": instrumentation, "browser": browser}


def validate_process_identity(phases):
    """Require repeat phases to reuse the same live process for each suffix."""
    problems = []
    identities = []
    for phase in phases:
        instrumentation = phase.get("instrumentation") or {}
        pid = instrumentation.get("pid")
        uid = instrumentation.get("uid")
        name = instrumentation.get("process")
        if not isinstance(pid, int) or pid <= 0:
            problems.append(f"{phase.get('label')}: missing process PID evidence")
        if not isinstance(uid, int) or uid <= 0:
            problems.append(f"{phase.get('label')}: missing application UID evidence")
        if not isinstance(name, str) or not name.startswith(FRAMEWORK_PACKAGE):
            problems.append(f"{phase.get('label')}: process name is not the framework host")
        identities.append({"label": phase.get("label"), "pid": pid, "uid": uid, "name": name})
    uids = {identity["uid"] for identity in identities if identity["uid"] is not None}
    if len(uids) != 1 or len(identities) != 5:
        problems.append("phases did not report one consistent framework-host app UID")
    by_label = {identity["label"]: identity for identity in identities}
    same_a_pid = by_label.get("A-first", {}).get("pid") == by_label.get("A-again", {}).get("pid")
    same_default_pid = (by_label.get("default-first", {}).get("pid")
                        == by_label.get("default-again", {}).get("pid"))
    if not same_a_pid:
        problems.append("suffix A repeat did not reuse its still-running process PID")
    if not same_default_pid:
        problems.append("default repeat did not reuse its still-running process PID")
    process_pids = {name: by_label.get(label, {}).get("pid") for name, label in
                    (("default", "default-first"), ("A", "A-first"), ("B", "B"))}
    if any(pid is None for pid in process_pids.values()) or len(set(process_pids.values())) != 3:
        problems.append("default, suffix A, and suffix B did not retain distinct process PIDs")
    a_names = {identity["name"] for identity in identities if identity["label"] in ("A-first", "A-again")}
    b_names = {identity["name"] for identity in identities if identity["label"] == "B"}
    default_names = {identity["name"] for identity in identities
                     if identity["label"] in ("default-first", "default-again")}
    if len(a_names) != 1 or len(b_names) != 1 or a_names == b_names:
        problems.append("suffix A and B did not run in distinct named application processes")
    if len(default_names) != 1 or default_names & (a_names | b_names):
        problems.append("default process identity did not remain separate from suffix processes")
    return {"status": "passed" if not problems else "failed", "problems": problems,
            "sameAppUid": len(uids) == 1 and len(identities) == 5,
            "distinctSequentialProcesses": len(a_names) == 1 and len(b_names) == 1 and a_names != b_names,
            "sameAProcess": same_a_pid, "sameDefaultProcess": same_default_pid,
            "distinctDefaultAPids": process_pids["default"] != process_pids["A"],
            "distinctABPids": process_pids["A"] != process_pids["B"],
            "distinctDefaultBPids": process_pids["default"] != process_pids["B"],
            "identities": identities}


def _await_activity_result(device, item, phase_out, deadline):
    result_path = f"/sdcard/Android/data/{FRAMEWORK_PACKAGE}/files/suffix-{item['run_id']}-{item['label']}.json"
    while time.monotonic() < deadline:
        read = device.adb("shell", "cat", result_path, timeout=4, check=False)
        try:
            candidate = json.loads(read.stdout)
            if candidate.get("runId") == item["run_id"] and candidate.get("phase") == item["label"]:
                (phase_out / "suffix-activity-result.json").write_text(json.dumps(candidate, indent=2) + "\n")
                return candidate
        except (json.JSONDecodeError, TypeError):
            pass
        time.sleep(0.2)
    raise RuntimeError(f"No suffix activity result before deadline for {item['label']}")


def _launch_phase(device, item, phase_out, expected_provider, deadline, *, force_stop):
    if force_stop:
        device.force_stop(FRAMEWORK_PACKAGE)
    # Force a fresh task root for every invocation. Android may otherwise route
    # the explicit intent to the topmost Activity in another suffix's task.
    command = ["shell", "am", "start", "-W", "-f", "0x18000000", "-n", item["component"]]
    for key, value in {"probeUrl": item["url"], "expectedProvider": expected_provider,
                       "runId": item["run_id"], "phase": item["label"]}.items():
        command += ["--es", key, value]
    launch = device.adb(*command, timeout=min(20, max(1, int(deadline - time.monotonic()))), check=False)
    (phase_out / "activity-start.txt").write_text(launch.stdout + launch.stderr)
    if launch.returncode != 0 or "Error:" in launch.stdout + launch.stderr:
        raise RuntimeError("Activity launch failed: " + (launch.stdout + launch.stderr).strip())
    return _await_activity_result(device, item, phase_out, deadline)


def _concurrent_process_check(device, out, phases, expected_provider):
    """Verify the already live default/A/B host PIDs and audit candidate profile FDs."""
    try:
        ps = device.adb("shell", "ps", "-A", "-o", "UID,PID,NAME", timeout=5).stdout
        live = set()
        for line in ps.splitlines():
            fields = line.split(None, 2)
            if len(fields) == 3:
                try:
                    live.add((int(fields[0]), int(fields[1]), fields[2]))
                except ValueError:
                    continue
        by_label = {phase["label"]: phase["instrumentation"] for phase in phases}
        identities = [{"label": label, "uid": by_label[label].get("uid"),
                       "pid": by_label[label].get("pid"), "process": by_label[label].get("process")}
                      for label in ("default-first", "A-first", "B")]
        problems = []
        if len({item["uid"] for item in identities}) != 1 or any(
                not isinstance(item["uid"], int) or item["uid"] <= 0 for item in identities):
            problems.append("live default/A/B processes do not share one positive app UID")
        for identity in identities:
            if (identity["uid"], identity["pid"], identity["process"]) not in live:
                problems.append(f"{identity['label']} process was not simultaneously live in ps")
        result = {"status": "passed" if not problems else "failed", "problems": problems,
                  "identities": identities, "liveProcesses": [list(item) for item in sorted(live)]}
        if expected_provider == "com.android.webview":
            result["nativeProfileFdAudit"] = _audit_native_profile_fds(device, out, phases)
        return result
    except Exception as exc:
        return {"status": "failed", "problems": [str(exc)], "identities": []}


def _audit_native_profile_fds(device, out, phases):
    """Capture host process FDs and profile directory evidence for candidate runs."""
    expected_dirs = {
        "A-first": hashlib.sha256(b"suffix_a").hexdigest(),
        "B": hashlib.sha256(b"suffix_b").hexdigest(),
    }
    reports = []
    app_data_dirs = {}
    for phase in phases:
        label = phase["label"]
        instrumentation = phase.get("instrumentation") or {}
        pid = instrumentation.get("pid")
        app_data_dir = instrumentation.get("appDataDir")
        fd_status = instrumentation.get("fdAuditStatus", "unavailable")
        fd_paths = instrumentation.get("nativeFdPaths", [])
        fd_paths = [path for path in fd_paths if isinstance(path, str)] if isinstance(fd_paths, list) else []
        if isinstance(app_data_dir, str):
            app_data_dirs[label] = app_data_dir
        try:
            result = device.adb("shell", "run-as", FRAMEWORK_PACKAGE, "ls", "-l", f"/proc/{pid}/fd",
                                timeout=8, check=False)
            raw = result.stdout + result.stderr
            external_status = "captured" if result.returncode == 0 and not result.stderr else "unavailable"
            external_error = result.stderr.strip() or None
            external_exit = result.returncode
        except Exception as exc:
            raw = str(exc)
            external_status = "unavailable"
            external_error = str(exc)
            external_exit = None
        (out / f"profile-fds-{label}.txt").write_text(raw)
        expected_hash = expected_dirs.get(label)
        matching_native_paths = [path for path in fd_paths if expected_hash
                                 and f"/app_geckoview_profiles/{expected_hash}/" in path]
        default_paths = [path for path in fd_paths if app_data_dir and path.startswith(app_data_dir + "/")
                         and "/app_geckoview_profiles/" not in path]
        filtered = [line for line in raw.splitlines()
                    if any(token in line.lower() for token in ("sqlite", "lock", "profile", "geckoview"))]
        reports.append({"label": label, "pid": pid, "exitCode": external_exit,
                        "externalAuditStatus": external_status, "externalAuditError": external_error,
                        "filteredExternalFdPaths": filtered,
                        "nativeFdAuditStatus": fd_status, "appDataDir": app_data_dir,
                        "nativeFdPaths": fd_paths,
                        "expectedHashedProfileDirectory": expected_hash,
                        "fdPathsMatchingExpectedProfile": matching_native_paths,
                        "defaultAppDataFdPaths": default_paths,
                        "observedExpectedProfileOpen": bool(matching_native_paths) if expected_hash else None})
    profile_root = f"/data/user/0/{FRAMEWORK_PACKAGE}/app_geckoview_profiles"
    try:
        inventory = device.adb("shell", "run-as", FRAMEWORK_PACKAGE, "ls", "-laR", profile_root,
                               timeout=8, check=False)
        inventory_text = inventory.stdout + inventory.stderr
        inventory_status = "captured" if inventory.returncode == 0 and not inventory.stderr else "unavailable"
        inventory_exit = inventory.returncode
    except Exception as exc:
        inventory_text = str(exc)
        inventory_status = "unavailable"
        inventory_exit = None
    (out / "native-profile-directory-inventory.txt").write_text(inventory_text)
    expected_hashes = [expected_dirs["A-first"], expected_dirs["B"]]
    audit = {"status": "captured" if all(item["nativeFdAuditStatus"] == "captured" for item in reports)
             else "partial", "scope": "read-only in-process FD paths plus external procfs diagnostic",
             "profileRoot": profile_root, "profileDirectoryInventoryStatus": inventory_status,
             "profileDirectoryInventoryExitCode": inventory_exit,
             "profileDirectoryInventory": inventory_text.splitlines(), "processes": reports,
             "expectedAProfileHash": expected_dirs["A-first"], "expectedBProfileHash": expected_dirs["B"],
             "expectedABHashesDistinct": expected_dirs["A-first"] != expected_dirs["B"],
             "expectedProfileDirs": {label: f"{app_data_dirs.get(label, '<unknown>')}/app_geckoview_profiles/{digest}"
                                     for label, digest in expected_dirs.items()},
             "actualProfileFileOpenEvidence": {item["label"]: item["observedExpectedProfileOpen"]
                                               for item in reports if item["label"] in expected_dirs},
             "defaultAppDataFdPaths": next((item["defaultAppDataFdPaths"] for item in reports
                                             if item["label"] == "default-first"), []),
             "defaultPathDistinctFromHashedAB": bool(
                 next((item["defaultAppDataFdPaths"] for item in reports
                       if item["label"] == "default-first"), []))
             and all(digest not in path for path in next(
                 (item["defaultAppDataFdPaths"] for item in reports if item["label"] == "default-first"), [])
                     for digest in expected_hashes)}
    (out / "native-profile-fd-audit.json").write_text(json.dumps(audit, indent=2) + "\n")
    return audit


def _run_suffix_scenario(device, out, fixture_server, base_url, *, expected_provider,
                         timeout=SCENARIO_TIMEOUT_SECONDS, nonce=None):
    """Run default → suffixone → suffixtwo → suffixone → default via host Activities.

    `fixture_server` is the server returned by `waydroid.fixtures`; artifacts are
    written under `out`. The host package is force-stopped once before launch and
    once during final cleanup. Each phase starts in a fresh task while its suffix
    process remains alive, preserving within-process cookie state.
    """
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    nonce = nonce or secrets.token_hex(8)
    plan = suffix_plan(base_url, nonce)
    started = time.monotonic()
    deadline = started + min(float(timeout), SCENARIO_TIMEOUT_SECONDS)
    phases = []
    error = None
    for item in plan:
        remaining = deadline - time.monotonic()
        if remaining <= 1:
            error = "scenario watchdog deadline reached before all phases completed"
            break
        phase_out = out / item["label"]
        phase_out.mkdir(exist_ok=True)
        phase_timeout = max(1, min(PHASE_TIMEOUT_SECONDS, int(remaining - 1)))
        browser = None
        try:
            instrumentation = _launch_phase(device, item, phase_out, expected_provider,
                                             min(deadline, time.monotonic() + phase_timeout), force_stop=False)
            # Keep each suffix process alive through all phases and the POST is awaited below.
            wait_timeout = max(0, min(FIXTURE_REPORT_TIMEOUT_SECONDS, deadline - time.monotonic()))
            browser = waydroid.wait_for_fixture_report(fixture_server, item["run_id"], timeout=wait_timeout)
        except Exception as exc:  # preserve partial phase evidence for the controller
            instrumentation = {"status": "failed", "error": str(exc)}
        phase = _validate_phase(item, instrumentation, browser, expected_provider)
        phase["plan"] = item
        phases.append(phase)
        (out / f"suffix-{item['label']}.json").write_text(json.dumps(phase, indent=2) + "\n")
        if phase["status"] != "passed":
            # Later A is still useful evidence, but do not let a phase overrun the watchdog.
            if deadline - time.monotonic() < 2:
                error = "scenario watchdog deadline reached"
                break

    process_checks = validate_process_identity(phases) if len(phases) == 5 else {
        "status": "failed", "problems": ["not all five process identities were observed"],
        "sameAppUid": False, "distinctSequentialPids": False, "identities": []}
    checks_passed = len(phases) == 5 and all(phase["status"] == "passed" for phase in phases)
    concurrent = None
    if checks_passed and process_checks["status"] == "passed":
        concurrent = _concurrent_process_check(device, out, phases, expected_provider)
    else:
        concurrent = {"status": "failed", "problems": [
            "live default/A/B process verification could not run because phase or identity checks failed"],
            "identities": []}
    status = "passed" if checks_passed and process_checks["status"] == "passed" and error is None \
        and concurrent["status"] == "passed" else "failed"
    report = {"status": status, "scenario": "framework-data-suffix-A-B-A-cookie-only",
              "expectedProvider": expected_provider, "sameApplicationUid": process_checks.get("sameAppUid", False),
              "concurrentRequired": True,
              "suffixes": ["default", "suffixone", "suffixtwo", "suffixone", "default"], "phases": phases,
              "processChecks": process_checks, "concurrentProcessChecks": concurrent,
              "browserFixtureEvidence": [p.get("browser") for p in phases],
              "elapsedSeconds": round(time.monotonic() - started, 3), "deadlineSeconds": min(timeout, SCENARIO_TIMEOUT_SECONDS)}
    if error:
        report["error"] = error
    (out / "suffix-scenario-result.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def run_suffix_scenario(device, out, fixture_server, base_url, *, expected_provider,
                        timeout=SCENARIO_TIMEOUT_SECONDS, nonce=None, require_concurrent=True):
    """Run one live-process suffix scenario and always stop the host at the end."""
    try:
        device.force_stop(FRAMEWORK_PACKAGE)
        return _run_suffix_scenario(device, out, fixture_server, base_url,
                                    expected_provider=expected_provider, timeout=timeout, nonce=nonce)
    finally:
        try:
            device.force_stop(FRAMEWORK_PACKAGE)
        except Exception:
            pass
