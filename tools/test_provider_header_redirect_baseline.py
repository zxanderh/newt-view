import copy
import http.client
import http.server
import threading
import unittest
import provider_header_redirect_baseline as study
import provider_trial as trial
import waydroid


class HeaderRedirectBaselineTests(unittest.TestCase):
    base = "http://127.0.0.1:1234"
    token = "probe"
    def sample(self):
        observations, events, callbacks = [], [], []
        supplied = {"xprobe": ("X-Probe-Header", "custom-" + self.token), "authorization": ("Authorization", "Bearer probe-" + self.token),
                    "cookie": ("Cookie", "probe_redirect=" + self.token), "referer": ("Referer", "http://referrer.invalid/probe-" + self.token),
                    "referersame": ("Referer", self.base + "/referrer-path?probe=" + self.token),
                    "useragent": ("User-Agent", "ProbeAgent/" + self.token), "accept": ("Accept", "application/x-probe-" + self.token),
                    "acceptlanguage": ("Accept-Language", "en-XP, fr;q=0.4"), "xsecond": ("X-Second-Probe", "second-" + self.token),
                    "xempty": ("X-Empty-Probe", "")}
        for route, cases in [(route, study.CASES) for route in study.ROUTES] + [("chain", ("combined", "referersame"))]:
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
        return {"status": "passed", "studyVersion": 4, "baseUrl": self.base, "token": self.token, "observations": observations, "events": callbacks}, events

    def test_does_not_assume_forwarding(self):
        result, events = self.sample()
        self.assertEqual(study.validate_observation(result, self.base, events), [])
        events[0]["headers"].append(["Authorization", "x"])
        self.assertEqual(study.validate_observation(result, self.base, events), [])

    def test_same_origin_referer_cases_and_version_are_required(self):
        result, events = self.sample()
        for route in ("same", "cross", "chain"):
            row = next(r for r in result["observations"] if r["route"] == route and r["case"] == "referersame")
            self.assertEqual(row["suppliedHeaders"]["Referer"], self.base + "/referrer-path?probe=" + self.token)
        result["studyVersion"] = 3
        self.assertTrue(study.validate_observation(result, self.base, events))
        result["studyVersion"] = 4
        result["observations"] = [r for r in result["observations"] if not (r["route"] == "same" and r["case"] == "referersame")]
        self.assertTrue(study.validate_observation(result, self.base, events))

    def test_same_origin_referer_path_compares_at_each_hop(self):
        baseline, events = self.sample()
        baseline["fixtureEvents"] = events
        candidate = copy.deepcopy(baseline)
        for route in ("same", "cross"):
            stock = next(e for e in baseline["fixtureEvents"] if e["case"] == "referersame" and e["route"] == route and e["hop"] == "start")
            other = next(e for e in candidate["fixtureEvents"] if e["case"] == "referersame" and e["route"] == route and e["hop"] == "start")
            stock["headers"].append(["Referer", self.base + "/referrer-path?probe=" + self.token])
            other["headers"].append(["Referer", self.base + "/"])
        self.assertEqual(len([d for d in trial.redirect_matrix_differences(baseline, candidate) if "referersame" in d]), 2)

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

    def test_paired_comparison_catches_missing_empty_and_cross_origin_leak(self):
        baseline, events = self.sample()
        baseline["fixtureEvents"] = events
        for row in baseline["observations"]:
            row["originalUrl"] = row["startUrl"]
        for event in events:
            if event["case"] == "xempty" and event["route"] == "same":
                event["headers"].append(["X-Empty-Probe", ""])
        candidate = copy.deepcopy(baseline)
        self.assertEqual(trial.redirect_matrix_differences(baseline, candidate), [])
        final = next(e for e in candidate["fixtureEvents"] if e["case"] == "xempty" and e["route"] == "same" and e["hop"] == "final")
        final["headers"].pop()
        self.assertTrue(trial.redirect_matrix_differences(baseline, candidate))
        candidate = copy.deepcopy(baseline)
        final = next(e for e in candidate["fixtureEvents"] if e["case"] == "authorization" and e["route"] == "cross" and e["hop"] == "final")
        final["headers"].append(["Authorization", "Bearer probe-probe"])
        self.assertTrue(trial.redirect_matrix_differences(baseline, candidate))

    def test_paired_ignores_engine_defaults_but_detects_supplied_value(self):
        baseline, events = self.sample()
        baseline["fixtureEvents"] = events
        candidate = copy.deepcopy(baseline)
        base_row = next(e for e in baseline["fixtureEvents"] if e["case"] == "useragent" and e["hop"] == "start")
        candidate_row = next(e for e in candidate["fixtureEvents"] if e["case"] == "useragent" and e["hop"] == "start")
        base_row["headers"].append(["User-Agent", "stock"])
        candidate_row["headers"].append(["User-Agent", "gecko"])
        self.assertEqual(trial.redirect_matrix_differences(baseline, candidate), [])
        candidate_row["headers"][-1][1] = "ProbeAgent/probe"
        self.assertTrue(trial.redirect_matrix_differences(baseline, candidate))

    def test_paired_accept_language_allows_default_only_after_origin_changes(self):
        baseline, events = self.sample()
        baseline["fixtureEvents"] = events
        supplied = "en-XP, fr;q=0.4"
        for row in events:
            if row["case"] == "acceptlanguage":
                value = "en-US,en;q=0.9" if (row["route"], row["hop"]) == ("cross", "final") else supplied
                row["headers"].append(["Accept-Language", value])
        candidate = copy.deepcopy(baseline)
        final = next(row for row in candidate["fixtureEvents"]
                     if (row["case"], row["route"], row["hop"]) == ("acceptlanguage", "cross", "final"))
        final["headers"][-1][1] = "en-US"
        self.assertEqual(trial.redirect_matrix_differences(baseline, candidate), [])
        final["headers"][-1][1] = supplied
        self.assertTrue(trial.redirect_matrix_differences(baseline, candidate))

    def test_v5_interception_evidence_is_separate_from_headers(self):
        result = {"studyVersion": 5, "observations": [{"route": "same", "case": "xprobe", "startUrl": "http://127.0.0.1:1/start"}],
                  "interceptions": [{"phase": "same:xprobe", "url": "http://127.0.0.1:1/start", "owner": True,
                                     "onUi": False, "topLevel": True, "method": "GET", "isRedirect": False}]}
        self.assertEqual(study.validate_initial_interception_evidence(result), [])
        altered = copy.deepcopy(result); altered["interceptions"][0]["isRedirect"] = True
        self.assertTrue(study.validate_initial_interception_evidence(altered))
        altered = copy.deepcopy(result)
        altered["interceptions"].append(dict(result["interceptions"][0], url="http://127.0.0.1:1/final"))
        self.assertTrue(study.validate_initial_interception_evidence(altered))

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
            ref_chain = "/header-redirect-study?token=refchain&case=referersame&route=chain&hop="
            for hop, expected_host, expected_next in (("start", "127.0.0.1", "localhost"), ("middle", "localhost", "127.0.0.1")):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", ref_chain + hop, headers={"Host": f"{expected_host}:{port}"})
                response = conn.getresponse(); self.assertEqual(response.status, 302)
                self.assertTrue(response.getheader("Location").startswith(f"http://{expected_next}:{port}/"))
                response.read(); conn.close()
            with server.header_redirect_study_lock: ref_rows = list(server.header_redirect_study_requests["refchain"])
            self.assertEqual([(row["case"], row["hop"]) for row in ref_rows], [("referersame", "start"), ("referersame", "middle")])
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)

    def test_scheme_transition_targets_localhost_https_and_marks_transport(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), waydroid.Fixtures)
        waydroid.Fixtures.initialize_state(server)
        server.header_redirect_https_port = 443
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            path = "/header-redirect-study?token=scheme&case=xprobe&route=scheme&hop=start"
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            conn.request("GET", path)
            response = conn.getresponse(); self.assertEqual(response.status, 302)
            self.assertTrue(response.getheader("Location").startswith("https://localhost:443/"))
            response.read(); conn.close()
            with server.header_redirect_study_lock:
                self.assertEqual(server.header_redirect_study_requests["scheme"][0]["scheme"], "http")
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)


if __name__ == "__main__": unittest.main()
