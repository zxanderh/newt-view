#!/usr/bin/env python3
"""Record stock WebView cookie behavior; never change provider selection."""
import argparse
import contextlib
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


def validate(result, events, policy_events=None, *, global_only=False, top_host="127.0.0.1:", same_site=False):
    errors = []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token):
        errors.append("missing token")
    checks = result.get("checks")
    expected_checks = {"setCallbacksRecorded": "passed", "livePolicyRecorded": "passed"}
    if not global_only:
        expected_checks["thirdPartyPolicyRecorded"] = "passed"
        expected_checks["chipsPolicyRecorded"] = "passed"
    if checks != expected_checks:
        errors.append("incomplete policy phases")
    observations = result.get("observations")
    if not isinstance(observations, dict):
        errors.append("missing observations"); observations = {}
    if observations.get("managerBeforeView") is not True or type(observations.get("originalAccept")) is not bool:
        errors.append("manager-before-view evidence missing")
    for key, accepted in (("acceptEnabled", True), ("acceptDisabled", False), ("acceptReenabled", True)):
        if observations.get(key) is not accepted:
            errors.append(f"global acceptance readback mismatch: {key}")
    for phase in ("enabled", "disabled", "disabledNewDocument", "reenabled"):
        value = observations.get(phase)
        if not isinstance(value, dict) or value.get("done") is not True or any(not isinstance(value.get(k), str) for k in ("before", "after", "network")) or "nativeGet" not in value or value.get("error"):
            errors.append(f"missing live policy observation: {phase}")
    if "disabledManagerNative" not in observations or (observations.get("disabledManagerNative") is not None and not isinstance(observations.get("disabledManagerNative"), str)):
        errors.append("disabled direct manager read missing")
    name = result.get("cookieName")
    for key in ("responseEnabled", "responseDisabled", "responseReenabled"):
        value = observations.get(key)
        if (not isinstance(value, dict) or value.get("done") is not True or value.get("status") != 200
                or value.get("error") or any(not isinstance(value.get(field), str) for field in ("before", "after", "network"))
                or "nativeGet" not in value or (value.get("nativeGet") is not None and not isinstance(value.get("nativeGet"), str))):
            errors.append(f"missing response cookie observation: {key}")
    enabled = observations.get("responseEnabled")
    if isinstance(enabled, dict) and isinstance(name, str):
        cookie = name + "_response_enabled=written"
        if any(cookie not in (enabled.get(field) or "") for field in ("after", "network", "nativeGet")):
            errors.append("enabled response cookie positive control missing")
    if not global_only:
        seed = observations.get("thirdPartySeedNative")
        if not isinstance(name, str) or not isinstance(seed, str) or f"{name}_third_seed=seed" not in seed:
            errors.append("secure third-party seed positive control missing")
        for key, label in (("thirdPartyAllowed", "allow"), ("thirdPartyBlocked", "block")):
            value = observations.get(key)
            if not isinstance(value, dict) or value.get("done") is not True or value.get("view") != label or value.get("token") != token or not isinstance(value.get("origin"), str) or not value["origin"].startswith("https://localhost:") or value.get("error") is not None or any(not isinstance(value.get(field), str) for field in ("before", "after", "network")):
                errors.append(f"third-party frame observation missing: {key}")
        for key, step, label in (("thirdPartyBlockedLive", "blockedLive", "allow"),
                                 ("thirdPartyReenabledLive", "reenabledLive", "allow"),
                                 ("thirdPartyConcurrentAllowed", "reenabledLive", "allow"),
                                 ("thirdPartyBlockedToAllowed", "reenabledLive", "block"),
                                 ("thirdPartySecondReblocked", "blockedLive", "block")):
            value = observations.get(key)
            if (not isinstance(value, dict) or value.get("done") is not True or value.get("view") != label
                    or value.get("token") != token or value.get("step") != step or value.get("error") is not None
                    or not isinstance(value.get("origin"), str) or not value["origin"].startswith("https://localhost:")
                    or any(not isinstance(value.get(field), str) for field in ("before", "after", "network"))):
                errors.append(f"live third-party observation missing: {key}")
        for key in ("thirdPartyTransitionFirstSetting", "thirdPartyTransitionSecondSetting"):
            if observations.get(key) is not True:
                errors.append(f"third-party transition setting mismatch: {key}")
        transitioned = observations.get("thirdPartyBlockedToAllowed")
        if isinstance(transitioned, dict) and isinstance(name, str):
            seed = name + "_third_seed=seed"
            if seed not in str(transitioned.get("network", "")):
                errors.append("second-view live allow shared-jar positive control missing")
        def cookie_has(key, field, marker):
            row = observations.get(key)
            return isinstance(row, dict) and marker in str(row.get(field, ""))
        if isinstance(name, str):
            seed = name + "_third_seed=seed"
            allow_set = name + "_set_allow=written"
            allow_blocked = name + "_js_allow_blockedLive=written"
            if (not cookie_has("thirdPartyAllowed", "before", allow_set)
                    or not cookie_has("thirdPartyBlockedLive", "before", seed)
                    or not cookie_has("thirdPartyBlockedLive", "after", allow_blocked)
                    or not cookie_has("thirdPartyReenabledLive", "network", allow_blocked)
                    or not cookie_has("thirdPartyConcurrentAllowed", "network", seed)):
                errors.append("initially allowed document cookie continuity mismatch")
            for key in ("thirdPartyBlocked", "thirdPartyBlockedToAllowed", "thirdPartySecondReblocked"):
                row = observations.get(key)
                if not isinstance(row, dict):
                    continue
                if same_site:
                    if seed not in row.get("before", "") or seed not in row.get("network", ""):
                        errors.append(f"same-site second view cookie missing: {key}")
                elif row.get("before") != "" or row.get("after") != "":
                    errors.append(f"initially blocked document cookie visibility mismatch: {key}")
            if not same_site:
                for key in ("thirdPartyBlockedLive", "thirdPartyBlocked", "thirdPartySecondReblocked"):
                    row = observations.get(key)
                    if isinstance(row, dict) and row.get("network") != "":
                        errors.append(f"blocked third-party network cookie present: {key}")
                if cookie_has("thirdPartyBlocked", "before", name + "_set_block=written"):
                    errors.append("blocked third-party response cookie accepted")
        allowed = observations.get("thirdPartyAllowed")
        if isinstance(allowed, dict) and isinstance(name, str):
            expected_seed = f"{name}_third_seed=seed"
            before, network = allowed.get("before"), allowed.get("network")
            if not isinstance(before, str) or not isinstance(network, str) or expected_seed not in before or expected_seed not in network:
                errors.append("allowed third-party positive control missing")
        for key in ("thirdPartyAllowSetting", "thirdPartyBlockSetting"):
            if type(observations.get(key)) is not bool:
                errors.append(f"third-party setting observation missing: {key}")
        if (type(observations.get("targetSdk")) is not int or observations["targetSdk"] < 1
                or type(observations.get("thirdPartyDefaultFirst")) is not bool
                or type(observations.get("thirdPartyDefaultSecond")) is not bool):
            errors.append("unmodified per-view third-party defaults missing")
        for key, label in (("chipsAllowed", "allow"), ("chipsBlocked", "block")):
            value = observations.get(key)
            if (not isinstance(value, dict) or value.get("done") is not True or value.get("view") != label
                    or value.get("token") != token or value.get("step") != "initial" or value.get("error") is not None
                    or not isinstance(value.get("origin"), str) or not value["origin"].startswith("https://localhost:")
                    or any(not isinstance(value.get(field), str) for field in ("before", "after", "network"))):
                errors.append(f"CHIPS observation missing: {key}")
        for key, step in (("chipsBlockedToAllowed", "reenabledLive"), ("chipsSecondReblocked", "blockedLive")):
            value = observations.get(key)
            if (not isinstance(value, dict) or value.get("done") is not True or value.get("view") != "block"
                    or value.get("token") != token or value.get("step") != step or value.get("error") is not None
                    or not isinstance(value.get("origin"), str) or not value["origin"].startswith("https://localhost:")
                    or any(not isinstance(value.get(field), str) for field in ("before", "after", "network"))):
                errors.append(f"live CHIPS observation missing: {key}")
        if isinstance(name, str):
            for key, view, step in (("chipsAllowed", "allow", "initial"),
                                    ("chipsBlocked", "block", "initial"),
                                    ("chipsBlockedToAllowed", "block", "reenabledLive"),
                                    ("chipsSecondReblocked", "block", "blockedLive")):
                js = f"{name}_chips_js_{view}_{step}=written"
                if not all(cookie_has(key, field, js) for field in ("after", "network")):
                    errors.append(f"CHIPS script cookie missing: {key}")
                if step == "initial":
                    server_cookie = f"{name}_chips_{view}=server"
                    if not all(cookie_has(key, field, server_cookie) for field in ("before", "after", "network")):
                        errors.append(f"CHIPS response cookie missing: {key}")
        if not isinstance(policy_events, list):
            errors.append("third-party fixture evidence missing")
        else:
            for label in ("allow", "block"):
                for path in ("/cookie-policy-top", "/cookie-policy-frame", "/cookie-policy-echo"):
                    matches = [e for e in policy_events if isinstance(e, dict) and e.get("view") == label and e.get("path") == path]
                    prefix = top_host if path.endswith("-top") else "localhost:"
                    expected_count = (4 if label == "allow" else 3) if path == "/cookie-policy-echo" else 1
                    if len(matches) != expected_count or any(not match.get("host", "").startswith(prefix) for match in matches):
                        errors.append(f"third-party fixture evidence mismatch: {label} {path}")
            for label in ("allow", "block"):
                for path in ("/cookie-chips-top", "/cookie-chips-frame", "/cookie-chips-echo"):
                    matches = [e for e in policy_events if isinstance(e, dict) and e.get("view") == label and e.get("path") == path]
                    prefix = top_host if path.endswith("-top") else "localhost:"
                    expected_count = 3 if label == "block" and path == "/cookie-chips-echo" else 1
                    if len(matches) != expected_count or any(not e.get("host", "").startswith(prefix) for e in matches):
                        errors.append(f"CHIPS fixture evidence mismatch: {label} {path}")
    callbacks = result.get("callbacks")
    expected_callbacks = CALLBACKS - ({"thirdPartySeed"} if global_only else set())
    if not isinstance(callbacks, list) or len(callbacks) != len(expected_callbacks) or {c.get("name") for c in callbacks if isinstance(c, dict)} != expected_callbacks:
        errors.append("incomplete set-cookie callback observations")
    else:
        for item in callbacks:
            if not isinstance(item, dict) or type(item.get("result")) is not bool or item.get("callbackCount") != 1 or type(item.get("creatorLooper")) is not bool or not isinstance(item.get("thread"), str):
                errors.append("invalid callback observation")
                break
    if not isinstance(events, list) or sum(1 for e in events if isinstance(e, dict) and e.get("path") == "/cookie-probe") != 2 or sum(1 for e in events if isinstance(e, dict) and e.get("path") == "/cookie-echo") < 5:
        errors.append("fixture network observations incomplete")
    for phase in ("enabled", "disabled", "reenabled"):
        if not isinstance(events, list) or sum(1 for e in events if isinstance(e, dict)
                and e.get("path") == "/cookie-policy-set-response" and e.get("phase") == phase) != 1:
            errors.append(f"response cookie fixture evidence missing: {phase}")
    if result.get("cleanupError"):
        errors.append("cookie cleanup failed")
    return errors


