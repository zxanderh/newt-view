"""Compare the host's TLS trust and per-domain cleartext policy with stock."""
import base64
import hashlib
import json
import pathlib
import re

PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = PACKAGE + "/dev.geckowebview.frameworkhost.ProviderHttpsTrustInstrumentation"
ALLOWED_HTTP_PATHS = {
    "allowed": "/cookie-probe",
    "httpredirect-start": "/cleartext-policy-redirect",
    "page": "/cleartext-policy-page",
    "allowedimage": "/cookie-probe-image",
    "worker": "/cleartext-policy-worker",
    "workerallowed": "/cookie-probe",
}
BLOCKED_HTTP_PATHS = {"cleartext": "/cookie-probe", "httpredirect": "/cookie-probe",
                      "subresource": "/cookie-probe-image", "workerdenied": "/cookie-probe"}
BLOCKED_HTTP_CASES = tuple(BLOCKED_HTTP_PATHS)


def normalize_token(value, token):
    if isinstance(value, dict):
        return {key: normalize_token(item, token) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_token(item, token) for item in value]
    if isinstance(value, str) and token:
        return value.replace(token, "<token>")
    return value


def https_network_trust_errors(result, trusted_requests, rejected_requests, cleartext_requests,
                               redirect_requests, redirect_target_requests):
    errors = []
    if not re.fullmatch(r"[0-9a-f]{32}", str(result.get("token", ""))):
        errors.append("invalid fixture token")
    policy = result.get("platformTlsPolicy")
    keys = {"trustedHostAccepted", "configuredAnchorUsed", "ipHostRejected"}
    if (not isinstance(policy, dict) or set(policy) != keys
            or any(policy[key] is not True for key in keys)):
        errors.append("Android host TLS trust oracle mismatch")
    for name, items, path in (("trusted", trusted_requests, "/cookie-probe"),
                              ("HTTPS redirect", redirect_requests, "/https-trust-redirect")):
        if (not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict)
                or items[0].get("path") != path):
            errors.append(f"{name} request not observed exactly once at expected path")
    for name, items in (("rejected TLS", rejected_requests), ("direct denied cleartext", cleartext_requests),
                        ("redirected denied cleartext", redirect_target_requests)):
        if items != []:
            errors.append(f"{name} request reached server or evidence missing")
    return errors


def validate(result, trusted_requests, rejected_requests, baseline=None, *, cleartext_requests=None, redirect_requests=None, redirect_target_requests=None):
    errors, differences = [], []
    if not re.fullmatch(r"[0-9a-f]{32}", str(result.get("token", ""))):
        errors.append("invalid fixture token")
    platform_policy = result.get("platformTlsPolicy")
    policy_keys = {"trustedHostAccepted", "configuredAnchorUsed", "ipHostRejected"}
    if (not isinstance(platform_policy, dict) or set(platform_policy) != policy_keys
            or any(platform_policy[key] is not True for key in policy_keys)):
        errors.append("Android host TLS trust oracle mismatch")
    failure = result.get("ipTrustFailure")
    if (not isinstance(failure, list) or not failure
            or any(not isinstance(item, dict) or not isinstance(item.get("class"), str)
                   or (item.get("message") is not None and not isinstance(item.get("message"), str))
                   or (item.get("reason") is not None and not isinstance(item.get("reason"), str)) for item in failure)):
        errors.append("IP trust exception chain missing")
    trusted, rejected = result.get("trusted"), result.get("rejected")
    expected_success = {"starts": 1, "finishes": 1, "sslErrors": 0, "sslPrimary": -1,
                        "mainErrors": 0, "mainErrorCode": 0, "completed": True}
    if trusted != expected_success:
        errors.append("trusted TLS callback evidence missing")
    expected_rejection = {"starts": 0, "finishes": 1, "sslErrors": 1, "sslPrimary": 3,
                          "mainErrors": 0, "mainErrorCode": 0, "completed": True}
    if rejected != expected_rejection:
        errors.append("rejected TLS callback evidence missing")
    if len([e for e in trusted_requests if e.get("path") == "/cookie-probe"]) != 1:
        errors.append("trusted request not observed exactly once")
    if rejected_requests:
        errors.append("rejected TLS connection sent an HTTP request")
    for name in ("cleartext", "redirect"):
        observation = result.get(name)
        events = observation.get("events") if isinstance(observation, dict) else None
        if (not isinstance(observation, dict) or observation.get("completed") is not True
                or not isinstance(events, list) or not events
                or any(not isinstance(e, dict) or e.get("kind") not in ("start", "finish", "error", "sslError")
                       or not isinstance(e.get("url"), str) or type(e.get("code")) is not int for e in events)
                or not any(e.get("kind") == "finish" for e in events)
                or not any(e.get("kind") == "error" and e.get("url", "").startswith("http://localhost:") for e in events)
                or any(e.get("kind") == "sslError" for e in events)):
            errors.append(f"{name} denial callback evidence missing")
    if cleartext_requests != []:
        errors.append("direct denied cleartext request reached server or evidence missing")
    if redirect_target_requests != []:
        errors.append("redirected denied cleartext request reached server or evidence missing")
    if not isinstance(redirect_requests, list) or len(redirect_requests) != 1:
        errors.append("HTTPS redirect request evidence missing")
    if baseline is not None:
        for key in ("platformTlsPolicy", "ipTrustFailure", "trusted", "rejected", "cleartext", "redirect"):
            actual = normalize_token(result.get(key), result.get("token"))
            expected = normalize_token(baseline.get(key), baseline.get("token"))
            if actual != expected:
                differences.append({"field": key, "baseline": expected, "candidate": actual})
    return errors, differences


