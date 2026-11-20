"""Paired framework history navigation validation."""
from __future__ import annotations

import json
import pathlib
import re

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/dev.geckowebview.frameworkhost.ProviderHistoryInstrumentation"
CHECKS = {"fourEntries", "backThree", "forwardTwo", "outOfRange", "forwardBranch", "clearHistory"}
BOUNDS = {
    "fourEntries": ("D", (True, True, True, False, False, False)),
    "backThree": ("A", (False, False, False, True, True, True)),
    "forwardTwo": ("C", (False, True, True, True, False, False)),
    "outOfRange": ("C", (False, True, True, True, False, False)),
    "replacedForward": ("D", (True, True, True, False, False, False)),
    "cleared": ("D", (False, False, False, False, False, False)),
}
OFFSETS = ("minus3", "minus2", "minus1", "plus1", "plus2", "plus3")


def validate_history(result, base_url, baseline=None):
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing or invalid history token")
    checks = result.get("checks")
    if not isinstance(checks, dict) or set(checks) != CHECKS or any(value != "passed" for value in checks.values()):
        errors.append("history instrumentation checks missing or failed")
    observations = result.get("observations")
    if not isinstance(observations, dict):
        errors.append("history observations missing")
        observations = {}
    initial = observations.get("initial")
    if not isinstance(initial, dict):
        errors.append("initial history snapshot missing")
    else:
        for key in ("back", "forward", *OFFSETS, "zero", "minimum", "maximum"):
            if type(initial.get(key)) is not bool:
                errors.append(f"invalid initial {key} observation")
    def url(entry):
        return f"{base_url.rstrip('/')}/history?token={token}&entry={entry}"
    for name, (entry, expected) in BOUNDS.items():
        item = observations.get(name)
        if not isinstance(item, dict):
            errors.append(f"missing history snapshot: {name}")
            continue
        if item.get("url") != url(entry):
            errors.append(f"history URL mismatch: {name}")
        if any(type(item.get(key)) is not bool or item[key] != value for key, value in zip(OFFSETS, expected)):
            errors.append(f"history offset bounds mismatch: {name}")
        for key in ("zero", "minimum", "maximum"):
            if type(item.get(key)) is not bool:
                errors.append(f"{key}-offset observation missing: {name}")
        if item.get("back") is not expected[2] or item.get("forward") is not expected[3]:
            errors.append(f"history back/forward mismatch: {name}")
    pages = result.get("pages")
    expected_pages = [url(entry) for entry in ("A", "B", "C", "D", "A", "C", "D")]
    if not isinstance(pages, list):
        errors.append("history page callback trace missing")
    else:
        position = 0
        for page in pages:
            if position < len(expected_pages) and page == expected_pages[position]:
                position += 1
        if position != len(expected_pages):
            errors.append("history page callback trace incomplete or out of order")
    for action in ("zeroAction", "minimumAction", "maximumAction"):
        item = observations.get(action)
        if (not isinstance(item, dict) or not isinstance(item.get("before"), dict)
                or not isinstance(item.get("after"), dict) or type(item.get("finishedDelta")) is not int):
            errors.append(f"missing navigation observation: {action}")
        elif action == "zeroAction" and (item["before"].get("url") != url("D") or not isinstance(item["after"].get("url"), str) or item["finishedDelta"] < 0):
            errors.append("invalid zero navigation observation")
    if baseline is not None:
        other = baseline.get("observations")
        if not isinstance(other, dict): other = {}
        for name in ("initial", *BOUNDS):
            current, reference = observations.get(name), other.get(name)
            for key in ("zero", "minimum", "maximum"):
                actual = current.get(key) if isinstance(current, dict) else None
                expected = reference.get(key) if isinstance(reference, dict) else None
                if type(actual) is not bool or type(expected) is not bool or actual != expected:
                    differences.append({"field": f"{name}.{key}", "baseline": expected, "candidate": actual})
        for name in ("zeroAction", "minimumAction", "maximumAction"):
            current, reference = observations.get(name), other.get(name)
            def outcome(value):
                if not isinstance(value, dict) or not isinstance(value.get("before"), dict) or not isinstance(value.get("after"), dict) or type(value.get("finishedDelta")) is not int:
                    return None
                return {"urlChanged": value["before"].get("url") != value["after"].get("url"), "finishedDelta": value["finishedDelta"]}
            actual, expected = outcome(current), outcome(reference)
            if actual is None or expected is None or actual != expected:
                differences.append({"field": name, "baseline": expected, "candidate": actual})
    return errors, differences


def run_history_scenario(device, extras, out, label, baseline=None, strict_extremes=True):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, extras, out, label, timeout=90)
    errors, differences = validate_history(result, extras["baseUrl"], baseline)
    result["instrumentationChecks"] = result.get("checks")
    extreme = [item for item in differences if item["field"].endswith((".minimum", ".maximum")) or item["field"] in ("minimumAction", "maximumAction")]
    blocking = differences if strict_extremes else [item for item in differences if item not in extreme]
    result["checks"] = {"historyContract": {"passed": not errors and not blocking, "errors": errors}}
    result["historyDifferences"] = differences
    result["extremeDifferences"] = extreme
    result["historyScope"] = "full observed offsets" if strict_extremes else "normal signed offsets; extreme differences remain unresolved"
    result["checksPassed"] = not errors and not blocking
    result["passed"] = bool(result.get("passed")) and not errors and not blocking
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
