#!/usr/bin/env python3
"""Record stock WebView cookie behavior; never change provider selection."""
import argparse
import datetime
import json
import pathlib
import re
import traceback

import cookie_policy_tls_fixture
import waydroid

PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = PACKAGE + "/dev.geckowebview.frameworkhost.ProviderCookiePolicyInstrumentation"
CALLBACKS = {"valid", "idempotent", "invalidDomain", "deleteMissing", "deleteExisting", "httpOnlySet", "thirdPartySeed", "disabledManagerSet"}


def validate(result, events, policy_events=None):
    errors = []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing token")
    checks = result.get("checks")
    if checks != {"setCallbacksRecorded": "passed", "livePolicyRecorded": "passed", "thirdPartyPolicyRecorded": "passed"}:
        errors.append("incomplete policy phases")
    observations = result.get("observations")
    if not isinstance(observations, dict):
        errors.append("missing observations"); observations = {}
    if observations.get("managerBeforeView") is not True or type(observations.get("originalAccept")) is not bool:
        errors.append("manager-before-view evidence missing")
    for phase in ("enabled", "disabled", "disabledNewDocument", "reenabled"):
        value = observations.get(phase)
        if not isinstance(value, dict) or value.get("done") is not True or any(not isinstance(value.get(k), str) for k in ("before", "after", "network")) or "nativeGet" not in value or value.get("error"):
            errors.append(f"missing live policy observation: {phase}")
    if "disabledManagerNative" not in observations or (observations.get("disabledManagerNative") is not None and not isinstance(observations.get("disabledManagerNative"), str)):
        errors.append("disabled direct manager read missing")
    name = result.get("cookieName")
    seed = observations.get("thirdPartySeedNative")
    if not isinstance(name, str) or not isinstance(seed, str) or f"{name}_third_seed=seed" not in seed:
        errors.append("secure third-party seed positive control missing")
    for key, label in (("thirdPartyAllowed", "allow"), ("thirdPartyBlocked", "block")):
        value = observations.get(key)
        if not isinstance(value, dict) or value.get("done") is not True or value.get("view") != label or value.get("token") != token or not isinstance(value.get("origin"), str) or not value["origin"].startswith("https://localhost:") or value.get("error") is not None or any(not isinstance(value.get(field), str) for field in ("before", "after", "network")):
            errors.append(f"third-party frame observation missing: {key}")
    for key, step in (("thirdPartyBlockedLive", "blockedLive"), ("thirdPartyReenabledLive", "reenabledLive")):
        value = observations.get(key)
        if (not isinstance(value, dict) or value.get("done") is not True or value.get("view") != "allow"
                or value.get("token") != token or value.get("step") != step or value.get("error") is not None
                or not isinstance(value.get("origin"), str) or not value["origin"].startswith("https://localhost:")
                or any(not isinstance(value.get(field), str) for field in ("before", "after", "network"))):
            errors.append(f"live third-party observation missing: {key}")
    allowed = observations.get("thirdPartyAllowed")
    if isinstance(allowed, dict) and isinstance(name, str):
        expected_seed = f"{name}_third_seed=seed"
        before, network = allowed.get("before"), allowed.get("network")
        if not isinstance(before, str) or not isinstance(network, str) or expected_seed not in before or expected_seed not in network:
            errors.append("allowed third-party positive control missing")
    for key in ("thirdPartyAllowSetting", "thirdPartyBlockSetting"):
        if type(observations.get(key)) is not bool:
            errors.append(f"third-party setting observation missing: {key}")
    if not isinstance(policy_events, list):
        errors.append("third-party fixture evidence missing")
    else:
        for label in ("allow", "block"):
            for path in ("/cookie-policy-top", "/cookie-policy-frame", "/cookie-policy-echo"):
                matches = [e for e in policy_events if isinstance(e, dict) and e.get("view") == label and e.get("path") == path]
                prefix = "127.0.0.1:" if path.endswith("-top") else "localhost:"
                expected_count = 3 if label == "allow" and path == "/cookie-policy-echo" else 1
                if len(matches) != expected_count or any(not match.get("host", "").startswith(prefix) for match in matches):
                    errors.append(f"third-party fixture evidence mismatch: {label} {path}")
    callbacks = result.get("callbacks")
    if not isinstance(callbacks, list) or len(callbacks) != len(CALLBACKS) or {c.get("name") for c in callbacks if isinstance(c, dict)} != CALLBACKS:
        errors.append("incomplete set-cookie callback observations")
    else:
        for item in callbacks:
            if not isinstance(item, dict) or type(item.get("result")) is not bool or item.get("callbackCount") != 1 or type(item.get("creatorLooper")) is not bool or not isinstance(item.get("thread"), str):
                errors.append("invalid callback observation")
                break
    if not isinstance(events, list) or sum(1 for e in events if isinstance(e, dict) and e.get("path") == "/cookie-probe") != 2 or sum(1 for e in events if isinstance(e, dict) and e.get("path") == "/cookie-echo") < 5:
        errors.append("fixture network observations incomplete")
    if result.get("cleanupError"):
        errors.append("cookie cleanup failed")
    return errors


