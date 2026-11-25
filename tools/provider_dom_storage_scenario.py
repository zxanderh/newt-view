"""Strict paired framework DOM storage observations."""
from __future__ import annotations

import json
import pathlib
import re

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/dev.geckowebview.frameworkhost.ProviderDomStorageInstrumentation"
PHASE_VIEWS = {"disabledA": "A", "disabledB": "B", "enabledA": "A", "siblingStillDisabled": "B",
               "disabledLiveA": "A", "enabledB": "B", "disabledReloadA": "A"}
BLANK_PHASES = {"explicitBlankA": "A", "firstBlankC": "C"}
OBSERVATIONS = set(PHASE_VIEWS) | set(BLANK_PHASES) | {"defaultA", "defaultB", "disabledLiveHeldA"}
STORAGE_FIELDS = {f"{kind}{operation}" for kind in ("localStorage", "sessionStorage")
                  for operation in ("Read", "Write", "Hold", "HeldRead")}
SAMPLE_FIELDS = STORAGE_FIELDS | {"href", "origin", "cookieSet", "indexedDB", "indexedDBType"}


def normalize_observations(observations, base_url, token):
    """Normalize fixture identity and engine-specific exception prose."""
    def normalize(value):
        if isinstance(value, str):
            return value.replace(base_url.rstrip("/"), "<origin>").replace(token, "<token>")
        if isinstance(value, list): return [normalize(item) for item in value]
        if isinstance(value, dict):
            exception = value.get("ok") is False or isinstance(value.get("error"), str)
            return {key: normalize(item) for key, item in value.items() if not (exception and key == "message")}
        return value
    return normalize(observations)


