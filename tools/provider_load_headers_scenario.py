"""Paired stock/candidate checks for app-supplied loadUrl request headers."""
from __future__ import annotations

import json
import pathlib
import re
import urllib.parse

FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = FRAMEWORK_PACKAGE + "/dev.geckowebview.frameworkhost.ProviderLoadHeadersInstrumentation"
PHASES = {"custom", "sibling", "next", "redirect", "reload"}
STATUS_CODES = (301, 303, 307, 308)
STATUS_CASES = ("xprobe", "xempty")


def selected(headers):
    if not isinstance(headers, list):
        return None
    result = {"x-probe-header": [], "x-late-header": []}
    for pair in headers:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not all(isinstance(x, str) for x in pair):
            return None
        name, value = pair
        if name.lower() in result:
            result[name.lower()].append(value)
    return result


def validate_load_headers(result, base_url, entries, baseline=None):
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing or invalid fixture token")
    observations = result.get("observations")
    if not isinstance(observations, dict) or set(observations) != PHASES:
        errors.append("load headers observation inventory mismatch")
        observations = observations if isinstance(observations, dict) else {}
    def url(case): return f"{base_url.rstrip('/')}/load-headers?token={token}&case={case}"
    expected_cases = {"custom": "custom", "sibling": "sibling", "next": "next", "redirect": "redirect-final", "reload": "redirect-final"}
    for phase, case in expected_cases.items():
        value = observations.get(phase)
        echo = value.get("echo") if isinstance(value, dict) else None
        if not isinstance(value, dict) or value.get("url") != url(case) or not isinstance(echo, dict) or echo.get("method") != "GET" or selected(echo.get("headers")) is None:
            errors.append(f"invalid document echo: {phase}")
    if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
        errors.append("fixture request trace missing")
        entries = []
    trace = []
    for entry in entries:
        header = selected(entry.get("headers"))
        if entry.get("method") != "GET" or entry.get("path") != "/load-headers" or header is None:
            errors.append("malformed fixture request")
            continue
        trace.append({"case": entry.get("case"), "headers": header})
    for case in ("custom", "sibling", "next", "redirect", "redirect-final"):
        if not any(item["case"] == case for item in trace):
            errors.append(f"missing fixture request: {case}")
    for case, expected in (("custom", ["original"]), ("sibling", []), ("next", []), ("redirect", ["redirect-value"])):
        items = [item for item in trace if item["case"] == case]
        if (not items or (case != "redirect" and len(items) != 1)
                or items[0]["headers"]["x-probe-header"] != expected or items[0]["headers"]["x-late-header"]):
            errors.append(f"header value/isolation mismatch: {case}")
    for phase in PHASES:
        item = observations.get(phase)
        echo = item.get("echo") if isinstance(item, dict) else None
        page_headers = selected(echo.get("headers")) if isinstance(echo, dict) else None
        corresponding = [row for row in trace if row["case"] == expected_cases[phase]]
        # Redirect final and reload may have different headers; each echoed
        # page must match some actual request, while ordered trace is compared below.
        if page_headers is not None and not any(row["headers"] == page_headers for row in corresponding):
            errors.append(f"page echo does not match server request: {phase}")
    events = result.get("events")
    if not isinstance(events, list) or not all(isinstance(e, dict) and e.get("owner") is True and e.get("onUi") is True for e in events):
        errors.append("invalid page callback owner/thread evidence")
    elif not PHASES.issubset({e.get("phase") for e in events}):
        errors.append("missing page callback phase")
    if baseline is not None:
        old_entries = baseline.get("fixtureEvents") if isinstance(baseline, dict) else None
        if not isinstance(old_entries, list):
            errors.append("stock request trace missing")
        else:
            old = [{"case": row.get("case"), "headers": selected(row.get("headers"))} for row in old_entries if isinstance(row, dict)]
            if old != trace:
                differences.append({"field": "requestTrace", "baseline": old, "candidate": trace})
            old_obs = baseline.get("observations", {})
            for phase in ("redirect", "reload"):
                a, b = observations.get(phase), old_obs.get(phase)
                actual = selected(a.get("echo", {}).get("headers")) if isinstance(a, dict) else None
                expected = selected(b.get("echo", {}).get("headers")) if isinstance(b, dict) else None
                if actual != expected:
                    differences.append({"field": phase + ".headers", "baseline": expected, "candidate": actual})
    return errors, differences


