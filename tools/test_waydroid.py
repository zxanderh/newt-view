import json
import http.client
import http.server
import pathlib
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from unittest import mock

import waydroid


class CommandResult:
    def __init__(self, stdout="", stderr=""):
        self.stdout = stdout
        self.stderr = stderr


class WaydroidRunnerTests(unittest.TestCase):
    def _fixture_server(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), waydroid.Fixtures)
        waydroid.Fixtures.initialize_state(server)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, thread, f"http://127.0.0.1:{server.server_port}"

    def test_java_interface_fixture_runs_first_probe_before_frames_and_preserves_cross_origin(self):
        server, thread, url = self._fixture_server()
        try:
            with urllib.request.urlopen(url + "/java-interface-main?token=probe&csp=1") as response:
                source = response.read().decode()
                policy = response.headers["Content-Security-Policy"]
            self.assertLess(source.index("window.firstBridge"), source.index("<iframe"))
            self.assertLess(source.index("window.frameResults"), source.index("<iframe"))
            self.assertIn("http://localhost:" + str(server.server_port), source)
            self.assertIn("nativeProbe.add(20,22)", source)
            self.assertIn("'nonce-java-interface-fixture'", policy)
            self.assertNotIn("unsafe-eval", policy)
            self.assertNotIn("unsafe-inline", policy)
            with urllib.request.urlopen(url + "/java-interface-frame?token=probe&label=cross&csp=1") as response:
                frame = response.read().decode()
            self.assertIn("parent.postMessage", frame)
            self.assertIn('"label": "cross"', frame)
            self.assertIn("origin:location.origin", frame)
            for path in ("/java-interface-main?token=%3Cbad%3E", "/java-interface-main?token=x&token=y",
                         "/java-interface-main?token=x&csp=0", "/java-interface-frame?token=x",
                         "/java-interface-frame?token=x&label=unknown"):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(url + path)
                self.assertEqual(error.exception.code, 400)
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)

    def test_routing_fixture_covers_frame_headers_and_redirect_without_mixing_tokens(self):
        server, thread, url = self._fixture_server()
        try:
            with urllib.request.urlopen(url + "/routing-main?token=session-A") as response:
                source = response.read().decode()
            self.assertIn("window.routingDone=true", source)
            self.assertIn("X-Routing-Token", source)
            self.assertIn("/routing-frame?token=session-A", source)
            with urllib.request.urlopen(url + "/routing-redirect?token=session-B") as response:
                payload = json.loads(response.read())
                self.assertTrue(response.url.endswith("/routing-final?token=session-B"))
            self.assertEqual(payload, {"token": "session-B", "path": "/routing-final"})
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(url + "/routing-fetch?token=A&token=B")
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)

    def test_origin_storage_fixture_is_port_scoped_and_rejects_invalid_reports(self):
        server, thread, url = self._fixture_server()
        try:
            for step in ("seedA", "seedB", "verifyA", "verifyB", "rewriteA"):
                query = urllib.parse.urlencode({"runId": "abc-" + step, "step": step, "token": "abc-" + step[-1]})
                with urllib.request.urlopen(url + "/storage-origin?" + query) as response:
                    page = response.read().decode()
                self.assertIn("indexedDB.open", page)
                self.assertIn("tx.oncomplete", page)
                self.assertIn("db.close()", page)
                self.assertIn("response.ok && matches", page)
                self.assertNotIn("localStorage", page)
            for query in ("runId=abc-seedA&step=seedA&token=abc-B",
                          "runId=abc-seedA&step=seedA&step=verifyA&token=abc-A",
                          "runId=bad%3C-seedA&step=seedA&token=bad%3C-A",
                          "runId=abc-verifyA&step=verifyA&token=abc-A&persist=1",
                          "runId=abc-seedA&step=seedA&token=abc-A&persist=0"):
                with self.assertRaises(urllib.error.HTTPError):
                    urllib.request.urlopen(url + "/storage-origin?" + query)
            with urllib.request.urlopen(url + "/storage-origin?runId=abc-seedA&step=seedA&token=abc-A&persist=1") as response:
                self.assertIn('"persist": true', response.read().decode())
            report = {"runId": "abc-seedA", "step": "seedA", "origin": url,
                      "idbBefore": None, "idbAfter": "abc-A", "cookieBefore": None,
                      "cookieAfter": "abc-A", "matches": True}
            def post(value):
                request = urllib.request.Request(url + "/storage-origin/report?runId=abc-seedA",
                    json.dumps(value).encode(), {"Content-Type": "application/json"})
                return urllib.request.urlopen(request)
            for invalid in ({**report, "runId": "other-seedA"}, {**report, "step": "verifyA"},
                            {**report, "idbAfter": "x" * 97}, {**report, "matches": 1},
                            {**report, "cookieBefore": []}):
                with self.assertRaises(urllib.error.HTTPError): post(invalid)
            self.assertIsNone(waydroid.wait_for_origin_storage_report(server, "abc-seedA", timeout=0))
            with post(report) as response: self.assertEqual(response.status, 204)
            self.assertEqual(waydroid.wait_for_origin_storage_report(server, "abc-seedA", timeout=0), report)
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)

    def test_javascript_fixture_enforces_page_csp_with_external_globals_and_frame(self):
        server, thread, url = self._fixture_server()
        try:
            with urllib.request.urlopen(url + "/javascript-page") as response:
                self.assertIsNone(response.headers.get("Content-Security-Policy"))
                self.assertIn(b"/javascript-frame", response.read())
            with urllib.request.urlopen(url + "/javascript-page?csp=1") as response:
                policy = response.headers["Content-Security-Policy"]
                self.assertIn("script-src 'self'", policy)
                self.assertNotIn("unsafe-eval", policy)
                self.assertNotIn("unsafe-inline", policy)
            with urllib.request.urlopen(url + "/javascript-page.js") as response:
                source = response.read()
                self.assertIn(b"let lexicalFixture=19", source)
                self.assertIn(b"window.cspEvalBlocked", source)
                self.assertIn(b"window.eval(", source)
            with urllib.request.urlopen(url + "/javascript-frame.js") as response:
                self.assertIn(b"window.frameGlobal=733", response.read())
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(url + "/javascript-page?csp=0")
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)

    def test_interception_probe_counts_network_fallthrough_and_has_no_synthetic_payload(self):
        server, thread, url = self._fixture_server()
        try:
            with urllib.request.urlopen(url + "/interception-probe?token=probe") as response:
                self.assertIn(b"/probe-intercepted.js?token=probe", response.read())
            with urllib.request.urlopen(url + "/probe-fallthrough.js?token=probe") as response:
                self.assertEqual(response.read(), b"window.fallthrough=91;")
            for path in ("/probe-intercepted.js", "/probe-synthetic-main", "/probe-binary", "/probe-binary-cancel"):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(url + path + "?token=probe")
                self.assertEqual(error.exception.code, 404)
            self.assertEqual([e["path"] for e in server.interception_probe_requests["probe"]],
                             ["/interception-probe", "/probe-fallthrough.js", "/probe-intercepted.js", "/probe-synthetic-main", "/probe-binary", "/probe-binary-cancel"])
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(url + "/interception-probe?token=%3Cbad%3E")
            self.assertEqual(len(server.interception_probe_requests), 1)
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)

    def test_storage_fixture_validates_inputs_and_collects_reports(self):
        server, thread, url = self._fixture_server()
        try:
            with urllib.request.urlopen(url + "/storage?runId=abc-seed&phase=seed&token=abc-storage") as response:
                page = response.read().decode()
            self.assertIn('indexedDB.open', page)
            self.assertIn('tx.oncomplete', page)
            self.assertIn("db.close()", page)
            self.assertIn("response.ok && matches", page)
            self.assertNotIn("localStorage", page)
            self.assertIn("document.cookie", page)
            self.assertIn("Max-Age=86400", page)
            self.assertIn("cookieBefore === expectedCookieBefore", page)
            self.assertIn("cookieAfter === expectedCookieAfter", page)
            self.assertIn("config.phase === 'clear' || config.phase === 'usable'", page)
            self.assertIn("after === config.token", page)
            for query in ("runId=abc-seed&phase=seed&token=wrong",
                          "runId=abc-seed&phase=seed&phase=clear&token=abc-storage",
                          "runId=%3Cscript%3E-seed&phase=seed&token=x"):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(url + "/storage?" + query)
                self.assertEqual(error.exception.code, 400)
            report = {"runId": "abc-seed", "phase": "seed", "origin": url,
                      "idbBefore": None, "idbAfter": "abc-storage",
                      "cookieBefore": None, "cookieAfter": None, "matches": True}
            def post(data):
                request = urllib.request.Request(url + "/storage/report?runId=abc-seed",
                    json.dumps(data).encode(), {"Content-Type": "application/json"})
                return urllib.request.urlopen(request)
            with self.assertRaises(urllib.error.HTTPError):
                post({**report, "runId": "other-seed"})
            for invalid in ({**report, "cookieAfter": "x" * 97},
                            {**report, "cookieBefore": 123},
                            {**report, "errorString": "x" * 513}):
                with self.assertRaises(urllib.error.HTTPError):
                    post(invalid)
            self.assertIsNone(waydroid.wait_for_storage_report(server, "abc-seed", timeout=0))
            with post(report) as response:
                self.assertEqual(response.status, 204)
            self.assertEqual(waydroid.wait_for_storage_report(server, "abc-seed", timeout=0), report)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_refuses_non_waydroid_device(self):
        with mock.patch.object(waydroid, "command", side_effect=[
                CommandResult("pixel\n"),
        ]) as run:
            with self.assertRaisesRegex(RuntimeError, "Refusing non-Waydroid"):
                waydroid.Device("device-serial")
        self.assertEqual(run.call_count, 1)

    def test_adb_shell_joins_and_quotes_remote_arguments(self):
        device = waydroid.Device.__new__(waydroid.Device)
        device.serial = "waydroid-test"
        url = "http://127.0.0.1:1234/isolation?runId=a&host=A&token=a-b"
        with mock.patch.object(waydroid, "command", return_value=CommandResult()) as run:
            device.adb("shell", "am", "instrument", "-e", "probeUrl", url)
        argv = run.call_args.args[0]
        self.assertEqual(argv[:4], ["adb", "-s", "waydroid-test", "shell"])
        self.assertEqual(argv[4], "am instrument -e probeUrl 'http://127.0.0.1:1234/isolation?runId=a&host=A&token=a-b'")

    def test_smoke_refuses_wrong_provider_before_install(self):
        device = mock.Mock()
        device.provider.return_value = {"package": "unexpected.provider", "version": "1"}
        with self.assertRaisesRegex(RuntimeError, "Expected expected.provider"):
            waydroid.smoke(device, pathlib.Path("/unused"), "expected.provider")
        device.install.assert_not_called()

    def test_log_diagnostics_are_specific_and_keep_exact_evidence(self):
        log = """unrelated app: android.permission.ACCESS_NETWORK_STATE
E Gecko: SecurityException: ConnectivityService: Neither user 10234 nor current process has android.permission.ACCESS_NETWORK_STATE
E Gecko: ServiceAllocator$BindException: Cannot connect to process
"""
        found = waydroid.probe_log_diagnostics(log)
        self.assertEqual([item["code"] for item in found], [
            "missing_access_network_state", "gecko_child_service_bind_failed"])
        self.assertIn("ConnectivityService", found[0]["evidence"])
        self.assertIn("ServiceAllocator$BindException", found[1]["evidence"])
        self.assertEqual(waydroid.probe_log_diagnostics("irrelevant crash from another process"), [])

    def test_isolation_plan_checks_empty_then_per_host_persistent_state(self):
        plan = waydroid.isolation_plan("http://127.0.0.1:8989", "nonce")
        self.assertEqual([item["label"] for item in plan], ["A-first", "B", "A-again"])
        self.assertEqual([item["expected"] for item in plan], [None, None, "nonce-A"])
        self.assertTrue(all(urllib.parse.urlsplit(item["url"]).netloc == "127.0.0.1:8989" for item in plan))
        events = []
        for item in plan:
            expected = item["expected"]
            events.append({
                "plan": item,
                "instrumentation": {"status": "passed", "externalHost": True},
                "browser": {"runId": item["run_id"], "host": item["host"], "origin": "http://127.0.0.1:8989",
                            "title": "Gecko provider probe", "expectedLocal": expected,
                            "expectedCookie": expected, "localBefore": expected, "cookieBefore": expected,
                            "writtenToken": item["token"], "cookieAfter": item["token"], "matches": True},
            })
        self.assertTrue(all(check["status"] == "passed" for check in waydroid.validate_isolation_reports(events)))
        events[1]["browser"]["localBefore"] = "nonce-A"
        failed = waydroid.validate_isolation_reports(events)
        self.assertEqual(failed[1]["status"], "failed")
        self.assertIn("localStorage leaked", failed[1]["problems"][0])

    def test_image_lifecycle_fixture_records_token_scoped_phases_and_images(self):
        server, thread, base = self._fixture_server()
        try:
            page = urllib.request.urlopen(base + "/image-lifecycle?token=one").read()
            self.assertIn(b"imageGate.snapshotAll", page)
            urllib.request.urlopen(base + "/image-lifecycle-phase?token=one&case=disabled-complete").read()
            with urllib.request.urlopen(base + "/image-lifecycle-image?token=one&case=detached") as response:
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertTrue(response.read().startswith(b"GIF89a"))
            urllib.request.urlopen(base + "/image-lifecycle-image?token=two&case=top").read()
            self.assertEqual([e["case"] for e in server.image_lifecycle_events["one"]], [None, "disabled-complete", "detached"])
            self.assertEqual(len(server.image_lifecycle_events["two"]), 1)
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(base + "/image-lifecycle-image?token=one&case=bad%2Fpath")
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)

    def test_fixture_accepts_only_matching_report_run_id(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), waydroid.Fixtures)
        server.isolation_reports = {}
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            page = urllib.request.urlopen(url + "/isolation?" + urllib.parse.urlencode({
                "runId": "run-1", "host": "A", "key": "key", "cookieName": "cookie",
                "token": "token", "expectedLocal": "__null__", "expectedCookie": "__null__",
            })).read().decode()
            self.assertIn("Gecko provider probe", page)
            payload = json.dumps({"runId": "run-1", "host": "A"}).encode()
            request = urllib.request.Request(url + "/report?runId=run-1", payload,
                                             {"Content-Type": "application/json"}, method="POST")
            urllib.request.urlopen(request)
            self.assertEqual(server.isolation_reports["run-1"]["host"], "A")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_navigation_pages_are_distinct_static_no_store_documents(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), waydroid.Fixtures)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            for letter in "abc":
                with self.subTest(page=letter):
                    response = urllib.request.urlopen(f"{base_url}/navigation/{letter}")
                    body = response.read().decode()
                    title = f"Navigation {letter.upper()}"
                    self.assertEqual(response.status, 200)
                    self.assertIn(f"<title>{title}</title>", body)
                    self.assertIn(f"navigation-marker-{letter}", body)
                    self.assertEqual(response.headers.get("Cache-Control"), "no-store")
                    self.assertNotIn("<script", body.lower())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_navigation_redirect_targets_page_b_without_caching(self):
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), waydroid.Fixtures)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            opener = urllib.request.build_opener(NoRedirect)
            request = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/navigation/redirect")
            with self.assertRaises(urllib.error.HTTPError) as caught:
                opener.open(request)
            response = caught.exception
            self.assertEqual(response.code, 302)
            self.assertEqual(response.headers.get("Location"), "/navigation/b")
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_gated_navigation_records_arrival_before_headers_and_releases_to_document(self):
        server, thread, base_url = self._fixture_server()
        token = "run_one"
        result = {}

        def fetch_held():
            try:
                with urllib.request.urlopen(f"{base_url}/navigation/gated?token={token}", timeout=8) as response:
                    result["status"] = response.status
                    result["body"] = response.read().decode()
            except Exception as error:  # surfaced in the main test thread
                result["error"] = error

        request_thread = threading.Thread(target=fetch_held)
        request_thread.start()
        try:
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                status = urllib.request.urlopen(f"{base_url}/navigation/gate-status?token={token}").read().decode()
                if status == "arrived":
                    break
            self.assertEqual(status, "arrived", "server did not observe the navigation request")
            self.assertTrue(request_thread.is_alive(), "held request sent a response before release")
            events = [event["event"] for event in server.navigation_gate_events if event["token"] == token]
            self.assertEqual(events, ["arrived"])
            released = urllib.request.urlopen(f"{base_url}/navigation/gate-release?token={token}").read().decode()
            self.assertEqual(released, "released")
            request_thread.join(timeout=3)
            self.assertFalse(request_thread.is_alive())
            self.assertNotIn("error", result)
            self.assertEqual(result["status"], 200)
            self.assertIn("<title>Navigation Held</title>", result["body"])
            status = urllib.request.urlopen(f"{base_url}/navigation/gate-status?token={token}").read().decode()
            self.assertEqual(status, "responded")
            evidence = waydroid.Fixtures.gate_evidence(server)
            self.assertTrue(evidence["gates"][token]["responseComplete"])
            self.assertNotIn("responseCompleteEvent", evidence["gates"][token])
            events = [event["event"] for event in server.navigation_gate_events if event["token"] == token]
            self.assertEqual(events, ["arrived", "release-requested", "released", "responded"])
        finally:
            waydroid.release_navigation_gates(server)
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_navigation_gate_tokens_are_independent_and_cleanup_releases_all(self):
        server, thread, base_url = self._fixture_server()
        results = {}

        def fetch(token):
            try:
                results[token] = urllib.request.urlopen(
                    f"{base_url}/navigation/gated?token={token}", timeout=8).read().decode()
            except Exception as error:
                results[token] = error

        requests = [threading.Thread(target=fetch, args=(token,)) for token in ("token_a", "token_b")]
        for request in requests:
            request.start()
        try:
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                statuses = [urllib.request.urlopen(
                    f"{base_url}/navigation/gate-status?token={token}").read().decode()
                    for token in ("token_a", "token_b")]
                if statuses == ["arrived", "arrived"]:
                    break
            self.assertEqual(statuses, ["arrived", "arrived"])
            with self.assertRaises(urllib.error.HTTPError) as duplicate:
                urllib.request.urlopen(
                    urllib.request.Request(f"{base_url}/navigation/gated?token=token_a"), timeout=2)
            self.assertEqual(duplicate.exception.code, 409)
            # Releasing A does not release B.
            urllib.request.urlopen(f"{base_url}/navigation/gate-release?token=token_a").read()
            requests[0].join(timeout=2)
            self.assertFalse(requests[0].is_alive())
            self.assertTrue(requests[1].is_alive())
            waydroid.release_navigation_gates(server)
            for request in requests:
                request.join(timeout=3)
            self.assertTrue(all(not request.is_alive() for request in requests))
            self.assertTrue(all(isinstance(value, str) and "Navigation Held" in value
                                for value in results.values()))
            self.assertTrue(all(server.navigation_gates[token]["state"]["released"]
                                for token in ("token_a", "token_b")))
        finally:
            waydroid.release_navigation_gates(server)
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_navigation_disconnect_closes_without_http_response_and_records_arrival(self):
        server, thread, base_url = self._fixture_server()
        token = "load_error_case"
        try:
            with self.assertRaises(http.client.RemoteDisconnected):
                urllib.request.urlopen(f"{base_url}/navigation/disconnect?token={token}", timeout=3)
            evidence = waydroid.Fixtures.disconnect_evidence(server)
            self.assertEqual(evidence["requests"][token]["arrivals"], 1)
            self.assertEqual([event["event"] for event in evidence["events"]],
                             ["disconnect-arrived", "disconnect-closed"])
            self.assertEqual([event["attempt"] for event in evidence["events"]], [1, 1])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_package_permission_inventory_tracks_requested_and_granted_state(self):
        dump = """requested permissions:
  android.permission.INTERNET
install permissions:
  android.permission.INTERNET: granted=true, flags=[ SYSTEM_FIXED]
runtime permissions:
"""
        inventory = waydroid.package_permission_inventory(dump)
        self.assertTrue(inventory["requested"]["android.permission.INTERNET"])
        self.assertFalse(inventory["requested"]["android.permission.ACCESS_NETWORK_STATE"])
        self.assertTrue(inventory["granted"]["android.permission.INTERNET"])

    def test_concurrent_process_validation_requires_distinct_host_and_child_ownership(self):
        package_a = waydroid.PACKAGES["external-host"]
        package_b = waydroid.PACKAGES["external-host-b"]
        child_a = {"uid": 99001, "pid": 111,
                   "name": "dev.geckowebview.engineprobe:isolatedTab_disable_art_image_0",
                   "serviceProcessName": "dev.geckowebview.engineprobe:isolatedTab:org.mozilla.GeckoChildProcessServices$isolatedTab0",
                   "servicePackage": package_a, "serviceCallerPackage": package_a, "serviceCallerUid": 10123,
                   "attributedToClient": True, "isolatedUidRange": True}
        child_b = {"uid": 99002, "pid": 222,
                   "name": "dev.geckowebview.engineprobe:isolatedTab_disable_art_image_0",
                   "serviceProcessName": "dev.geckowebview.engineprobe:isolatedTab:org.mozilla.GeckoChildProcessServices$isolatedTab0",
                   "servicePackage": package_b, "serviceCallerPackage": package_b, "serviceCallerUid": 10124,
                   "attributedToClient": True, "isolatedUidRange": True}
        inventory = {"reports": [
            {"package": package_a, "parentUid": 10123, "isolatedContentChildren": [child_a],
             "relatedProcesses": [child_a]},
            {"package": package_b, "parentUid": 10124, "isolatedContentChildren": [child_b],
             "relatedProcesses": [child_b]},
        ]}
        self.assertEqual(waydroid.validate_process_ownership(inventory)["status"], "passed")
        inventory["reports"][1]["isolatedContentChildren"][0]["serviceCallerPackage"] = package_a
        failed = waydroid.validate_process_ownership(inventory)
        self.assertEqual(failed["status"], "failed")
        self.assertIn("matching service/client attribution", failed["problems"][0])
        inventory["reports"][1]["isolatedContentChildren"][0]["serviceCallerPackage"] = package_b
        inventory["reports"][1]["isolatedContentChildren"][0]["uid"] = 99001
        failed = waydroid.validate_process_ownership(inventory)
        self.assertEqual(failed["status"], "failed")
        self.assertIn("hosts share an isolated child UID", failed["problems"])

    def test_timeout_writes_diagnostics_and_cleans_up(self):
        class FakeDevice:
            serial = "waydroid-test"

            def __init__(self):
                self.calls = []

            def adb(self, *args, **kwargs):
                self.calls.append((args, kwargs))
                if args[:3] == ("shell", "pm", "list"):
                    return CommandResult("package:dev.geckowebview.externalhost uid:10234\n")
                if args[:3] == ("shell", "am", "instrument"):
                    raise subprocess.TimeoutExpired(args, 90, output="partial output\n")
                return CommandResult()

        class FakeLogger:
            instance = None

            def __init__(self, argv, **kwargs):
                self.terminated = False
                FakeLogger.instance = self
                log_path = pathlib.Path(kwargs["stdout"].name)
                log_path.write_text("E Gecko: SecurityException: ConnectivityService: missing android.permission.ACCESS_NETWORK_STATE\n")

            def terminate(self):
                self.terminated = True

            def wait(self, timeout=None):
                return 0

        device = FakeDevice()
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(waydroid.subprocess, "Popen", FakeLogger):
            out = pathlib.Path(temporary)
            self.assertFalse(waydroid.run_probe(device, out, "external-host", "ExternalActivity"))
            result = json.loads((out / "external-host-result.json").read_text())
            self.assertEqual(result["status"], "failed")
            self.assertTrue(result["detail"].startswith("Instrumentation timed out after 90 seconds"))
            self.assertEqual(result["diagnostics"][0]["code"], "missing_access_network_state")
            self.assertIn("partial output", (out / "external-host-instrumentation.txt").read_text())
        self.assertTrue(any(call[0][-2:] == ("force-stop", waydroid.PACKAGES["external-host"])
                            for call in device.calls))
        self.assertTrue(FakeLogger.instance.terminated)


if __name__ == "__main__":
    unittest.main()
