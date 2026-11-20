"""Validate the paired framework request-interception lifecycle diagnostic."""
from __future__ import annotations

import json
import pathlib
import re

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/dev.geckowebview.frameworkhost.ProviderInterceptionLifecycleInstrumentation"
CHECKS = {"twoViewRouting", "streamReadFailure", "serviceWorkerNull", "serviceWorkerAppOverride", "pendingStopClose", "pendingDestroyClose"}
SYNTHETIC_PATHS = {"/interception-fail", "/interception-pending", "/interception-shared", "/sw-synthetic", "/sw-app-override"}


def validate_interception_lifecycle(result, base_url, counts, baseline=None):
    """Return errors and stock/candidate differences without normalizing away behavior."""
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing or invalid fixture token")
    checks = result.get("checks")
    if not isinstance(checks, dict) or set(checks) != CHECKS or any(v != "passed" for v in checks.values()):
        errors.append("instrumentation checks missing or failed")
    observations = result.get("observations")
    if not isinstance(observations, dict):
        errors.append("missing lifecycle observations")
        observations = {}
    for key, expected in (("sharedFirst", "first"), ("sharedSecond", "second")):
        value = observations.get(key)
        if not isinstance(value, dict) or value.get("done") is not True or value.get("value") != expected:
            errors.append(f"view routing mismatch: {key}")
    failure = observations.get("streamFailure")
    if not isinstance(failure, dict) or failure.get("done") is not True or failure.get("rejected") is not True:
        errors.append("read exception did not reject fetch")
    worker = observations.get("serviceWorker")
    if not isinstance(worker, dict) or worker.get("done") is not True or worker.get("controlled") is not True or worker.get("value") != "service-worker-marker":
        errors.append("service worker response mismatch")
    fallback = observations.get("serviceWorkerFallback")
    if not isinstance(fallback, dict) or fallback.get("done") is not True or fallback.get("value") != "network-fallback-marker":
        errors.append("service worker network fallback mismatch")
    fallback_callback = observations.get("serviceWorkerFallbackCallbackObserved")
    if type(fallback_callback) is not bool:
        errors.append("service worker network fallback callback eligibility not recorded")
    override = observations.get("serviceWorkerAppOverride")
    if (not isinstance(override, dict) or override.get("done") is not True or override.get("controlled") is not True
            or override.get("value") != "app-fallback-marker" or override.get("status") != 203
            or override.get("header") != "app" or override.get("origin") != base_url.rstrip("/")
            or override.get("url") != f"{base_url.rstrip('/')}/sw-app-override?token={token}"):
        errors.append("service worker app response mismatch")
    if observations.get("serviceWorkerAppOverrideCallbacks") != 1 or observations.get("serviceWorkerAppOverrideCloses") != 1:
        errors.append("service worker app response callback or close count mismatch")
    cleanup = observations.get("serviceWorkerCleanup")
    if not isinstance(cleanup, dict) or cleanup.get("done") is not True or cleanup.get("unregistered") is not True:
        errors.append("service worker registration not removed")
    callback_observed = observations.get("serviceWorkerCallbackObserved")
    if type(callback_observed) is not bool:
        errors.append("service worker callback eligibility not recorded")
    for key in ("failureCloses", "stopLateCloses", "destroyLateCloses"):
        if type(observations.get(key)) is not int or observations[key] != 1:
            errors.append(f"stream close count mismatch: {key}")
    if type(observations.get("failureReads")) is not int or observations["failureReads"] < 1:
        errors.append("failure stream was not read")
    if observations.get("wrongThread") is not False or observations.get("wrongHost") is not False:
        errors.append("callback thread or WebView ownership mismatch")
    requests = result.get("requests")
    if not isinstance(requests, list):
        errors.append("missing request trace")
        requests = []
    prefix = base_url.rstrip("/")
    for path, client, main_frame in (("/interception-shared", "first", False), ("/interception-shared", "second", False),
                                      ("/interception-fail", "first", False), ("/interception-pending", "first", True),
                                      ("/interception-pending", "second", True)):
        url = f"{prefix}{path}?token={token}"
        matching = [item for item in requests if isinstance(item, dict) and item.get("url") == url and item.get("client") == client]
        if not matching or not all(item.get("offUi") is True and item.get("ownerMatches") is True and
                                   item.get("mainFrame") is main_frame and item.get("method") == "GET" for item in matching):
            errors.append(f"request trace mismatch: {path} {client}")
    sw_url = f"{prefix}/sw-synthetic?token={token}"
    sw_calls = [item for item in requests if isinstance(item, dict) and item.get("url") == sw_url and item.get("client") == "first"]
    if type(callback_observed) is bool and bool(sw_calls) != callback_observed:
        errors.append("service worker callback evidence contradicts request trace")
    if any(item.get("offUi") is not True or item.get("ownerMatches") is not True or item.get("mainFrame") is not False or item.get("method") != "GET" for item in sw_calls):
        errors.append("service worker request callback metadata mismatch")
    fallback_url = f"{prefix}/sw-network-fallback?token={token}"
    fallback_calls = [item for item in requests if isinstance(item, dict) and item.get("url") == fallback_url and item.get("client") == "first"]
    if type(fallback_callback) is bool and bool(fallback_calls) != fallback_callback:
        errors.append("service worker network fallback callback evidence contradicts request trace")
    if any(item.get("offUi") is not True or item.get("ownerMatches") is not True or item.get("mainFrame") is not False or item.get("method") != "GET" for item in fallback_calls):
        errors.append("service worker network fallback callback metadata mismatch")
    override_url = f"{prefix}/sw-app-override?token={token}"
    override_calls = [item for item in requests if isinstance(item, dict) and item.get("url") == override_url]
    if len(override_calls) != 1 or any(item.get("client") != "first" or item.get("offUi") is not True
            or item.get("ownerMatches") is not True or item.get("mainFrame") is not False or item.get("method") != "GET" for item in override_calls):
        errors.append("service worker app response request trace mismatch")
    if not isinstance(counts, dict) or any(type(value) is not int or value < 0 for value in counts.values()):
        errors.append("invalid fixture counts")
        counts = {}
    for path in SYNTHETIC_PATHS:
        if counts.get(path, 0): errors.append(f"intercepted request reached fixture: {path}")
    if counts.get("/interception-lifecycle", 0) < 3 or counts.get("/interception-sw.js", 0) < 1:
        errors.append("fixture document or worker script was not loaded")
    if counts.get("/sw-network-fallback", 0) != 1:
        errors.append("service worker network fallback fixture count mismatch")
    if baseline is not None:
        baseline_obs = baseline.get("observations")
        old = baseline_obs.get("serviceWorkerCallbackObserved") if isinstance(baseline_obs, dict) else None
        if type(old) is not bool or type(callback_observed) is not bool or old != callback_observed:
            differences.append({"field": "serviceWorkerCallbackObserved", "baseline": old, "candidate": callback_observed})
        old_fallback = baseline_obs.get("serviceWorkerFallbackCallbackObserved") if isinstance(baseline_obs, dict) else None
        if type(old_fallback) is not bool or type(fallback_callback) is not bool or old_fallback != fallback_callback:
            differences.append({"field": "serviceWorkerFallbackCallbackObserved", "baseline": old_fallback, "candidate": fallback_callback})
        baseline_counts = baseline.get("fixtureCounts")
        if not isinstance(baseline_counts, dict):
            differences.append({"field": "fixtureCounts", "baseline": baseline_counts, "candidate": counts})
        else:
            # Synthetic paths must never reach the server for either provider;
            # page/script fetch counts can vary due to caching and worker updates.
            for path in SYNTHETIC_PATHS:
                if baseline_counts.get(path, 0) != counts.get(path, 0):
                    differences.append({"field": f"fixtureCounts.{path}", "baseline": baseline_counts.get(path, 0), "candidate": counts.get(path, 0)})
    return errors, differences


def run_interception_lifecycle_scenario(device, extras, out, label, fixture_server, baseline=None):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, extras, out, label, timeout=90)
    token = result.get("token")
    with fixture_server.interception_probe_lock:
        entries = list(fixture_server.interception_probe_requests.get(token, []))
    counts = {}
    for entry in entries:
        path = entry.get("path")
        counts[path] = counts.get(path, 0) + 1
    errors, differences = validate_interception_lifecycle(result, extras["baseUrl"], counts, baseline)
    result["instrumentationChecks"] = result.get("checks")
    result["checks"] = {"interceptionLifecycle": {"passed": not errors and not differences, "errors": errors}}
    result["lifecycleDifferences"] = differences
    result["fixtureCounts"] = counts
    result["fixtureEvents"] = entries
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
