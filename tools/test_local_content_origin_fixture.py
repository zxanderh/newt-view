import io
import threading
import unittest
import urllib.parse
from types import SimpleNamespace

import local_content_origin_fixture as fixture


class FakeHandler:
    def __init__(self, path, method="GET", headers=None):
        self.path = path
        self.command = method
        self.headers = headers or {}
        self.server = SimpleNamespace(local_content_lock=threading.Lock(), local_content_events={})
        self.wfile = io.BytesIO()
        self.status = None
        self.response_headers = {}

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        self.response_headers[name.lower()] = value

    def end_headers(self):
        pass


class LocalContentOriginFixtureTest(unittest.TestCase):
    def call(self, endpoint, method="GET", headers=None):
        handler = FakeHandler(f"/local-content/tok_1/origin/{endpoint}", method, headers)
        handled = fixture.handle(handler, urllib.parse.urlsplit(handler.path))
        return handler, handled

    def test_same_origin_endpoint_has_distinct_json_without_cors_permission(self):
        handler, handled = self.call("same", headers={"Host": "127.0.0.1:1000", "Referer": "http://127.0.0.1:1000/page"})
        self.assertTrue(handled)
        self.assertEqual(handler.status, 200)
        self.assertNotIn("access-control-allow-origin", handler.response_headers)
        self.assertEqual(handler.wfile.getvalue(),
                         b'{"fixture":"local-content-origin-v1","token":"tok_1","endpoint":"same","body":"origin-policy-proof:tok_1:same","requestOrigin":null}')
        self.assertEqual(handler.server.local_content_events["tok_1"], [{
            "method": "GET", "path": "/local-content/tok_1/origin/same", "host": "127.0.0.1:1000",
            "referer": "http://127.0.0.1:1000/page", "origin": None, "accessControlRequestMethod": None,
        }])

    def test_allow_echoes_exact_origin_and_deny_does_not(self):
        origin = "http://localhost:43210"
        allowed, _ = self.call("allow", headers={"Origin": origin})
        denied, _ = self.call("deny", headers={"Origin": origin})
        self.assertEqual(allowed.response_headers["access-control-allow-origin"], origin)
        self.assertEqual(allowed.response_headers["vary"], "Origin")
        self.assertNotIn("access-control-allow-credentials", allowed.response_headers)
        self.assertNotIn("access-control-allow-origin", denied.response_headers)
        self.assertIn(b"origin-policy-proof:tok_1:allow", allowed.wfile.getvalue())
        self.assertIn(b"origin-policy-proof:tok_1:deny", denied.wfile.getvalue())

    def test_null_origin_is_reflected_only_by_explicit_null_control(self):
        intentional, _ = self.call("allow-null", headers={"Origin": "null"})
        ordinary, _ = self.call("allow", headers={"Origin": "null"})
        self.assertEqual(intentional.response_headers["access-control-allow-origin"], "null")
        self.assertNotIn("access-control-allow-origin", ordinary.response_headers)

    def test_csp_blocked_endpoint_is_observable_and_never_grants_cors(self):
        handler, _ = self.call("csp-blocked", headers={"Origin": "http://localhost:43210"})
        self.assertEqual(handler.status, 200)
        self.assertIn(b"origin-policy-proof:tok_1:csp-blocked", handler.wfile.getvalue())
        self.assertNotIn("access-control-allow-origin", handler.response_headers)

    def test_preflight_is_recorded_and_allows_only_configured_cors_routes(self):
        handler, _ = self.call("allow", method="OPTIONS", headers={
            "Origin": "http://localhost:43210", "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-probe",
        })
        self.assertEqual(handler.status, 204)
        self.assertEqual(handler.response_headers["access-control-allow-origin"], "http://localhost:43210")
        self.assertEqual(handler.response_headers["access-control-allow-headers"], "x-probe")
        self.assertEqual(handler.server.local_content_events["tok_1"][0]["method"], "OPTIONS")

    def test_unrelated_path_is_not_handled(self):
        handler = FakeHandler("/other/path")
        self.assertFalse(fixture.handle(handler, urllib.parse.urlsplit(handler.path)))
        self.assertIsNone(handler.status)


if __name__ == "__main__":
    unittest.main()
