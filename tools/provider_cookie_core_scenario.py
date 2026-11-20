"""Validate paired CookieManager core behavior in a fresh test profile."""
import json
import pathlib
import re

PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = PACKAGE + "/dev.geckowebview.frameworkhost.ProviderCookieCoreInstrumentation"
CALLBACKS = {"valid", "idempotent", "invalidDomain", "deleteMissing", "deleteExisting", "removeSession", "removeAll", "removeAllEmpty"}


def validate_cookie_core(result, events, baseline=None):
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token):
        errors.append("invalid token")
    if result.get("checks") != {"managerCore": "passed", "viewLoaded": "passed", "removal": "passed"}:
        errors.append("core instrumentation checks missing or failed")
    obs = result.get("observations")
    if not isinstance(obs, dict): errors.append("missing observations"); obs = {}
    name = obs.get("cookieName")
    if obs.get("managerBeforeView") is not True or obs.get("suffix") != "core-" + str(token) or name != "core_" + str(token):
        errors.append("isolated manager-before-view evidence missing")
    before, after, dom = obs.get("beforeViewCookies"), obs.get("afterSession"), obs.get("domCookies")
    if not isinstance(before, str) or f"{name}_http=secret" not in before or f"{name}_persistent=keep" not in before or obs.get("hasBefore") is not True or obs.get("syncFlushReturned") is not True:
        errors.append("sync cookie operations failed")
    if not isinstance(after, str) or f"{name}_persistent=keep" not in after or f"{name}_http=secret" in after:
        errors.append("session removal did not preserve persistent cookie")
    if not isinstance(dom, str) or f"{name}_http=secret" in dom or f"{name}_persistent=keep" not in dom:
        errors.append("HttpOnly DOM visibility mismatch")
    if obs.get("hasAfter") is not False or obs.get("afterAll") is not None:
        errors.append("remove all did not clear profile")
    callbacks = result.get("callbacks")
    cb = {}
    if isinstance(callbacks, list):
        for item in callbacks:
            if not isinstance(item, dict) or item.get("name") in cb: errors.append("duplicate or invalid callback"); continue
            cb[item.get("name")] = item
    if set(cb) != CALLBACKS: errors.append("callback inventory mismatch")
    for item in cb.values():
        if type(item.get("result")) is not bool or item.get("creatorLooper") is not True or item.get("count") != 1:
            errors.append("callback result, looper or count invalid")
    if not isinstance(events, list) or len([e for e in events if e.get("path") == "/cookie-probe" and f"{name}_http=secret" in e.get("cookie", "") and f"{name}_persistent=keep" in e.get("cookie", "")]) != 1:
        errors.append("network did not receive seeded HttpOnly and persistent cookies")
    if baseline is not None:
        reference = {x.get("name"): x.get("result") for x in baseline.get("callbacks", []) if isinstance(x, dict)}
        for key in sorted(CALLBACKS):
            actual, expected = cb.get(key, {}).get("result"), reference.get(key)
            if type(actual) is not bool or type(expected) is not bool or actual != expected:
                differences.append({"field": "callbacks." + key, "baseline": expected, "candidate": actual})
    return errors, differences


def run_cookie_core_scenario(device, extras, out, label, fixture_server, baseline=None):
    result = device.run_instrumentation(PACKAGE, COMPONENT, extras, out, label, timeout=90)
    with fixture_server.cookie_probe_lock:
        events = list(fixture_server.cookie_probe_requests.get(result.get("token"), []))
    errors, differences = validate_cookie_core(result, events, baseline)
    result["instrumentationChecks"] = result.get("checks")
    result["checks"] = {"cookieCore": {"passed": not errors and not differences, "errors": errors}}
    result["cookieDifferences"] = differences
    result["fixtureEvents"] = events
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]: result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
