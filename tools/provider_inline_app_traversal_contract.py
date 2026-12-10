"""Paired contract for app-driven traversal of unactivated inline fragment entries."""
from __future__ import annotations

import json

ORIGINAL_INLINE_URL = "data:text/html;charset=utf-8;base64,"
CASES = ("goBack", "goBackOrForward")


def _normalized(value, token):
    if isinstance(value, dict):
        return {key: _normalized(item, token) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalized(item, token) for item in value]
    if isinstance(value, str) and token:
        return value.replace(token, "<token>")
    return value


def validate(result, events, base_url, baseline=None):
    errors, differences = [], []
    if not isinstance(result, dict) or result.get("status") != "passed":
        return ["app fragment traversal instrumentation did not pass"], differences
    token = result.get("token")
    if not isinstance(token, str) or not token:
        return ["app fragment traversal token missing"], differences
    if events != []:
        errors.append("inline fragment traversal made a fixture request")

    cases = result.get("appInlineFragmentTraversal")
    if not isinstance(cases, dict) or set(cases) != set(CASES):
        errors.append("app traversal case inventory mismatch")
        cases = cases if isinstance(cases, dict) else {}
    origin = base_url.rstrip("/")
    original = ORIGINAL_INLINE_URL
    for name in CASES:
        item = cases.get(name)
        if not isinstance(item, dict):
            continue
        root = f"{origin}/local-content/{token}/app-fragment-traversal/{name}/"
        history_url = root + "history-entry"
        initial, fragment, traversal = (item.get(key) for key in ("initial", "fragment", "traversal"))
        if not all(isinstance(value, dict) for value in (initial, fragment, traversal)):
            errors.append(f"{name} observation inventory incomplete")
            continue
        first_doc = initial.get("document")
        fragment_doc = fragment.get("document")
        final_doc = traversal.get("document")
        if (initial.get("url") != history_url or initial.get("originalUrl") != original
                or not isinstance(first_doc, dict) or first_doc.get("href") != root
                or first_doc.get("url") != root or first_doc.get("text") != "unactivated fragment 世界"
                or first_doc.get("origin") != origin or first_doc.get("realmOrigin") != origin):
            errors.append(f"{name} initial inline document identity mismatch")
        if (not isinstance(fragment_doc, dict) or fragment_doc.get("href") != root + "#unactivated"
                or fragment_doc.get("hash") != "#unactivated" or fragment_doc.get("hashChanges") != 1
                or fragment_doc.get("text") != "unactivated fragment 世界"
                or fragment_doc.get("origin") != origin or fragment_doc.get("realmOrigin") != origin):
            errors.append(f"{name} script-created fragment was not observed")
        for label, document in (("initial", first_doc), ("fragment", fragment_doc), ("traversal", final_doc)):
            if isinstance(document, dict) and (document.get("trustedClick") is not False
                    or document.get("hasBeenActive") is not False):
                errors.append(f"{name} {label} page had user activation")
        before_history, fragment_history = initial.get("history"), fragment.get("history")
        if (not isinstance(before_history, dict) or before_history.get("index") != 0
                or before_history.get("entries") != [{"url": original, "originalUrl": original}]):
            errors.append(f"{name} initial history mismatch")
        doubled = [{"url": original, "originalUrl": original}] * 2
        if (not isinstance(fragment_history, dict) or fragment_history.get("index") != 1
                or fragment_history.get("entries") != doubled):
            errors.append(f"{name} fragment history entry missing")
        final_history = traversal.get("history")
        if (traversal.get("url") != history_url or traversal.get("originalUrl") != original
                or not isinstance(final_history, dict) or final_history.get("entries") != doubled
                or final_history.get("index") not in (0, 1) or not isinstance(final_doc, dict)):
            errors.append(f"{name} traversal history observation invalid")
        elif ((final_history["index"] == 1 and (final_doc.get("hash") != "#unactivated"
                  or final_doc.get("href") != root + "#unactivated" or final_doc.get("hashChanges") != 1
                  or final_doc.get("origin") != origin or final_doc.get("realmOrigin") != origin))
              or (final_history["index"] == 0 and (final_doc.get("hash") != ""
                  or final_doc.get("href") != root or final_doc.get("hashChanges") not in (1, 2)
                  or final_doc.get("origin") != origin or final_doc.get("realmOrigin") != origin))):
            errors.append(f"{name} traversal DOM and history index disagree")
        callbacks = traversal.get("callbacks")
        if (not isinstance(callbacks, list) or any(not isinstance(row, dict)
                or row.get("owner") is not True or row.get("onUi") is not True for row in callbacks)):
            errors.append(f"{name} traversal callback ownership evidence invalid")

    callbacks = result.get("callbacks")
    if (not isinstance(callbacks, list) or any(not isinstance(row, dict)
            or row.get("owner") is not True or row.get("onUi") is not True for row in callbacks)):
        errors.append("page callback owner/Looper evidence invalid")

    if baseline is not None:
        if not isinstance(baseline, dict) or baseline.get("status") != "passed":
            errors.append("stock app traversal baseline did not pass")
        else:
            for key in ("appInlineFragmentTraversal", "callbacks"):
                current = _normalized(result.get(key), token)
                expected = _normalized(baseline.get(key), baseline.get("token"))
                if json.dumps(current, sort_keys=True) != json.dumps(expected, sort_keys=True):
                    differences.append({"field": key, "baseline": expected, "candidate": current})
    final_case = cases.get("goBackOrForward")
    final_traversal = final_case.get("traversal") if isinstance(final_case, dict) else None
    final_history = final_traversal.get("history") if isinstance(final_traversal, dict) else None
    if result.get("history") != final_history:
        errors.append("top-level history does not match the final app traversal observation")
    return errors, differences
