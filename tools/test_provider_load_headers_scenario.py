import copy
import http.server
import json
import pathlib
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from types import SimpleNamespace
from unittest import mock
import provider_load_headers_scenario as scenario
import waydroid


class LoadHeadersTests(unittest.TestCase):
    base = "http://127.0.0.1:1234"
    token = "probe"
    def row(self, case, value=None):
        headers = [["Host", "127.0.0.1:1234"]]
        if value is not None: headers.append(["X-Probe-Header", value])
        return {"path": "/load-headers", "case": case, "method": "GET", "headers": headers}
    def sample(self):
        entries = [self.row("custom", "original"), self.row("sibling"), self.row("next"),
                   self.row("redirect", "redirect-value"), self.row("redirect-final", "redirect-value"), self.row("redirect-final")]
        phases = {"custom": 0, "sibling": 1, "next": 2, "redirect": 4, "reload": 5}
        observations = {phase: {"url": f"{self.base}/load-headers?token={self.token}&case={entries[i]['case']}",
                                "echo": {"method": "GET", "headers": entries[i]["headers"]}} for phase, i in phases.items()}
        result = {"status": "passed", "passed": True, "token": self.token, "observations": observations,
                  "events": [{"phase": phase, "owner": True, "onUi": True} for phase in phases]}
        return result, entries
    def test_baseline_and_redirect_difference(self):
        stock, entries = self.sample(); stock["fixtureEvents"] = copy.deepcopy(entries)
        self.assertEqual(scenario.validate_load_headers(stock, self.base, entries, stock), ([], []))
        candidate = copy.deepcopy(entries); candidate[4]["headers"] = candidate[4]["headers"][:1]
        errors, differences = scenario.validate_load_headers(stock, self.base, candidate, stock)
        self.assertTrue(errors or differences)
        self.assertTrue(any(item["field"] == "requestTrace" for item in differences))
    def test_bad_map_snapshot_or_view_isolation_fail(self):
        for kind in ("mutated", "leak", "missing", "thread"):
            with self.subTest(kind=kind):
                result, entries = self.sample()
                if kind == "mutated": entries[0]["headers"][1][1] = "mutated"
                if kind == "leak": entries[1]["headers"].append(["X-Probe-Header", "original"])
                if kind == "missing": entries.pop(2)
                if kind == "thread": result["events"][0]["onUi"] = False
                self.assertTrue(scenario.validate_load_headers(result, self.base, entries)[0])
    def test_runner_persists_difference(self):
        baseline, entries = self.sample(); baseline["fixtureEvents"] = copy.deepcopy(entries)
        candidate, current = self.sample(); current[4]["headers"] = current[4]["headers"][:1]
        device = mock.Mock(); device.run_instrumentation.return_value = candidate
        fixture = SimpleNamespace(load_headers_lock=threading.Lock(), load_headers_requests={self.token: current})
        with tempfile.TemporaryDirectory() as temp:
            output = scenario.run_load_headers_scenario(device, {"baseUrl": self.base}, pathlib.Path(temp), "candidate", fixture, baseline)
            self.assertFalse(output["passed"])
            self.assertEqual(json.loads(pathlib.Path(temp, "candidate-result.json").read_text())["status"], "failed")
    def test_fixture_records_real_headers_and_redirect(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), waydroid.Fixtures)
        waydroid.Fixtures.initialize_state(server)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            request = urllib.request.Request(base + "/load-headers?token=abc&case=redirect", headers={"X-Probe-Header": "original"})
            with urllib.request.urlopen(request) as response:
                self.assertEqual(response.status, 200)
                self.assertIn(b"X-Probe-Header", response.read())
            with server.load_headers_lock:
                rows = list(server.load_headers_requests["abc"])
            self.assertEqual([row["case"] for row in rows], ["redirect", "redirect-final"])
            self.assertEqual(scenario.selected(rows[0]["headers"])["x-probe-header"], ["original"])
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)


if __name__ == "__main__": unittest.main()
