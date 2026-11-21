#!/usr/bin/env python3
"""Capture stock loadDataWithBaseURL behavior without changing provider selection."""
import argparse
import datetime
import hashlib
import http.server
import json
import pathlib
import re
import threading
import traceback

import provider_trial as trial

PACKAGE = trial.FRAMEWORK_PACKAGE
COMPONENT = PACKAGE + "/.ProviderLocalContentInstrumentation"
PNG_1X1 = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c636000020000050001a5f645400000000049454e44ae426082")


class LocalContentFixture(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        token = self.path.split("/", 3)[2] if self.path.startswith("/local-content/") else ""
        row = {"method": "GET", "path": self.path, "host": self.headers.get("Host"),
               "referer": self.headers.get("Referer")}
        with self.server.lock:
            self.server.events.setdefault(token, []).append(row)
        if self.path.endswith("/relative.png"):
            body, mime = PNG_1X1, "image/png"
        elif self.path.endswith("/history-entry"):
            body, mime = b"history entry should not be fetched", "text/plain"
        else:
            body, mime = b"not found", "text/plain"
            self.send_response(404)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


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
    if len(image_hits) != 1:
        errors.append("relative base-URL image did not make exactly one fixture request")
    if any(event.get("path") == f"/local-content/{token}/history-entry" for event in fixture_events):
        errors.append("history URL was fetched")
    callbacks = result.get("callbacks")
    if not isinstance(callbacks, list) or sum(1 for row in callbacks if isinstance(row, dict) and row.get("kind") == "pageFinished") < 2:
        errors.append("missing callback trace")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial")
    parser.add_argument("--apk", type=pathlib.Path, default=trial.ROOT / "framework-host/build/outputs/apk/debug/framework-host-debug.apk")
    parser.add_argument("--output", type=pathlib.Path)
    args = parser.parse_args()
    out = args.output or trial.ROOT / "artifacts" / ("local-content-stock-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    out.mkdir(parents=True, exist_ok=False)
    device = trial.Device(args.serial)
    report = {"status": "failed", "scope": "Stock observation only; not a provider conformance result",
              "providerSelectionAttempted": False}
    before = None
    server = None
    thread = None
    mapped = False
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
        report["apkSha256"] = hashlib.sha256(args.apk.read_bytes()).hexdigest()
        report["install"] = device.install(args.apk, out, "framework-host")
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), LocalContentFixture)
        server.events = {}
        server.lock = threading.Lock()
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        device.adb("reverse", "--no-rebind", f"tcp:{port}", f"tcp:{port}")
        mapped = True
        base = f"http://127.0.0.1:{port}"
        result = device.run_instrumentation(PACKAGE, COMPONENT,
            {"expectedProvider": before["package"], "baseUrl": base}, out, "local-content", 75)
        with server.lock:
            fixture_events = list(server.events.get(result.get("token"), []))
        errors = validate(result, fixture_events)
        report.update(observations=result, fixtureEvents=fixture_events, validationErrors=errors)
        if errors:
            raise RuntimeError("Stock local-content capture is incomplete: " + "; ".join(errors))
        report["status"] = "recorded"
    except BaseException as error:
        report["error"] = str(error) or error.__class__.__name__
        report["traceback"] = traceback.format_exc()
    finally:
        if mapped:
            try:
                device.adb("reverse", "--remove", f"tcp:{port}", check=False, timeout=10)
            except Exception:
                pass
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=5)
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
