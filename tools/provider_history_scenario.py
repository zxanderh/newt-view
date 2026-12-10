"""Paired framework history navigation validation."""
from __future__ import annotations

import json
import pathlib
import re

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/dev.geckowebview.frameworkhost.ProviderHistoryInstrumentation"
CHECKS = {"fourEntries", "backThree", "forwardTwo", "outOfRange", "forwardBranch", "clearHistory"}
LIST_CHECKS = {"initialEmpty", "fourEntries", "traversalAndSnapshot", "bounds", "branchReplacement", "clearHistory", "redirectMetadata", "redirectChain"}
BOUNDS = {
    "fourEntries": ("D", (True, True, True, False, False, False)),
    "backThree": ("A", (False, False, False, True, True, True)),
    "forwardTwo": ("C", (False, True, True, True, False, False)),
    "outOfRange": ("C", (False, True, True, True, False, False)),
    "replacedForward": ("D", (True, True, True, False, False, False)),
    "cleared": ("D", (False, False, False, False, False, False)),
}
OFFSETS = ("minus3", "minus2", "minus1", "plus1", "plus2", "plus3")


def normalize_history_tokens(value, token):
    if isinstance(value, str):
        return value.replace("token=" + token, "token=<token>")
    if isinstance(value, list):
        return [normalize_history_tokens(item, token) for item in value]
    if isinstance(value, dict):
        return {key: normalize_history_tokens(item, token) for key, item in value.items()}
    return value


def validate_history(result, base_url, baseline=None):
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing or invalid history token")
    checks = result.get("checks")
    if not isinstance(checks, dict) or set(checks) != CHECKS or any(value != "passed" for value in checks.values()):
        errors.append("history instrumentation checks missing or failed")
    observations = result.get("observations")
    if not isinstance(observations, dict):
        errors.append("history observations missing")
        observations = {}
    initial = observations.get("initial")
    if not isinstance(initial, dict):
        errors.append("initial history snapshot missing")
    else:
        for key in ("back", "forward", *OFFSETS, "zero", "minimum", "maximum"):
            if type(initial.get(key)) is not bool:
                errors.append(f"invalid initial {key} observation")
    def url(entry):
        return f"{base_url.rstrip('/')}/history?token={token}&entry={entry}"
    for name, (entry, expected) in BOUNDS.items():
        item = observations.get(name)
        if not isinstance(item, dict):
            errors.append(f"missing history snapshot: {name}")
            continue
        if item.get("url") != url(entry):
            errors.append(f"history URL mismatch: {name}")
        if any(type(item.get(key)) is not bool or item[key] != value for key, value in zip(OFFSETS, expected)):
            errors.append(f"history offset bounds mismatch: {name}")
        for key in ("zero", "minimum", "maximum"):
            if type(item.get(key)) is not bool:
                errors.append(f"{key}-offset observation missing: {name}")
        if item.get("back") is not expected[2] or item.get("forward") is not expected[3]:
            errors.append(f"history back/forward mismatch: {name}")
    pages = result.get("pages")
    expected_pages = [url(entry) for entry in ("A", "B", "C", "D", "A", "C", "D")]
    if not isinstance(pages, list):
        errors.append("history page callback trace missing")
    else:
        position = 0
        for page in pages:
            if position < len(expected_pages) and page == expected_pages[position]:
                position += 1
        if position != len(expected_pages):
            errors.append("history page callback trace incomplete or out of order")
    for action in ("zeroAction", "minimumAction", "maximumAction"):
        item = observations.get(action)
        if (not isinstance(item, dict) or not isinstance(item.get("before"), dict)
                or not isinstance(item.get("after"), dict) or type(item.get("finishedDelta")) is not int):
            errors.append(f"missing navigation observation: {action}")
        elif action == "zeroAction" and (item["before"].get("url") != url("D") or not isinstance(item["after"].get("url"), str) or item["finishedDelta"] < 0):
            errors.append("invalid zero navigation observation")
    if baseline is not None:
        other = baseline.get("observations")
        if not isinstance(other, dict): other = {}
        for name in ("initial", *BOUNDS):
            current, reference = observations.get(name), other.get(name)
            for key in ("zero", "minimum", "maximum"):
                actual = current.get(key) if isinstance(current, dict) else None
                expected = reference.get(key) if isinstance(reference, dict) else None
                if type(actual) is not bool or type(expected) is not bool or actual != expected:
                    differences.append({"field": f"{name}.{key}", "baseline": expected, "candidate": actual})
        for name in ("zeroAction", "minimumAction", "maximumAction"):
            current, reference = observations.get(name), other.get(name)
            def outcome(value):
                if not isinstance(value, dict) or not isinstance(value.get("before"), dict) or not isinstance(value.get("after"), dict) or type(value.get("finishedDelta")) is not int:
                    return None
                return {"urlChanged": value["before"].get("url") != value["after"].get("url"), "finishedDelta": value["finishedDelta"]}
            actual, expected = outcome(current), outcome(reference)
            if actual is None or expected is None or actual != expected:
                differences.append({"field": name, "baseline": expected, "candidate": actual})
    return errors, differences


