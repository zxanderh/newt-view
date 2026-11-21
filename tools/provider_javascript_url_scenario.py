"""Paired framework contract checks for WebView.loadUrl with javascript: URLs."""
from __future__ import annotations

import json
import pathlib
import re

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/.ProviderJavascriptUrlInstrumentation"


def validate_javascript_url(result, base_url, baseline=None):
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing javascript-url token")
    expected_url = base_url.rstrip("/") + "/javascript-page"
    initial, enabled, disabled = (result.get(name) for name in ("initial", "enabled", "disabled"))
    for name, value in (("initial", initial), ("enabled", enabled), ("disabled", disabled)):
        if not isinstance(value, dict) or not isinstance(value.get("document"), dict):
            errors.append(f"missing {name} page observation")
            continue
        if value.get("url") != expected_url or value.get("originalUrl") != expected_url:
            errors.append(f"{name} framework URL changed")
        document = value["document"]
        if document.get("href") != expected_url:
            errors.append(f"{name} document URL changed")
        deltas = value.get("callbackDelta")
        if name != "initial" and (not isinstance(deltas, dict)
                or any(type(deltas.get(key)) is not int for key in ("pageStarts", "pageFinishes", "titleCallbacks"))):
            errors.append(f"missing {name} callback deltas")
    if isinstance(initial, dict) and initial.get("title") != "JavaScript fixture":
        errors.append("initial fixture title mismatch")
    if isinstance(enabled, dict):
        document = enabled.get("document", {})
        if document.get("sideEffect") != "ran" or document.get("marker") != "javascript url mutation":
            errors.append("enabled javascript: URL side effect missing")
        if enabled.get("title") != "JS URL title":
            errors.append("enabled javascript: URL title change missing")
    if isinstance(disabled, dict):
        document = disabled.get("document", {})
        if document.get("sideEffect") is not None or document.get("marker") != "javascript url mutation":
            errors.append("disabled javascript: URL side effect was not blocked")
    callbacks = result.get("callbacks")
    if not isinstance(callbacks, list) or not callbacks:
        errors.append("callback trace missing")
    elif any(not isinstance(item, dict) or item.get("onUi") is not True
             or item.get("kind") not in ("pageStarted", "pageFinished", "title") for item in callbacks):
        errors.append("invalid callback trace")
    if type(result.get("directLoadOverrides")) is not int or result["directLoadOverrides"] != 0:
        errors.append("app-initiated load invoked shouldOverrideUrlLoading")
    if baseline is not None:
        fields = ("initial", "enabled", "disabled", "callbacks")
        for field in fields:
            if result.get(field) != baseline.get(field):
                differences.append({"field": field, "baseline": baseline.get(field), "candidate": result.get(field)})
    return errors, differences


def run_javascript_url_scenario(device, extras, out, label, baseline=None):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, extras, out, label, timeout=75)
    errors, differences = validate_javascript_url(result, extras["baseUrl"], baseline)
    result["instrumentationJavascriptUrl"] = {key: result.get(key) for key in ("initial", "enabled", "disabled", "callbacks")}
    result["checks"] = {"javascriptUrlContract": {"passed": not errors and not differences, "errors": errors}}
    result["javascriptUrlDifferences"] = differences
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
