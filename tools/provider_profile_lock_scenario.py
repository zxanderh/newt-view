#!/usr/bin/env python3
"""Exercise same-UID profile-lock conflicts and recovery after owner exit."""
from __future__ import annotations

import json
import pathlib
import secrets
import time
import urllib.parse

import waydroid

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
SCENARIO_TIMEOUT_SECONDS = 85
PHASE_TIMEOUT_SECONDS = 16
FIXTURE_REPORT_TIMEOUT_SECONDS = 5

PROFILES = (
    {"label": "suffix-a", "suffix": "suffix_a",
     "owner": FRAMEWORK_PACKAGE + "/.SuffixAActivity",
     "duplicate": FRAMEWORK_PACKAGE + "/.SuffixDuplicateAActivity"},
    {"label": "default", "suffix": None,
     "owner": FRAMEWORK_PACKAGE + "/.SuffixDefaultActivity",
     "duplicate": FRAMEWORK_PACKAGE + "/.SuffixDuplicateDefaultActivity"},
)


def _cookie_url(base_url, nonce, label, phase):
    """Each page writes only its own new nonce cookie; no prior-state claim."""
    run_id = f"{nonce}-{label}-{phase}"
    host = "suffix_a" if label == "suffix-a" else "default"
    query = urllib.parse.urlencode({"runId": run_id, "host": host,
                                    "cookieName": f"pl_{nonce}_{label.replace('-', '_')}_{phase}",
                                    "token": f"{nonce}-{label}-{phase}",
                                    "expectedCookie": "__null__"})
    return {"runId": run_id, "phase": phase, "host": host,
            "token": f"{nonce}-{label}-{phase}",
            "url": f"{base_url}/profile-cookie?{query}"}


def _result_path(item):
    return f"/sdcard/Android/data/{FRAMEWORK_PACKAGE}/files/suffix-{item['runId']}-{item['phase']}.json"


def _read_result(device, item, deadline, phase_out):
    result_path = _result_path(item)
    while time.monotonic() < deadline:
        read = device.adb("shell", "cat", result_path, timeout=3, check=False)
        try:
            value = json.loads(read.stdout)
            if value.get("runId") == item["runId"] and value.get("phase") == item["phase"]:
                (phase_out / "activity-result.json").write_text(json.dumps(value, indent=2) + "\n")
                return value
        except (json.JSONDecodeError, TypeError):
            pass
        time.sleep(0.15)
    return None


def _launch(device, item, component, expected_provider, phase_out, deadline, *, exit_process=False):
    phase_out.mkdir(parents=True, exist_ok=True)
    command = ["shell", "am", "start", "-W", "-f", "0x18000000", "-n", component]
    extras = {"runId": item["runId"], "phase": item["phase"],
              "expectedProvider": expected_provider}
    if exit_process:
        command += ["--ez", "exitProcess", "true"]
    else:
        extras["probeUrl"] = item["url"]
    for key, value in extras.items():
        command += ["--es", key, value]
    launch = device.adb(*command, timeout=min(15, max(1, int(deadline - time.monotonic()))), check=False)
    raw = launch.stdout + launch.stderr
    (phase_out / "activity-start.txt").write_text(raw)
    if launch.returncode != 0 or "Error:" in raw:
        raise RuntimeError(f"Activity launch failed for {item['phase']}: {raw.strip()}")
    result = _read_result(device, item, deadline, phase_out)
    if result is None:
        # Preserve the missing result as an observation. The trial controller
        # captures UID-scoped logcat separately; an unscoped dump can include
        # unrelated app data and is not useful evidence here.
        (phase_out / "activity-result-missing.txt").write_text(
            "No Activity result before deadline; inspect the controller's UID-scoped logcat artifact.\n")
    return result