def run_history_scenario(device, extras, out, label, baseline=None, strict_extremes=True):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, extras, out, label, timeout=90)
    errors, differences = validate_history(result, extras["baseUrl"], baseline)
    result["instrumentationChecks"] = result.get("checks")
    extreme = [item for item in differences if item["field"].endswith((".minimum", ".maximum")) or item["field"] in ("minimumAction", "maximumAction")]
    blocking = differences if strict_extremes else [item for item in differences if item not in extreme]
    result["checks"] = {"historyContract": {"passed": not errors and not blocking, "errors": errors}}
    result["historyDifferences"] = differences
    result["extremeDifferences"] = extreme
    result["historyScope"] = "full observed offsets" if strict_extremes else "normal signed offsets; extreme differences remain unresolved"
    result["checksPassed"] = not errors and not blocking
    result["passed"] = bool(result.get("passed")) and not errors and not blocking
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def validate_history_list(result, base_url, baseline=None):
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing or invalid history-list token")
    checks = result.get("historyListChecks")
    if not isinstance(checks, dict) or set(checks) != LIST_CHECKS or any(value != "passed" for value in checks.values()):
        errors.append("history-list instrumentation checks missing or failed")
    observations = result.get("historyListObservations")
    if not isinstance(observations, dict):
        errors.append("history-list observations missing")
        observations = {}

    def expected_url(entry):
        return f"{base_url.rstrip('/')}/history?token={token}&entry={entry}"

    def check_snapshot(name, entries, index):
        snapshot = observations.get(name)
        if not isinstance(snapshot, dict) or snapshot.get("size") != len(entries) or snapshot.get("currentIndex") != index:
            errors.append(f"history-list size/index mismatch: {name}")
            return
        items = snapshot.get("items")
        if not isinstance(items, list) or len(items) != len(entries):
            errors.append(f"history-list item count mismatch: {name}")
            return
        for item_index, (item, entry) in enumerate(zip(items, entries)):
            if (not isinstance(item, dict) or item.get("url") != expected_url(entry)
                    or item.get("originalUrl") != expected_url(entry) or item.get("title") != f"History {entry}"):
                errors.append(f"history-list item mismatch: {name}[{item_index}]")

    check_snapshot("initial", [], -1)
    check_snapshot("fourEntries", ["A", "B", "C", "D"], 3)
    check_snapshot("afterTraversal", ["A", "B", "C", "D"], 1)
    check_snapshot("savedAfterTraversal", ["A", "B", "C", "D"], 3)
    if observations.get("savedAfterTraversal") != observations.get("fourEntries"):
        errors.append("copied WebBackForwardList changed after traversal")
    bounds = observations.get("bounds")
    if not isinstance(bounds, dict) or bounds != {"negativeIsNull": True, "sizeIsNull": True}:
        errors.append("history-list out-of-range bounds mismatch")
    check_snapshot("branchReplacement", ["A", "B", "D"], 2)
    check_snapshot("clearHistory", ["D"], 0)
    check_snapshot("loadAfterClear", ["D", "E"], 1)

    redirect = observations.get("redirectHistory")
    if not isinstance(redirect, dict) or redirect.get("size") != 3 or redirect.get("currentIndex") != 2:
        errors.append("redirect history snapshot size/index mismatch")
    else:
        items = redirect.get("items")
        final_url = base_url.rstrip("/") + "/navigation/b"
        original_url = base_url.rstrip("/") + "/navigation/redirect"
        if not isinstance(items, list) or len(items) != 3:
            errors.append("redirect history items missing")
        else:
            item = items[2]
            if not isinstance(item, dict) or item.get("url") != final_url or item.get("title") != "Navigation B":
                errors.append("redirect history final URL/title mismatch")
            elif "originalUrl" not in item or item.get("originalUrl") not in (original_url, final_url, None):
                errors.append("invalid redirect history original URL observation")

    redirect_chain = observations.get("redirectChainHistory")
    chain_start = base_url.rstrip("/") + "/navigation/redirect-chain"
    chain_final = base_url.rstrip("/").replace("127.0.0.1", "localhost", 1) + "/navigation/c"
    if not isinstance(redirect_chain, dict) or redirect_chain.get("size") != 4 or redirect_chain.get("currentIndex") != 3:
        errors.append("cross-origin redirect chain did not create exactly one history entry")
    else:
        items = redirect_chain.get("items")
        if not isinstance(items, list) or len(items) != 4:
            errors.append("cross-origin redirect chain history items missing")
        else:
            item = items[3]
            if (not isinstance(item, dict) or item.get("url") != chain_final
                    or item.get("originalUrl") != chain_start or item.get("title") != "Navigation C"):
                errors.append("cross-origin redirect chain original/final URL or title mismatch")

    pages = result.get("pages")
    expected_pages = [expected_url(entry) for entry in ("A", "B", "C", "D", "B", "D", "E")]
    expected_pages.append(base_url.rstrip("/") + "/navigation/b")
    expected_pages.append(chain_final)
    if not isinstance(pages, list):
        errors.append("history-list callback trace missing")
    else:
        position = 0
        for page in pages:
            if position < len(expected_pages) and page == expected_pages[position]:
                position += 1
        if position != len(expected_pages):
            errors.append("history-list page callback trace incomplete or out of order")

    if baseline is not None:
        reference = baseline.get("historyListObservations")
        if not isinstance(reference, dict):
            errors.append("stock history-list observations missing")
        else:
            baseline_token = baseline.get("token", "")
            actual = normalize_history_tokens(observations, token)
            expected = normalize_history_tokens(reference, baseline_token)
            if actual != expected:
                differences.append({"field": "historyListObservations", "baseline": expected, "candidate": actual})
    return errors, differences


