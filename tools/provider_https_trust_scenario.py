"""Validate host-scoped localhost CA trust and the IP TLS rejection control."""
import json
import pathlib
import re

PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = PACKAGE + "/dev.geckowebview.frameworkhost.ProviderHttpsTrustInstrumentation"


def validate(result, trusted_requests, rejected_requests, baseline=None):
    errors, differences = [], []
    if not re.fullmatch(r"[0-9a-f]{32}", str(result.get("token", ""))):
        errors.append("invalid fixture token")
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
    if baseline is not None:
        for key in ("trusted", "rejected"):
            if result.get(key) != baseline.get(key):
                differences.append({"field": key, "baseline": baseline.get(key), "candidate": result.get(key)})
    return errors, differences


def run_https_trust_scenario(device, extras, out, label, server, baseline=None):
    result = device.run_instrumentation(PACKAGE, COMPONENT, extras, out, label, timeout=50)
    token = result.get("token") or ""
    with server.cookie_probe_lock:
        trusted = list(server.cookie_probe_requests.get(token + "trusted", []))
        rejected = list(server.cookie_probe_requests.get(token + "rejected", []))
    errors, differences = validate(result, trusted, rejected, baseline)
    result["checks"] = {"httpsTrust": {"passed": not errors and not differences, "errors": errors}}
    result["differences"] = differences
    result["trustedRequests"] = trusted
    result["rejectedRequests"] = rejected
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]: result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
