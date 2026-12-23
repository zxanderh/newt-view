"""Paired WebView DownloadListener contract and local attachment fixture."""
import re
import threading
import urllib.parse

BODY = b"provider-download-contract\n"
CONTENT_DISPOSITION = 'attachment; FILENAME="download-contract.txt"; probe=original'
MIME_TYPE = "application/octet-stream"


def initialize(server):
    server.download_probe_lock = threading.Lock()
    server.download_probe_requests = {}


def handle(handler, parsed):
    if parsed.path != "/download-probe":
        return False
    params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    if (set(params) != {"token"} or len(params["token"]) != 1
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])):
        handler._send(400, b"Invalid download probe")
        return True
    token = params["token"][0]
    with handler.server.download_probe_lock:
        handler.server.download_probe_requests.setdefault(token, []).append({
            "method": handler.command, "url": "http://" + handler.headers.get("Host", "") + handler.path,
            "userAgent": handler.headers.get("User-Agent"),
        })
    handler.send_response(200)
    handler.send_header("Content-Type", MIME_TYPE)
    handler.send_header("Content-Disposition", CONTENT_DISPOSITION)
    handler.send_header("Content-Length", str(len(BODY)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(BODY)
    return True


def validate(result, requests, base):
    errors = []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        return ["invalid token"]
    if result.get("status") != "passed" or result.get("baseUrl") != base:
        errors.append("instrumentation or fixture origin failed")
    expected_url = f"{base}/download-probe?token={token}"
    callbacks = result.get("callbacks")
    if result.get("callbackCount") != 1 or not isinstance(callbacks, list) or len(callbacks) != 1:
        errors.append("expected exactly one DownloadListener callback")
    else:
        callback = callbacks[0]
        expected = {"url": expected_url, "contentDisposition": CONTENT_DISPOSITION,
                    "mimeType": MIME_TYPE, "contentLength": len(BODY), "owner": True, "onUi": True}
        for key, value in expected.items():
            if callback.get(key) != value:
                errors.append(f"callback {key} mismatch: expected {value!r}, observed {callback.get(key)!r}")
        if not isinstance(callback.get("userAgent"), str) or not callback["userAgent"]:
            errors.append("callback omitted request User-Agent")
    expected_request = [{"method": "GET", "url": expected_url}]
    if len(requests) != 1 or any(row.get(key) != value for row, expected_row in zip(requests, expected_request)
                                 for key, value in expected_row.items()):
        errors.append(f"attachment request mismatch: expected one GET to {expected_url}, observed {requests!r}")
    elif not isinstance(requests[0].get("userAgent"), str) or not requests[0]["userAgent"]:
        errors.append("attachment request omitted User-Agent")
    elif callbacks and callbacks[0].get("userAgent") != requests[0].get("userAgent"):
        errors.append("callback User-Agent differs from attachment request")
    return errors


def run_download_scenario(device, extras, out, label, fixture_server, baseline=None):
    import provider_trial as trial
    result = device.run_instrumentation(trial.FRAMEWORK_PACKAGE,
        trial.FRAMEWORK_PACKAGE + "/.ProviderDownloadInstrumentation", extras, out, label, 45)
    with fixture_server.download_probe_lock:
        requests = list(fixture_server.download_probe_requests.get(result.get("token"), []))
    errors = validate(result, requests, extras["baseUrl"])
    if baseline is not None:
        baseline_callbacks = baseline.get("callbacks")
        callbacks = result.get("callbacks")
        if (not isinstance(baseline_callbacks, list) or not isinstance(callbacks, list)
                or len(baseline_callbacks) != 1 or len(callbacks) != 1):
            errors.append("cannot compare callback observations")
        else:
            for key in ("contentDisposition", "mimeType", "contentLength"):
                if callbacks[0].get(key) != baseline_callbacks[0].get(key):
                    errors.append(f"stock/candidate {key} mismatch")
    result["fixtureRequests"] = requests
    result["checks"] = {"downloadListener": {"passed": not errors, "errors": errors}}
    result["passed"] = bool(result.get("passed")) and not errors
    if not result["passed"]:
        result["status"] = "failed"
    trial.write_report(out / f"{label}-result.json", result)
    return result
