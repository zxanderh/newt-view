"""Opt-in hostname mismatch observation with a trusted localhost-only leaf."""
import base64
import hashlib
import json
import pathlib
import re
from provider_https_trust_scenario import PACKAGE, COMPONENT, normalize_token


def validate_hostname(result, requests, leaf_digest, baseline=None):
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{32}", token): errors.append("invalid token")
    oracle = result.get("hostnameOracle")
    keys = {"localhostDnsSan", "ipSanAbsent", "localhostCaTrusted", "ipCaTrusted"}
    if not isinstance(oracle, dict) or set(oracle) != keys or any(oracle[k] is not True for k in keys):
        errors.append("hostname identity or trust control incomplete")
    for name, suffix in (("hostnameTrusted", "hostnametrusted"), ("hostnameCancel", "hostnamecancel"), ("hostnameProceed", "hostnameproceed")):
        obs = result.get(name)
        events = obs.get("events") if isinstance(obs, dict) else None
        if (not isinstance(obs, dict) or type(obs.get("completed")) is not bool or not isinstance(events, list)
                or not events or any(not isinstance(e, dict) or e.get("owner") is not True or e.get("onUi") is not True
                or e.get("kind") not in ("start", "finish", "error", "sslError") or not isinstance(e.get("url"), str)
                or type(e.get("code")) is not int for e in events)):
            errors.append(f"incomplete callback evidence: {name}"); continue
        ssl = [e for e in events if e["kind"] == "sslError"]
        if name == "hostnameCancel":
            if (len(ssl) != 1 or ssl[0]["code"] != 2 or not ssl[0]["url"].startswith("https://127.0.0.1:")
                    or not ssl[0]["url"].endswith(str(token) + suffix) or obs.get("certificateSha256") != leaf_digest):
                errors.append("typed hostname mismatch cancellation evidence missing")
        if name == "hostnameTrusted" and (ssl or obs.get("completed") is not True):
            errors.append("trusted localhost positive control failed")
        rows = requests.get(name) if isinstance(requests, dict) else None
        if not isinstance(rows, list) or any(not isinstance(row, dict) or row.get("path") != "/cookie-probe" for row in rows) or len(rows) > 1:
            errors.append(f"network evidence invalid: {name}")
        elif name == "hostnameTrusted" and len(rows) != 1:
            errors.append("trusted localhost request missing")
        elif name == "hostnameCancel" and rows:
            errors.append("cancelled hostname request reached server")
        if baseline is not None:
            actual = normalize_token(obs, token); expected = normalize_token(baseline.get(name), baseline.get("token"))
            if actual != expected: differences.append({"field": name, "baseline": expected, "candidate": actual})
            expected_rows = baseline.get("hostnameRequests", {}).get(name)
            if rows != expected_rows: differences.append({"field": name + "Requests", "baseline": expected_rows, "candidate": rows})
    if baseline is not None and oracle != baseline.get("hostnameOracle"):
        differences.append({"field": "hostnameOracle", "baseline": baseline.get("hostnameOracle"), "candidate": oracle})
    return errors, differences


def run_https_hostname_scenario(device, extras, out, label, server, baseline=None):
    result = device.run_instrumentation(PACKAGE, COMPONENT, {**extras, "hostnameMismatchProbe": "true"}, out, label, timeout=90)
    token = result.get("token") or ""
    with server.cookie_probe_lock:
        requests = {name: list(server.cookie_probe_requests.get(token + suffix, [])) for name, suffix in
                    (("hostnameTrusted", "hostnametrusted"), ("hostnameCancel", "hostnamecancel"), ("hostnameProceed", "hostnameproceed"))}
    try:
        leaf_digest = hashlib.sha256(base64.b64decode(extras["tlsFixtureLeaf"], validate=True)).hexdigest()
        errors, differences = validate_hostname(result, requests, leaf_digest, baseline)
    except (KeyError, ValueError, TypeError): errors, differences = ["invalid fixture leaf"], []
    result["checks"] = {"httpsHostnameMismatch": {"passed": not errors and not differences, "errors": errors}}
    result["hostnameRequests"] = requests
    result["differences"] = differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]: result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