def validate_dom_storage(result, base_url, baseline=None):
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing or invalid fixture token")
        token = ""
    base = base_url.rstrip("/") if isinstance(base_url, str) else ""
    if result.get("status") != "passed" or result.get("baseUrl") != base:
        errors.append("instrumentation failed or reported wrong fixture origin")
    observations = result.get("observations")
    if not isinstance(observations, dict) or set(observations) != OBSERVATIONS:
        errors.append("storage observation inventory mismatch")
        observations = observations if isinstance(observations, dict) else {}
    for key in ("defaultA", "defaultB"):
        if type(observations.get(key)) is not bool:
            errors.append(f"missing boolean setting default: {key}")
    for phase, view in PHASE_VIEWS.items():
        sample = observations.get(phase)
        if not isinstance(sample, dict) or set(sample) != SAMPLE_FIELDS:
            errors.append(f"storage sample inventory mismatch: {phase}")
            continue
        if sample.get("origin") != base or sample.get("href") != f"{base}/history?token={token}&entry={view}":
            errors.append(f"storage document identity mismatch: {phase}")
        for field in STORAGE_FIELDS | {"cookieSet"}:
            item = sample.get(field)
            if not isinstance(item, dict) or type(item.get("ok")) is not bool:
                errors.append(f"invalid storage operation: {phase}.{field}")
            elif item["ok"] and (not isinstance(item.get("type"), str) or "value" not in item):
                errors.append(f"incomplete storage value: {phase}.{field}")
            elif not item["ok"] and (not isinstance(item.get("name"), str) or not isinstance(item.get("message"), str)):
                errors.append(f"incomplete storage exception: {phase}.{field}")
        if sample.get("cookieSet") != {"ok": True, "type": "string", "value": f"domprobe={token}"}:
            errors.append(f"fixture cookie was not read back: {phase}")
        idb = sample.get("indexedDB")
        if not isinstance(sample.get("indexedDBType"), str) or not isinstance(idb, dict) or type(idb.get("ok")) is not bool:
            errors.append(f"IndexedDB result missing or pending: {phase}")
    held = observations.get("disabledLiveHeldA")
    if not isinstance(held, dict) or set(held) != {"localStorage", "sessionStorage"} or not all(isinstance(value, dict) for value in held.values()):
        errors.append("held-storage observations missing")
    for phase in BLANK_PHASES:
        if observations.get(phase) != {"url": "about:blank", "href": "about:blank"}:
            errors.append(f"explicit blank document identity mismatch: {phase}")
    events = result.get("events")
    initial_blank = []
    explicit_blank_counts = {phase: 0 for phase in BLANK_PHASES}
    if not isinstance(events, list) or not events:
        errors.append("callback evidence missing")
    else:
        seen = set()
        for event in events:
            if not isinstance(event, dict) or event.get("correctThread") is not True or event.get("view") not in ("A", "B", "C"):
                errors.append("invalid callback thread or view evidence")
                continue
            kind, phase, view = event.get("kind"), event.get("phase"), event.get("view")
            if kind == "pageFinished":
                if event.get("correctView") is not True:
                    errors.append("invalid page callback identity")
                elif phase in BLANK_PHASES and view == BLANK_PHASES[phase] and event.get("url") == "about:blank":
                    explicit_blank_counts[phase] += 1
                elif phase == "startup" and view in ("A", "B") and event.get("url") == "about:blank":
                    initial_blank.append(view)
                    # Preserve the extra observable callback for stock comparison;
                    # it does not satisfy the required fixture page callback.
                    continue
                elif event.get("url") != f"{base}/history?token={token}&entry={view}":
                    errors.append("invalid page callback identity")
            elif kind != "eval":
                errors.append("unexpected callback kind")
            seen.add((phase, kind, view))
        required = {(phase, "eval", view) for phase, view in PHASE_VIEWS.items()}
        required |= {(phase, kind, view) for phase, view in BLANK_PHASES.items() for kind in ("eval", "pageFinished")}
        required |= {("startup", "pageFinished", "A"), ("startup", "pageFinished", "B"), ("disabledReloadA", "pageFinished", "A")}
        if not required.issubset(seen): errors.append("callback phase inventory incomplete")
    if baseline is not None:
        if not isinstance(baseline, dict):
            errors.append("invalid stock baseline")
        else:
            old_token, old_base = baseline.get("token"), baseline.get("baseUrl")
            old_errors, _ = validate_dom_storage(baseline, old_base)
            if old_errors:
                errors.append("invalid stock baseline: " + "; ".join(old_errors))
            elif token:
                current = normalize_observations(observations, base, token)
                control = normalize_observations(baseline["observations"], old_base, old_token)
                for name in sorted(OBSERVATIONS):
                    if current.get(name) != control.get(name):
                        differences.append({"field": name, "baseline": control.get(name), "candidate": current.get(name)})
                old_blanks = [event.get("view") for event in baseline.get("events", [])
                              if isinstance(event, dict) and event.get("kind") == "pageFinished"
                              and event.get("phase") == "startup" and event.get("url") == "about:blank"]
                if initial_blank != old_blanks:
                    differences.append({"field": "startupAboutBlankCallbacks", "baseline": old_blanks, "candidate": initial_blank})
                old_explicit = {phase: sum(1 for event in baseline.get("events", [])
                                     if isinstance(event, dict) and event.get("kind") == "pageFinished"
                                     and event.get("phase") == phase and event.get("view") == view
                                     and event.get("url") == "about:blank")
                                for phase, view in BLANK_PHASES.items()}
                if explicit_blank_counts != old_explicit:
                    differences.append({"field": "explicitAboutBlankCallbackCounts", "baseline": old_explicit, "candidate": explicit_blank_counts})
    return errors, differences


def run_dom_storage_scenario(device, extras, out, label, baseline=None):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, extras, out, label, timeout=90)
    errors, differences = validate_dom_storage(result, extras["baseUrl"], baseline)
    result["checks"] = {"domStorage": {"passed": not errors and not differences, "errors": errors}}
    result["domStorageDifferences"] = differences
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]: result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
