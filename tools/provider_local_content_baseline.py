#!/usr/bin/env python3
"""Capture stock loadDataWithBaseURL behavior without changing provider selection."""
import argparse
import datetime
import json
import pathlib
import re
import traceback

import provider_local_cache_contract
import provider_inline_app_traversal_contract
import provider_local_content_uri_contract
import provider_local_mime_contract
import provider_local_origin_contract
import waydroid

PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = PACKAGE + "/.ProviderLocalContentInstrumentation"
ANDROID_RESOURCE_COMPONENT = PACKAGE + "/.ProviderAndroidResourceInstrumentation"
FILE_ACCESS_COMPONENT = PACKAGE + "/.ProviderFileAccessInstrumentation"
ORIGINAL_INLINE_URL = "data:text/html;charset=utf-8;base64,"


def validate(result, fixture_events):
    errors = []
    if not isinstance(result, dict) or result.get("status") != "passed":
        return ["instrumentation did not pass"]
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing fixture token")
    observations = {key: result.get(key) for key in ("withBase", "nullBase")}
    for label, item in observations.items():
        if not isinstance(item, dict) or not isinstance(item.get("document"), dict):
            errors.append(f"missing {label} document observation")
            continue
        if "callbackUrl" not in item or "url" not in item or "originalUrl" not in item:
            errors.append(f"missing {label} callback/framework URL fields")
        doc = item["document"]
        for key in ("href", "origin", "baseURI", "url", "text", "imageComplete", "imageNaturalWidth"):
            if key not in doc:
                errors.append(f"missing {label} document field: {key}")
        if label == "withBase" and doc.get("text") != "café 世界":
            errors.append("Unicode payload did not survive")
        if label == "withBase" and (doc.get("imageComplete") is not True or doc.get("imageNaturalWidth") != 1):
            errors.append("relative image did not decode")
        if label == "nullBase" and doc.get("text") != "null base 世界":
            errors.append("null-base Unicode payload did not survive")
    expected_path = f"/local-content/{token}/base/relative.png" if token else None
    image_hits = [event for event in fixture_events if event.get("path") == expected_path]
    if "httpReload" in result and len(image_hits) != 2:
        errors.append("HTTP inline load and reload did not each request the image")
    elif "httpReload" not in result and len(image_hits) != 1:
        errors.append("relative base-URL image did not make exactly one fixture request")
    if any(event.get("path") == f"/local-content/{token}/history-entry" for event in fixture_events):
        errors.append("history URL was fetched")
    callbacks = result.get("callbacks")
    if not isinstance(callbacks, list) or sum(1 for row in callbacks if isinstance(row, dict) and row.get("kind") == "pageFinished") < 2:
        errors.append("missing callback trace")
    return errors


def validate_fresh_inline_null(result, events):
    if result.get("status") != "passed":
        return ["instrumentation did not pass"]
    url, original = "about:blank", ORIGINAL_INLINE_URL
    expected = {"url": url, "originalUrl": original, "callbackUrl": url,
                "document": {"href": url, "baseURI": url, "url": url, "origin": "null", "realmOrigin": "null",
                             "text": "fresh null base 世界", "imageComplete": False, "imageNaturalWidth": 0}}
    errors = []
    if result.get("freshNullBase") != expected:
        errors.append("fresh null-base URL, payload or opaque origin mismatch")
    if result.get("history") != {"index": 0, "entries": [{"url": original, "originalUrl": original}]}:
        errors.append("fresh null-base history mismatch")
    if result.get("callbacks") != [
            {"phase": "freshNullBase", "kind": callback, "url": url, "owner": True, "onUi": True}
            for callback in ("pageStarted", "pageFinished")]:
        errors.append("fresh null-base callback trace mismatch")
    if events:
        errors.append("fresh null-base load made a fixture request")
    return errors