def run_history_list_scenario(device, extras, out, label, baseline=None):
    args = {**extras, "historyList": "true"}
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, args, out, label, timeout=90)
    errors, differences = validate_history_list(result, extras["baseUrl"], baseline)
    result["instrumentationHistoryListChecks"] = result.get("historyListChecks")
    result["checks"] = {"historyListContract": {"passed": not errors and not differences, "errors": errors}}
    result["historyListDifferences"] = differences
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def run_history_favicon_scenario(device, extras, out, label, baseline=None):
    """Compare current favicon, retained history entries and callbacks with stock."""
    args = {**extras, "historyFavicon": "true"}
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, args, out, label, timeout=75)
    token = result.get("token")
    observations = result.get("historyFaviconObservations")
    errors = []
    if not result.get("passed"):
        errors.append("history favicon instrumentation did not complete")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing or invalid history favicon token")
    if not isinstance(observations, dict):
        errors.append("history favicon observations missing")
        observations = {}
    for key in ("afterA", "afterB", "noIcon", "retainedSnapshotAfterNoIcon", "backToB", "callbackTrace"):
        if key not in observations:
            errors.append(f"history favicon observation missing: {key}")
    callbacks = observations.get("callbackTrace")
    if not isinstance(callbacks, list) or any(not isinstance(event, dict)
            or event.get("owner") is not True or event.get("onUi") is not True for event in callbacks):
        errors.append("history favicon callback owner or Looper mismatch")
    differences = []
    if baseline is not None and not errors:
        reference = baseline.get("historyFaviconObservations", {})
        actual = normalize_history_tokens(observations, token)
        expected = normalize_history_tokens(reference, baseline["token"])
        differences = [key for key in expected if expected[key] != actual.get(key)]
    result["historyFaviconDifferences"] = differences
    result["historyFaviconContract"] = {
        "passed": not errors and not differences,
        "errors": errors,
    }
    result["checks"] = {"historyFavicon": result["historyFaviconContract"]}
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and result["checksPassed"]
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def run_saved_state_scenario(device, extras, out, label):
    component = FRAMEWORK_PACKAGE + "/.ProviderSavedStateInstrumentation"
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, component, extras, out, label, timeout=75)
    observations = result.get("observations", {})
    history = observations.get("saveReturn")
    errors = []
    if not result.get("passed"):
        errors.append("saved state instrumentation did not complete")
    prefix = f"{extras['baseUrl']}/history?token={result.get('token')}&entry="
    expected_items = [{"url": prefix + entry, "originalUrl": prefix + entry, "title": "History " + entry}
                      for entry in ("A", "B", "C")]
    if history != {"size": 3, "currentIndex": 1, "items": expected_items}:
        errors.append("save did not synchronously return A/B/C history at B")
    elif (history != observations.get("sourceBeforeSave", {}).get("history")
          or observations.get("restoreReturn") != history
          or observations.get("restoreImmediate", {}).get("history") != history):
        errors.append("save and immediate restore history differ")
    for phase in ("restoreImmediate", "restoreAfterTwoSeconds"):
        view = observations.get(phase, {})
        if (any(view.get(key) != value for key, value in expected_items[1].items())
                or view.get("canGoBack") is not True or view.get("canGoForward") is not True
                or view.get("history") != history):
            errors.append(f"restored WebView state mismatch: {phase}")
    expected_callbacks = [{"kind": kind, "url": prefix + "B", "owner": True, "onUi": True}
                          for kind in ("start", "finish")]
    if observations.get("restoreCallbacks") != expected_callbacks:
        errors.append("restored entry callback trace mismatch")
    if not observations.get("bundle", {}).get("keys"):
        errors.append("saved Bundle did not carry state")
    malformed = observations.get("malformed", {})
    if ("return" not in malformed or malformed["return"] is not None
            or malformed.get("view", {}).get("history") != {"size": 0, "currentIndex": -1, "items": []}):
        errors.append("malformed Bundle did not leave an empty view")
    if ("truncatedReturn" not in malformed or malformed["truncatedReturn"] is not None
            or malformed.get("truncatedView", {}).get("history") != {"size": 0, "currentIndex": -1, "items": []}):
        errors.append("truncated saved state did not leave an empty view")
    result["checks"] = {"savedState": {"passed": not errors, "errors": errors}}
    result["passed"] = not errors
    if errors:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def run_saved_state_presentation_scenario(device, extras, out, label, baseline=None):
    """Compare restored form and scroll state after each provider reaches an edited page."""
    args = {**extras, "savedStatePresentation": "true"}
    component = FRAMEWORK_PACKAGE + "/.ProviderSavedStateInstrumentation"
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, component, args, out, label, timeout=75)
    observations = result.get("observations", {})
    errors = []
    token = result.get("token")
    prefix = f"{extras['baseUrl']}/saved-state-presentation?token={token}&entry="
    expected_history = {"size": 3, "currentIndex": 1, "items": [
        {"url": prefix + entry, "originalUrl": prefix + entry, "title": "Presentation " + entry}
        for entry in ("A", "B", "C")
    ]}
    for name in ("sourceBeforeSave", "restoreImmediate", "restoreAfterTwoSeconds"):
        if observations.get(name, {}).get("history") != expected_history:
            errors.append(f"saved-state history observation missing or mismatched: {name}")
    if observations.get("saveReturn") != expected_history or observations.get("restoreReturn") != expected_history:
        errors.append("saved-state Bundle round trip history observation missing or mismatched")
    for name in ("presentationSource", "presentationRestored"):
        sample = observations.get(name)
        if (not isinstance(sample, dict) or not isinstance(sample.get("page"), dict)
                or "value" not in sample["page"] or "scrollY" not in sample["page"]
                or "viewScrollY" not in sample):
            errors.append(f"missing saved-state presentation observation: {name}")
    source_page = observations.get("presentationSource", {}).get("page", {})
    source_scroll = source_page.get("scrollY")
    input_state = observations.get("presentationInput", {})
    if any(input_state.get(field) is not True for field in ("focused", "activated", "tapped")):
        errors.append("source did not confirm trusted input and focus")
    if (source_page.get("value") != "ui-safe-note" or not isinstance(source_scroll, (int, float))
            or not 0 < source_scroll <= source_page.get("bodyHeight", 0)):
        errors.append("source did not reach the requested form value and a nonzero scroll position")
    if not result.get("passed"):
        errors.append("saved state presentation instrumentation did not complete")
    differences = []
    if baseline:
        reference = baseline.get("observations", {})
        expected = reference.get("presentationRestored", {}).get("page", {})
        actual = observations.get("presentationRestored", {}).get("page", {})
        for field in ("value", "scrollY"):
            if expected.get(field) != actual.get(field):
                differences.append({"field": field, "baseline": expected.get(field), "candidate": actual.get(field)})
    result["savedStatePresentationDifferences"] = differences
    result["passed"] = not errors and not differences
    result["checks"] = {"savedStatePresentation": {"passed": result["passed"], "errors": errors}}
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
