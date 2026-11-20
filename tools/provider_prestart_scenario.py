#!/usr/bin/env python3
"""Exercise recovery from a pre-native WebView profile setup failure."""
from __future__ import annotations

import json
import pathlib
import secrets
import time
import urllib.parse

import waydroid

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/.PrestartFailureActivity"
CANDIDATE_PROVIDER = "com.android.webview"
SCENARIO_TIMEOUT_SECONDS = 55


def _plan(base_url, nonce):
    run_id = nonce
    token = f"{nonce}-prestart"
    host = "prestart"
    query = urllib.parse.urlencode({"runId": run_id, "host": host,
                                    "cookieName": f"prestart_{nonce}", "token": token,
                                    "expectedCookie": "__null__"})
    return {"runId": run_id, "host": host, "token": token,
            "url": f"{base_url}/profile-cookie?{query}"}


def _validate(plan, activity, browser, expected_provider):
    problems = []
    candidate = expected_provider == CANDIDATE_PROVIDER
    if not isinstance(activity, dict):
        activity = {}
        problems.append("no activity result collected")
    for field, expected in (("status", "loaded"), ("runId", plan["runId"]),
                            ("provider", expected_provider),
                            ("suffix", f"prestart-{plan['runId']}"),
                            ("injectionApplicable", candidate),
                            ("webViewCreated", True), ("callbackOnUiThread", True)):
        if activity.get(field) != expected:
            problems.append(f"activity {field} did not match expected {expected!r}")
    if not isinstance(activity.get("pid"), int) or isinstance(activity.get("pid"), bool) or activity["pid"] <= 0:
        problems.append("missing process PID")
    if not isinstance(activity.get("uid"), int) or isinstance(activity.get("uid"), bool) or activity["uid"] <= 0:
        problems.append("missing application UID")
    if activity.get("process") != FRAMEWORK_PACKAGE + ":prestart_failure":
        problems.append("unexpected activity process")
    if activity.get("callbackHostIdentity") is not True:
        problems.append("callback did not identify the host WebView")
    if candidate:
        for field in ("failureCaught", "repairedOnlyOwnFile", "secondViewCreated"):
            if activity.get(field) is not True:
                problems.append(f"candidate did not confirm {field}")
        if activity.get("firstAttemptPid") != activity.get("pid") or activity.get("retryPid") != activity.get("pid"):
            problems.append("failure and retry did not occur in the same process")
        if activity.get("failureClass") != "java.lang.IllegalStateException":
            problems.append("candidate did not catch the expected IllegalStateException")
        if "Cannot create Gecko profile directory" not in (activity.get("failureStack") or ""):
            problems.append("candidate did not report the profile directory failure")
    elif activity.get("secondViewCreated") is not False:
        problems.append("baseline should create one control WebView")
    if not isinstance(browser, dict):
        problems.append("fixture received no browser state report")
    else:
        parsed = urllib.parse.urlsplit(plan["url"])
        expected_browser = {"runId": plan["runId"], "host": plan["host"],
                            "origin": f"{parsed.scheme}://{parsed.netloc}",
                            "expectedCookie": None, "cookieBefore": None,
                            "writtenToken": plan["token"], "cookieAfter": plan["token"],
                            "matches": True, "online": True}
        for field, expected in expected_browser.items():
            if browser.get(field) != expected:
                problems.append(f"browser {field} mismatch")
    return {"status": "failed" if problems else "passed", "problems": problems,
            "injectionApplicable": candidate, "activity": activity, "browser": browser}


def run_prestart_scenario(device, out, fixture_server, base_url, *, expected_provider,
                          timeout=SCENARIO_TIMEOUT_SECONDS, nonce=None):
    """Run the candidate recovery or stock suffix-load control with a fresh cookie."""
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    plan = _plan(base_url, nonce or secrets.token_hex(8))
    started = time.monotonic()
    limit = max(0, min(float(timeout), SCENARIO_TIMEOUT_SECONDS))
    deadline = started + limit
    activity, browser, error = None, None, None
    try:
        device.force_stop(FRAMEWORK_PACKAGE)
        command = ["shell", "am", "start", "-W", "-f", "0x18000000", "-n", COMPONENT]
        for key, value in {"runId": plan["runId"], "expectedProvider": expected_provider,
                           "probeUrl": plan["url"]}.items():
            command += ["--es", key, value]
        if time.monotonic() >= deadline:
            raise RuntimeError("scenario watchdog deadline reached")
        launch = device.adb(*command, timeout=min(20, max(1, int(deadline - time.monotonic()))), check=False)
        raw = launch.stdout + launch.stderr
        (out / "activity-start.txt").write_text(raw)
        if launch.returncode != 0 or "Error:" in raw:
            raise RuntimeError("Activity launch failed: " + raw.strip())
        path = f"/sdcard/Android/data/{FRAMEWORK_PACKAGE}/files/prestart-{plan['runId']}.json"
        while time.monotonic() < deadline:
            read = device.adb("shell", "cat", path, timeout=min(3, max(1, int(deadline - time.monotonic()))), check=False)
            try:
                value = json.loads(read.stdout)
                if isinstance(value, dict) and value.get("runId") == plan["runId"]:
                    activity = value
                    (out / "activity-result.json").write_text(json.dumps(value, indent=2) + "\n")
                    break
            except (ValueError, TypeError):
                pass
            time.sleep(min(0.15, max(0, deadline - time.monotonic())))
        if activity is not None:
            browser = waydroid.wait_for_fixture_report(fixture_server, plan["runId"],
                                                       timeout=max(0, min(8, deadline - time.monotonic())))
    except Exception as exc:
        error = str(exc)
    finally:
        try:
            device.force_stop(FRAMEWORK_PACKAGE)
        except Exception:
            pass
    checks = _validate(plan, activity, browser, expected_provider)
    if error:
        checks["problems"].append(error)
        checks["status"] = "failed"
    report = {"status": checks["status"], "scenario": "framework-prestart-failure-retry",
              "expectedProvider": expected_provider, "plan": plan, "checks": checks,
              "activityResult": activity, "browserFixtureEvidence": browser,
              "provenance": {"cookieScope": "fresh nonce; no process-death durability claim",
                             "injectionApplicable": expected_provider == CANDIDATE_PROVIDER},
              "elapsedSeconds": round(time.monotonic() - started, 3), "deadlineSeconds": limit}
    (out / "prestart-scenario-result.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