def run_load_headers_scenario(device, extras, out, label, fixture_server, baseline=None):
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, extras, out, label, timeout=90)
    with fixture_server.load_headers_lock:
        entries = list(fixture_server.load_headers_requests.get(result.get("token"), []))
    errors, differences = validate_load_headers(result, extras["baseUrl"], entries, baseline)
    result["checks"] = {"loadHeaders": {"passed": not errors and not differences, "errors": errors}}
    result["headerDifferences"] = differences
    result["fixtureEvents"] = entries
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]: result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def _status_headers(headers):
    if not isinstance(headers, list):
        return None
    values = {"x-probe-header": [], "x-empty-probe": []}
    for pair in headers:
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or not all(isinstance(part, str) for part in pair)):
            return None
        name, value = pair
        if name.lower() in values:
            values[name.lower()].append(value)
    return values


def validate_redirect_header_status(result, base_url, entries, baseline=None):
    """Check same-origin GET header forwarding across 301/303/307/308."""
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        return ["missing or invalid token"], differences
    if result.get("status") != "passed":
        errors.append("status instrumentation did not pass")
    base = base_url.rstrip("/")

    expected_keys = [(status, case) for status in STATUS_CODES for case in STATUS_CASES]
    observations = result.get("statusObservations")
    if (not isinstance(observations, list) or len(observations) != len(expected_keys)
            or any(not isinstance(item, dict) for item in observations)
            or [(item.get("status"), item.get("case")) for item in observations] != expected_keys):
        errors.append("redirect status observation inventory mismatch")
    else:
        for item in observations:
            status, case = item["status"], item["case"]
            final_url = (f"{base}/load-header-status?token={token}&case={case}"
                         f"&status={status}&hop=final")
            observation = item.get("observation")
            if (not isinstance(observation, dict) or observation.get("url") != final_url
                    or not isinstance(observation.get("echo"), dict)
                    or observation["echo"].get("method") != "GET"):
                errors.append(f"invalid final document observation: {status}/{case}")

    expected_request_keys = [(status, case, hop) for status, case in expected_keys
                             for hop in ("start", "final")]
    actual_keys = [(row.get("status"), row.get("case"), row.get("hop"))
                   for row in entries if isinstance(row, dict)] if isinstance(entries, list) else []
    if actual_keys != expected_request_keys:
        errors.append("redirect status fixture request sequence mismatch")
    if isinstance(entries, list):
        expected_host = urllib.parse.urlsplit(base).netloc
        for row in entries:
            if not isinstance(row, dict):
                errors.append("malformed redirect status request"); continue
            status, case, hop = row.get("status"), row.get("case"), row.get("hop")
            if (row.get("path") != "/load-header-status" or row.get("method") != "GET"
                    or row.get("responseStatus") != (status if hop == "start" else 200)
                    or row.get("host") != expected_host):
                errors.append(f"invalid redirect status request: {status}/{case}/{hop}")
                continue
            got = _status_headers(row.get("headers"))
            expected_value = f"status-{status}" if case == "xprobe" else ""
            name = "x-probe-header" if case == "xprobe" else "x-empty-probe"
            if got is None:
                errors.append(f"invalid raw headers: {status}/{case}/{hop}")
            elif hop == "start" and got[name] != [expected_value]:
                errors.append(f"app header missing on initial request: {status}/{case}")

    if isinstance(observations, list) and isinstance(entries, list):
        by_key = {(row.get("status"), row.get("case"), row.get("hop")): row for row in entries
                  if isinstance(row, dict)}
        for item in observations:
            if not isinstance(item, dict):
                continue
            key = (item.get("status"), item.get("case"))
            observation = item.get("observation")
            echo = observation.get("echo") if isinstance(observation, dict) else None
            final = by_key.get((*key, "final"))
            if not isinstance(echo, dict) or final is None:
                continue
            echoed = _status_headers(echo.get("headers"))
            actual = _status_headers(final.get("headers"))
            if echoed is None or actual is None or echoed != actual:
                errors.append(f"final document header echo mismatch: {key[0]}/{key[1]}")

    callback_phases = {f"status-{status}-{case}" for status, case in expected_keys}
    callbacks = result.get("events")
    if (not isinstance(callbacks, list)
            or any(not isinstance(event, dict) or event.get("owner") is not True
                   or event.get("onUi") is not True for event in callbacks)
            or not callback_phases.issubset({event.get("phase") for event in callbacks
                                             if isinstance(event, dict)})):
        errors.append("missing status probe page callback owner/thread evidence")

    if baseline is not None:
        baseline_rows = baseline.get("fixtureEvents") if isinstance(baseline, dict) else None
        if not isinstance(baseline_rows, list):
            errors.append("stock redirect status request trace missing")
        else:
            def normalized(rows):
                return [(row.get("status"), row.get("case"), row.get("hop"), row.get("method"),
                         row.get("responseStatus"), _status_headers(row.get("headers")))
                        for row in rows if isinstance(row, dict)]
            expected_trace, candidate_trace = normalized(baseline_rows), normalized(entries)
            if expected_trace != candidate_trace:
                differences.append({"field": "redirectStatusRequestTrace",
                                    "baseline": expected_trace, "candidate": candidate_trace})
    return errors, differences


