#!/usr/bin/env python3
"""Run isolated Gecko diagnostics without changing the system WebView provider."""
from engine_settings_images_contract import validate_settings_images
import argparse
import datetime
import json
import pathlib
import traceback
import uuid

import provider_trial as trial
import waydroid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial")
    parser.add_argument("--probe", choices=("java-bridge", "bridge-actor", "routing", "interception", "cookie", "cookie-durability", "cookie-flush-fault", "settings-images", "image-lifecycle", "gc", "both", "all"), default="both")
    parser.add_argument("--apk", type=pathlib.Path, default=trial.ROOT / "engine-probe/build/outputs/apk/debug/engine-probe-debug.apk")
    parser.add_argument("--output", type=pathlib.Path)
    parser.add_argument("--require-native-flush", action="store_true")
    parser.add_argument("--require-native-set-result", action="store_true")
    args = parser.parse_args()
    out = args.output or trial.ROOT / "artifacts" / ("engine-proofs-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    out.mkdir(parents=True, exist_ok=False)
    package = "dev.geckowebview.engineprobe"
    device = trial.Device(args.serial)
    report = {"status": "failed", "probe": args.probe}
    try:
        report["identity"] = device.identity()
        report["backup"] = trial.verify_backup(trial.DEFAULT_BACKUP_DIR / "manifest.json", trial.DEFAULT_BACKUP_DIR / "waydroid.tar.zst")
        before = device.provider()
        if not trial.provider_settled(before, "com.google.android.webview"):
            raise RuntimeError("Restore the settled original Google WebView before standalone diagnostics")
        report["providerBefore"] = before
        report["install"] = device.install(args.apk, out, "engine-probe")
        passed = True
        if args.probe in ("cookie-flush-fault", "settings-images"):
            component = "CookieFlushFaultInstrumentation" if args.probe == "cookie-flush-fault" else "SettingsImagesProbeInstrumentation"
            with waydroid.fixtures(device) as (base, server):
                result = device.run_instrumentation(package, package + "/." + component, {"baseUrl": base}, out, args.probe, 90)
                if args.probe == "settings-images":
                    with server.settings_probe_lock:
                        report["settingsImageRequests"] = list(server.settings_probe_requests.get(result.get("token"), []))
            report["diagnostic"] = result
            if args.probe == "settings-images":
                execution_ok = result.get("status") == "recorded" and result.get("instrumentationCodePassed") is True and not result.get("timedOut")
                report["diagnosticExecutionPassed"] = execution_ok
                report["settingsImageContractErrors"] = validate_settings_images(result, report["settingsImageRequests"])
                report["settingsImageBlockChecksPassed"] = not report["settingsImageContractErrors"]
                report["settingsImageTimingLimit"] = "Probe event order proves the disabled sample preceded reenable; fixture and Android clocks are not correlated, so network timing relative to that sample is not established."
                passed = execution_ok and report["settingsImageBlockChecksPassed"]
            else:
                passed = result.get("passed") is True
        if args.probe == "image-lifecycle":
            with waydroid.fixtures(device) as (base, server):
                result = device.run_instrumentation(package, package + "/.ImageLifecycleProbeInstrumentation",
                                                    {"baseUrl": base}, out, "image-lifecycle", 85)
                with server.image_lifecycle_lock:
                    report["imageLifecycleRequests"] = list(server.image_lifecycle_events.get(result.get("token"), []))
            report["diagnostic"] = result
            passed = result.get("status") == "recorded" and result.get("instrumentationCodePassed") is True and not result.get("timedOut")
            report["diagnosticExecutionPassed"] = passed
            report["limitations"] = "Raw diagnostic; request and phase evidence is not a full lifecycle or CSS parity verdict."
        if args.probe == "gc":
            result = device.run_instrumentation(package, package + "/.JavaBridgeGcProbeInstrumentation", {}, out, "gc", 80)
            report["gc"] = result
            passed = bool(result.get("passed"))
        if args.probe in ("cookie", "cookie-durability"):
            with waydroid.fixtures(device) as (base, server):
                token = uuid.uuid4().hex
                result = device.run_instrumentation(package, package + "/.CookieProbeInstrumentation",
                    {"baseUrl": base, "token": token, "phase": "seed"}, out, "cookie", 80)
                report["cookie"] = result
                if args.probe == "cookie-durability":
                    if not result.get("passed") or result.get("synthetic", {}).get("flushCompleted") is not True:
                        raise RuntimeError("Durability seed did not complete a native persistence barrier")
                    # run_instrumentation force-stops the package before every launch.
                    # The verifier reopens this profile and performs no cookie writes.
                    verify = device.run_instrumentation(package, package + "/.CookieProbeInstrumentation",
                        {"baseUrl": base, "token": token, "phase": "verify"}, out, "cookie-restart", 80)
                    report["cookieRestart"] = verify
                    report["cookieRestartChecksPassed"] = cookie_restart_contract(result, verify)
                with server.cookie_probe_lock:
                    requests = {key: list(value) for key, value in server.cookie_probe_requests.items()}
            paths = [entry["path"] for entry in requests.get(result.get("token"), [])]
            visits = 2 if args.probe == "cookie-durability" else 1
            network_ok = paths.count("/cookie-probe") == visits and paths.count("/cookie-echo") == visits and "/cookie-synthetic" not in paths
            report["cookie"] = result
            report["cookieNetworkRequests"] = requests
            report["cookieNetworkChecksPassed"] = network_ok
            native = result.get("synthetic", {})
            flush_ok = not args.require_native_flush or (native.get("flushSupported") is True and native.get("flushCompleted") is True)
            report["nativeFlushChecksPassed"] = flush_ok
            set_ok = not args.require_native_set_result or (native.get("setResultSupported") is True
                and native.get("setResults") == {"valid": True, "idempotent": True, "invalidDomain": False,
                                                 "deleteMissing": True, "deleteExisting": True})
            report["nativeSetResultChecksPassed"] = set_ok
            passed = bool(result.get("passed")) and network_ok and flush_ok and set_ok
            if args.probe == "cookie-durability":
                passed = passed and report["cookieRestartChecksPassed"]
        if args.probe in ("java-bridge", "both", "all"):
            result = device.run_instrumentation(package, package + "/.JavaBridgeFeasibilityInstrumentation", {}, out, "java-bridge", 80)
            report["javaBridge"] = result
            passed = passed and bool(result.get("passed"))
        for key, component in (("bridgeActor", "JavaBridgeActorProbeInstrumentation"), ("routing", "InterceptionRoutingInstrumentation")):
            if args.probe not in (("bridge-actor" if key == "bridgeActor" else "routing"), "all"):
                continue
            with waydroid.fixtures(device) as (base, server):
                result = device.run_instrumentation(package, package + "/." + component, {"baseUrl": base}, out,
                                                    "bridge-actor" if key == "bridgeActor" else "routing", 85)
            report[key] = result
            passed = passed and bool(result.get("passed"))
        if args.probe in ("interception", "both", "all"):
            with waydroid.fixtures(device) as (base, server):
                result = device.run_instrumentation(package, package + "/.InterceptionFeasibilityInstrumentation", {"baseUrl": base}, out, "interception", 80)
                with server.interception_probe_lock:
                    requests = {key: list(value) for key, value in server.interception_probe_requests.items()}
            token_requests = requests.get(result.get("token"), [])
            paths = [request["path"] for request in token_requests]
            main_paths = [request["path"] for request in requests.get(str(result.get("token")) + "-main", [])]
            # Neither synthesized resource is available at the HTTP fixture.
            network_ok = (paths == ["/interception-probe", "/probe-fallthrough.js"]
                          and main_paths == ["/probe-fallthrough.js"]
                          and result.get("phase") == "binaryStreaming")
            binary = result.get("binary", {})
            canceled = result.get("cancel", {})
            streams = result.get("engine", {}).get("streams", {})
            complete_stream, canceled_stream = streams.get("1", {}), streams.get("2", {})
            pressure = result.get("engine", {}).get("pipePressure", {})
            stream_ok = (binary.get("received") == 262144 and binary.get("bad") == 0 and binary.get("done") is True
                         and canceled.get("received", 0) > 0 and canceled.get("done") is True
                         and result.get("incrementalBeforeEof") is True and result.get("streamCloseCalls") == 2
                         and result.get("streamCancelCloseCalls", 0) >= 1
                         and complete_stream.get("bytes") == 262144 and complete_stream.get("eof") is True
                         and complete_stream.get("bodySucceeded") is True
                         and 0 < canceled_stream.get("bytes", 0) < 262144 and canceled_stream.get("eof") is False
                         and canceled_stream.get("bodySucceeded") is False and canceled_stream.get("closeReason") == "body-complete"
                         and pressure.get("capacity") == 8192 and pressure.get("filled") == 8192
                         and pressure.get("wouldBlock") is True and pressure.get("released") == 4096
                         and pressure.get("resumed") is True and pressure.get("rewritten", 0) > 0)
            report["interception"] = result
            report["networkRequests"] = requests
            report["networkChecksPassed"] = network_ok
            report["streamChecksPassed"] = stream_ok
            passed = passed and bool(result.get("passed")) and network_ok and stream_ok
        report["status"] = "passed" if passed else "failed"
    except Exception:
        report["error"] = traceback.format_exc()
    finally:
        device.force_stop(package)
        try:
            report["providerAfter"] = device.provider()
            if "providerBefore" in report and report["providerAfter"] != report["providerBefore"]:
                raise RuntimeError("System WebView state changed during standalone diagnostics")
        except Exception:
            report["status"] = "failed"
            report["providerError"] = traceback.format_exc()
        (out / "proof-results.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"{report['status']}: {out}")
    return 0 if report["status"] == "passed" else 1


def cookie_restart_contract(seed, verify):
    """Require actual persisted HttpOnly state; session cookie survival is optional."""
    token = seed.get("token")
    if not isinstance(token, str) or not token or not seed.get("profile"):
        return False
    native = verify.get("synthetic", {})
    page = verify.get("page", {})
    def contains(header, name):
        return name + "=" + token in [part.strip() for part in header.split(";")]
    return (seed.get("passed") is True and seed.get("synthetic", {}).get("flushCompleted") is True
            and verify.get("passed") is True and verify.get("phase") == "verify"
            and verify.get("token") == token and verify.get("profile") == seed["profile"]
            and native.get("readOnly") is True and native.get("channelOpened") is False
            and native.get("phase") == "verify" and native.get("before") == native.get("after")
            and contains(native.get("before", ""), "gvHttpOnly")
            and contains(page.get("echo", {}).get("cookie", ""), "gvHttpOnly")
            and not contains(page.get("documentCookie", ""), "gvHttpOnly"))


if __name__ == "__main__":
    raise SystemExit(main())
