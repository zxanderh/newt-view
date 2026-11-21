"""Guarded stock/candidate comparison for real WebView scroll metrics."""
from __future__ import annotations

import json
import pathlib

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/.ProviderScrollMetricsInstrumentation"
PHASES = ("top", "far", "returnedTop")
DOM_FIELDS = ("href", "origin", "scrollX", "scrollY", "scrollMaxX", "scrollMaxY", "width", "height",
              "visualWidth", "visualHeight", "visualScale", "devicePixelRatio", "innerWidth", "innerHeight")
DOM_NUMBER_FIELDS = tuple(field for field in DOM_FIELDS if field not in ("href", "origin"))
METRIC_FIELDS = ("rangeX", "rangeY", "extentX", "extentY", "offsetX", "offsetY", "viewWidth", "viewHeight",
                 "viewScrollX", "viewScrollY")


def validate_scroll_metrics(result, base_url, baseline=None):
    errors, differences = [], []
    expected_url = base_url.rstrip("/") + "/javascript-page"
    samples = {phase: result.get(phase) for phase in PHASES}
    for phase, sample in samples.items():
        if not isinstance(sample, dict) or not isinstance(sample.get("document"), dict) or not isinstance(sample.get("metrics"), dict):
            errors.append(f"missing scroll sample: {phase}")
            continue
        if sample.get("url") != expected_url:
            errors.append(f"framework URL changed: {phase}")
        document, metrics = sample["document"], sample["metrics"]
        for field in ("href", "origin"):
            if not isinstance(document.get(field), str):
                errors.append(f"missing DOM geometry field: {phase}.{field}")
        for field in DOM_NUMBER_FIELDS:
            if type(document.get(field)) not in (int, float):
                errors.append(f"missing DOM geometry field: {phase}.{field}")
        for field in METRIC_FIELDS:
            if type(metrics.get(field)) is not int:
                errors.append(f"missing framework metric: {phase}.{field}")
        dimensions = ("width", "height", "scrollX", "scrollY", "devicePixelRatio", "visualScale")
        if all(type(document.get(field)) in (int, float) for field in dimensions):
            scale = document["devicePixelRatio"] * document["visualScale"]
            for axis, dimension in (("X", "width"), ("Y", "height")):
                if all(type(metrics.get(field + axis)) is int for field in ("range", "extent", "offset")):
                    expected_range = max(metrics["extent" + axis], round(document[dimension] * scale))
                    expected_offset = round(document["scroll" + axis] * scale)
                    if abs(metrics["range" + axis] - expected_range) > 1 or abs(metrics["offset" + axis] - expected_offset) > 1:
                        errors.append(f"framework metrics disagree with engine coordinates: {phase}.{axis}")
    content_heights = result.get("contentHeights")
    if not isinstance(content_heights, dict):
        errors.append("content-height observations missing")
        content_heights = {}
    heights = {}
    for phase, expected_height in (("initial", None), ("fixed", 4500), ("expanded", 6000)):
        sample = content_heights.get(phase)
        if (not isinstance(sample, dict) or type(sample.get("contentHeight")) is not int
                or not isinstance(sample.get("document"), dict)):
            errors.append(f"invalid content-height sample: {phase}")
            continue
        document = sample["document"]
        if sample.get("url") != expected_url or document.get("href") != expected_url or document.get("origin") != base_url.rstrip("/"):
            errors.append(f"content-height URL/origin mismatch: {phase}")
        for field in ("documentHeight", "scrollingHeight", "bodyHeight", "visualHeight", "visualScale", "devicePixelRatio"):
            if type(document.get(field)) not in (int, float):
                errors.append(f"missing content-height geometry: {phase}.{field}")
        api_height, dom_height = sample["contentHeight"], document.get("documentHeight")
        if expected_height is not None and (api_height != expected_height or dom_height != expected_height):
            errors.append(f"getContentHeight or DOM height did not match the controlled root height: {phase}")
        heights[phase] = (api_height, dom_height)
    if len(heights) == 3:
        result["verifiedContentHeights"] = {
            "initialApiHeight": heights["initial"][0],
            "fixedApiHeight": heights["fixed"][0], "expandedApiHeight": heights["expanded"][0],
            "fixedDomHeight": heights["fixed"][1], "expandedDomHeight": heights["expanded"][1],
            "apiHeightDelta": heights["expanded"][0] - heights["fixed"][0],
        }
    top, far, returned = samples.get("top"), samples.get("far"), samples.get("returnedTop")
    if all(isinstance(sample, dict) and isinstance(sample.get("document"), dict) and isinstance(sample.get("metrics"), dict)
           for sample in (top, far, returned)):
        top_doc, far_doc, returned_doc = top["document"], far["document"], returned["document"]
        top_m, far_m, returned_m = top["metrics"], far["metrics"], returned["metrics"]
        if top_doc.get("href") != expected_url or top_doc.get("origin") != base_url.rstrip("/"):
            errors.append("document URL/origin does not match local fixture")
        if top_doc.get("width", 0) < 2500 or top_doc.get("height", 0) < 4000:
            errors.append("known document did not overflow both axes")
        if min(top_doc.get("visualWidth", 0), top_doc.get("visualHeight", 0), top_doc.get("visualScale", 0), top_doc.get("devicePixelRatio", 0)) <= 0:
            errors.append("missing viewport or scale measurements")
        if top_doc.get("scrollX") != 0 or top_doc.get("scrollY") != 0 or top_m.get("offsetX") != 0 or top_m.get("offsetY") != 0:
            errors.append("top sample is not at origin")
        if top_m.get("rangeX", 0) <= top_m.get("extentX", 0) or top_m.get("rangeY", 0) <= top_m.get("extentY", 0):
            errors.append("framework ranges do not exceed viewport extents")
        if (far_doc.get("scrollX") != 0 or abs(far_doc.get("scrollY", 0) - 1500) >= 1
                or far_m.get("offsetX") != 0 or far_m.get("offsetY", 0) <= top_m.get("offsetY", 0)):
            errors.append("framework offsets did not follow real scrolling")
        if returned_doc.get("scrollX") != 0 or returned_doc.get("scrollY") != 0 or returned_m.get("offsetX") != 0 or returned_m.get("offsetY") != 0:
            errors.append("returned-top sample did not return to origin")
        result["verifiedDistances"] = {
            "horizontalRange": top_m.get("rangeX"), "horizontalExtent": top_m.get("extentX"),
            "verticalRange": top_m.get("rangeY"), "verticalExtent": top_m.get("extentY"),
            "farOffsetX": far_m.get("offsetX"), "farOffsetY": far_m.get("offsetY"),
            "cssScrollWidth": top_doc.get("width"), "cssScrollHeight": top_doc.get("height"),
            "devicePixelRatio": top_doc.get("devicePixelRatio"), "visualScale": top_doc.get("visualScale"),
        }
    callbacks = result.get("callbacks")
    if (not isinstance(callbacks, list) or not any(isinstance(item, dict) and item.get("kind") == "pageStarted" for item in callbacks)
            or not any(isinstance(item, dict) and item.get("kind") == "pageFinished" for item in callbacks)
            or any(not isinstance(item, dict) or item.get("owner") is not True or item.get("onUi") is not True for item in callbacks)):
        errors.append("framework callback evidence missing or invalid")
    if baseline is not None:
        for phase in PHASES:
            expected = (baseline.get(phase) or {}).get("metrics")
            actual = (result.get(phase) or {}).get("metrics")
            if actual != expected:
                differences.append({"field": phase, "baseline": expected, "candidate": actual})
        if result.get("callbacks") != baseline.get("callbacks"):
            differences.append({"field": "callbacks", "baseline": baseline.get("callbacks"), "candidate": result.get("callbacks")})
        if result.get("contentHeights") != baseline.get("contentHeights"):
            differences.append({"field": "contentHeights", "baseline": baseline.get("contentHeights"),
                                "candidate": result.get("contentHeights")})
    return errors, differences


def run_scroll_metrics_scenario(device, extras, out, label, baseline=None):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, extras, out, label, timeout=90)
    errors, differences = validate_scroll_metrics(result, extras["baseUrl"], baseline)
    result["checks"] = {"scrollMetrics": {"passed": not errors and not differences, "errors": errors}}
    result["scrollMetricDifferences"] = differences
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