def _processes(device):
    output = device.adb("shell", "ps", "-A", "-o", "UID,PID,NAME", timeout=5, check=False).stdout
    result = []
    for line in output.splitlines():
        fields = line.split(None, 2)
        if len(fields) == 3:
            try:
                result.append({"uid": int(fields[0]), "pid": int(fields[1]), "name": fields[2]})
            except ValueError:
                continue
    return result


def _wait_process_gone(device, identity, timeout=5):
    """Require the original process to exit without a replacement with the same UID and name."""
    deadline = time.monotonic() + timeout
    absent_since = None
    while True:
        matches = [item for item in _processes(device)
                   if item["uid"] == identity.get("uid") and item["name"] == identity.get("process")]
        if any(item["pid"] != identity.get("pid") for item in matches):
            return False, "process respawned after self-exit"
        if not matches:
            absent_since = absent_since or time.monotonic()
            if time.monotonic() - absent_since >= 0.5:
                return True, None
        else:
            absent_since = None
        if time.monotonic() >= deadline:
            return False, "process remained live after self-exit"
        time.sleep(0.15)


def _validate_fixture(plan, report):
    problems = []
    if not isinstance(report, dict):
        return ["fixture did not receive browser report"]
    origin = urllib.parse.urlsplit(plan["url"])
    if report.get("runId") != plan["runId"]:
        problems.append("fixture runId mismatch")
    if report.get("host") != plan["host"]:
        problems.append("fixture host mismatch")
    if report.get("origin") != f"{origin.scheme}://{origin.netloc}":
        problems.append("fixture origin mismatch")
    if report.get("expectedCookie") is not None or report.get("cookieBefore") is not None:
        problems.append("fresh nonce cookie unexpectedly existed before write")
    if report.get("writtenToken") != plan["token"] or report.get("cookieAfter") != plan["token"]:
        problems.append("page did not write its fresh nonce cookie")
    if report.get("matches") is not True or report.get("online") is not True:
        problems.append("browser-side fresh-cookie or fixture-access assertion failed")
    return problems


def _validate_loaded(result, profile, provider):
    problems = []
    if not isinstance(result, dict) or result.get("status") != "loaded":
        return ["activity did not report loaded"]
    if result.get("provider") != provider:
        problems.append("activity did not report expected provider")
    if result.get("suffix") != profile["suffix"]:
        problems.append("activity result suffix mismatch")
    if result.get("lateSuffixRejected") is not True:
        problems.append("activity did not verify late suffix rejection")
    if result.get("webViewCreated") is not True:
        problems.append("activity did not confirm WebView creation")
    return problems


def _validate_conflict(result, expected_suffix, provider="com.android.webview"):
    problems = []
    if not isinstance(result, dict):
        return ["conflicting Activity produced no Java result (possible native crash or process death)"]
    if result.get("status") != "failed":
        problems.append("same-profile competitor did not fail")
    candidate = provider == "com.android.webview"
    expected_class = "java.lang.IllegalStateException" if candidate else "java.lang.RuntimeException"
    if result.get("errorClass") != expected_class:
        problems.append(f"conflict was not reported as a Java {expected_class}")
    errors = [str(result.get("error", ""))]
    causes = result.get("errorCause")
    if isinstance(causes, list):
        errors.extend(str(cause.get("message", "")) for cause in causes if isinstance(cause, dict))
    message = " ".join(errors).lower()
    if candidate and "profile is already in use" not in message:
        problems.append("exception did not identify the profile as already in use")
    if not candidate and not all(fragment in message for fragment in
                                 ("same data directory is not supported", "lock owner", "is alive")):
        problems.append("reference exception did not identify the unsupported shared data directory and live lock owner")
    if result.get("webViewCreated") is not False:
        problems.append("conflicting process created a WebView before reporting failure")
    if result.get("suffix") != expected_suffix:
        problems.append("conflicting Activity result suffix mismatch")
    return problems


