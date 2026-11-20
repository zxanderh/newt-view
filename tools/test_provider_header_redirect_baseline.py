import copy
import http.client
import http.server
import threading
import unittest
import provider_header_redirect_baseline as study
import waydroid


class HeaderRedirectBaselineTests(unittest.TestCase):
    base = "http://127.0.0.1:1234"
    token = "probe"
    def sample(self):
        observations, events, callbacks = [], [], []
        supplied = {"xprobe": ("X-Probe-Header", "custom-" + self.token), "authorization": ("Authorization", "Bearer probe-" + self.token),
                    "cookie": ("Cookie", "probe_redirect=" + self.token), "referer": ("Referer", "http://referrer.invalid/probe-" + self.token),
                    "useragent": ("User-Agent", "ProbeAgent/" + self.token), "accept": ("Accept", "application/x-probe-" + self.token),
                    "acceptlanguage": ("Accept-Language", "en-XP, fr;q=0.4"), "xsecond": ("X-Second-Probe", "second-" + self.token),
                    "xempty": ("X-Empty-Probe", "")}
        for route, cases in [(route, study.CASES) for route in study.ROUTES] + [("chain", ("combined",))]:
            for case in cases:
                tail = f"/header-redirect-study?token={self.token}&case={case}&route={route}&hop="
                target = f"http://{'localhost' if route == 'cross' else '127.0.0.1'}:1234{tail}final"
                observations.append({"route": route, "case": case, "startUrl": self.base + tail + "start",
                                     "finalUrl": target, "suppliedHeaders": dict(supplied[key] for key in ("xprobe", "authorization", "cookie", "referer", "useragent")) if case == "combined" else dict([supplied[case]])})
                callbacks.append({"phase": route + ":" + case, "kind": "pageFinished", "url": target, "owner": True, "onUi": True})
                hops = (("start", "127.0.0.1"), ("middle", "localhost"), ("final", "127.0.0.1")) if route == "chain" else (("start", "127.0.0.1"), ("final", "localhost" if route == "cross" else "127.0.0.1"))
                for hop, host in hops:
                    events.append({"path": "/header-redirect-study", "route": route, "case": case, "hop": hop,
                                   "method": "GET", "headers": [["Host", host + ":1234"]]})
        return {"status": "passed", "studyVersion": 2, "baseUrl": self.base, "token": self.token, "observations": observations, "events": callbacks}, events

    def test_does_not_assume_forwarding(self):
        result, events = self.sample()
        self.assertEqual(study.validate_observation(result, self.base, events), [])
        events[0]["headers"].append(["Authorization", "x"])
        self.assertEqual(study.validate_observation(result, self.base, events), [])

    def test_missing_wrong_origin_and_callback_fail(self):
        for fault in ("missing", "host", "callback", "wrongurl", "badheaders"):
            with self.subTest(fault=fault):
                result, events = self.sample()
                if fault == "missing": events.pop()
                if fault == "host": next(e for e in events if e["route"] == "cross" and e["hop"] == "final")["headers"][0][1] = "127.0.0.1:1234"
                if fault == "callback": result["events"][0]["onUi"] = False
                if fault == "wrongurl": result["observations"][0]["finalUrl"] = "http://other"
                if fault == "badheaders": events[0]["headers"] = "bad"
                self.assertTrue(study.validate_observation(result, self.base, events))

    def test_fixture_redirects_and_records_original_headers(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), waydroid.Fixtures)
        waydroid.Fixtures.initialize_state(server)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            port = server.server_port
            path = "/header-redirect-study?token=abc&case=authorization&route=cross&hop=start"
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", path, headers={"Authorization": "Bearer probe-abc"})
            response = conn.getresponse(); self.assertEqual(response.status, 302)
            self.assertEqual(response.getheader("Location"), f"http://localhost:{port}/header-redirect-study?token=abc&case=authorization&route=cross&hop=final")
            response.read(); conn.close()
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", path.replace("hop=start", "hop=final"), headers={"Host": f"localhost:{port}"})
            response = conn.getresponse(); self.assertEqual(response.status, 200); response.read(); conn.close()
            with server.header_redirect_study_lock: rows = list(server.header_redirect_study_requests["abc"])
            self.assertEqual([row["hop"] for row in rows], ["start", "final"])
            self.assertIn(("Authorization", "Bearer probe-abc"), rows[0]["headers"])
            self.assertFalse(any(key.lower() == "authorization" for key, _ in rows[1]["headers"]))
            chain = "/header-redirect-study?token=chain&case=combined&route=chain&hop="
            for hop, expected_host, expected_next in (("start", "127.0.0.1", "localhost"), ("middle", "localhost", "127.0.0.1")):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", chain + hop, headers={"Host": f"{expected_host}:{port}", "X-Empty-Probe": ""})
                response = conn.getresponse(); self.assertEqual(response.status, 302)
                self.assertTrue(response.getheader("Location").startswith(f"http://{expected_next}:{port}/"))
                response.read(); conn.close()
            with server.header_redirect_study_lock: chain_rows = list(server.header_redirect_study_requests["chain"])
            self.assertEqual([row["hop"] for row in chain_rows], ["start", "middle"])
            self.assertIn(("X-Empty-Probe", ""), chain_rows[0]["headers"])
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)


if __name__ == "__main__": unittest.main()