def main():
    import provider_trial as trial
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial")
    parser.add_argument("--framework-apk", required=True, type=pathlib.Path)
    parser.add_argument("--output", type=pathlib.Path)
    args = parser.parse_args()
    out = args.output or trial.ROOT / "artifacts" / ("cookie-policy-stock-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    out.mkdir(parents=True, exist_ok=False)
    device = trial.Device(args.serial)
    report = {"status": "failed", "providerSelectionAttempted": False}
    before = None
    try:
        report["identity"] = device.identity()
        report["backup"] = trial.verify_backup(trial.DEFAULT_BACKUP_DIR / "manifest.json", trial.DEFAULT_BACKUP_DIR / "waydroid.tar.zst")
        before = device.provider()
        if not trial.provider_settled(before, "com.google.android.webview"):
            raise RuntimeError("A settled original Google WebView is required for stock baseline")
        report["providerBefore"] = before
        report["install"] = device.install(args.framework_apk, out, "framework-host")
        if not trial.provider_settled(device.provider(), before["package"]):
            raise RuntimeError("Provider changed during framework-host install")
        with waydroid.fixtures(device) as (base, server), cookie_policy_tls_fixture.fixtures(device) as (https_base, https_server):
            server.cookie_policy_https_port = https_server.server_port
            result = device.run_instrumentation(PACKAGE, COMPONENT,
                {"expectedProvider": before["package"], "baseUrl": base, "httpsBaseUrl": https_base}, out, "stock", 90)
            with server.cookie_probe_lock:
                events = list(server.cookie_probe_requests.get(result.get("token"), []))
            with server.cookie_policy_lock:
                policy_events = list(server.cookie_policy_events.get(result.get("token"), []))
            with https_server.cookie_policy_lock:
                policy_events.extend(https_server.cookie_policy_events.get(result.get("token"), []))
        errors = validate(result, events, policy_events)
        report.update(result=result, fixtureEvents=events, thirdPartyFixtureEvents=policy_events, validationErrors=errors)
        if not result.get("passed") or errors:
            raise RuntimeError("Cookie policy baseline observations incomplete")
        report["status"] = "passed"
    except BaseException as error:
        report["error"] = str(error) or error.__class__.__name__
        report["traceback"] = traceback.format_exc()
    finally:
        if before is not None:
            try:
                after = device.provider()
                report["providerAfter"] = after
                if not trial.provider_settled(after, before["package"]) or after.get("version") != before.get("version"):
                    report["status"] = "failed"
                    report["providerChanged"] = True
            except Exception as error:
                report["status"] = "failed"; report["providerAfterError"] = str(error)
        trial.write_report(out / "cookie-policy-result.json", report)
    print("Artifacts:", out)
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