def validate_ssl_decisions(result, requests, expected_leaf_sha256, baseline=None):
    """Validate collection, then compare to stock without assuming proceed is permitted."""
    errors, differences = [], []
    token = result.get("token")
    for name in ("sslCancel", "sslProceed"):
        obs = result.get(name)
        events = obs.get("events") if isinstance(obs, dict) else None
        if (not isinstance(obs, dict) or type(obs.get("completed")) is not bool
                or not isinstance(events, list) or not events
                or any(not isinstance(e, dict) or e.get("owner") is not True or e.get("onUi") is not True
                       or e.get("kind") not in ("start", "finish", "sslError", "error")
                       or not isinstance(e.get("url"), str) or type(e.get("code")) is not int for e in events)):
            errors.append(f"{name} callback collection incomplete")
            continue
        ssl_events = [e for e in events if e["kind"] == "sslError"]
        suffix = "sslcancel" if name == "sslCancel" else "sslproceed"
        if (not isinstance(token, str) or len(ssl_events) != 1
                or not ssl_events[0]["url"].startswith("https://127.0.0.1:")
                or not ssl_events[0]["url"].endswith(token + suffix)):
            errors.append(f"{name} SSL callback identity missing")
        if obs.get("certificateSha256") != expected_leaf_sha256:
            errors.append(f"{name} callback certificate differs from fixture leaf")
        evidence = requests.get(name)
        if not isinstance(evidence, list) or any(not isinstance(row, dict) or row.get("path") != "/cookie-probe" for row in evidence):
            errors.append(f"{name} invalid fixture evidence")
        if baseline is not None:
            expected = normalize_token(baseline.get(name), baseline.get("token"))
            actual = normalize_token(obs, result.get("token"))
            if actual != expected:
                differences.append({"field": name, "baseline": expected, "candidate": actual})
            old = baseline.get("sslDecisionRequests", {}).get(name)
            old_paths = [row.get("path") for row in old] if isinstance(old, list) else None
            new_paths = [row.get("path") for row in evidence] if isinstance(evidence, list) else None
            if new_paths != old_paths:
                differences.append({"field": name + "Requests", "baseline": old_paths, "candidate": new_paths})
    if requests.get("sslCancel") != []:
        errors.append("cancelled SSL request reached server")
    return errors, differences


