#!/usr/bin/env python3
"""Exercise process foreground transitions through framework Activity callbacks."""
from __future__ import annotations

import base64
import json
import pathlib
import re
import secrets
import time

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/.ProcessLifecycleActivity"
CANDIDATE_PROVIDER = "com.android.webview"
SCENARIO_TIMEOUT_SECONDS = 70


def _document_url(title):
    html = f"<!doctype html><title>{title}</title><body>{title}</body>"
    return "data:text/html;base64," + base64.b64encode(html.encode("utf-8")).decode("ascii")


def _document_loaded(activity, *, resumed=False):
    title = "Lifecycle resumed" if resumed else "Lifecycle probe"
    prefix = "resumed" if resumed else "initial"
    callbacks = activity.get("callbacks")
    return (activity.get(prefix + "Loaded") is True
            and activity.get(prefix + "TitleReceived") is True
            and isinstance(callbacks, list)
            and any(isinstance(c, dict) and c.get("event") == "finished" and c.get("value") == _document_url(title) and c.get("onCreatorLooper") is True for c in callbacks)
            and any(isinstance(c, dict) and c.get("event") == "title" and c.get("value") == title and c.get("onCreatorLooper") is True for c in callbacks))


def _events(activity):
    return activity.get("events", []) if isinstance(activity, dict) else []


def _has(activity, name):
    return any(isinstance(e, dict) and e.get("event") == name for e in _events(activity))


def _bridge_events(log, pid):
    # threadtime: date time PID TID priority tag: message. Filter PID and exact tag.
    pattern = re.compile(r"^\S+\s+\S+\s+(\d+)\s+\d+\s+I\s+GeckoRuntime\s*:\s*Embedding lifecycle: (foreground|background)\s*$")
    return [m.group(2) for line in log.splitlines() if (m := pattern.match(line)) and int(m.group(1)) == pid]


def _validate(stages, logs, expected_provider, run_id, creator_mode):
    problems = []
    initial, companion, background, resumed = (stages.get(k) or {} for k in ("initial", "companion", "background", "resumed"))
    pid = initial.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        problems.append("missing process PID")
    for name, activity in (("initial", initial), ("companion", companion), ("background", background), ("resumed", resumed)):
        for key, expected in (("runId", run_id), ("provider", expected_provider), ("expectedProvider", expected_provider),
                              ("creatorMode", creator_mode), ("process", FRAMEWORK_PACKAGE + ":lifecycle_probe"), ("pid", pid)):
            if activity.get(key) != expected:
                problems.append(f"{name} {key} mismatch")
        if activity.get("createdOnRequestedLooper") is not True or activity.get("loaded") is not True or activity.get("titleReceived") is not True:
            problems.append(f"{name} missing WebView load or creator looper evidence")
        if not _document_loaded(activity):
            problems.append(f"{name} missing initial document URL or title evidence")
        callbacks = activity.get("callbacks")
        if not isinstance(callbacks, list) or not callbacks or any(not isinstance(c, dict) or c.get("onCreatorLooper") is not True for c in callbacks):
            problems.append(f"{name} callback looper evidence invalid")
    if not _has(companion, "companionOpened") or _has(companion, "backgroundSettled"):
        problems.append("internal activity switch did not complete without backgrounding")
    if (not _has(background, "backgroundSettled") or background.get("stopped") is not True
            or not any(e.get("event") == "stopped" and e.get("activity") == "ProcessLifecycleActivity"
                       and e.get("startedCount") == 0 for e in _events(background) if isinstance(e, dict))):
        problems.append("HOME did not produce a settled stop")
    if not _has(resumed, "foregroundSettled") or resumed.get("resumedAfterStop") is not True or resumed.get("status") != "passed":
        problems.append("same process did not resume after HOME")
    if not _document_loaded(resumed, resumed=True) or resumed.get("foregroundSettled") is not True:
        problems.append("missing resumed document URL, title, or settled foreground evidence")
    bridge = {name: _bridge_events(logs.get(name, ""), pid) if isinstance(pid, int) and not isinstance(pid, bool) else [] for name in ("initial", "companion", "background", "resumed")}
    if expected_provider == CANDIDATE_PROVIDER:
        before, switched, stopped, returned = (bridge[k] for k in ("initial", "companion", "background", "resumed"))
        if not before or before[-1] != "foreground":
            problems.append("missing initial GeckoRuntime foreground event")
        if switched != before:
            problems.append("internal activity switch changed GeckoRuntime lifecycle")
        if stopped != switched + ["background"]:
            problems.append("missing or duplicate GeckoRuntime background event")
        if returned != stopped + ["foreground"]:
            problems.append("missing or duplicate GeckoRuntime resumed foreground event")
    return {"status": "failed" if problems else "passed", "problems": problems, "bridgeEvents": bridge}


