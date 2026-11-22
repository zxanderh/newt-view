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
    def navigation_cookies(run):
        return _normalize([event.get("cookie") for event in run.get("fixtureEvents", [])
                           if event.get("path") == "/cookie-probe"], run.get("token"))
    actual_requests, expected_requests = navigation_cookies(result), navigation_cookies(baseline)
    if actual_requests != expected_requests:
        differences.append({"field": "navigationRequestCookies", "baseline": expected_requests, "candidate": actual_requests})
    return differences


def run_cookie_policy_scenario(device, extras, out, label, fixture_server, https_server, baseline=None, *,
                               global_only=False, top_server=None, topology="cross-site"):
    if global_only: extras = {**extras, "globalOnly": "true"}
    result = device.run_instrumentation(stock.PACKAGE, stock.COMPONENT, extras, out, label, timeout=90)
    token = result.get("token")
    with fixture_server.cookie_probe_lock:
        events = list(fixture_server.cookie_probe_requests.get(token, []))
    with fixture_server.cookie_policy_lock:
        policy_events = list(fixture_server.cookie_policy_events.get(token, []))
    if https_server is not None:
        with https_server.cookie_policy_lock:
            policy_events.extend(https_server.cookie_policy_events.get(token, []))
    if top_server is not None and top_server is not fixture_server:
        with top_server.cookie_policy_lock:
            policy_events.extend(top_server.cookie_policy_events.get(token, []))
    errors = stock.validate(result, events, policy_events, global_only=global_only,
                            top_host="127.0.0.1:" if topology == "cross-site" else "localhost:",
                            same_site=topology == "port-change")
    result["fixtureEvents"] = events
    differences = compare(result, baseline) if baseline is not None else []
    result["instrumentationChecks"] = result.get("checks")
    result["checks"] = {"cookiePolicy": {"passed": not errors and not differences, "errors": errors}}
    result["cookieDifferences"] = differences
    result["thirdPartyFixtureEvents"] = policy_events
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def run_cookie_global_policy_scenario(device, extras, out, label, fixture_server, baseline=None):
    return run_cookie_policy_scenario(device, extras, out, label, fixture_server, None, baseline, global_only=True)
