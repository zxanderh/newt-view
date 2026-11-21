#!/usr/bin/env python3
"""Collect stock WebView header behavior across same/cross-origin redirects."""
import argparse
import datetime
import hashlib
import json
import pathlib
import re
import traceback

import provider_trial as trial
import waydroid

CASES = ("xprobe", "authorization", "cookie", "referer", "referersame", "useragent", "combined", "accept", "acceptlanguage", "xsecond", "xempty")
ROUTES = ("same", "cross")
SELECTED = ("x-probe-header", "authorization", "cookie", "referer", "user-agent", "accept", "accept-language", "x-second-probe", "x-empty-probe", "host")


def validate_observation(result, base, events):
    """Validate collection only; header forwarding itself is deliberately unasserted."""
    errors = []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        return ["missing or invalid token"]
    if result.get("status") != "passed" or result.get("baseUrl") != base or result.get("studyVersion") != 4:
        errors.append("instrumentation failed or fixture origin mismatch")
    port = base.rsplit(":", 1)[-1]
    observations = result.get("observations")
    pairs = {(route, case) for route in ROUTES for case in CASES} | {("chain", "combined"), ("chain", "referersame")}
    if (not isinstance(observations, list) or len(observations) != len(pairs)
            or any(not isinstance(row, dict) for row in observations)
            or {(row.get("route"), row.get("case")) for row in observations} != pairs):
        errors.append("redirect observation inventory mismatch")
    else:
        supplied = {"xprobe": ("X-Probe-Header", "custom-" + token),
                    "authorization": ("Authorization", "Bearer probe-" + token),
                    "cookie": ("Cookie", "probe_redirect=" + token),
                    "referer": ("Referer", "http://referrer.invalid/probe-" + token),
                    "referersame": ("Referer", base + "/referrer-path?probe=" + token),
                    "useragent": ("User-Agent", "ProbeAgent/" + token),
                    "accept": ("Accept", "application/x-probe-" + token),
                    "acceptlanguage": ("Accept-Language", "en-XP, fr;q=0.4"),
                    "xsecond": ("X-Second-Probe", "second-" + token),
                    "xempty": ("X-Empty-Probe", "")}
        for row in observations:
            route, case = row["route"], row["case"]
            tail = f"/header-redirect-study?token={token}&case={case}&route={route}&hop="
            target = f"http://{'localhost' if route == 'cross' else '127.0.0.1'}:{port}{tail}final"
            if row.get("startUrl") != base + tail + "start" or row.get("finalUrl") != target or not isinstance(row.get("suppliedHeaders"), dict):
                errors.append(f"redirect document identity mismatch: {route}/{case}")
            expected_headers = dict(supplied[key] for key in ("xprobe", "authorization", "cookie", "referer", "useragent")) if case == "combined" else dict([supplied[case]])
            if row.get("suppliedHeaders") != expected_headers:
                errors.append(f"supplied header inventory mismatch: {route}/{case}")
    if not isinstance(events, list):
        return errors + ["missing fixture events"]
    grouped = {}
    for row in events:
        if not isinstance(row, dict) or row.get("path") != "/header-redirect-study" or row.get("method") != "GET":
            errors.append("invalid fixture event")
            continue
        pair = (row.get("route"), row.get("case"))
        if pair not in pairs or row.get("hop") not in ("start", "middle", "final"):
            errors.append("unexpected fixture request")
            continue
        headers = row.get("headers")
        if not isinstance(headers, list) or any(not isinstance(item, (list, tuple)) or len(item) != 2 or not all(isinstance(part, str) for part in item) for item in headers):
            errors.append("invalid raw fixture headers")
            continue
        grouped.setdefault(pair, []).append(row)
    if set(grouped) != pairs:
        errors.append("fixture request inventory mismatch")
    for (route, case), rows in grouped.items():
        expected_hops = ["start", "middle", "final"] if route == "chain" else ["start", "final"]
        if [row.get("hop") for row in rows] != expected_hops:
            errors.append(f"unexpected redirect request sequence: {route}/{case}")
            continue
        hosts = ("127.0.0.1", "localhost", "127.0.0.1") if route == "chain" else ("127.0.0.1", "localhost" if route == "cross" else "127.0.0.1")
        for row, host in zip(rows, hosts):
            host_values = [value for key, value in row["headers"] if key.lower() == "host"]
            if host_values != [f"{host}:{port}"]:
                errors.append(f"wrong request origin: {route}/{case}/{row['hop']}")
    callbacks = result.get("events")
    if not isinstance(callbacks, list) or any(not isinstance(row, dict) or row.get("owner") is not True or row.get("onUi") is not True for row in callbacks):
        errors.append("invalid callback identity/thread")
    else:
        for route, case in pairs:
            tail = f"/header-redirect-study?token={token}&case={case}&route={route}&hop=final"
            target = f"http://{'localhost' if route == 'cross' else '127.0.0.1'}:{port}{tail}"
            if not any(row.get("phase") == route + ":" + case and row.get("kind") == "pageFinished" and row.get("url") == target for row in callbacks):
                errors.append(f"missing final page callback: {route}/{case}")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial")
    parser.add_argument("--apk", type=pathlib.Path, default=trial.ROOT / "framework-host/build/outputs/apk/debug/framework-host-debug.apk")
    parser.add_argument("--output", type=pathlib.Path)
    args = parser.parse_args()
    out = args.output or trial.ROOT / "artifacts" / ("header-redirect-stock-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    out.mkdir(parents=True, exist_ok=False)
    device = trial.Device(args.serial)
    report = {"status": "failed", "studyVersion": 4, "scope": "Stock observation only; no candidate or general redirect compatibility claim"}
    try:
        report["identity"] = device.identity()
        report["backup"] = trial.verify_backup(trial.DEFAULT_BACKUP_DIR / "manifest.json", trial.DEFAULT_BACKUP_DIR / "waydroid.tar.zst")
        before = device.provider()
        if not trial.provider_settled(before, "com.google.android.webview"):
            raise RuntimeError("Restore settled Google WebView before recording its contract")
        report["providerBefore"] = before
        report["apkSha256"] = hashlib.sha256(args.apk.read_bytes()).hexdigest()
        report["install"] = device.install(args.apk, out, "framework")
        with waydroid.fixtures(device) as (base, server):
            result = device.run_instrumentation(trial.FRAMEWORK_PACKAGE,
                trial.FRAMEWORK_PACKAGE + "/.ProviderHeaderRedirectInstrumentation",
                {"expectedProvider": before["package"], "baseUrl": base}, out, "header-redirect", 125)
            with server.header_redirect_study_lock:
                fixture = list(server.header_redirect_study_requests.get(result.get("token"), []))
        report["observations"] = result
        report["fixtureEvents"] = fixture
        errors = validate_observation(result, base, fixture)
        report["collectionErrors"] = errors
        report["selectedHeaders"] = [{"route": row.get("route"), "case": row.get("case"), "hop": row.get("hop"),
            "headers": {name: [value for key, value in row.get("headers", []) if key.lower() == name] for name in SELECTED}}
            for row in fixture]
        if not result.get("passed") or errors:
            raise RuntimeError("Header redirect observation was incomplete")
        report["status"] = "recorded"
    except Exception:
        report["error"] = traceback.format_exc()
    finally:
        try:
            device.force_stop(trial.FRAMEWORK_PACKAGE)
            report["providerAfter"] = device.provider()
            if "providerBefore" in report and report["providerAfter"] != report["providerBefore"]:
                raise RuntimeError("System provider state changed during baseline collection")
        except Exception:
            report["status"] = "failed"
            report["providerError"] = traceback.format_exc()
        (out / "baseline-result.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"{report['status']}: {out}")
    return 0 if report["status"] == "recorded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
