"""Run and compare the existing framework cookie-policy fixture."""
import json
import pathlib
import re

import provider_cookie_policy_baseline as stock


def _normalize(value, token):
    if isinstance(value, dict):
        return {key: _normalize(item, token) for key, item in value.items() if key != "thread"}
    if isinstance(value, list):
        return [_normalize(item, token) for item in value]
    if isinstance(value, str):
        value = value.replace(token, "<token>") if token else value
        return re.sub(r"(https?://(?:localhost|127\.0\.0\.1)):\d+", r"\1:<port>", value)
    return value


def compare(result, baseline):
    """Compare all observed policy outcomes, after removing fixture identity."""
    actual = _normalize(result.get("observations", {}), result.get("token"))
    expected = _normalize(baseline.get("observations", {}), baseline.get("token"))
    differences = []
    for key in sorted(set(actual) | set(expected)):
        if actual.get(key) != expected.get(key) or (key in actual) != (key in expected):
            differences.append({"field": key, "baseline": expected.get(key), "candidate": actual.get(key)})
    return differences


def run_cookie_policy_scenario(device, extras, out, label, fixture_server, https_server, baseline=None):
    result = device.run_instrumentation(stock.PACKAGE, stock.COMPONENT, extras, out, label, timeout=90)
    token = result.get("token")
    with fixture_server.cookie_probe_lock:
        events = list(fixture_server.cookie_probe_requests.get(token, []))
    with fixture_server.cookie_policy_lock:
        policy_events = list(fixture_server.cookie_policy_events.get(token, []))
    with https_server.cookie_policy_lock:
        policy_events.extend(https_server.cookie_policy_events.get(token, []))
    errors = stock.validate(result, events, policy_events)
    differences = compare(result, baseline) if baseline is not None else []
    result["instrumentationChecks"] = result.get("checks")
    result["checks"] = {"cookiePolicy": {"passed": not errors and not differences, "errors": errors}}
    result["cookieDifferences"] = differences
    result["fixtureEvents"] = events
    result["thirdPartyFixtureEvents"] = policy_events
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