def main():
    import provider_trial as trial
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial")
    parser.add_argument("--framework-apk", required=True, type=pathlib.Path)
    parser.add_argument("--third-party-topology", choices=cookie_policy_tls_fixture.THIRD_PARTY_TOPOLOGIES, default="cross-site")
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
        with contextlib.ExitStack() as fixtures:
            base, server = fixtures.enter_context(waydroid.fixtures(device))
            https_base, https_server = fixtures.enter_context(cookie_policy_tls_fixture.fixtures(device))
            top_base, top_server = cookie_policy_tls_fixture.configure_topology(
                fixtures, device, base, server, https_server, args.third_party_topology)
            report["thirdPartyTopBase"] = top_base
            result = device.run_instrumentation(PACKAGE, COMPONENT,
                {"expectedProvider": before["package"], "baseUrl": base, "httpsBaseUrl": https_base, "thirdPartyTopBase": top_base}, out, "stock", 90)
            with server.cookie_probe_lock:
                events = list(server.cookie_probe_requests.get(result.get("token"), []))
            policy_events = []
            for fixture in (top_server, https_server):
                with fixture.cookie_policy_lock:
                    policy_events.extend(fixture.cookie_policy_events.get(result.get("token"), []))
        errors = validate(result, events, policy_events, top_host=top_server.cookie_policy_top_host,
                          same_site=args.third_party_topology == "port-change")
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
