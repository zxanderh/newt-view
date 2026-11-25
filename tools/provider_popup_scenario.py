"""Paired framework popup creation, messaging and close validation."""
from __future__ import annotations

import json
import pathlib
import re

PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = PACKAGE + "/.ProviderPopupInstrumentation"


def validate_popup(result, fixture_requests, baseline=None):
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token):
        errors.append("invalid popup token")
    if result.get("status") != "passed":
        errors.append("popup instrumentation did not pass")
    rejected, accepted = result.get("rejected"), result.get("accepted")
    for name, case, expected_transport in (("rejected", rejected, 0), ("accepted", accepted, 1)):
        if not isinstance(case, dict):
            errors.append(f"popup observation missing: {name}")
            continue
        if (case.get("createCount") != 1 or case.get("isUserGesture") is not True
                or case.get("createOwner") is not True or case.get("createOnUi") is not True
                or type(case.get("defaultJsAutoOpen")) is not bool):
            errors.append(f"invalid popup request callback evidence: {name}")
        if case.get("transportSent") != expected_transport:
            errors.append(f"popup transport behavior mismatch: {name}")
        page = case.get("page")
        if (not isinstance(page, dict) or page.get("trusted") is not True
                or page.get("activation") is not True
                or not isinstance(page.get("origin"), str) or page.get("sourceOk") is not (name == "accepted")):
            errors.append(f"popup page gesture/opener evidence missing: {name}")
        if isinstance(page, dict) and (page.get("href") != case.get("mainUrl")
                or page.get("origin") != case.get("mainUrl", "").split("/popup-main", 1)[0]):
            errors.append(f"popup main document URL/origin changed: {name}")
        if name == "rejected":
            if (case.get("popupStarts") != 0 or case.get("popupFinishes") != 0
                    or case.get("closeCallbacks") != 0 or not isinstance(page, dict)
                    or page.get("openResult") not in ("null", "opened")):
                errors.append("rejected window was opened")
        else:
            if (case.get("popupStarts", 0) < 1 or case.get("popupFinishes", 0) < 1
                    or case.get("closeCallbacks") != 1 or case.get("closeOwner") is not True
                    or case.get("closeOnUi") is not True or not isinstance(page, dict)
                    or page.get("openResult") != "opened"
                    or not isinstance(page.get("message"), dict)
                    or page["message"].get("storage") is not True
                    or page["message"].get("token") != token
                    or page["message"].get("href") != case.get("targetUrl")):
                errors.append("accepted popup navigation/message/close contract mismatch")
    if not isinstance(fixture_requests, list):
        errors.append("popup fixture request evidence missing")
        fixture_requests = []
    actual = [(row.get("phase"), row.get("path")) for row in fixture_requests if isinstance(row, dict)]
    expected = [("reject", "/popup-main"), ("accept", "/popup-main"), ("accept", "/popup-target")]
    if actual != expected:
        errors.append("popup fixture request sequence mismatch")
    if baseline is not None:
        def normalized(value, source_token):
            encoded = json.dumps(value, sort_keys=True)
            return encoded.replace(source_token, "<token>") if source_token else encoded
        for key in ("rejected", "accepted"):
            expected_value, actual_value = baseline.get(key), result.get(key)
            if normalized(expected_value, baseline.get("token")) != normalized(actual_value, token):
                differences.append({"field": key, "baseline": expected_value, "candidate": actual_value})
    return errors, differences


def run_popup_scenario(device, extras, out, label, fixture_server, baseline=None):
    result = device.run_instrumentation(PACKAGE, COMPONENT, extras, out, label, timeout=80)
    token = result.get("token") or ""
    with fixture_server.popup_lock:
        requests = list(fixture_server.popup_requests.get(token, []))
    errors, differences = validate_popup(result, requests, baseline)
    result["fixtureRequests"] = requests
    result["popupErrors"] = errors
    result["popupDifferences"] = differences
    result["checks"] = {
        "popupWindowBehavior": {"passed": not errors, "errors": errors},
        "popupWindowContract": {"passed": not errors and not differences,
                                "differences": [difference["field"] for difference in differences]},
    }
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
