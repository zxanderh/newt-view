"""Paired WebView HTTP Basic authentication callback validation."""
from __future__ import annotations

import json
import pathlib
import re
from urllib.parse import urlsplit

PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = PACKAGE + "/.ProviderHttpAuthInstrumentation"
CASES = {"accept": ("fixture-accept", 1, ["none", "correct"]),
         "cancel": ("fixture-cancel", 1, ["none"]),
         "retry": ("fixture-retry", 2, ["none", "other", "correct"]),
         "replace": ("fixture-replace", 1, ["none"])}


def validate_http_auth(result, base_url, server_requests, baseline=None):
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token):
        errors.append("invalid HTTP auth fixture token")
    observations = result.get("observations")
    if not isinstance(observations, dict):
        errors.append("HTTP auth observations missing")
        observations = {}
    expected_host = urlsplit(base_url).hostname
    for name, (realm, callback_count, _) in CASES.items():
        case = observations.get(name)
        if (not isinstance(case, dict) or case.get("authCallbacksCompleted") is not True
                or case.get("terminalObserved") is not True or case.get("callbackCount") != callback_count
                or type(case.get("finishes")) is not int or type(case.get("mainErrors")) is not int):
            errors.append(f"HTTP auth lifecycle incomplete: {name}")
            continue
        callbacks = case.get("callbacks")
        if not isinstance(callbacks, list) or len(callbacks) != callback_count:
            errors.append(f"HTTP auth callback count mismatch: {name}")
            continue
        for index, callback in enumerate(callbacks, 1):
            if (not isinstance(callback, dict) or callback.get("realm") != realm
                    or callback.get("host") not in (expected_host, f"{expected_host}:{urlsplit(base_url).port}")
                    or callback.get("call") != index or callback.get("owner") is not True
                    or callback.get("onUi") is not True or type(callback.get("useStoredCredentials")) is not bool):
                errors.append(f"HTTP auth callback identity, ownership or thread mismatch: {name}[{index}]")
        if name == "cancel" and (case.get("finishes", 0) + case.get("mainErrors", 0) < 1):
            errors.append("cancelled auth request did not reach a terminal page callback")
        if name != "cancel" and case.get("finishes", 0) < 1:
            errors.append(f"expected page did not finish: {name}")
        if name == "replace" and case.get("staleProceedInvoked") is not True:
            errors.append("stale auth handler was not invoked after the replacing page finished")

    if not isinstance(server_requests, dict):
        errors.append("HTTP auth server evidence missing")
        server_requests = {}
    for name, (_, _, expected_classes) in CASES.items():
        rows = server_requests.get(name)
        if (not isinstance(rows, list) or [row.get("credentialClass") for row in rows if isinstance(row, dict)]
                != expected_classes or any(row.get("accepted") is not (row.get("credentialClass") == "correct")
                                           for row in rows if isinstance(row, dict))):
            errors.append(f"HTTP auth credential classification mismatch: {name}")
        if isinstance(rows, list) and any(not isinstance(row, dict) or "authorization" in row
                                          or "username" in row or "password" in row for row in rows):
            errors.append(f"raw credential material present in fixture report: {name}")

    if baseline is not None:
        reference = baseline.get("observations", {})
        for name in CASES:
            current, expected = observations.get(name), reference.get(name)
            def summary(value):
                if not isinstance(value, dict):
                    return None
                callbacks = value.get("callbacks")
                if not isinstance(callbacks, list):
                    return None
                return {
                    "callbacks": [{key: item.get(key) for key in
                                   ("host", "realm", "call", "useStoredCredentials", "owner", "onUi")}
                                  for item in callbacks if isinstance(item, dict)],
                    "callbackCount": value.get("callbackCount"),
                    "finishes": value.get("finishes"), "mainErrors": value.get("mainErrors"),
                }
            actual_summary, expected_summary = summary(current), summary(expected)
            if actual_summary is None or expected_summary is None or actual_summary != expected_summary:
                differences.append({"field": name, "baseline": expected_summary, "candidate": actual_summary})
    return errors, differences


def run_http_auth_scenario(device, extras, out, label, fixture_server, baseline=None):
    result = device.run_instrumentation(PACKAGE, COMPONENT, extras, out, label, timeout=105)
    token = result.get("token") or result.get("observations", {}).get("token", "")
    with fixture_server.http_auth_lock:
        rows = list(fixture_server.http_auth_requests.get(token, []))
    grouped = {name: [row for row in rows if row.get("case") == name] for name in CASES}
    errors, differences = validate_http_auth(result, extras["baseUrl"], grouped, baseline)
    result["fixtureCredentialClassifications"] = grouped
    result["httpAuthErrors"] = errors
    result["httpAuthDifferences"] = differences
    result["checks"] = {"httpAuth": {"passed": not errors and not differences}}
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
