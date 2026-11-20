#!/usr/bin/env python3
"""Record stock DOM storage behavior without selecting or installing a provider."""
import argparse
import datetime
import hashlib
import json
import pathlib
import traceback

import provider_trial as trial
import waydroid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial")
    parser.add_argument("--apk", type=pathlib.Path, default=trial.ROOT / "framework-host/build/outputs/apk/debug/framework-host-debug.apk")
    parser.add_argument("--output", type=pathlib.Path)
    args = parser.parse_args()
    out = args.output or trial.ROOT / "artifacts" / ("dom-storage-stock-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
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
        with waydroid.fixtures(device) as (base, _):
            result = device.run_instrumentation(trial.FRAMEWORK_PACKAGE,
                trial.FRAMEWORK_PACKAGE + "/.ProviderDomStorageInstrumentation",
                {"expectedProvider": before["package"], "baseUrl": base}, out, "dom-storage", 90)
        report["observations"] = result
        report["status"] = "recorded" if result.get("passed") else "failed"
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
