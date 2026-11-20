"""Read-only process observations during a gated navigation and after host stop."""
from __future__ import annotations

import json
from pathlib import Path
import re
import threading
import time

import inspect_probe_processes as inspector


class ProcessLifecycleObserver:
    def __init__(self, device, fixture_server, out, label,
                 package="dev.geckowebview.frameworkhost"):
        self.device, self.server = device, fixture_server
        self.out, self.label, self.package = Path(out), label, package
        self.stop_event = threading.Event()
        self.thread = None
        self.report = {"package": package, "status": "unassessed", "observedProcesses": [],
                       "residualProcesses": [], "errors": [],
                       "identityLimitation": "Identity is PID, UID and name; reuse of all three cannot be distinguished without process start time.",
                       "scope": "Observed process cleanup after host force-stop; not per-view cleanup or an RSS leak assessment."}

    def _adb(self, *args):
        return self.device.adb(*args, timeout=2).stdout

    def _write(self, suffix, content):
        (self.out / f"{self.label}-{suffix}").write_text(content)

    def __enter__(self):
        self.out.mkdir(parents=True, exist_ok=True)
        with self.server.navigation_gate_lock:
            self.baseline = set(self.server.navigation_gates)
        self.thread = threading.Thread(target=self._observe, daemon=True)
        self.thread.start()
        return self

    def _observe(self):
        while not self.stop_event.is_set():
            with self.server.navigation_gate_lock:
                arrivals = [token for token, gate in self.server.navigation_gates.items()
                            if token not in self.baseline and gate["state"].get("arrived")]
            if arrivals:
                self.report["gateToken"] = arrivals[0]
                try:
                    listing = self._adb("shell", "pm", "list", "packages", "-U", self.package)
                    match = re.search(rf"(?m)^package:{re.escape(self.package)}\s+.*?\buid:(\d+)\b", listing)
                    if not match:
                        raise RuntimeError("Could not resolve host UID")
                    uid = int(match.group(1))
                    ps = self._adb("shell", "ps", "-A", "-o", "USER,UID,PID,PPID,NAME")
                    self._write("during-ps.txt", ps)
                    services = self._adb("shell", "dumpsys", "activity", "services", self.package)
                    self._write("during-services.txt", services)
                    related, children = inspector.classify_processes(
                        self.package, uid, inspector.parse_processes(ps), services)
                    host = [p for p in related if int(p["uid"]) == uid and
                            (p["name"] == self.package or str(p["name"]).startswith(self.package + ":"))]
                    by_identity = {(p["pid"], p["uid"], p["name"]): p for p in host + children}
                    self.report.update(hostUid=uid, observedProcesses=list(by_identity.values()))
                except Exception as exc:
                    self.report["errors"].append(f"observation: {exc}")
                return
            self.stop_event.wait(0.05)

    def __exit__(self, exc_type, exc, traceback):
        self.stop_event.set()
        self.thread.join(timeout=7)
        if self.thread.is_alive():
            self.report["errors"].append("observation thread did not stop within deadline")
        else:
            observed = self.report["observedProcesses"]
            identities = {(p["pid"], p["uid"], p["name"]) for p in observed}
            deadline = time.monotonic() + 3
            try:
                while True:
                    ps = self._adb("shell", "ps", "-A", "-o", "USER,UID,PID,PPID,NAME")
                    self._write("after-stop-ps.txt", ps)
                    processes = inspector.parse_processes(ps)
                    residual = [p for p in processes if (p["pid"], p["uid"], p["name"]) in identities]
                    self.report["residualProcesses"] = residual
                    if not residual or time.monotonic() >= deadline:
                        break
                    time.sleep(min(0.1, max(0, deadline - time.monotonic())))
                if identities and not self.report["errors"]:
                    self.report["status"] = "residual" if residual else "cleaned_up"
            except Exception as error:
                self.report["errors"].append(f"after-stop: {error}")
        self._write("process-lifecycle.json", json.dumps(self.report, indent=2) + "\n")
        return False
