"""Capture and compare framework loadData observations."""
import json
import pathlib
import re

PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = PACKAGE + "/dev.geckowebview.frameworkhost.ProviderLoadDataInstrumentation"
CASES = {"percent", "fragment", "multipleHashes", "directEncoding", "base64", "dataBase", "dataBaseCharset"}


def comparable_urls(value):
    """Ignore the observed optional space before a MIME charset parameter."""
    if isinstance(value, list):
        return [comparable_urls(item) for item in value]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key in ("url", "originalUrl", "href") and isinstance(item, str) and item.startswith("data:"):
                media_type, comma, payload = item.partition(",")
                result[key] = re.sub(r"; +(?=charset=)", ";", media_type, flags=re.IGNORECASE) + comma + payload
            else:
                result[key] = comparable_urls(item)
        return result
    return value


def validate(result, baseline=None):
    errors, differences = [], []
    target_sdk = result.get("targetSdk")
    if type(target_sdk) is not int or target_sdk <= 0:
        errors.append("framework target SDK missing or invalid")
    cases = result.get("cases")
    if not isinstance(cases, dict) or set(cases) != CASES:
        errors.append("loadData case inventory incomplete")
        cases = cases if isinstance(cases, dict) else {}
    for name, case in cases.items():
        if not isinstance(case, dict) or any(k not in case for k in ("url", "originalUrl", "document")):
            errors.append(f"case observation incomplete: {name}"); continue
        document = case.get("document")
        if not isinstance(document, dict) or any(not isinstance(document.get(k), str) for k in ("text", "origin", "hash", "characterSet", "href")):
            errors.append(f"document observation incomplete: {name}")
        if any(case[k] is not None and not isinstance(case[k], str) for k in ("url", "originalUrl")):
            errors.append(f"invalid URL observation: {name}")
    callbacks = result.get("callbacks")
    if not isinstance(callbacks, list):
        errors.append("callbacks missing")
    else:
        for name in CASES:
            items = [c for c in callbacks if isinstance(c, dict) and c.get("phase") == name]
            if not any(c.get("kind") == "start" for c in items) or not any(c.get("kind") == "finish" for c in items) or any(c.get("onUi") is not True or "url" not in c for c in items):
                errors.append(f"callback evidence incomplete: {name}")
    if baseline is not None:
        for field in ("targetSdk", "cases", "callbacks"):
            if comparable_urls(result.get(field)) != comparable_urls(baseline.get(field)):
                differences.append({"field": field, "baseline": baseline.get(field), "candidate": result.get(field)})
    return errors, differences


def run_load_data_scenario(device, extras, out, label, baseline=None):
    result = device.run_instrumentation(PACKAGE, COMPONENT, extras, out, label, timeout=80)
    errors, differences = validate(result, baseline)
    result["checks"] = {"loadData": {"passed": not errors and not differences, "errors": errors}}
    result["differences"] = differences
    if baseline is not None:
        result["mimeWhitespaceDifferences"] = [field for field in ("cases", "callbacks")
            if result.get(field) != baseline.get(field)
            and comparable_urls(result.get(field)) == comparable_urls(baseline.get(field))]
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]: result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
