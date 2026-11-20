#!/usr/bin/env python3
"""Verify persistent Web Storage clearing across fresh host processes."""
import json
import pathlib
import secrets
import time
import urllib.parse

import waydroid

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/.StorageActivity"
SCENARIO_TIMEOUT_SECONDS = 85


def _plan(base_url, nonce):
    token = nonce + "-storage"
    urls = {}
    for phase in ("seed", "verify", "clear", "usable"):
        query = urllib.parse.urlencode({"runId": nonce + "-" + phase, "phase": phase, "token": token})
        urls[phase] = base_url + "/storage?" + query
    return {"runId": nonce, "profileSuffix": "storage_" + nonce, "token": token, "urls": urls}


def _validate(plan, phases, browsers, expected_provider):
    problems = []
    pids = []
    for phase in ("seed", "verify", "clear"):
        activity = phases.get(phase)
        if not isinstance(activity, dict):
            activity = {}
        for key, expected in (("runId", plan["runId"]), ("phase", phase), ("status", "passed"),
                              ("provider", expected_provider), ("expectedProvider", expected_provider),
                              ("process", FRAMEWORK_PACKAGE + ":storage_probe"), ("profileSuffix", plan["profileSuffix"]),
                              ("webViewCreated", True), ("probeFinished", True), ("phasePassed", True)):
            if activity.get(key) != expected or (isinstance(expected, bool) and activity.get(key) is not expected):
                problems.append(f"{phase} activity {key} mismatch")
        pid = activity.get("pid")
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
            problems.append(f"{phase} missing PID")
        else:
            pids.append(pid)
        callbacks = activity.get("callbacks")
        if not isinstance(callbacks, list) or not callbacks or any(not isinstance(c, dict) or c.get("onMainLooper") is not True for c in callbacks):
            problems.append(f"{phase} callbacks missing or off main looper")
        if phase == "clear" and any(activity.get(key) is not True for key in ("singleton", "deletedBeforeView", "deletedAfterView", "usablePassed", "usableFinished")):
            problems.append("clear did not confirm singleton, pre-WebView deletion, and reuse")
    if len(pids) != 3 or len(set(pids)) != 3:
        problems.append("phases did not run in three distinct processes")
    origin = urllib.parse.urlsplit(plan["urls"]["seed"])
    origin = f"{origin.scheme}://{origin.netloc}"
    for phase in ("seed", "verify", "clear", "usable"):
        browser = browsers.get(phase)
        if not isinstance(browser, dict):
            browser = {}
        before = plan["token"] if phase == "verify" else None
        after = plan["token"]
        cookie_before = plan["token"] if phase == "usable" else None
        cookie_after = plan["token"] if phase in ("clear", "usable") else None
        for key, expected in (("runId", plan["runId"] + "-" + phase), ("phase", phase),
                              ("origin", origin), ("idbBefore", before), ("idbAfter", after),
                              ("cookieBefore", cookie_before), ("cookieAfter", cookie_after), ("matches", True)):
            if (key not in browser or browser[key] != expected
                    or (isinstance(expected, bool) and browser[key] is not expected)):
                problems.append(f"{phase} browser {key} mismatch")
    return {"status": "failed" if problems else "passed", "problems": problems}


def run_storage_scenario(device, out, fixture_server, base_url, *, expected_provider,
                         timeout=SCENARIO_TIMEOUT_SECONDS, nonce=None):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    plan = _plan(base_url, nonce or secrets.token_hex(8))
    started = time.monotonic()
    limit = max(0, min(float(timeout), SCENARIO_TIMEOUT_SECONDS))
    deadline = started + limit
    phases, browsers, error = {}, {}, None
    try:
        for phase in ("seed", "verify", "clear"):
            device.force_stop(FRAMEWORK_PACKAGE)
            if time.monotonic() >= deadline:
                raise RuntimeError("scenario watchdog deadline reached")
            path = f"/sdcard/Android/data/{FRAMEWORK_PACKAGE}/files/storage-{plan['runId']}-{phase}.json"
            removal = device.adb("shell", "rm", "-f", path, timeout=3, check=False)
            if removal.returncode:
                raise RuntimeError(f"cannot remove stale {phase} activity result")
            command = ["shell", "am", "start", "-W", "-f", "0x18000000", "-n", COMPONENT]
            extras = {"runId": plan["runId"], "profileSuffix": plan["profileSuffix"], "phase": phase, "expectedProvider": expected_provider,
                      "probeUrl": plan["urls"][phase]}
            if phase == "clear":
                extras["usableUrl"] = plan["urls"]["usable"]
            for key, value in extras.items():
                command += ["--es", key, value]
            launch = device.adb(*command, timeout=min(20, max(1, int(deadline-time.monotonic()))), check=False)
            raw = launch.stdout + launch.stderr
            (out / f"{phase}-start.txt").write_text(raw)
            if launch.returncode or "Error:" in raw:
                raise RuntimeError(f"{phase} launch failed: {raw.strip()}")
            while time.monotonic() < deadline:
                read = device.adb("shell", "cat", path, timeout=min(3, max(1, int(deadline-time.monotonic()))), check=False)
                try:
                    result = json.loads(read.stdout)
                    if (isinstance(result, dict) and result.get("runId") == plan["runId"]
                            and result.get("phase") == phase and result.get("status") in ("passed", "failed")):
                        phases[phase] = result
                        (out / f"{phase}-activity.json").write_text(json.dumps(result, indent=2) + "\n")
                        break
                except (ValueError, TypeError):
                    pass
                time.sleep(min(.15, max(0, deadline-time.monotonic())))
            for fixture_phase in ([phase, "usable"] if phase == "clear" else [phase]):
                browsers[fixture_phase] = waydroid.wait_for_storage_report(
                    fixture_server, plan["runId"] + "-" + fixture_phase,
                    timeout=max(0, min(5, deadline-time.monotonic())))
            if phases.get(phase, {}).get("status") != "passed":
                break
    except Exception as exc:
        error = str(exc)
    finally:
        try:
            device.force_stop(FRAMEWORK_PACKAGE)
        except Exception:
            pass
    checks = _validate(plan, phases, browsers, expected_provider)
    if error:
        checks["problems"].append(error)
        checks["status"] = "failed"
    report = {"status": checks["status"], "scenario": "framework-web-storage-persistence-and-clear",
              "expectedProvider": expected_provider, "plan": plan, "checks": checks,
              "activityResults": phases, "browserFixtureEvidence": browsers,
              "localStorage": "not asserted: DOM storage setting unavailable in candidate",
              "cookieScope": "preservation across second deletion in clear process; no cross-process persistence claim",
              "elapsedSeconds": round(time.monotonic()-started, 3), "deadlineSeconds": limit}
    (out / "storage-scenario-result.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