def _run_profile(device, out, fixture_server, base_url, expected_provider, nonce, profile, deadline):
    phases = []
    owner_plan = _cookie_url(base_url, nonce, profile["label"], "owner")
    conflict_plan = _cookie_url(base_url, nonce, profile["label"], "conflict")
    recovery_plan = _cookie_url(base_url, nonce, profile["label"], "recovery")
    profile_out = out / profile["label"]
    profile_out.mkdir(parents=True, exist_ok=True)

    owner_result = _launch(device, owner_plan, profile["owner"], expected_provider,
                           profile_out / "owner", min(deadline, time.monotonic() + PHASE_TIMEOUT_SECONDS))
    owner_fixture = waydroid.wait_for_fixture_report(fixture_server, owner_plan["runId"],
                                                     min(FIXTURE_REPORT_TIMEOUT_SECONDS, max(0, deadline - time.monotonic())))
    owner_problems = _validate_loaded(owner_result, profile, expected_provider)
    owner_problems.extend(_validate_fixture(owner_plan, owner_fixture))
    owner_identity = {key: owner_result.get(key) for key in ("pid", "uid", "process")} if owner_result else {}
    expected_owner_process = FRAMEWORK_PACKAGE + (":" + profile["suffix"] if profile["suffix"] else "")
    if owner_identity.get("process") != expected_owner_process:
        owner_problems.append("owner process name does not match its profile process")
    if not isinstance(owner_identity.get("uid"), int) or owner_identity["uid"] <= 0:
        owner_problems.append("owner did not report a positive app UID")
    owner_phase = {"phase": "owner", "status": "passed" if not owner_problems else "failed",
                   "problems": owner_problems, "activity": owner_result, "fixture": owner_fixture}
    phases.append(owner_phase)
    (profile_out / "owner" / "phase.json").write_text(json.dumps(owner_phase, indent=2) + "\n")
    if owner_problems:
        return {"profile": profile["label"], "status": "failed", "problems": owner_problems,
                "phases": phases, "ownerIdentity": owner_identity}

    conflict_result = _launch(device, conflict_plan, profile["duplicate"], expected_provider,
                              profile_out / "conflict", min(deadline, time.monotonic() + PHASE_TIMEOUT_SECONDS))
    conflict_problems = _validate_conflict(conflict_result, profile["suffix"], expected_provider)
    conflict_fixture = fixture_server.isolation_reports.get(conflict_plan["runId"])
    if conflict_fixture is not None:
        conflict_problems.append("conflicting Activity reached browser fixture and POSTed a report")
    competitor = {key: conflict_result.get(key) for key in ("pid", "uid", "process")} if conflict_result else {}
    if owner_identity.get("uid") != competitor.get("uid"):
        conflict_problems.append("owner and competitor did not report the same app UID")
    if owner_identity.get("pid") == competitor.get("pid"):
        conflict_problems.append("owner and competitor unexpectedly shared a PID")
    expected_competitor_process = FRAMEWORK_PACKAGE + ":" + (
        "suffix_a_duplicate" if profile["suffix"] == "suffix_a" else "suffix_default_duplicate")
    if competitor.get("process") != expected_competitor_process:
        conflict_problems.append("competitor process name does not match its profile process")
    live = {(item["uid"], item["pid"], item["name"]) for item in _processes(device)}
    for name, identity in (("owner", owner_identity), ("competitor", competitor)):
        if (identity.get("uid"), identity.get("pid"), identity.get("process")) not in live:
            conflict_problems.append(f"{name} process was not simultaneously live in ps after conflict")
    conflict_phase = {"phase": "conflict", "status": "passed" if not conflict_problems else "failed",
                      "problems": conflict_problems, "activity": conflict_result,
                      "fixtureReport": conflict_fixture}
    phases.append(conflict_phase)
    (profile_out / "conflict" / "phase.json").write_text(json.dumps(conflict_phase, indent=2) + "\n")

    exit_item = {"runId": f"{nonce}-{profile['label']}-owner-exit", "phase": "owner-exit"}
    exit_result = _launch(device, exit_item, profile["owner"], expected_provider, profile_out / "owner-exit",
                          min(deadline, time.monotonic() + 8), exit_process=True)
    owner_gone, owner_exit_error = _wait_process_gone(device, owner_identity, 5)
    exit_problems = []
    if (not isinstance(exit_result, dict) or exit_result.get("status") != "exiting"
            or exit_result.get("pid") != owner_identity.get("pid")):
        exit_problems.append("owner Activity did not report self-exit")
    if not owner_gone:
        exit_problems.append("owner " + owner_exit_error)
    exit_phase = {"phase": "owner-exit", "status": "passed" if not exit_problems else "failed",
                  "problems": exit_problems, "activity": exit_result, "ownerPidGone": owner_gone}
    phases.append(exit_phase)
    (profile_out / "owner-exit" / "phase.json").write_text(json.dumps(exit_phase, indent=2) + "\n")
    if exit_problems:
        problems = [f"{phase['phase']}: {problem}" for phase in phases for problem in phase["problems"]]
        return {"profile": profile["label"], "status": "failed", "problems": problems,
                "phases": phases, "ownerIdentity": owner_identity, "conflictIdentity": competitor,
                "abortScenario": True}

    recovery_result = _launch(device, recovery_plan, profile["duplicate"], expected_provider,
                              profile_out / "recovery", min(deadline, time.monotonic() + PHASE_TIMEOUT_SECONDS))
    recovery_fixture = waydroid.wait_for_fixture_report(fixture_server, recovery_plan["runId"],
                                                        min(FIXTURE_REPORT_TIMEOUT_SECONDS, max(0, deadline - time.monotonic())))
    recovery_problems = _validate_loaded(recovery_result, profile, expected_provider)
    recovery_problems.extend(_validate_fixture(recovery_plan, recovery_fixture))
    if isinstance(recovery_result, dict) and recovery_result.get("uid") != owner_identity.get("uid"):
        recovery_problems.append("recovery process UID differs from owner app UID")
    in_place_recovery = (isinstance(recovery_result, dict)
                         and recovery_result.get("pid") == competitor.get("pid"))
    if conflict_result is not None and not in_place_recovery:
        recovery_problems.append("conflict process did not recover in place after owner exit")
    reference = expected_provider != "com.android.webview"
    recovery_phase = {"phase": "recovery", "status": ("observed" if reference else
                      ("passed" if not recovery_problems else "failed")),
                      "problems": recovery_problems, "activity": recovery_result, "fixture": recovery_fixture,
                      "sameCompetitorPid": in_place_recovery,
                      "inPlaceRecovery": in_place_recovery and not recovery_problems}
    if reference:
        recovery_phase["referenceObservation"] = "in-place recovery passed" if not recovery_problems else "in-place recovery failed"
    phases.append(recovery_phase)
    (profile_out / "recovery" / "phase.json").write_text(json.dumps(recovery_phase, indent=2) + "\n")
    if reference:
        restart_exit = {"runId": f"{nonce}-{profile['label']}-competitor-exit", "phase": "competitor-exit"}
        competitor_exit = _launch(device, restart_exit, profile["duplicate"], expected_provider,
                                  profile_out / "competitor-exit", min(deadline, time.monotonic() + 8), exit_process=True)
        gone, competitor_exit_error = _wait_process_gone(device, competitor, 5)
        exit_errors = []
        if not isinstance(competitor_exit, dict) or competitor_exit.get("status") != "exiting" or competitor_exit.get("pid") != competitor.get("pid"):
            exit_errors.append("competitor did not report self-exit from the original process")
        if not gone:
            exit_errors.append("competitor " + competitor_exit_error)
        phase = {"phase": "competitor-exit", "status": "failed" if exit_errors else "passed",
                 "problems": exit_errors, "activity": competitor_exit, "competitorPidGone": gone}
        phases.append(phase)
        (profile_out / "competitor-exit" / "phase.json").write_text(json.dumps(phase, indent=2) + "\n")
        if exit_errors:
            problems = [f"{item['phase']}: {problem}" for item in phases if item["status"] != "observed" for problem in item["problems"]]
            return {"profile": profile["label"], "status": "failed", "problems": problems,
                    "phases": phases, "ownerIdentity": owner_identity, "conflictIdentity": competitor,
                    "abortScenario": True}
        fresh_plan = _cookie_url(base_url, nonce, profile["label"], "fresh-recovery")
        fresh = _launch(device, fresh_plan, profile["duplicate"], expected_provider,
                        profile_out / "fresh-recovery", min(deadline, time.monotonic() + PHASE_TIMEOUT_SECONDS))
        fixture = waydroid.wait_for_fixture_report(fixture_server, fresh_plan["runId"],
                                                  min(FIXTURE_REPORT_TIMEOUT_SECONDS, max(0, deadline - time.monotonic())))
        fresh_errors = _validate_loaded(fresh, profile, expected_provider) + _validate_fixture(fresh_plan, fixture)
        if isinstance(fresh, dict) and (fresh.get("pid") == competitor.get("pid") or fresh.get("uid") != owner_identity.get("uid")):
            fresh_errors.append("fresh recovery did not use a new process with the owner UID")
        phase = {"phase": "fresh-recovery", "status": "failed" if fresh_errors else "passed",
                 "problems": fresh_errors, "activity": fresh, "fixture": fixture}
        phases.append(phase)
        (profile_out / "fresh-recovery" / "phase.json").write_text(json.dumps(phase, indent=2) + "\n")
    problems = [f"{phase['phase']}: {problem}" for phase in phases if phase["status"] != "observed" for problem in phase["problems"]]
    return {"profile": profile["label"], "status": "passed" if not problems else "failed",
            "problems": problems, "phases": phases, "ownerIdentity": owner_identity,
            "conflictIdentity": competitor}