def run_lifecycle_scenario(device, out, fixture_server, base_url, *, expected_provider,
                           creator_mode="main", timeout=SCENARIO_TIMEOUT_SECONDS, nonce=None):
    if creator_mode not in ("main", "background"):
        raise ValueError("creator_mode must be main or background")
    run_id = nonce or secrets.token_hex(8)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", run_id):
        raise ValueError("invalid run ID")
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    limit = max(0, min(float(timeout), SCENARIO_TIMEOUT_SECONDS))
    deadline = start + limit
    stages, logs, error = {}, {}, None
    path = f"/sdcard/Android/data/{FRAMEWORK_PACKAGE}/files/lifecycle-{run_id}.json"

    def launch(name, action=None):
        command = ["shell", "am", "start", "-W", "-f", "0x10000000", "-n", COMPONENT]
        if action:
            command += ["-a", action]
        else:
            for key, value in (("runId", run_id), ("expectedProvider", expected_provider), ("creatorMode", creator_mode)):
                command += ["--es", key, value]
        result = device.adb(*command, timeout=min(20, max(1, int(deadline - time.monotonic()))), check=False)
        raw = result.stdout + result.stderr
        (out / f"{name}-start.txt").write_text(raw)
        if result.returncode or "Error:" in raw:
            raise RuntimeError(f"{name} launch failed: {raw.strip()}")

    def wait_stage(name, predicate):
        while time.monotonic() < deadline:
            result = device.adb("shell", "cat", path, timeout=min(3, max(1, int(deadline - time.monotonic()))), check=False)
            try:
                value = json.loads(result.stdout)
                if isinstance(value, dict) and value.get("runId") == run_id:
                    stages[name] = value
                    if value.get("status") == "failed":
                        raise RuntimeError(f"activity failed: {value.get('exception')}")
                    if predicate(value):
                        (out / f"{name}-result.json").write_text(json.dumps(value, indent=2) + "\n")
                        return
            except (ValueError, TypeError):
                pass
            time.sleep(min(0.15, max(0, deadline - time.monotonic())))
        raise RuntimeError(f"timed out waiting for {name}")

    def snapshot(name, expected=None):
        # The parent redirects adb's stdout directly into this file; no Python output buffer is involved.
        while True:
            try:
                content = (out / "logcat.txt").read_text(errors="replace")
            except FileNotFoundError:
                content = ""
            logs[name] = content
            pid = stages.get("initial", {}).get("pid")
            events = _bridge_events(content, pid) if isinstance(pid, int) and not isinstance(pid, bool) else []
            if expected_provider != CANDIDATE_PROVIDER or expected is None or (events and events[-1] == expected) or time.monotonic() >= deadline:
                break
            time.sleep(min(0.1, max(0, deadline - time.monotonic())))
        (out / f"{name}-logcat-snapshot.txt").write_text(content)

    try:
        device.force_stop(FRAMEWORK_PACKAGE)
        launch("initial")
        wait_stage("initial", lambda v: _document_loaded(v))
        snapshot("initial", "foreground")
        launch("companion", "companionProbe")
        wait_stage("companion", lambda v: _has(v, "companionOpened") and any(e.get("event") == "resumed" and e.get("activity") == "ProcessLifecycleActivity" for e in _events(v)[next((i for i, e in enumerate(_events(v)) if e.get("event") == "companionOpened"), len(_events(v))):]))
        # Allow the bridge's delayed background transition to fire if incorrectly scheduled.
        time.sleep(min(2.5, max(0, deadline - time.monotonic())))
        wait_stage("companion", lambda v: _has(v, "companionOpened"))
        snapshot("companion")
        launch("background", "backgroundProbe")
        wait_stage("background", lambda v: _has(v, "backgroundSettled"))
        snapshot("background", "background")
        launch("resumed", "resumeProbe")
        wait_stage("resumed", lambda v: _has(v, "foregroundSettled") and v.get("status") == "passed" and _document_loaded(v, resumed=True))
        snapshot("resumed", "foreground")
    except Exception as exc:
        error = str(exc)
    finally:
        try:
            device.force_stop(FRAMEWORK_PACKAGE)
        except Exception:
            pass
    checks = _validate(stages, logs, expected_provider, run_id, creator_mode)
    if error:
        checks["problems"].append(error)
        checks["status"] = "failed"
    report = {"status": checks["status"], "scenario": "framework-process-lifecycle", "expectedProvider": expected_provider,
              "creatorMode": creator_mode, "runId": run_id, "checks": checks, "activityStages": stages,
              "elapsedSeconds": round(time.monotonic() - start, 3), "deadlineSeconds": limit}
    (out / "lifecycle-scenario-result.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
