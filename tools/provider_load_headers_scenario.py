"""Paired stock/candidate checks for app-supplied loadUrl request headers."""
from __future__ import annotations

import json
import pathlib
import re

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/dev.geckowebview.frameworkhost.ProviderLoadHeadersInstrumentation"
PHASES = {"custom", "sibling", "next", "redirect", "reload"}


def selected(headers):
    if not isinstance(headers, list):
        return None
    result = {"x-probe-header": [], "x-late-header": []}
    for pair in headers:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not all(isinstance(x, str) for x in pair):
            return None
        name, value = pair
        if name.lower() in result:
            result[name.lower()].append(value)
    return result


def validate_load_headers(result, base_url, entries, baseline=None):
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing or invalid fixture token")
    observations = result.get("observations")
    if not isinstance(observations, dict) or set(observations) != PHASES:
        errors.append("load headers observation inventory mismatch")
        observations = observations if isinstance(observations, dict) else {}
    def url(case): return f"{base_url.rstrip('/')}/load-headers?token={token}&case={case}"
    expected_cases = {"custom": "custom", "sibling": "sibling", "next": "next", "redirect": "redirect-final", "reload": "redirect-final"}
    for phase, case in expected_cases.items():
        value = observations.get(phase)
        echo = value.get("echo") if isinstance(value, dict) else None
        if not isinstance(value, dict) or value.get("url") != url(case) or not isinstance(echo, dict) or echo.get("method") != "GET" or selected(echo.get("headers")) is None:
            errors.append(f"invalid document echo: {phase}")
    if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
        errors.append("fixture request trace missing")
        entries = []
    trace = []
    for entry in entries:
        header = selected(entry.get("headers"))
        if entry.get("method") != "GET" or entry.get("path") != "/load-headers" or header is None:
            errors.append("malformed fixture request")
            continue
        trace.append({"case": entry.get("case"), "headers": header})
    for case in ("custom", "sibling", "next", "redirect", "redirect-final"):
        if not any(item["case"] == case for item in trace):
            errors.append(f"missing fixture request: {case}")
    for case, expected in (("custom", ["original"]), ("sibling", []), ("next", []), ("redirect", ["redirect-value"])):
        items = [item for item in trace if item["case"] == case]
        if (not items or (case != "redirect" and len(items) != 1)
                or items[0]["headers"]["x-probe-header"] != expected or items[0]["headers"]["x-late-header"]):
            errors.append(f"header value/isolation mismatch: {case}")
    for phase in PHASES:
        item = observations.get(phase)
        echo = item.get("echo") if isinstance(item, dict) else None
        page_headers = selected(echo.get("headers")) if isinstance(echo, dict) else None
        corresponding = [row for row in trace if row["case"] == expected_cases[phase]]
        # Redirect final and reload may have different headers; each echoed
        # page must match some actual request, while ordered trace is compared below.
        if page_headers is not None and not any(row["headers"] == page_headers for row in corresponding):
            errors.append(f"page echo does not match server request: {phase}")
    events = result.get("events")
    if not isinstance(events, list) or not all(isinstance(e, dict) and e.get("owner") is True and e.get("onUi") is True for e in events):
        errors.append("invalid page callback owner/thread evidence")
    elif not PHASES.issubset({e.get("phase") for e in events}):
        errors.append("missing page callback phase")
    if baseline is not None:
        old_entries = baseline.get("fixtureEvents") if isinstance(baseline, dict) else None
        if not isinstance(old_entries, list):
            errors.append("stock request trace missing")
        else:
            old = [{"case": row.get("case"), "headers": selected(row.get("headers"))} for row in old_entries if isinstance(row, dict)]
            if old != trace:
                differences.append({"field": "requestTrace", "baseline": old, "candidate": trace})
            old_obs = baseline.get("observations", {})
            for phase in ("redirect", "reload"):
                a, b = observations.get(phase), old_obs.get(phase)
                actual = selected(a.get("echo", {}).get("headers")) if isinstance(a, dict) else None
                expected = selected(b.get("echo", {}).get("headers")) if isinstance(b, dict) else None
                if actual != expected:
                    differences.append({"field": phase + ".headers", "baseline": expected, "candidate": actual})
    return errors, differences


def run_load_headers_scenario(device, extras, out, label, fixture_server, baseline=None):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, extras, out, label, timeout=90)
    with fixture_server.load_headers_lock:
        entries = list(fixture_server.load_headers_requests.get(result.get("token"), []))
    errors, differences = validate_load_headers(result, extras["baseUrl"], entries, baseline)
    result["checks"] = {"loadHeaders": {"passed": not errors and not differences, "errors": errors}}
    result["headerDifferences"] = differences
    result["fixtureEvents"] = entries
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]: result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