def run_profile_lock_scenario(device, out, fixture_server, base_url, *, expected_provider,
                              timeout=SCENARIO_TIMEOUT_SECONDS, nonce=None):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    nonce = nonce or secrets.token_hex(8)
    started = time.monotonic()
    deadline = started + timeout
    profiles = []
    device.force_stop(FRAMEWORK_PACKAGE)
    try:
        for profile in PROFILES:
            if time.monotonic() >= deadline:
                profiles.append({"profile": profile["label"], "status": "failed",
                                 "problems": ["scenario deadline elapsed before this profile started"], "phases": []})
                continue
            profiles.append(_run_profile(device, out, fixture_server, base_url,
                                         expected_provider, nonce, profile, deadline))
            if profiles[-1].get("abortScenario"):
                break
        problems = [f"{item['profile']}: {problem}" for item in profiles for problem in item["problems"]]
        report = {"scenario": "same-app-uid-profile-lock-conflict-and-recovery",
                  "status": "passed" if not problems else "failed", "problems": problems,
                  "expectedProvider": expected_provider, "nonce": nonce,
                  "elapsedSeconds": round(time.monotonic() - started, 3), "profiles": profiles,
                  "semantics": "Each browser load checks only a fresh nonce cookie written by that page; no persistence claim is made."}
        (out / "profile-lock-scenario-result.json").write_text(json.dumps(report, indent=2) + "\n")
        return report
    except Exception as exc:
        report = {"scenario": "same-app-uid-profile-lock-conflict-and-recovery", "status": "failed",
                  "problems": [str(exc)], "expectedProvider": expected_provider, "nonce": nonce,
                  "elapsedSeconds": round(time.monotonic() - started, 3), "profiles": profiles}
        (out / "profile-lock-scenario-result.json").write_text(json.dumps(report, indent=2) + "\n")
        return report
    finally:
        device.force_stop(FRAMEWORK_PACKAGE)
