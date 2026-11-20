"""Paired framework image lifecycle checks for the scoped five-image fixture."""
from __future__ import annotations

from collections import Counter
import json
import pathlib
import re

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/dev.geckowebview.frameworkhost.ProviderImageLifecycleInstrumentation"
IMAGES = {"top", "detached", "shadow", "frame", "adopted"}
REQUEST_CASES = IMAGES | {"preload"}
PHASES = {"disabled", "reenabled"}


def normalize_observations(observations):
    result = json.loads(json.dumps(observations))
    for phase in PHASES:
        state = result.get(phase)
        if isinstance(state, dict) and isinstance(state.get("events"), list):
            # Load events may interleave differently; preserve duplicate counts.
            state["events"] = sorted(state["events"])
    return result


def validate_image_lifecycle(result, base_url, fixture_events, baseline=None):
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing or invalid fixture token")
        token = ""
    base = base_url.rstrip("/") if isinstance(base_url, str) else ""
    expected_url = f"{base}/image-lifecycle?token={token}"
    if result.get("status") != "passed" or result.get("baseUrl") != base or result.get("documentUrl") != expected_url:
        errors.append("instrumentation failed or document identity mismatch")
    observations = result.get("observations")
    if not isinstance(observations, dict) or set(observations) != PHASES:
        errors.append("image lifecycle phase inventory mismatch")
        observations = observations if isinstance(observations, dict) else {}
    for phase in PHASES:
        state = observations.get(phase)
        if not isinstance(state, dict) or set(state) != IMAGES | {"pageLoaded", "ready", "events"}:
            errors.append(f"image state inventory mismatch: {phase}")
            continue
        if state.get("pageLoaded") is not True or state.get("ready") is not True:
            errors.append(f"document or frame readiness missing: {phase}")
        if not isinstance(state.get("events"), list) or any(not isinstance(event, str) for event in state["events"]):
            errors.append(f"invalid image events: {phase}")
        for image in IMAGES:
            item = state.get(image)
            keys = {"complete", "width", "ownerIsFrame"} if image == "adopted" else {"complete", "width"}
            if (not isinstance(item, dict) or set(item) != keys or type(item.get("complete")) is not bool
                    or type(item.get("width")) is not int or item["width"] < 0
                    or (image == "adopted" and type(item.get("ownerIsFrame")) is not bool)):
                errors.append(f"invalid image state: {phase}.{image}")
    callbacks = result.get("callbacks")
    extra_blank = []
    if not isinstance(callbacks, list) or not callbacks:
        errors.append("callback evidence missing")
    else:
        seen = set()
        for item in callbacks:
            if not isinstance(item, dict) or item.get("onUi") is not True:
                errors.append("invalid callback UI thread evidence")
                continue
            kind, phase = item.get("kind"), item.get("phase")
            if kind == "pageFinished":
                if item.get("owner") is not True:
                    errors.append("invalid callback WebView identity")
                elif phase == "startup" and item.get("url") == "about:blank":
                    extra_blank.append("about:blank")
                    continue
                elif item.get("url") != expected_url:
                    errors.append("invalid callback document identity")
            elif kind != "eval":
                errors.append("unexpected callback kind")
            seen.add((phase, kind))
        if not {("startup", "pageFinished"), ("setup", "eval"), ("disabled", "eval"),
                ("reenabling", "eval"), ("reenabled", "eval")}.issubset(seen):
            errors.append("callback phase inventory incomplete")
    counts = Counter()
    if not isinstance(fixture_events, list) or any(not isinstance(row, dict) for row in fixture_events):
        errors.append("fixture event evidence missing")
        fixture_events = []
    marker_names = [row.get("case") for row in fixture_events if row.get("path") == "/image-lifecycle-phase"]
    if marker_names != ["disabled-complete", "reenabled"]:
        errors.append("fixture phase markers missing or out of order")
    disabled_index = next((i for i, row in enumerate(fixture_events) if row.get("path") == "/image-lifecycle-phase" and row.get("case") == "disabled-complete"), None)
    for index, row in enumerate(fixture_events):
        if row.get("path") == "/image-lifecycle-image":
            case = row.get("case")
            if case not in REQUEST_CASES: errors.append(f"unknown image request: {case}")
            else: counts[case] += 1
            if disabled_index is None or index < disabled_index:
                errors.append(f"image requested before disabled-complete: {case}")
    if not any(row.get("path") == "/image-lifecycle" for row in fixture_events):
        errors.append("fixture document request missing")
    if set(counts) != REQUEST_CASES:
        errors.append("image request case inventory incomplete")
    if baseline is not None:
        if not isinstance(baseline, dict):
            errors.append("invalid stock baseline")
        else:
            old_events = baseline.get("fixtureEvents")
            old_errors, _ = validate_image_lifecycle(baseline, baseline.get("baseUrl"), old_events)
            if old_errors:
                errors.append("invalid stock baseline: " + "; ".join(old_errors))
            else:
                current = normalize_observations(observations)
                control = normalize_observations(baseline["observations"])
                for phase in sorted(PHASES):
                    if current.get(phase) != control.get(phase):
                        differences.append({"field": phase, "baseline": control.get(phase), "candidate": current.get(phase)})
                old_counts = Counter(row.get("case") for row in old_events if row.get("path") == "/image-lifecycle-image")
                if counts != old_counts:
                    differences.append({"field": "imageRequestCounts", "baseline": dict(old_counts), "candidate": dict(counts)})
                old_blank = [item.get("url") for item in baseline.get("callbacks", []) if isinstance(item, dict)
                             and item.get("kind") == "pageFinished" and item.get("phase") == "startup" and item.get("url") == "about:blank"]
                if extra_blank != old_blank:
                    differences.append({"field": "startupAboutBlankCallbacks", "baseline": old_blank, "candidate": extra_blank})
    return errors, differences


def run_image_lifecycle_scenario(device, extras, out, label, fixture_server, baseline=None):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, extras, out, label, timeout=90)
    with fixture_server.image_lifecycle_lock:
        events = list(fixture_server.image_lifecycle_events.get(result.get("token"), []))
    errors, differences = validate_image_lifecycle(result, extras["baseUrl"], events, baseline)
    result["checks"] = {"imageLifecycle": {"passed": not errors and not differences, "errors": errors}}
    result["imageLifecycleDifferences"] = differences
    result["fixtureEvents"] = events
    result["scope"] = "Five image objects plus dynamic image preload; CSS and other image paths remain untested."
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]: result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
