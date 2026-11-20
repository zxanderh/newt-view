#!/usr/bin/env python3
"""Run the framework WebView creator-thread callback probe."""
from __future__ import annotations

import json
import pathlib
import secrets
import time

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/.ThreadHostActivity"
SCENARIO_TIMEOUT_SECONDS = 40


def _validate(activity, expected_provider, run_id, creator_mode="background"):
    problems = []
    if not isinstance(activity, dict):
        return {"status": "failed", "problems": ["no activity result collected"]}
    for key, expected in (("status", "passed"), ("runId", run_id),
                          ("provider", expected_provider), ("expectedProvider", expected_provider),
                          ("creatorMode", creator_mode),
                          ("constructorThread", "main" if creator_mode == "main" else "webview-creator"),
                          ("createdOnRequestedLooper", True), ("finished", True),
                          ("titleReceived", True),
                          ("process", FRAMEWORK_PACKAGE + ":thread_probe")):
        if activity.get(key) != expected:
            problems.append(f"activity {key} did not match expected {expected!r}")
    if not isinstance(activity.get("pid"), int) or isinstance(activity.get("pid"), bool) or activity["pid"] <= 0:
        problems.append("missing activity PID")
    callbacks = activity.get("callbacks")
    if not isinstance(callbacks, list) or not callbacks:
        problems.append("no callback evidence")
    else:
        for callback in callbacks:
            if not isinstance(callback, dict) or not callback.get("event") or callback.get("onCreatorLooper") is not True or callback.get("sameView") is not True:
                problems.append("callback did not use creator looper and original WebView")
    return {"status": "failed" if problems else "passed", "problems": problems}


def run_thread_scenario(device, out, *, expected_provider, timeout=SCENARIO_TIMEOUT_SECONDS, nonce=None,
                        creator_mode="background", mixed_probe=False):
    """Run a fresh host process and preserve the activity's actual result."""
    if creator_mode not in ("main", "background"):
        raise ValueError("creator_mode must be main or background")
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    run_id = nonce or secrets.token_hex(8)
    start = time.monotonic()
    limit = max(0, min(float(timeout), SCENARIO_TIMEOUT_SECONDS))
    deadline = start + limit
    activity, error = None, None
    try:
        device.force_stop(FRAMEWORK_PACKAGE)
        if time.monotonic() >= deadline:
            raise RuntimeError("scenario watchdog deadline reached")
        command = ["shell", "am", "start", "-W", "-f", "0x18000000", "-n", COMPONENT,
                   "--es", "runId", run_id, "--es", "expectedProvider", expected_provider,
                   "--es", "creatorMode", creator_mode, "--ez", "mixedProbe", str(bool(mixed_probe)).lower()]
        result = device.adb(*command, timeout=min(20, max(1, int(deadline - time.monotonic()))), check=False)
        raw = result.stdout + result.stderr
        (out / "activity-start.txt").write_text(raw)
        if result.returncode != 0 or "Error:" in raw:
            raise RuntimeError("Activity launch failed: " + raw.strip())
        path = f"/sdcard/Android/data/{FRAMEWORK_PACKAGE}/files/thread-{run_id}.json"
        poll_deadline = min(deadline, start + 38)
        while time.monotonic() < poll_deadline:
            result = device.adb("shell", "cat", path, timeout=min(3, max(1, int(poll_deadline - time.monotonic()))), check=False)
            try:
                value = json.loads(result.stdout)
                if isinstance(value, dict) and value.get("runId") == run_id:
                    activity = value
                    (out / "activity-result.json").write_text(json.dumps(value, indent=2) + "\n")
                    break
            except (ValueError, TypeError):
                pass
            time.sleep(min(0.15, max(0, poll_deadline - time.monotonic())))
    except Exception as exc:
        error = str(exc)
    finally:
        try:
            device.force_stop(FRAMEWORK_PACKAGE)
        except Exception:
            pass
    checks = _validate(activity, expected_provider, run_id, creator_mode)
    if error:
        checks["problems"].append(error)
        checks["status"] = "failed"
    mixed = None
    if isinstance(activity, dict):
        mixed = {"requested": activity.get("mixedRequested"),
                 "status": activity.get("mixedStatus"),
                 "exception": activity.get("mixedException"),
                 "webViewLooper": activity.get("mixedWebViewLooper"),
                 "callbacks": activity.get("mixedCallbacks"),
                 "finished": activity.get("mixedFinished"),
                 "titleReceived": activity.get("mixedTitleReceived"),
                 "scope": "diagnostic only; primary status covers the first WebView"}
    report = {"status": checks["status"], "scenario": "framework-creator-thread",
              "expectedProvider": expected_provider, "runId": run_id,
              "checks": checks, "activityProof": activity, "creatorMode": creator_mode,
              "mixedProbeRequested": bool(mixed_probe),
              "mixedOutcome": mixed,
              "elapsedSeconds": round(time.monotonic() - start, 3), "deadlineSeconds": limit}
    if error:
        report["error"] = error
    (out / "thread-scenario-result.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
