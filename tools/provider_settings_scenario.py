"""Validate paired stock/candidate WebSettings observations and fixture traffic."""
from __future__ import annotations

import json
import math
import pathlib
import re

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/dev.geckowebview.frameworkhost.ProviderSettingsInstrumentation"
IMPLEMENTED = ("getJavaScriptEnabled", "getUserAgentString", "getTextZoom", "getLoadsImagesAutomatically")


def _decoded(value):
    if not isinstance(value, str):
        return None
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return None


def validate_settings(result, counts, baseline=None, events=None):
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing or invalid fixture token")
    if result.get("status") != "passed":
        errors.append("instrumentation did not complete")
    obs = result.get("observations")
    if not isinstance(obs, dict):
        return errors + ["missing observations"], differences
    defaults = obs.get("defaultsA", {}); sibling_defaults = obs.get("defaultsB", {})
    changed = obs.get("changedA", {}); sibling = obs.get("unchangedB", {})
    zoom_a = obs.get("zoomAndImagesA", {}); zoom_b = obs.get("zoomAndImagesB", {})
    reset = obs.get("resetA", {})
    snapshots = (defaults, sibling_defaults, changed, sibling, zoom_a, zoom_b, reset)
    if any(not isinstance(x, dict) for x in snapshots):
        return errors + ["missing settings snapshots"], differences
    for snapshot_name, snapshot in (("defaultsA", defaults), ("defaultsB", sibling_defaults)):
        for key, expected in (("getJavaScriptEnabled", False), ("getTextZoom", 100), ("getLoadsImagesAutomatically", True)):
            if snapshot.get(key) != expected or type(snapshot.get(key)) is not type(expected):
                errors.append(f"{snapshot_name}.{key} invalid")
    default_ua = _decoded(obs.get("defaultNavigatorUserAgent"))
    override_ua = _decoded(obs.get("overrideNavigatorUserAgent"))
    reset_ua = _decoded(obs.get("resetNavigatorUserAgent"))
    if not isinstance(default_ua, str) or not default_ua:
        errors.append("missing default navigator user agent")
    if defaults.get("getUserAgentString") != default_ua or sibling_defaults.get("getUserAgentString") != default_ua:
        errors.append("default user agent getter disagrees with navigator")
    if override_ua != "ProbeAgent/42" or changed.get("getUserAgentString") != override_ua:
        errors.append("user agent override getter or navigator mismatch")
    if reset_ua != default_ua or reset.get("getUserAgentString") != default_ua:
        errors.append("user agent reset getter or navigator mismatch")
    if sibling.get("getUserAgentString") != sibling_defaults.get("getUserAgentString"):
        errors.append("user agent override leaked to sibling")
    for key, title in (("javascriptDefaultPage", "before"), ("javascriptEnabledPage", "script-ran"), ("javascriptSiblingPage", "before"), ("javascriptSwapFirstPage", "before"), ("javascriptSwapSecondPage", "script-ran")):
        if not isinstance(obs.get(key), dict) or obs[key].get("title") != title:
            errors.append(f"JavaScript page effect mismatch: {key}")
    if obs.get("javascriptSwapSettings") != {"first": False, "second": True}:
        errors.append("JavaScript swapped settings mismatch")
    if changed.get("getJavaScriptEnabled") is not True or sibling.get("getJavaScriptEnabled") is not False:
        errors.append("JavaScript setting or sibling isolation mismatch")
    legacy = obs.get("legacySettings")
    expected_legacy = {
        "saveFormData": [False, False, False], "savePassword": [False, False, False],
        "lightTouch": [False, False, False], "defaultZoom": ["MEDIUM", "MEDIUM", "MEDIUM"],
        "databasePath": ["", "", ""], "pluginState": ["OFF", "ON", "ON_DEMAND", "OFF"],
        "siblingPluginState": ["OFF", "OFF", "OFF", "OFF"],
    }
    if not isinstance(legacy, dict):
        errors.append("missing legacy settings observations")
    else:
        for key, expected in expected_legacy.items():
            actual = legacy.get(key)
            if (not isinstance(actual, list) or len(actual) != len(expected)
                    or any(type(value) is not type(reference) or value != reference
                           for value, reference in zip(actual, expected))):
                errors.append(f"legacy setting mismatch: {key}")
    if zoom_a.get("getTextZoom") != 200 or zoom_a.get("getLoadsImagesAutomatically") is not False:
        errors.append("mutated zoom/image getters mismatch")
    if zoom_b.get("getTextZoom") != 100 or zoom_b.get("getLoadsImagesAutomatically") is not True:
        errors.append("zoom/image setting leaked to sibling")
    measures = [_decoded(obs.get(k)) for k in ("zoom100ImagesEnabled", "zoom200ImagesDisabled", "zoom200ImagesReenabled")]
    ratios = {}
    if not all(isinstance(item, dict) for item in measures):
        errors.append("missing zoom/image geometry")
    else:
        before, disabled, reenabled = measures
        for field in ("height", "frameHeight"):
            original, zoomed = before.get(field), disabled.get(field)
            if (isinstance(original, bool) or not isinstance(original, (int, float)) or not math.isfinite(original) or original <= 0 or
                isinstance(zoomed, bool) or not isinstance(zoomed, (int, float)) or not math.isfinite(zoomed)):
                errors.append(f"invalid geometry: {field}")
            else:
                ratios[field] = zoomed / original
                if ratios[field] < 1.4:
                    errors.append(f"text zoom did not increase geometry: {field}")
        for label, m, width in (("enabled", before, 1), ("disabled", disabled, 0), ("reenabled", reenabled, 1)):
            if m.get("imageWidth") != width:
                errors.append(f"image loading effect mismatch: {label}")
    if not isinstance(counts, dict) or counts.get("/settings-image-a", 0) != 1 or counts.get("/settings-image-c", 0) != 1:
        errors.append("image fixture requests do not establish disabled-then-reenabled behavior")
    markers = ("disabled-complete", "reenabling", "reenabled-complete")
    if not isinstance(events, list) or any(not isinstance(item, dict) for item in events):
        errors.append("missing ordered image fixture events")
    else:
        positions = {phase: [i for i, item in enumerate(events) if item.get("path") == "/settings-phase" and item.get("phase") == phase] for phase in markers}
        if any(len(positions[phase]) != 1 for phase in markers):
            errors.append("missing or duplicate settings phase markers")
        else:
            disabled, reenabling, complete = (positions[phase][0] for phase in markers)
            if not disabled < reenabling < complete:
                errors.append("settings phase markers out of order")
            if any(item.get("path") == "/settings-image-b" for item in events[:reenabling]):
                errors.append("disabled image reached network before reenabling")
            if any(item.get("path") == "/settings-image-c" for item in events[:reenabling]):
                errors.append("reenabled image reached network before reenabling")
    if baseline is not None:
        if not isinstance(baseline, dict):
            return errors + ["stock baseline is not an object"], differences
        base_obs = baseline.get("observations")
        base_counts = baseline.get("fixtureCounts")
        baseline_errors, _ = validate_settings({"status": baseline.get("status"), "token": baseline.get("token"), "observations": base_obs}, base_counts, events=baseline.get("fixtureEvents"))
        if baseline_errors:
            errors.append("stock baseline invalid: " + "; ".join(baseline_errors))
        else:
            base_defaults = base_obs["defaultsA"]
            for key in IMPLEMENTED:
                if key != "getUserAgentString" and defaults.get(key) != base_defaults.get(key):
                    differences.append({"field": "defaultsA." + key, "baseline": base_defaults.get(key), "candidate": defaults.get(key)})
            for key in ("javascriptDefaultPage", "javascriptEnabledPage", "javascriptSiblingPage", "javascriptSwapFirstPage", "javascriptSwapSecondPage"):
                current = obs.get(key) if isinstance(obs.get(key), dict) else {}
                if current.get("title") != base_obs[key].get("title"):
                    differences.append({"field": key + ".title", "baseline": base_obs[key].get("title"), "candidate": current.get("title")})
            if legacy != base_obs.get("legacySettings"):
                differences.append({"field": "legacySettings", "baseline": base_obs.get("legacySettings"), "candidate": legacy})
            base_before = _decoded(base_obs["zoom100ImagesEnabled"]); base_zoom = _decoded(base_obs["zoom200ImagesDisabled"])
            for field, ratio in ratios.items():
                old = base_zoom[field] / base_before[field]
                if abs(ratio - old) > 0.15:
                    differences.append({"field": "zoomRatio." + field, "baseline": old, "candidate": ratio})
            for key, current in zip(("zoom100ImagesEnabled", "zoom200ImagesDisabled", "zoom200ImagesReenabled"), measures):
                prior = _decoded(base_obs[key])
                if not isinstance(current, dict):
                    continue
                for field in ("imageComplete", "imageWidth"):
                    if current.get(field) != prior.get(field):
                        differences.append({"field": key + "." + field, "baseline": prior.get(field), "candidate": current.get(field)})
    return errors, differences


def run_settings_scenario(device, extras, out, label, fixture_server, baseline=None):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, extras, out, label, timeout=90)
    with fixture_server.settings_probe_lock:
        entries = list(fixture_server.settings_probe_requests.get(result.get("token"), []))
    counts = {}
    for item in entries:
        path = item.get("path")
        counts[path] = counts.get(path, 0) + 1
    errors, differences = validate_settings(result, counts, baseline, entries)
    result["checks"] = {"settings": {"passed": not errors and not differences, "errors": errors}}
    result["settingsDifferences"] = differences
    result["fixtureCounts"] = counts
    result["fixtureEvents"] = entries
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
