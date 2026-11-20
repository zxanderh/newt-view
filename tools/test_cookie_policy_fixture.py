import http.client
import http.server
import json
import pathlib
import ssl
import threading
import unittest
import cookie_policy_tls_fixture as tls_fixture
import waydroid


class CookiePolicyFixtureTests(unittest.TestCase):
    def test_https_distinct_hosts_cookie_and_parameter_guards(self):
        plain_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), waydroid.Fixtures)
        waydroid.Fixtures.initialize_state(plain_server)
        https = tls_fixture.new_server()
        plain_server.cookie_policy_https_port = https.server_port
        threads = [threading.Thread(target=server.serve_forever, daemon=True) for server in (plain_server, https)]
        for thread in threads: thread.start()
        def cleanup():
            for server in (plain_server, https): server.shutdown(); server.server_close()
            for thread in threads: thread.join()
        self.addCleanup(cleanup)
        ca = tls_fixture.CA_CERTIFICATE
        app_ca = pathlib.Path(__file__).resolve().parent.parent / "framework-host/src/main/res/raw/cookie_policy_test_ca.pem"
        self.assertEqual(ca.read_bytes(), app_ca.read_bytes())
        def get(server, path, host, cookie=None, secure=False):
            if secure:
                context = ssl.create_default_context(cafile=str(ca))
                conn = http.client.HTTPSConnection("localhost", server.server_port, timeout=3, context=context)
            else:
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            headers = {"Host": f"{host}:{server.server_port}"}
            if cookie is not None: headers["Cookie"] = cookie
            conn.request("GET", path, headers=headers)
            response = conn.getresponse(); body = response.read(); values = dict(response.getheaders()); status = response.status
            conn.close(); return status, values, body
        query = "?token=abc&view=allow"
        status, _, top = get(plain_server, "/cookie-policy-top" + query, "127.0.0.1")
        self.assertEqual(status, 200); self.assertIn(f"https://localhost:{https.server_port}".encode(), top)
        status, headers, frame = get(https, "/cookie-policy-frame" + query, "localhost", "pabc_third_seed=seed", secure=True)
        self.assertEqual(status, 200); self.assertIn("SameSite=None; Secure", headers["Set-Cookie"])
        self.assertIn(b"document.cookie", frame); self.assertIn(b"parent.postMessage", frame)
        status, _, echo = get(https, "/cookie-policy-echo" + query, "localhost", "pabc_third_seed=seed", secure=True)
        self.assertEqual(status, 200); self.assertEqual(json.loads(echo)["cookie"], "pabc_third_seed=seed")
        self.assertEqual(get(plain_server, "/cookie-policy-frame" + query, "localhost")[0], 400)
        self.assertEqual(get(https, "/cookie-policy-frame" + query, "127.0.0.1", secure=True)[0], 400)
        self.assertEqual(get(https, "/cookie-policy-frame?token=abc&view=allow&view=block", "localhost", secure=True)[0], 400)
        self.assertEqual(len(plain_server.cookie_policy_events["abc"]), 1)
        self.assertEqual(len(https.cookie_policy_events["abc"]), 2)
        conn = http.client.HTTPSConnection("localhost", https.server_port, timeout=3, context=ssl.create_default_context())
        with self.assertRaises(ssl.SSLCertVerificationError): conn.request("GET", "/")
        conn.close()


if __name__ == "__main__": unittest.main()