def run_redirect_header_status_scenario(device, extras, out, label, fixture_server, baseline=None):
    """Collect and compare the bounded status probe without changing the default load-headers run."""
    args = {**extras, "redirectStatusProbe": "true"}
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, args, out, label, timeout=90)
    with fixture_server.load_header_status_lock:
        entries = list(fixture_server.load_header_status_requests.get(result.get("token"), []))
    errors, differences = validate_redirect_header_status(result, extras["baseUrl"], entries, baseline)
    result["fixtureEvents"] = entries
    result["checks"] = {"redirectHeaderStatus": {"passed": not errors and not differences, "errors": errors}}
    result["headerDifferences"] = differences
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def validate_header_image_redirect(result, base_url, entries, baseline=None):
    """Check app-header isolation from a parser image request and its redirect."""
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        return ["missing or invalid fixture token"], differences
    if result.get("status") != "passed":
        errors.append("image header instrumentation did not pass")
    base = base_url.rstrip("/")
    main_url = f"{base}/load-header-image?token={token}&hop=main"
    observation = result.get("imageObservation")
    document = observation.get("document") if isinstance(observation, dict) else None
    echo = document.get("echo") if isinstance(document, dict) else None
    if (not isinstance(document, dict) or document.get("url") != main_url
            or document.get("imageComplete") is not True or document.get("imageWidth") != 1
            or not isinstance(echo, dict) or echo.get("method") != "GET"):
        errors.append("main document or redirected image observation is invalid")

    expected_hops = ["main", "start", "final"]
    expected_statuses = [200, 302, 200]
    if not isinstance(entries, list) or len(entries) != len(expected_hops):
        errors.append("image redirect fixture request inventory mismatch")
        entries = entries if isinstance(entries, list) else []
    host = urllib.parse.urlsplit(base).netloc
    trace = []
    for index, row in enumerate(entries):
        if not isinstance(row, dict):
            errors.append("malformed image redirect request")
            continue
        hop = expected_hops[index] if index < len(expected_hops) else None
        status = expected_statuses[index] if index < len(expected_statuses) else None
        headers = selected(row.get("headers"))
        if (row.get("path") != "/load-header-image" or row.get("method") != "GET"
                or row.get("host") != host or row.get("hop") != hop
                or row.get("responseStatus") != status or headers is None):
            errors.append(f"invalid image redirect request: {row.get('hop')}")
            continue
        expected_probe = ["image-main"] if hop == "main" else []
        if headers["x-probe-header"] != expected_probe or headers["x-late-header"]:
            errors.append(f"app header leaked or missing at image hop: {hop}")
        trace.append({"hop": hop, "method": "GET", "responseStatus": status, "headers": headers})

    if isinstance(echo, dict):
        echoed = selected(echo.get("headers"))
        if echoed is None or not entries or not isinstance(entries[0], dict) or echoed != selected(entries[0].get("headers")):
            errors.append("main document echo does not match its request headers")

    callbacks = result.get("events")
    if (not isinstance(callbacks, list)
            or not any(isinstance(event, dict) and event.get("phase") == "image-main"
                       and event.get("url") == main_url and event.get("owner") is True
                       and event.get("onUi") is True for event in callbacks)):
        errors.append("missing owning UI callback for main document")

    if baseline is not None:
        old_rows = baseline.get("fixtureEvents") if isinstance(baseline, dict) else None
        if not isinstance(old_rows, list):
            errors.append("stock image redirect fixture trace missing")
        else:
            normalized = []
            for row in old_rows:
                if isinstance(row, dict) and row.get("path") == "/load-header-image":
                    normalized.append({"hop": row.get("hop"), "method": row.get("method"),
                        "responseStatus": row.get("responseStatus"), "headers": selected(row.get("headers"))})
            if normalized != trace:
                differences.append({"field": "imageRedirectRequestTrace", "baseline": normalized, "candidate": trace})
    return errors, differences