def validate_late_ssl_decision(result, requests, baseline=None):
    errors, differences = [], []
    token = result.get("token")
    observation = result.get("lateSslDecision")
    events = observation.get("events") if isinstance(observation, dict) else None
    if (not isinstance(observation, dict) or observation.get("handlerCaptured") is not True
            or observation.get("replacementFinishedBeforeProceed") is not True
            or observation.get("staleProceedInvoked") is not True or not isinstance(events, list)
            or any(not isinstance(e, dict) or e.get("kind") not in ("start", "finish", "error", "sslError")
                   or e.get("owner") is not True or e.get("onUi") is not True
                   or not isinstance(e.get("url"), str) or type(e.get("code")) is not int for e in events)):
        errors.append("late SSL decision observation incomplete")
    elif not any(e.get("kind") == "sslError" and e["url"].startswith("https://127.0.0.1:")
                 and e["url"].endswith(str(token) + "ssllateold") for e in events):
        errors.append("late SSL handler identity missing")
    elif not any(e.get("kind") == "finish" and e["url"].startswith("https://localhost:")
                 and e["url"].endswith(str(token) + "ssllatereplacement") for e in events):
        errors.append("replacement page completion missing")
    if (not isinstance(requests, dict) or not isinstance(requests.get("old"), list)
            or len(requests["old"]) > 1 or not isinstance(requests.get("replacement"), list)
            or len(requests["replacement"]) != 1
            or any(not isinstance(row, dict) or row.get("path") != "/cookie-probe"
                   for rows in requests.values() if isinstance(rows, list) for row in rows)):
        errors.append("late SSL fixture requests incomplete")
    if baseline is not None:
        for key, actual, expected in (("lateSslDecision", observation, baseline.get("lateSslDecision")),
                                      ("lateSslRequests", requests, baseline.get("lateSslRequests"))):
            actual = normalize_token(actual, token)
            expected = normalize_token(expected, baseline.get("token"))
            if actual != expected: differences.append({"field": key, "baseline": expected, "candidate": actual})
    return errors, differences


def run_https_trust_scenario(device, extras, out, label, server, baseline=None, *, http_server):
    callback_probe = extras.get("sslCallbackProbe") == "true"
    late_probe = extras.get("lateSslDecisionProbe") == "true"
    result = device.run_instrumentation(PACKAGE, COMPONENT, extras, out, label, timeout=170 if late_probe else (125 if callback_probe else 80))
    token = result.get("token") or ""
    with server.cookie_probe_lock:
        trusted = list(server.cookie_probe_requests.get(token + "trusted", []))
        rejected = list(server.cookie_probe_requests.get(token + "rejected", []))
        ssl_requests = {name: list(server.cookie_probe_requests.get(token + suffix, []))
                        for name, suffix in (("sslCancel", "sslcancel"), ("sslProceed", "sslproceed"))} if callback_probe else None
        late_requests = {name: list(server.cookie_probe_requests.get(token + suffix, []))
                         for name, suffix in (("old", "ssllateold"), ("replacement", "ssllatereplacement"))} if late_probe else None
    with http_server.cookie_probe_lock:
        cleartext = list(http_server.cookie_probe_requests.get(token + "cleartext", []))
        redirect_target = list(http_server.cookie_probe_requests.get(token + "redirect", []))
    with server.https_trust_lock:
        redirect = list(server.https_trust_requests.get(token, []))
    errors, differences = validate(result, trusted, rejected, baseline, cleartext_requests=cleartext,
                                   redirect_requests=redirect, redirect_target_requests=redirect_target)
    network_errors = https_network_trust_errors(result, trusted, rejected, cleartext, redirect, redirect_target)
    if callback_probe:
        try:
            leaf_sha256 = hashlib.sha256(base64.b64decode(extras["tlsFixtureLeaf"], validate=True)).hexdigest()
            callback_errors, callback_differences = validate_ssl_decisions(result, ssl_requests, leaf_sha256, baseline)
        except (KeyError, ValueError, TypeError):
            callback_errors, callback_differences = ["missing or invalid fixture leaf"], []
        errors.extend(callback_errors)
        differences.extend(callback_differences)
        result["sslDecisionRequests"] = ssl_requests
        result["sslCallbackProbe"] = True
    if late_probe:
        late_errors, late_differences = validate_late_ssl_decision(result, late_requests, baseline)
        errors.extend(late_errors)
        differences.extend(late_differences)
        result["lateSslRequests"] = late_requests
        result["lateSslDecisionProbe"] = True
    result["checks"] = {
        "httpsNetworkTrust": {"passed": not network_errors, "errors": network_errors},
        "httpsTrust": {"passed": not errors and not differences and not network_errors,
                       "errors": errors + network_errors},
    }
    result["differences"] = differences
    result["trustedRequests"] = trusted
    result["rejectedRequests"] = rejected
    result["cleartextRequests"] = cleartext
    result["redirectRequests"] = redirect
    result["redirectTargetRequests"] = redirect_target
    result["passed"] = bool(result.get("passed")) and not errors and not differences and not network_errors
    if not result["passed"]: result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def cleartext_network_errors(worker_result, requests, target_sdk=33):
    errors = []
    legacy = type(target_sdk) is int and target_sdk < 26
    if worker_result != ("loaded,loaded" if legacy else "loaded,blocked"):
        errors.append("worker allowed/denied result missing or incorrect")
    if not isinstance(requests, dict):
        return errors + ["missing cleartext network evidence"]
    expected_requests = {**ALLOWED_HTTP_PATHS, **(BLOCKED_HTTP_PATHS if legacy else {})}
    for name, path in expected_requests.items():
        observed = requests.get(name)
        if (not isinstance(observed, list) or len(observed) != 1
                or not isinstance(observed[0], dict) or observed[0].get("path") != path):
            errors.append(f"missing allowed network evidence: {name}")
    for name in (() if legacy else BLOCKED_HTTP_CASES):
        if requests.get(name) != []:
            errors.append(f"blocked cleartext reached server or evidence missing: {name}")
    return errors


