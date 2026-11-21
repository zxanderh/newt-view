#!/usr/bin/env python3
"""Collect stock framework image lifecycle observations without selecting a provider."""
import argparse
import datetime
import hashlib
import json
import pathlib
import traceback

import provider_trial as trial
import waydroid


from provider_image_lifecycle_scenario import css_evidence

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial")
    parser.add_argument("--css-probe", action="store_true", help="Also observe initial, dynamic and inserted-frame CSS images")
    parser.add_argument("--apk", type=pathlib.Path, default=trial.ROOT / "framework-host/build/outputs/apk/debug/framework-host-debug.apk")
    parser.add_argument("--output", type=pathlib.Path)
    args = parser.parse_args()
    out = args.output or trial.ROOT / "artifacts" / ("image-lifecycle-stock-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    out.mkdir(parents=True, exist_ok=False)
    device = trial.Device(args.serial)
    report = {"status": "failed", "scope": "Stock observation collection; not a provider conformance result"}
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
                trial.FRAMEWORK_PACKAGE + "/.ProviderImageLifecycleInstrumentation",
                {"expectedProvider": before["package"], "baseUrl": base, "cssProbe": str(args.css_probe).lower()}, out, "image-lifecycle", 90)
            with server.image_lifecycle_lock:
                fixture = list(server.image_lifecycle_events.get(result.get("token"), []))
        report["observations"] = result
        report["fixtureEvents"] = fixture
        markers = [row.get("case") for row in fixture if row.get("path") == "/image-lifecycle-phase"]
        if args.css_probe:
            errors, ordered = css_evidence(result, fixture)
            report["cssOrderedEvents"] = ordered
            report["cssCollectionErrors"] = errors
        else:
            errors = [] if markers == ["disabled-complete", "reenabled"] else ["phase inventory mismatch"]
        if not result.get("passed") or errors:
            raise RuntimeError("Image lifecycle observation or fixture marker evidence incomplete")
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