def run_header_image_redirect_scenario(device, extras, out, label, fixture_server, baseline=None):
    """Run the isolated app-header versus redirected parser-image probe."""
    args = {**extras, "headerImageProbe": "true"}
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, args, out, label, timeout=90)
    with fixture_server.load_headers_lock:
        entries = list(fixture_server.load_headers_requests.get(result.get("token"), []))
    errors, differences = validate_header_image_redirect(result, extras["baseUrl"], entries, baseline)
    result["fixtureEvents"] = entries
    result["checks"] = {"headerImageRedirect": {"passed": not errors and not differences, "errors": errors}}
    result["headerDifferences"] = differences
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def validate_header_worker_redirect(result, base_url, entries, baseline=None):
    """Check app-header scope across a worker script and its redirected fetch."""
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        return ["missing or invalid fixture token"], differences
    if result.get("status") != "passed":
        errors.append("worker header instrumentation did not pass")
    base = base_url.rstrip("/")
    main_url = f"{base}/load-header-worker?token={token}&hop=main"
    observation = result.get("workerObservation")
    document = observation.get("document") if isinstance(observation, dict) else None
    echo = document.get("echo") if isinstance(document, dict) else None
    if (not isinstance(document, dict) or document.get("url") != main_url
            or document.get("workerDone") is not True
            or document.get("workerBody") != "worker redirect 世界"
            or not isinstance(echo, dict) or echo.get("method") != "GET"):
        errors.append("main document or worker body observation is invalid")

    expected_hops = ["main", "script", "start", "final"]
    expected_statuses = [200, 200, 302, 200]
    if not isinstance(entries, list) or len(entries) != len(expected_hops):
        errors.append("worker redirect fixture request inventory mismatch")
        entries = entries if isinstance(entries, list) else []
    host = urllib.parse.urlsplit(base).netloc
    trace = []
    for index, row in enumerate(entries):
        if not isinstance(row, dict):
            errors.append("malformed worker redirect request")
            continue
        hop = expected_hops[index] if index < len(expected_hops) else None
        status = expected_statuses[index] if index < len(expected_statuses) else None
        headers = selected(row.get("headers"))
        if (row.get("path") != "/load-header-worker" or row.get("method") != "GET"
                or row.get("host") != host or row.get("hop") != hop
                or row.get("responseStatus") != status or headers is None):
            errors.append(f"invalid worker redirect request: {row.get('hop')}")
            continue
        expected_probe = ["worker-main"] if hop == "main" else []
        if headers["x-probe-header"] != expected_probe or headers["x-late-header"]:
            errors.append(f"app header leaked or missing at worker hop: {hop}")
        trace.append({"hop": hop, "method": "GET", "responseStatus": status, "headers": headers})

    if isinstance(echo, dict):
        echoed = selected(echo.get("headers"))
        if echoed is None or not entries or not isinstance(entries[0], dict) or echoed != selected(entries[0].get("headers")):
            errors.append("main document echo does not match its request headers")
    callbacks = result.get("events")
    if (not isinstance(callbacks, list)
            or not any(isinstance(event, dict) and event.get("phase") == "worker-main"
                       and event.get("url") == main_url and event.get("owner") is True
                       and event.get("onUi") is True for event in callbacks)):
        errors.append("missing owning UI callback for main document")

    if baseline is not None:
        old_rows = baseline.get("fixtureEvents") if isinstance(baseline, dict) else None
        if not isinstance(old_rows, list):
            errors.append("stock worker redirect fixture trace missing")
        else:
            normalized = [{"hop": row.get("hop"), "method": row.get("method"),
                "responseStatus": row.get("responseStatus"), "headers": selected(row.get("headers"))}
                for row in old_rows if isinstance(row, dict) and row.get("path") == "/load-header-worker"]
            if normalized != trace:
                differences.append({"field": "workerRedirectRequestTrace", "baseline": normalized, "candidate": trace})
    return errors, differences