def validate_fragments(result, original, *, activated=False):
    initial = result["withBase"]
    base = initial["document"]["url"]
    entries = [{"url": original, "originalUrl": original} for _ in range(2)]
    phases = (
        ("addFragment", 1, 1, base + "#unicode", original),
        ("backFromFragment", 2, 0, base, base),
        ("forwardToFragment", 2, 1, base, base),
        ("returnFromFragment", 2, 0, base, base),
    )
    fragment_observations = result.get("fragments", {})
    errors, callbacks = [], []
    for phase, changes, index, url, callback_url in phases:
        expected = {
            "url": initial["url"],
            "originalUrl": original,
            "document": {**initial["document"], "href": url, "baseURI": url, "url": url, "hashChanges": changes},
            "history": {"index": index, "entries": entries},
        }
        if activated:
            expected["document"]["trustedClick"] = True
        if fragment_observations.get(phase) != expected:
            errors.append(f"inline fragment URL, history or document mismatch: {phase}")
        callbacks.append({"phase": phase, "kind": "pageFinished", "url": callback_url, "owner": True, "onUi": True})
    return errors, callbacks


def validate_history_api(result, events, base, baseline=None):
    if not result.get("passed"):
        return [result.get("detail", "inline History API instrumentation did not pass")]
    errors = []
    root = f"{base}/local-content/{result['token']}/history-api/"
    for label, step in (("inlineHistoryReplace", "replace"), ("inlineHistoryPush", "push"),
                        ("inlineHistoryBack", "replace")):
        item = result.get(label, {})
        document = item.get("document") or {}
        path = "replaced" if step == "replace" else "pushed"
        url = root if label == "inlineHistoryBack" else root + f"{path}?step={step}"
        if (item.get("stateObserved") is not True or document.get("url") != url or document.get("href") != url
                or document.get("state") != {"step": step} or document.get("text") != "history API 世界"):
            errors.append(f"{label} did not preserve the inline payload and selected state")
    if result.get("inlineHistoryApiEvents") != [
            {"href": root, "state": {"step": "replace"}, "type": "popstate"}]:
        errors.append("inline History API popstate trace mismatch")
    if events:
        errors.append("inline History API made a fixture request")
    if baseline is not None:
        for key in ("inlineHistoryInitial", "inlineHistoryReplace", "inlineHistoryPush", "inlineHistoryBack",
                    "inlineHistoryApiHistory", "callbacks"):
            actual = json.dumps(result.get(key), sort_keys=True).replace(result["token"], "<token>")
            expected = json.dumps(baseline.get(key), sort_keys=True).replace(baseline["token"], "<token>")
            if actual != expected:
                errors.append(f"{key} differs from stock")
    return errors


def validate_history_api_cold(result, events, baseline=None):
    if not result.get("passed"):
        return [result.get("detail", "cold History API instrumentation did not pass")]
    errors = []
    initial = result.get("inlineHistoryColdInitial", {}).get("cacheState", {})
    restored = result.get("inlineHistoryColdRestored", {})
    state = restored.get("cacheState", {})
    if (not initial.get("realmId") or not state.get("realmId") or state.get("realmId") == initial.get("realmId")
            or state.get("persisted") is not False or state.get("text") != "history API cold 世界"):
        errors.append("cold History API traversal did not recreate the inline document")
    history = result.get("inlineHistoryColdHistory", {})
    if history.get("index") != 1 or len(history.get("entries", [])) != 12:
        errors.append("cold History API traversal did not return to the pushed entry")
    if events:
        errors.append("cold History API traversal made a fixture request")
    if baseline is not None:
        def observations(trial):
            item = trial["inlineHistoryColdRestored"]
            cache_state = {key: value for key, value in item.get("cacheState", {}).items() if key != "realmId"}
            keys = ("inlineHistoryColdEvents", "inlineHistoryColdHistory", "inlineHistoryColdCallbacks")
            values = {key: trial.get(key) for key in keys}
            values["restored"] = {**item, "cacheState": cache_state}
            return json.dumps(values, sort_keys=True).replace(trial["token"], "<token>")
        if observations(result) != observations(baseline):
            errors.append("cold History API restoration differs from stock")
    return errors


