import copy
import http.client
import http.server
import threading
import unittest

import provider_post_scenario as post
import waydroid


class PostScenarioTests(unittest.TestCase):
    def sample(self):
        token, base = 'probe', 'http://127.0.0.1:1234'
        expected = {case: f'{base}/post-probe?token={token}&case={case}&hop=' +
                    ('final' if case.startswith('redirect') else 'start') for case in post.CASES}
        expected['nonNetwork'] = 'about:blank'
        result = {'status': 'passed', 'token': token, 'baseUrl': base, 'observations': expected,
                  'events': [{'phase': k, 'url': v, 'owner': True, 'onUi': True} for k, v in expected.items()]}
        events = []
        for case in post.CASES:
            body = b'' if case == 'empty' else post.BODY
            events.append({'case': case, 'hop': 'start', 'method': 'POST', 'length': len(body),
                'sha256': post.EMPTY_HASH if case == 'empty' else post.BODY_HASH,
                'contentType': 'application/x-www-form-urlencoded'})
            if case.startswith('redirect'):
                keep = case in post.PRESERVE_POST
                events.append({'case': case, 'hop': 'final', 'method': 'POST' if keep else 'GET',
                    'length': len(post.BODY) if keep else 0, 'sha256': post.BODY_HASH if keep else post.EMPTY_HASH,
                    'contentType': 'application/x-www-form-urlencoded' if keep else None})
        return result, events, base

    def test_contract_rejects_body_and_method_mismatch(self):
        result, events, base = self.sample()
        self.assertEqual(post.validate(result, events, base), [])
        for key, value in [('sha256', post.EMPTY_HASH), ('method', 'GET'), ('contentType', None)]:
            changed = copy.deepcopy(events)
            changed[-1][key] = value
            self.assertTrue(post.validate(result, changed, base), key)
        result['observations']['nonNetwork'] = 'wrong'
        self.assertTrue(post.validate(result, events, base))

    def test_fixture_records_only_digest_and_redirects(self):
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), waydroid.Fixtures)
        waydroid.Fixtures.initialize_state(server)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
            path = '/post-probe?token=probe&case=redirect307&hop=start'
            conn.request('POST', path, body=post.BODY, headers={'Content-Type': 'application/x-www-form-urlencoded'})
            response = conn.getresponse()
            self.assertEqual(response.status, 307)
            self.assertEqual(response.getheader('Location'), path.replace('hop=start', 'hop=final'))
            response.read(); conn.close()
            with server.post_probe_lock: row = server.post_probe_events['probe'][0]
            self.assertEqual(row['sha256'], post.BODY_HASH)
            self.assertNotIn('body', row)

            for case, status in post.REDIRECT_STATUS.items():
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                path = f'/post-probe?token=probe&case={case}&hop=start'
                conn.request('POST', path, body=post.BODY,
                             headers={'Content-Type': 'application/x-www-form-urlencoded'})
                response = conn.getresponse()
                self.assertEqual(response.status, status, case)
                self.assertEqual(response.getheader('Location'), path.replace('hop=start', 'hop=final'), case)
                response.read(); conn.close()
            with server.post_probe_lock:
                recorded = server.post_probe_events['probe']
            self.assertEqual([row['case'] for row in recorded], ['redirect307', *post.REDIRECT_STATUS])
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)

if __name__ == '__main__': unittest.main()