def run_header_worker_redirect_scenario(device, extras, out, label, fixture_server, baseline=None):
    """Run the isolated app-header versus worker-request probe."""
    args = {**extras, "headerWorkerProbe": "true"}
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, args, out, label, timeout=90)
    with fixture_server.load_headers_lock:
        entries = list(fixture_server.load_headers_requests.get(result.get("token"), []))
    errors, differences = validate_header_worker_redirect(result, extras["baseUrl"], entries, baseline)
    result["fixtureEvents"] = entries
    result["checks"] = {"headerWorkerRedirect": {"passed": not errors and not differences, "errors": errors}}
    result["headerDifferences"] = differences
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def validate_header_service_worker_redirect(result, base_url, entries, baseline=None):
    """Record app-header visibility at a service-worker redirect and its final GET."""
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        return ["missing or invalid fixture token"], differences
    if result.get("status") != "passed":
        errors.append("service worker header instrumentation did not pass")
    base = base_url.rstrip("/")
    root = f"{base}/load-header-sw/{token}"
    observation = result.get("serviceWorkerObservation")
    setup = root + "/setup?token=" + token
    start = root + "/main?token=" + token
    target = root + "/final?token=" + token
    if (not isinstance(observation, dict) or observation.get("setupUrl") != setup
            or observation.get("startUrl") != start
            or observation.get("finalUrl") != target
            or observation.get("marker") != "service-worker-redirect-final"
            or observation.get("fetchEventSeen") is not True):
        errors.append("service worker setup, redirect final page, or fetch event observation is missing")
    callbacks = result.get("events")
    if (not isinstance(callbacks, list)
            or not any(isinstance(event, dict) and event.get("phase") == "service-worker-redirect"
                       and event.get("url") == target and event.get("owner") is True
                       and event.get("onUi") is True for event in callbacks)):
        errors.append("missing owning UI callback for service worker redirect final page")
    if not isinstance(entries, list):
        errors.append("service worker fixture trace missing")
        entries = []
    for hop in ("setup", "sw.js", "report"):
        if sum(isinstance(row, dict) and row.get("case") == "service-worker-" + hop for row in entries) != 1:
            errors.append(f"service worker fixture route missing or repeated: {hop}")
    if any(isinstance(row, dict) and row.get("case") == "service-worker-main" for row in entries):
        errors.append("the synthetic redirect source unexpectedly reached the network")
    report_events = [row for row in entries if isinstance(row, dict)
                     and row.get("case") == "service-worker-fetch-event"]
    final_rows = [row for row in entries if isinstance(row, dict)
                  and row.get("case") == "service-worker-final"]
    host = urllib.parse.urlsplit(base).netloc
    if (len(report_events) != 1 or report_events[0].get("event") != "fetch-main"
            or not isinstance(report_events[0].get("observedHeader"), str)):
        errors.append("service worker FetchEvent header observation is missing")
        observed_header = None
    else:
        observed_header = report_events[0]["observedHeader"]
    if len(final_rows) != 1:
        errors.append("service worker redirect final GET inventory mismatch")
        final_headers = None
    else:
        final = final_rows[0]
        final_headers = selected(final.get("headers"))
        if (final.get("path") != f"/load-header-sw/{token}/final" or final.get("method") != "GET"
                or final.get("host") != host or final_headers is None):
            errors.append("malformed service worker redirect final GET")
        elif final_headers["x-probe-header"] not in ([], ["service-worker-token"]) or final_headers["x-late-header"]:
            errors.append("unexpected custom header value on service worker redirect final GET")
    if baseline is not None:
        old_report = next((row for row in baseline.get("fixtureEvents", []) if isinstance(row, dict)
                           and row.get("case") == "service-worker-fetch-event"), {}) if isinstance(baseline, dict) else {}
        old_final = next((row for row in baseline.get("fixtureEvents", []) if isinstance(row, dict)
                          and row.get("case") == "service-worker-final"), {}) if isinstance(baseline, dict) else {}
        old_headers = selected(old_final.get("headers")) if isinstance(old_final, dict) else None
        if old_report.get("observedHeader") != observed_header:
            differences.append({"field": "fetchEventHeader", "baseline": old_report.get("observedHeader"), "candidate": observed_header})
        current_final = final_headers.get("x-probe-header") if final_headers is not None else None
        prior_final = old_headers.get("x-probe-header") if old_headers is not None else None
        if current_final != prior_final:
            differences.append({"field": "finalRequestHeader", "baseline": prior_final, "candidate": current_final})
    return errors, differences


