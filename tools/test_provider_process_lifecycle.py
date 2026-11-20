import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from provider_process_lifecycle import ProcessLifecycleObserver

PACKAGE = "dev.geckowebview.frameworkhost"
PS = f"USER UID PID PPID NAME\nu0_a1 10001 10 1 {PACKAGE}\nu0_i1 99001 11 1 provider:child\nu0_i2 99002 12 1 provider:foreign\n"
SERVICES = f'''  * ServiceRecord{{123 u0 {PACKAGE}/org.mozilla.gecko.process.GeckoChildProcessServices$isolatedTab0}}
    packageName={PACKAGE}
    recentCallingPackage={PACKAGE}
    recentCallingUid=10001
    app=ProcessRecord{{abc 11:provider:child/u0i1}}
  * ServiceRecord{{456 u0 other/org.mozilla.gecko.process.GeckoChildProcessServices$isolatedTab0}}
    packageName=other
    recentCallingPackage=other
    recentCallingUid=10002
    app=ProcessRecord{{def 12:provider:foreign/u0i2}}
'''


class Device:
    def __init__(self, after):
        self.ps_calls = 0
        self.after = after
    def adb(self, *args, **kwargs):
        assert kwargs["timeout"] == 2
        if "pm" in args:
            output = f"package:{PACKAGE} uid:10001\n"
        elif "dumpsys" in args:
            output = SERVICES
        else:
            self.ps_calls += 1
            output = PS if self.ps_calls == 1 else self.after
        return SimpleNamespace(stdout=output)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.server = SimpleNamespace(navigation_gate_lock=threading.RLock(), navigation_gates={})
    def arrive(self, token):
        with self.server.navigation_gate_lock:
            self.server.navigation_gates[token] = {"state": {"arrived": True}}
    def wait_observed(self, observer):
        deadline = time.monotonic() + 2
        while observer.thread.is_alive() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(observer.thread.is_alive())
    def test_first_new_gate_and_owned_processes_only(self):
        self.arrive("old")
        device = Device("USER UID PID PPID NAME\n")
        with ProcessLifecycleObserver(device, self.server, self.tmp.name, "trial") as observer:
            time.sleep(.1)
            self.assertTrue(observer.thread.is_alive())
            self.arrive("new")
            self.wait_observed(observer)
        self.assertEqual(observer.report["gateToken"], "new")
        self.assertEqual({p["pid"] for p in observer.report["observedProcesses"]}, {10, 11})
        self.assertEqual(observer.report["status"], "cleaned_up")
        self.assertTrue((Path(self.tmp.name) / "trial-during-services.txt").exists())
    def test_residual_and_no_observation(self):
        device = Device(PS)
        with ProcessLifecycleObserver(device, self.server, self.tmp.name, "residual") as observer:
            self.arrive("new")
            self.wait_observed(observer)
        self.assertEqual(observer.report["status"], "residual")
        self.assertEqual({p["pid"] for p in observer.report["residualProcesses"]}, {10, 11})
        with ProcessLifecycleObserver(Device(PS), self.server, self.tmp.name, "none") as none:
            pass
        self.assertEqual(none.report["status"], "unassessed")


if __name__ == "__main__":
    unittest.main()
