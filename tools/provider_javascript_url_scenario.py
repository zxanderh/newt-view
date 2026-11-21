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
    for name, keys in (("encoded", ("href", "origin", "value", "marker")),
                       ("replacement", ("href", "origin", "body", "replacement", "oldMarker"))):
        value = result.get(name)
        document = value.get("document") if isinstance(value, dict) else None
        delta = value.get("callbackDelta") if isinstance(value, dict) else None
        if (not isinstance(value, dict) or not isinstance(document, dict)
                or any(key not in document for key in keys)
                or not isinstance(delta, dict)
                or any(type(delta.get(key)) is not int for key in ("pageStarts", "pageFinishes", "titleCallbacks"))
                or any(key not in value for key in ("url", "originalUrl", "title"))):
            errors.append(f"missing {name} observation")
            continue
        if value.get("url") != expected_url or value.get("originalUrl") != expected_url or document.get("href") != expected_url:
            errors.append(f"{name} changed the document URL or original URL")
        if document.get("origin") != base_url.rstrip("/"):
            errors.append(f"{name} changed the document origin")
        if delta.get("pageStarts") or delta.get("pageFinishes"):
            errors.append(f"{name} emitted a page lifecycle callback")
        if name == "encoded" and document.get("value") != "encoded # %":
            errors.append("encoded javascript: URL did not decode source")
        if name == "replacement":
            if (document.get("body") != "replacement body" or document.get("replacement") != "replacement body"
                    or document.get("oldMarker") is not None or value.get("title") != "JS replacement"):
                errors.append("string-result javascript: URL did not replace the document")
            progress = value.get("progressTrace")
            if (not isinstance(progress, list) or not progress or progress[-1] != 100
                    or any(type(value) is not int or value < 0 or value > 100 for value in progress)
                    or progress != sorted(progress)):
                errors.append("string-result javascript: URL did not report completed progress")
    if result.get("afterReplacement") != {"url": base_url.rstrip("/") + "/navigation/a", "pageStarts": 1, "pageFinishes": 1}:
        errors.append("HTTP load after the replacement is missing its lifecycle callbacks")
    callbacks = result.get("callbacks")
    if not isinstance(callbacks, list) or not callbacks:
        errors.append("callback trace missing")
    elif any(not isinstance(item, dict) or item.get("onUi") is not True
             or item.get("kind") not in ("pageStarted", "pageFinished", "title") for item in callbacks):
        errors.append("invalid callback trace")
    if type(result.get("directLoadOverrides")) is not int or result["directLoadOverrides"] != 0:
        errors.append("app-initiated load invoked shouldOverrideUrlLoading")
    if baseline is not None:
        fields = ("initial", "enabled", "disabled", "encoded", "replacement", "afterReplacement", "callbacks")
        for field in fields:
            current, prior = result.get(field), baseline.get(field)
            if field == "replacement" and isinstance(current, dict) and isinstance(prior, dict):
                # Intermediate progress values come from each engine's estimator.
                current = {key: value for key, value in current.items() if key != "progressTrace"}
                prior = {key: value for key, value in prior.items() if key != "progressTrace"}
            if current != prior:
                differences.append({"field": field, "baseline": prior, "candidate": current})
    return errors, differences


def run_javascript_url_scenario(device, extras, out, label, baseline=None):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, extras, out, label, timeout=75)
    errors, differences = validate_javascript_url(result, extras["baseUrl"], baseline)
    result["instrumentationJavascriptUrl"] = {key: result.get(key) for key in ("initial", "enabled", "disabled", "encoded", "replacement", "afterReplacement", "callbacks")}
    result["checks"] = {"javascriptUrlContract": {"passed": not errors and not differences, "errors": errors}}
    result["javascriptUrlDifferences"] = differences
    if baseline is not None and isinstance(result.get("replacement"), dict):
        current = result["replacement"].get("progressTrace")
        prior = (baseline.get("replacement") or {}).get("progressTrace")
        if current != prior:
            result["replacementProgressDifference"] = {"baseline": prior, "candidate": current}
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