def run_header_service_worker_redirect_scenario(device, extras, out, label, fixture_server, baseline=None):
    """Run the opt-in app-header service-worker-synthesized redirect probe."""
    args = {**extras, "headerServiceWorkerRedirectProbe": "true"}
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, args, out, label, timeout=90)
    with fixture_server.load_headers_lock:
        entries = list(fixture_server.load_headers_requests.get(result.get("token"), []))
    errors, differences = validate_header_service_worker_redirect(result, extras["baseUrl"], entries, baseline)
    result["fixtureEvents"] = entries
    result["checks"] = {"headerServiceWorkerRedirect": {"passed": not errors, "errors": errors}}
    result["headerDifferences"] = differences
    result["checksPassed"] = not errors
    result["passed"] = bool(result.get("passed")) and not errors
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def validate_header_redirect_cancellation(result, base_url, entries, gate_state, gate_events, baseline=None):
    """Check that releasing a held app-header redirect cannot beat replacement navigation."""
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        return ["missing or invalid fixture token"], differences
    if result.get("status") != "passed":
        errors.append("header redirect cancellation instrumentation did not pass")
    base = base_url.rstrip("/")
    source_url = f"{base}/load-header-gated-redirect?token={token}"
    replacement_url = f"{base}/load-header-replacement?token={token}"
    observation = result.get("cancellationObservation")
    if (not isinstance(observation, dict) or observation.get("sourceUrl") != source_url
            or observation.get("replacementUrl") != replacement_url
            or observation.get("finalUrl") != replacement_url
            or observation.get("finalTitle") != "Header replacement"
            or observation.get("gateResponse") not in ("responded", "disconnected")):
        errors.append("replacement did not remain current after releasing the held redirect")

    if not isinstance(entries, list) or len(entries) != 2:
        errors.append("cancellation fixture must contain only source and replacement requests")
        entries = entries if isinstance(entries, list) else []
    expected = [("/load-header-gated-redirect", "source", 302, ["pending-redirect"]),
                ("/load-header-replacement", "replacement", 200, [])]
    trace = []
    host = urllib.parse.urlsplit(base).netloc
    for index, row in enumerate(entries):
        if not isinstance(row, dict):
            errors.append("malformed cancellation fixture request")
            continue
        spec = expected[index] if index < len(expected) else (None, None, None, None)
        headers = selected(row.get("headers"))
        path, hop, status, probe = spec
        if (row.get("path") != path or row.get("hop") != hop or row.get("method") != "GET"
                or row.get("responseStatus") != status or row.get("host") != host or headers is None):
            errors.append(f"invalid cancellation request: {row.get('path')}")
            continue
        if headers["x-probe-header"] != probe or headers["x-late-header"]:
            errors.append(f"app header missing from source or leaked to replacement: {hop}")
        trace.append({"path": path, "hop": hop, "method": "GET", "responseStatus": status,
                      "headers": headers})

    if (not isinstance(gate_state, dict) or gate_state.get("arrived") is not True
            or gate_state.get("released") is not True or gate_state.get("timedOut") is not False
            or gate_state.get("responseComplete") is not True):
        errors.append("held redirect source was not explicitly released and completed")
    expected_gate_events = {"arrived", "release-requested", "released"}
    observed_gate_events = ({event.get("event") for event in gate_events if isinstance(event, dict)}
                            if isinstance(gate_events, list) else set())
    if (not expected_gate_events.issubset(observed_gate_events)
            or not observed_gate_events.intersection({"responded", "client-disconnected"})):
        errors.append("redirect gate event sequence incomplete")

    callbacks = result.get("events")
    if (not isinstance(callbacks, list)
            or not any(isinstance(event, dict) and event.get("phase") == "cancellation-replacement"
                       and event.get("url") == replacement_url and event.get("owner") is True
                       and event.get("onUi") is True for event in callbacks)):
        errors.append("missing owning UI callback for replacement page")

    if baseline is not None:
        baseline_rows = baseline.get("fixtureEvents") if isinstance(baseline, dict) else None
        if not isinstance(baseline_rows, list):
            errors.append("stock cancellation fixture trace missing")
        else:
            old = [{"path": row.get("path"), "hop": row.get("hop"), "method": row.get("method"),
                    "responseStatus": row.get("responseStatus"), "headers": selected(row.get("headers"))}
                   for row in baseline_rows if isinstance(row, dict)
                   and row.get("path") in ("/load-header-gated-redirect", "/load-header-replacement",
                                            "/load-header-redirect-target")]
            if old != trace:
                differences.append({"field": "headerRedirectCancellationTrace", "baseline": old,
                                    "candidate": trace})
    return errors, differences


def run_header_redirect_cancellation_scenario(device, extras, out, label, fixture_server, baseline=None):
    """Run stop/replace while a same-origin app-header redirect response is held."""
    args = {**extras, "headerRedirectCancellationProbe": "true"}
    result = device.run_instrumentation(FRAMEWORK_PACKAGE, COMPONENT, args, out, label, timeout=90)
    token = result.get("token")
    with fixture_server.load_headers_lock:
        entries = list(fixture_server.load_headers_requests.get(token, []))
    with fixture_server.navigation_gate_lock:
        gate = fixture_server.navigation_gates.get(token)
        gate_state = ({key: value for key, value in gate["state"].items()
                       if key != "responseCompleteEvent"} if gate else None)
        gate_events = [dict(event) for event in fixture_server.navigation_gate_events
                       if event.get("token") == token]
    errors, differences = validate_header_redirect_cancellation(
        result, extras["baseUrl"], entries, gate_state, gate_events, baseline)
    result["fixtureEvents"] = entries
    result["navigationGate"] = {"state": gate_state, "events": gate_events}
    result["checks"] = {"headerRedirectCancellation": {
        "passed": not errors and not differences, "errors": errors}}
    result["headerDifferences"] = differences
    result["checksPassed"] = not errors and not differences
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
