import http.server
import threading
import unittest
import urllib.request

import provider_image_lifecycle_baseline as baseline
import waydroid


class CssDiagnosticTests(unittest.TestCase):
    def test_observations_do_not_assume_css_requests(self):
        result = {'cssProbe': True, 'documentUrl': 'http://127.0.0.1:1/image-lifecycle?token=x&css=1'}
        fixture = [{'path': '/image-lifecycle-phase', 'case': c} for c in
                   ('css-created', 'disabled-complete', 'css-before-enable', 'reenabled', 'css-settled')]
        errors, ordered = baseline.css_evidence(result, fixture)
        self.assertEqual(errors, [])
        fixture.insert(1, {'path': '/image-lifecycle-image', 'case': 'css-dynamic'})
        errors, ordered = baseline.css_evidence(result, fixture)
        self.assertEqual(errors, [])
        self.assertEqual(ordered[1]['case'], 'css-dynamic')
        fixture.pop()
        self.assertTrue(baseline.css_evidence(result, fixture)[0])

    def test_css_fixture_is_opt_in(self):
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), waydroid.Fixtures)
        waydroid.Fixtures.initialize_state(server)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}/image-lifecycle?token=probe'
            plain = urllib.request.urlopen(url).read()
            css = urllib.request.urlopen(url + '&css=1').read()
            self.assertNotIn(b'id="css-initial"', plain)
            self.assertIn(b'id="css-initial"', css)
            self.assertIn(b'case=css-initial', css)
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)

if __name__ == '__main__': unittest.main()
