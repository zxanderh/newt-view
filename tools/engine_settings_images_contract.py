"""Validate standalone Gecko image deferral evidence without modifying observations."""
from collections import Counter
import math


def validate_settings_images(result, requests):
    errors = []
    if result.get("status") != "recorded" or result.get("instrumentationCodePassed") is not True or result.get("timedOut"):
        errors.append("instrumentation did not complete successfully")
    observations = result.get("observations")
    if not isinstance(observations, dict):
        observations = {}
        errors.append("missing image observations")
    for key in ("enabledA", "pendingBAfterReenable", "enabledC"):
        value = observations.get(key)
        if (not isinstance(value, dict) or value.get("complete") is not True
                or type(value.get("width")) not in (int, float) or not math.isfinite(value["width"]) or value["width"] <= 0):
            errors.append(f"image did not load: {key}")
    disabled = observations.get("disabledB")
    if not isinstance(disabled, dict) or disabled.get("complete") is not False or type(disabled.get("width")) not in (int, float) or disabled["width"] != 0:
        errors.append("disabled image was not pending with zero width")
    if result.get("imagesBlocked") is not True:
        errors.append("probe did not report image blocking")
    if not isinstance(requests, list) or any(not isinstance(item, dict) for item in requests):
        errors.append("missing fixture request trace")
        requests = []
    counts = Counter(item.get("path") for item in requests)
    for suffix in ("a", "b", "c"):
        path = "/settings-image-" + suffix
        if counts[path] != 1:
            errors.append(f"fixture request count mismatch: {path}")
    events = result.get("events")
    if not isinstance(events, list) or any(not isinstance(event, dict) for event in events):
        errors.append("missing image probe events")
    else:
        expected = [("updateAcknowledged", False), ("navigate", "b"), ("sample", "disabledB"),
                    ("updateAcknowledged", True), ("sample", "pendingBAfterReenable")]
        position = 0
        for event in events:
            if position < len(expected) and event.get("name") == expected[position][0] and event.get("value") == expected[position][1] and type(event.get("value")) is type(expected[position][1]):
                position += 1
        if position != len(expected):
            errors.append("disabled sample and reenable events missing or out of order")
    return errors
