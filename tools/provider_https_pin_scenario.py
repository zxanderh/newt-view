"""Opt-in pin-mismatch check for the restricted test APK and existing TLS fixture."""
import json
import pathlib
import re

from provider_https_trust_scenario import PACKAGE, COMPONENT, normalize_token


def validate_pin(result, requests, baseline=None):
    errors, differences = [], []
    if not re.fullmatch(r"[0-9a-f]{32}", str(result.get("token", ""))):
        errors.append("invalid fixture token")
    oracle = result.get("pinOracle")
    keys = {"controlAccepted", "pinUnmatched", "appRejected"}
    if (not isinstance(oracle, dict) or set(oracle) != keys
            or any(oracle[key] is not True for key in keys)):
        errors.append("pin mismatch oracle evidence incomplete")
    probe = result.get("pinProceed")
    events = probe.get("events") if isinstance(probe, dict) else None
    if (not isinstance(probe, dict) or type(probe.get("completed")) is not bool
            or not isinstance(events, list) or not events
            or any(not isinstance(e, dict) or e.get("kind") not in ("start", "finish", "error", "sslError")
                   or e.get("owner") is not True or e.get("onUi") is not True for e in events)):
        errors.append("pin probe callback evidence incomplete")
    else:
        ssl_count = sum(e.get("kind") == "sslError" for e in events)
        error_count = sum(e.get("kind") == "error" for e in events)
        if ssl_count == 0 and error_count != 1:
            errors.append("pin hard failure needs one main-frame error or an SSL callback")
    failure = result.get("pinTrustFailure")
    if (not isinstance(failure, list) or not failure
            or any(not isinstance(item, dict) or not isinstance(item.get("class"), str)
                   or (item.get("message") is not None and not isinstance(item.get("message"), str))
                   or (item.get("reason") is not None and not isinstance(item.get("reason"), str))
                   for item in failure)):
        errors.append("pin trust exception chain missing")
    ssl_events = [e for e in events if isinstance(e, dict) and e.get("kind") == "sslError"] if isinstance(events, list) else []
    expected_url = re.compile(r"^https://localhost:[0-9]{1,5}/cookie-probe\?token=" + re.escape(str(result.get("token", ""))) + r"pin$")
    genuine_ssl = (len(ssl_events) == 1 and ssl_events[0].get("owner") is True
                   and ssl_events[0].get("onUi") is True and type(ssl_events[0].get("code")) is int
                   and isinstance(ssl_events[0].get("url"), str) and expected_url.fullmatch(ssl_events[0]["url"]) is not None)
    if ssl_events and not genuine_ssl:
        errors.append("pin SSL callback evidence invalid")
    if (not isinstance(requests, list) or len(requests) > 1
            or any(not isinstance(item, dict) or item.get("path") != "/cookie-probe" for item in requests)
            or (len(requests) == 1 and not genuine_ssl)):
        errors.append("pin request evidence invalid")
    if baseline is not None:
        for key in ("pinOracle", "pinTrustFailure", "pinProceed"):
            actual = normalize_token(result.get(key), result.get("token"))
            expected = normalize_token(baseline.get(key), baseline.get("token"))
            if actual != expected:
                differences.append({"field": key, "baseline": expected, "candidate": actual})
        actual_requests = normalize_token(requests, result.get("token"))
        expected_requests = normalize_token(baseline.get("pinRequests"), baseline.get("token"))
        if actual_requests != expected_requests:
            differences.append({"field": "pinRequests", "baseline": expected_requests, "candidate": actual_requests})
    return errors, differences


def run_https_pin_scenario(device, extras, out, label, server, baseline=None):
    result = device.run_instrumentation(PACKAGE, COMPONENT, {**extras, "pinMismatchProbe": "true"}, out, label, timeout=60)
    token = result.get("token") or ""
    with server.cookie_probe_lock:
        requests = list(server.cookie_probe_requests.get(token + "pin", []))
    errors, differences = validate_pin(result, requests, baseline)
    network_errors = [] if requests == [] else ["pin-rejected HTTPS request reached server or request evidence missing"]
    result["checks"] = {
        "httpsPinMismatch": {"passed": not errors and not differences, "errors": errors},
        "httpsPinNetworkEnforcement": {"passed": not network_errors, "errors": network_errors},
    }
    result["differences"] = differences
    result["pinRequests"] = requests
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]: result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