def run_local_content_scenario(device, extras, out, label, http_server, https_server=None, baseline=None):
    result = device.run_instrumentation(PACKAGE, COMPONENT, extras, out, label, 75)
    with http_server.local_content_lock:
        http_events = list(http_server.local_content_events.get(result.get("token"), []))
    events = list(http_events)
    if https_server is not None:
        with https_server.local_content_lock:
            events.extend(https_server.local_content_events.get(result.get("token"), []))
    fresh_null = extras.get("freshInlineNull") == "true"
    origin_policy = extras.get("inlineOriginPolicy") == "true"
    history_api = extras.get("inlineHistoryApi") == "true"
    cold_history_api = extras.get("inlineHistoryApiCold") == "true"
    mime_probe = extras.get("inlineMime") == "true"
    cache_probe = any(extras.get(key) == "true" for key in ("inlineCache", "inlineCacheHttps", "inlineCacheNull"))
    content_uri = extras.get("contentUri") == "true"
    inline_content_image = extras.get("inlineContentImage") == "true"
    content_access = extras.get("contentAccess") == "true"
    app_inline_fragment_traversal = extras.get("appInlineFragmentTraversal") == "true"
    differences = []
    if fresh_null:
        errors = validate_fresh_inline_null(result, events)
    elif origin_policy:
        errors = provider_local_origin_contract.validate(result, events, extras, ORIGINAL_INLINE_URL)
    elif history_api:
        errors = validate_history_api(result, events, extras["baseUrl"], baseline)
    elif cold_history_api:
        errors = validate_history_api_cold(result, events, baseline)
    elif mime_probe:
        errors = provider_local_mime_contract.validate(result, events, extras, ORIGINAL_INLINE_URL)
    elif extras.get("inlineCacheNull") == "true":
        errors = provider_local_cache_contract.validate_null(result, events, ORIGINAL_INLINE_URL, baseline)
    elif cache_probe:
        errors = provider_local_cache_contract.validate(result, events, extras, ORIGINAL_INLINE_URL)
    elif content_uri:
        errors = provider_local_content_uri_contract.validate(result, events, extras)
    elif inline_content_image:
        errors = provider_local_content_uri_contract.validate_inline_image(result, events, extras, ORIGINAL_INLINE_URL)
    elif content_access:
        errors = provider_local_content_uri_contract.validate_access(result, events)
    elif app_inline_fragment_traversal:
        errors, differences = provider_inline_app_traversal_contract.validate(
            result, events, extras["baseUrl"], baseline)
    else:
        errors = validate(result, http_events)
    if not errors and not (fresh_null or origin_policy or history_api or cold_history_api or mime_probe or cache_probe
                           or content_uri or inline_content_image or content_access or app_inline_fragment_traversal):
        token = result["token"]
        original = ORIGINAL_INLINE_URL
        activated_fragments = extras.get("activatedInlineFragments") == "true"
        fragments = activated_fragments or extras.get("inlineFragments") == "true"
        origins = {"withBase": extras["baseUrl"]}
        if "httpReload" in result:
            origins["httpReload"] = extras["baseUrl"]
        elif fragments:
            errors.append("missing inline fragment fixture setup")
        origins["nullBase"] = None
        if https_server is not None:
            origins["withHttps"] = extras["httpsBaseUrl"]
        expected_events, expected_callbacks = [], []
        for name, origin in origins.items():
            path = f"/local-content/{token}"
            url = "about:blank" if origin is None else origin + path + "/base/"
            history_url = "about:blank" if origin is None else origin + path + "/history-entry"
            item = result.get(name, {})
            document = item.get("document")
            if not isinstance(document, dict):
                document = {}
            if (item.get("url") != history_url or item.get("callbackUrl") != url
                    or item.get("originalUrl") != original
                    or any(document.get(key) != url for key in ("href", "url", "baseURI"))
                    or any(document.get(key) != (origin or "null") for key in ("origin", "realmOrigin"))):
                errors.append(f"inline URL or origin mismatch: {name}")
            for callback in ("pageStarted", "pageFinished"):
                expected_callbacks.append({"phase": name, "kind": callback, "url": url,
                                           "owner": True, "onUi": True})
            if name == "httpReload" and fragments:
                fragment_errors, fragment_callbacks = validate_fragments(result, original, activated=activated_fragments)
                errors.extend(fragment_errors)
                expected_callbacks.extend(fragment_callbacks)
            if origin is not None:
                if (document.get("text") != "café 世界" or document.get("imageComplete") is not True
                        or document.get("imageNaturalWidth") != 1):
                    errors.append(f"inline document or relative image did not load: {name}")
                expected_events.append({"method": "GET", "path": path + "/base/relative.png",
                                        "host": origin.split("://", 1)[1], "referer": url})
        if events != expected_events:
            errors.append("inline network trace differs from the expected relative resource loads")
        history_size = 3 if https_server is not None else 2
        entries = [{"url": original, "originalUrl": original} for _ in range(history_size)]
        expected_history = {"index": history_size - 1, "entries": entries}
        if result.get("history") != expected_history:
            errors.append("inline back/forward list URL mismatch")
        if extras.get("inlineReplay") == "true":
            steps = {
                "backToNull": ("nullBase", 1),
                "backToHttp": ("withBase", 0),
                "forwardToNull": ("nullBase", 1),
                "forwardToHttps": ("withHttps", 2),
            }
            replay = result.get("replay", {})
            if set(replay) != steps.keys():
                errors.append("missing or unexpected inline history traversal")
            for phase, (target, index) in steps.items():
                original_observation = result.get(target, {})
                expected = {**original_observation, "history": {"index": index, "entries": entries}}
                if replay.get(phase) != expected:
                    errors.append(f"inline document or history changed during {phase}")
                for callback in ("pageStarted", "pageFinished"):
                    expected_callbacks.append({"phase": phase, "kind": callback,
                                               "url": original_observation.get("callbackUrl"),
                                               "owner": True, "onUi": True})
        if result.get("callbacks") != expected_callbacks:
            errors.append("inline page start/finish trace mismatch")
        if baseline is not None:
            for name in origins:
                actual = json.dumps(result.get(name), sort_keys=True).replace(token, "<token>")
                expected = json.dumps(baseline.get(name), sort_keys=True).replace(baseline["token"], "<token>")
                if actual != expected:
                    errors.append(f"stock and candidate observations disagree: {name}")

    result["fixtureEvents"] = events
    result["checks"] = {"inlineContent": {
        "passed": not errors and (not app_inline_fragment_traversal or not differences), "errors": errors}}
    if app_inline_fragment_traversal:
        result["checks"]["appInlineFragmentTraversal"] = {
            "passed": not errors and not differences, "errors": errors}
        result["appInlineFragmentTraversalDifferences"] = differences
    result["passed"] = bool(result.get("passed")) and not errors and (not app_inline_fragment_traversal or not differences)
    if not result["passed"]:
        result["status"] = "failed"
    (out / f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def validate_android_resources(result):
    if not result.get("passed"):
        return [result.get("detail", "Android resource instrumentation did not pass")]
    errors = []
    cases = result.get("cases", {})
    for name, url, body in (
        ("asset", "file:///android_asset/p07/page/index.html", "Android asset fixture 世界"),
        ("resource", "file:///android_res/raw/p07_resource_page.html", "Android resource fixture 世界"),
    ):
        for setting in ("Default", "FileAccessDisabled"):
            label = name + setting
            item = cases.get(label, {})
            document = item.get("document") or {}
            if (item.get("terminalKind") != "pageFinished" or item.get("inputUrl") != url
                    or item.get("url") != url or item.get("originalUrl") != url or document.get("text") != body
                    or document.get("imageNaturalWidth") != 1 or document.get("imageComplete") is not True
                    or any(document.get(key) != url for key in ("href", "baseURI", "documentUrl"))):
                errors.append(f"{label} did not load the packaged page and image at the original URL")
            if item.get("requests") != []:
                errors.append(f"{label} reached the app interception callback")
    return errors


def run_android_resource_scenario(device, extras, out, label, baseline=None):
    evidence = device.run_instrumentation(PACKAGE, ANDROID_RESOURCE_COMPONENT, extras, out, label, timeout=65)
    errors = validate_android_resources(evidence)
    if extras.get("packagedActiveResources") == "true":
        for name, url, color in (
            ("asset", "file:///android_asset/p07/active/index.html", "rgb(17, 34, 51)"),
            ("resource", "file:///android_res/raw/p07_active_resource_page.html", "rgb(51, 68, 85)"),
        ):
            key = name + "ActiveResources"
            item = evidence.get("cases", {}).get(key, {})
            document = item.get("document") or {}
            if (item.get("url") != url or item.get("originalUrl") != url or item.get("terminalKind") != "pageFinished"
                    or document.get("href") != url or document.get("text") != name + " active resources 世界"
                    or document.get("scriptMarker") != name + " classic script loaded"
                    or document.get("computedColor") != color):
                errors.append(f"{key} did not execute the packaged script and apply the stylesheet")
            if item.get("requests") != []:
                errors.append(f"{key} reached the app interception callback")
        if "baseUrl" in extras:
            url = extras["baseUrl"] + "/android-packaged-active-control"
            control = evidence.get("cases", {}).get("httpPackagedResourceControl", {})
            document = control.get("document") or {}
            if (control.get("terminalKind") != "pageFinished" or document.get("href") != url
                    or document.get("computedColor") != "rgb(1, 2, 3)" or document.get("scriptMarker") is not None):
                errors.append("HTTP document loaded a packaged script or stylesheet")
            requests = control.get("requests", [])
            if ({"phase": "httpPackagedResourceControl", "url": url, "mainFrame": True, "owner": True} not in requests
                    or any(request.get("url", "").startswith("file:") for request in requests)):
                errors.append("HTTP control did not keep packaged resources out of app interception")
    if baseline is not None and not errors:
        if evidence.get("callbacks") != baseline.get("callbacks"):
            errors.append("Android resource callbacks differ from stock")
        for name, case in evidence["cases"].items():
            stock = baseline["cases"].get(name, {})
            for field in ("document", "history", "terminalKind", "requests"):
                if name == "httpPackagedResourceControl" and field == "requests":
                    continue
                if case.get(field) != stock.get(field):
                    errors.append(f"{name} {field} differs from stock")
    report = {**evidence, "status": "failed" if errors else "passed", "passed": not errors,
              "checks": {"androidResources": {"passed": not errors, "errors": errors}}}
    (out / f"{label}-contract.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def run_android_resource_frames_scenario(device, extras, out, label):
    """Check app-owned packaged frames and deny the same frame to an HTTP document."""
    args = {**extras, "packagedResourceFrames": "true"}
    evidence = device.run_instrumentation(PACKAGE, ANDROID_RESOURCE_COMPONENT, args, out, label, timeout=65)
    errors = []
    cases = evidence.get("cases")
    if not evidence.get("passed"):
        errors.append(evidence.get("detail", "Android packaged frame instrumentation did not pass"))
    if not isinstance(cases, dict):
        errors.append("packaged frame cases missing")
        cases = {}
    frame_pages = {
        "assetFrame": ("file:///android_asset/p07/frames/index.html",
                       "file:///android_asset/p07/frames/child.html", "Android asset frame child 世界"),
        "resourceFrame": ("file:///android_res/raw/p07_resource_frames_page.html",
                           "file:///android_res/raw/p07_resource_frames_child.html", "Android resource frame child 世界"),
        "httpFrameControl": (extras["baseUrl"] + "/android-packaged-frame-control", None, None),
    }
    for name, (top_url, child_url, child_text) in frame_pages.items():
        item = cases.get(name)
        if not isinstance(item, dict) or not isinstance(item.get("token"), str):
            errors.append(f"incomplete packaged frame observation: {name}")
            continue
        token = item["token"]
        expected_top = f"{top_url}?token={token}"
        state = item.get("state") or {}
        top = state.get("top", {})
        expected_callbacks = [{"phase": name, "kind": kind, "url": expected_top, "owner": True, "onUi": True}
                              for kind in ("pageStarted", "pageFinished")]
        if (item.get("inputUrl") != expected_top or top.get("href") != expected_top
                or item.get("terminalKind") != "pageFinished" or item.get("callbacks") != expected_callbacks):
            errors.append(f"wrong top-frame load or callbacks: {name}")
        if child_url is None:
            requests = item.get("requests", [])
            request = {"phase": name, "url": expected_top, "mainFrame": True, "owner": True}
            if (item.get("postMessageReceived") is not False or state.get("childMessage") is not None
                    or request not in requests or any(x.get("url", "").startswith("file:") for x in requests)):
                errors.append("HTTP document reached the packaged child or its file request")
            continue
        child = state.get("childMessage") or {}
        if (item.get("postMessageReceived") is not True or child.get("href") != f"{child_url}?token={token}"
                or child.get("text") != child_text or item.get("requests") != []):
            errors.append(f"packaged child did not load at its app-owned URL: {name}")
        for document in (top, child):
            if (document.get("origin") != "file://" or document.get("selfOrigin") != "null"
                    or document.get("secureContext") is not True):
                errors.append(f"packaged document origin or secure context differs: {name}")
        access = state.get("topAccess", {})
        if access.get("allowed") is not False or access.get("error") != "SecurityError":
            errors.append(f"packaged parent could read its opaque frame: {name}")
    report = {**evidence, "status": "failed" if errors else "passed", "passed": not errors,
              "checks": {"packagedResourceFrames": {"passed": not errors, "errors": errors}}}
    (out / f"{label}-contract.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def run_file_access_scenario(device, extras, out, label, baseline=None):
    evidence = device.run_instrumentation(PACKAGE, FILE_ACCESS_COMPONENT, extras, out, label, timeout=60)
    errors = []
    if not evidence.get("passed") or evidence.get("fixtureRemoved") is not True:
        errors.append(evidence.get("detail", "file-access instrumentation did not finish and clean up"))
    uri, target = evidence.get("fixtureUri"), evidence.get("targetSdk")
    if not isinstance(target, int) or not isinstance(uri, str) or not uri.startswith("file:///"):
        errors.append("file fixture identity or target SDK missing")
    else:
        for key, enabled in (("fileDefault", False), ("fileEnabledSetting", True), ("fileDisabledAgainSetting", False)):
            expected = {"before": key == "fileDisabledAgainSetting" or target < 30,
                        "after": enabled, "setter": "returned"}
            if evidence.get(key) != expected:
                errors.append(f"{key} did not report the expected setting and target SDK default")
        for phase in ("fileDisabled", "fileEnabled", "fileDisabledAgain"):
            item = evidence.get(phase, {})
            document = item.get("document") or {}
            callbacks = [event for event in evidence.get("callbacks", []) if event.get("phase") == phase]
            expected_uri = uri.removesuffix("index.html") + "after.html" if phase == "fileDisabledAgain" else uri
            current_urls = (expected_uri, uri) if phase == "fileDisabledAgain" else (expected_uri,)
            original_urls = (expected_uri,) if phase == "fileEnabled" else (*current_urls, None)
            if (item.get("inputUrl") != expected_uri or item.get("url") not in current_urls
                    or item.get("originalUrl") not in original_urls or not callbacks
                    or any(event.get("url") != expected_uri or event.get("owner") is not True
                           or event.get("onUi") is not True for event in callbacks)):
                errors.append(f"{phase} did not retain the file URI and owning UI callbacks")
            kinds = [event.get("kind", "") for event in callbacks]
            if phase == "fileEnabled":
                if (document.get("text") != "app file access 世界" or document.get("imageNaturalWidth") != 1
                        or document.get("href") != uri or document.get("origin") != "file://"
                        or kinds != ["pageStarted", "pageFinished"]):
                    errors.append("enabled file access did not load the app's page and relative image")
            else:
                sentinel = "new file sentinel 世界" if phase == "fileDisabledAgain" else "app file access 世界"
                if (document.get("text") == sentinel or document.get("href") == expected_uri
                        or kinds != ["pageStarted", "pageError:-1", "pageFinished"]):
                    errors.append(f"{phase} did not deny the app file")
            if baseline is not None:
                stock_kinds = [event["kind"] for event in baseline["callbacks"] if event["phase"] == phase]
                if kinds != stock_kinds:
                    errors.append(f"{phase} callback sequence differs from stock")
    report = {**evidence, "status": "failed" if errors else "passed", "passed": not errors,
              "checks": {"fileAccess": {"passed": not errors, "errors": errors}}}
    (out / f"{label}-contract.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def run_file_access_active_scenario(device, extras, out, label, baseline=None):
    """Probe app-owned ordinary file classic script and stylesheet loads."""
    args = {**extras, "ordinaryFileActive": "true"}
    evidence = device.run_instrumentation(PACKAGE, FILE_ACCESS_COMPONENT, args, out, label, timeout=60)
    errors = []
    target = evidence.get("targetSdk")
    uri = evidence.get("fixtureUri")
    if not evidence.get("passed") or evidence.get("fixtureRemoved") is not True:
        errors.append(evidence.get("detail", "ordinary file active instrumentation did not finish and clean up"))
    if not isinstance(target, int) or not isinstance(uri, str) or not uri.startswith("file:///"):
        errors.append("ordinary file fixture identity or target SDK missing")
    else:
        default = target < 30
        enabled = evidence.get("fileActiveSetting")
        if enabled != {"before": default, "setter": "returned", "after": True}:
            errors.append("active file load did not enable ordinary file access")
        disabled = evidence.get("fileActiveDisabledSetting")
        if disabled != {"before": default, "setter": "returned", "after": False}:
            errors.append("fresh active file view did not disable ordinary file access")
        active = evidence.get("fileActive", {})
        document = active.get("document") or {}
        active_callbacks = [event.get("kind") for event in evidence.get("callbacks", [])
                            if event.get("phase") == "fileActive"]
        active_url = uri.removesuffix("index.html") + "active.html"
        if (active.get("inputUrl") != active_url or active.get("url") != active_url
                or document.get("href") != active_url
                or document.get("text") != "ordinary file active resources 世界"
                or document.get("scriptMarker") != "ordinary file classic script"
                or document.get("computedColor") != "rgb(17, 34, 51)"
                or active_callbacks != ["pageStarted", "pageFinished"]):
            errors.append("enabled ordinary file page did not load its classic script and stylesheet")
        blocked = evidence.get("fileActiveDisabled", {})
        blocked_document = blocked.get("document") or {}
        blocked_callbacks = [event.get("kind") for event in evidence.get("callbacks", [])
                             if event.get("phase") == "fileActiveDisabled"]
        if (blocked.get("inputUrl") != active_url or blocked_document.get("scriptMarker") is not None
                or blocked_document.get("computedColor") is not None
                or blocked_callbacks != ["pageStarted", "pageError:-1", "pageFinished"]):
            errors.append("fresh disabled view loaded the ordinary file active fixture")
        if baseline is not None:
            stock_document = (baseline.get("fileActive", {}).get("document") or {})
            for key in ("text", "scriptMarker", "computedColor"):
                if document.get(key) != stock_document.get(key):
                    errors.append(f"ordinary file active resource {key} differs from stock")
            stock_blocked = (baseline.get("fileActiveDisabled", {}).get("document") or {})
            if (blocked_document.get("scriptMarker") != stock_blocked.get("scriptMarker")
                    or blocked_document.get("computedColor") != stock_blocked.get("computedColor")):
                errors.append("disabled ordinary file active result differs from stock")
    report = {**evidence, "status": "failed" if errors else "passed", "passed": not errors,
              "checks": {"fileAccessActiveResources": {"passed": not errors, "errors": errors}}}
    (out / f"{label}-contract.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main():
    import provider_trial as trial

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial")
    parser.add_argument("--apk", type=pathlib.Path, default=trial.ROOT / "framework-host/build/outputs/apk/debug/framework-host-debug.apk")
    parser.add_argument("--output", type=pathlib.Path)
    parser.add_argument("--android-resources", action="store_true", help="Observe packaged assets and resources")
    args = parser.parse_args()
    out = args.output or trial.ROOT / "artifacts" / ("local-content-stock-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    out.mkdir(parents=True, exist_ok=False)
    device = trial.Device(args.serial)
    report = {"status": "failed", "scope": "Stock observation only; not a provider conformance result",
              "providerSelectionAttempted": False}
    before = None
    try:
        identity = device.identity()
        report["identity"] = identity
        report["backup"] = trial.verify_backup(trial.DEFAULT_BACKUP_DIR / "manifest.json", trial.DEFAULT_BACKUP_DIR / "waydroid.tar.zst")
        capture = trial.compare_framework_capture(identity, device.framework_sha256(), trial.DEFAULT_INVENTORY)
        report["frameworkCapture"] = capture
        if not capture["passed"]:
            raise RuntimeError("Waydroid framework differs from the pinned inventory")
        before = device.provider()
        if not trial.provider_settled(before, "com.google.android.webview"):
            raise RuntimeError("A settled Google WebView provider is required for stock capture")
        report["providerBefore"] = before
        aapt = trial.verify_provider_apk.resolve_tool("aapt", None)
        report["apkSha256"] = trial.check_test_apk(args.apk, PACKAGE, aapt, "framework")["sha256"]
        report["install"] = device.install(args.apk, out, "framework-host")
        if args.android_resources:
            result = device.run_instrumentation(PACKAGE, ANDROID_RESOURCE_COMPONENT,
                {"expectedProvider": before["package"]}, out, "android-resources", timeout=65)
            errors = validate_android_resources(result)
        else:
            with waydroid.fixtures(device) as (base, server):
                result = run_local_content_scenario(device, {"expectedProvider": before["package"],
                    "baseUrl": base}, out, "local-content", server)
            errors = result["checks"]["inlineContent"]["errors"]
            report["fixtureEvents"] = result["fixtureEvents"]
        report.update(observations=result, validationErrors=errors)
        if errors:
            raise RuntimeError("Stock local-content capture is incomplete: " + "; ".join(errors))
        report["status"] = "recorded"
    except BaseException as error:
        report["error"] = str(error) or error.__class__.__name__
        report["traceback"] = traceback.format_exc()
    finally:
        if before is not None:
            try:
                device.force_stop(PACKAGE)
                after = device.provider()
                report["providerAfter"] = after
                if not trial.provider_settled(after, before["package"]) or after.get("version") != before.get("version"):
                    report["status"] = "failed"
                    report["providerChanged"] = True
            except Exception:
                report["status"] = "failed"
                report["providerAfterError"] = traceback.format_exc()
        (out / "baseline-result.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"{report['status']}: {out}")
    return 0 if report["status"] == "recorded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