def validate_cleartext(result, requests, baseline=None):
    """Require real request evidence for allowed paths and none for blocked paths."""
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{32}", token):
        errors.append("invalid fixture token")
    target_sdk = result.get("targetSdk")
    if type(target_sdk) is not int or target_sdk < 1:
        errors.append("invalid host target SDK")
    policy = result.get("networkSecurityPolicy")
    if (not isinstance(policy, dict) or set(policy) != {"127.0.0.1", "localhost"}
            or policy.get("127.0.0.1") is not True or policy.get("localhost") is not False):
        errors.append("host cleartext policy configuration mismatch")
    legacy = type(target_sdk) is int and target_sdk < 26
    for name in ("allowed", "cleartext", "httpRedirect", "page"):
        obs = result.get(name)
        events = obs.get("events") if isinstance(obs, dict) else None
        if (not isinstance(obs, dict) or obs.get("completed") is not True
                or not isinstance(events, list) or not events
                or any(not isinstance(e, dict) or e.get("kind") not in ("start", "finish", "error", "sslError")
                       or not isinstance(e.get("url"), str) or type(e.get("code")) is not int for e in events)
                or not any(e.get("kind") == "finish" for e in events)):
            errors.append(f"incomplete cleartext observation: {name}")
            continue
        if not legacy and name in ("cleartext", "httpRedirect"):
            if not any(e.get("kind") == "error" and e.get("url", "").startswith("http://localhost:") for e in events):
                errors.append(f"missing cleartext denial: {name}")
        elif any(e.get("kind") in ("error", "sslError") for e in events):
            errors.append(f"allowed cleartext load failed: {name}")
    errors.extend(cleartext_network_errors(result.get("workerResult"), requests, target_sdk))
    if baseline is not None:
        for key in ("targetSdk", "networkSecurityPolicy", "allowed", "cleartext", "httpRedirect", "page", "workerResult"):
            actual = normalize_token(result.get(key), token)
            expected = normalize_token(baseline.get(key), baseline.get("token"))
            if actual != expected:
                differences.append({"field": key, "baseline": expected, "candidate": actual})
    return errors, differences


def run_cleartext_policy_scenario(device, extras, out, label, http_server, baseline=None):
    result = device.run_instrumentation(PACKAGE, COMPONENT, {**extras, "cleartextOnly": "true"}, out, label, timeout=80)
    token = result.get("token") or ""
    suffixes = (*ALLOWED_HTTP_PATHS, *BLOCKED_HTTP_CASES)
    with http_server.cookie_probe_lock:
        requests = {suffix: list(http_server.cookie_probe_requests.get(token + suffix, [])) for suffix in suffixes}
    errors, differences = validate_cleartext(result, requests, baseline)
    network_errors = cleartext_network_errors(result.get("workerResult"), requests, result.get("targetSdk"))
    result["checks"] = {
        "cleartextNetwork": {"passed": not network_errors, "errors": network_errors},
        "cleartextPolicy": {"passed": not errors and not differences, "errors": errors},
    }
    result["differences"] = differences
    result["fixtureRequests"] = requests
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]: result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
