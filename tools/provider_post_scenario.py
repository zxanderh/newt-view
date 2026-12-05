"""Paired framework postUrl contract and bounded local fixture."""
import hashlib
import re
import threading
import urllib.parse

BODY = bytes([0, 1, 0x7f, 0x80, 0xff, 0x26, 0x3d, 0x0a, 0x0d])
EMPTY_HASH = hashlib.sha256(b'').hexdigest()
BODY_HASH = hashlib.sha256(BODY).hexdigest()
CASES = ('direct', 'empty', 'redirect301', 'redirect302', 'redirect303', 'redirect307', 'redirect308')
REDIRECT_STATUS = {'redirect301': 301, 'redirect302': 302, 'redirect303': 303,
                   'redirect307': 307, 'redirect308': 308}
PRESERVE_POST = frozenset(('redirect307', 'redirect308'))


def initialize(server):
    server.post_probe_lock = threading.Lock()
    server.post_probe_events = {}


def handle(handler, parsed, method):
    if parsed.path != '/post-probe':
        return False
    params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    if (set(params) != {'token', 'case', 'hop'} or any(len(v) != 1 for v in params.values())
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,96}', params['token'][0])
            or params['case'][0] not in CASES or params['hop'][0] not in ('start', 'final')):
        handler._send(400, b'Invalid post probe'); return True
    try:
        lengths = handler.headers.get_all('Content-Length', [])
        if len(lengths) > 1 or handler.headers.get('Transfer-Encoding'):
            raise ValueError('unsupported framing')
        length = int(lengths[0]) if lengths else 0
        if length < 0 or length > 4096:
            raise ValueError('invalid length')
        body = handler.rfile.read(length)
        if len(body) != length: raise ValueError('short body')
    except (ValueError, OSError):
        handler._send(400, b'Invalid post body'); return True
    case, hop, token = (params[k][0] for k in ('case', 'hop', 'token'))
    event = {'case': case, 'hop': hop, 'method': method, 'length': length,
             'sha256': hashlib.sha256(body).hexdigest(),
             'contentType': handler.headers.get('Content-Type')}
    with handler.server.post_probe_lock:
        handler.server.post_probe_events.setdefault(token, []).append(event)
    if hop == 'start' and case in REDIRECT_STATUS:
        handler.send_response(REDIRECT_STATUS[case])
        query = urllib.parse.urlencode({'token': token, 'case': case, 'hop': 'final'})
        handler.send_header('Location', '/post-probe?' + query)
        handler.send_header('Content-Length', '0')
        handler.end_headers()
    else:
        handler._send(200, b'<!doctype html><title>POST probe</title>', content_type='text/html; charset=utf-8')
    return True


def validate(result, events, base):
    errors = []
    token = result.get('token')
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,96}', token):
        return ['invalid token']
    if result.get('status') != 'passed' or result.get('baseUrl') != base:
        errors.append('instrumentation or fixture origin failed')
    expected = []
    for case in CASES:
        expected.append({'case': case, 'hop': 'start', 'method': 'POST',
            'length': 0 if case == 'empty' else len(BODY),
            'sha256': EMPTY_HASH if case == 'empty' else BODY_HASH,
            'contentType': 'application/x-www-form-urlencoded'})
        if case.startswith('redirect'):
            preserved = case in PRESERVE_POST
            expected.append({'case': case, 'hop': 'final', 'method': 'POST' if preserved else 'GET',
                'length': len(BODY) if preserved else 0, 'sha256': BODY_HASH if preserved else EMPTY_HASH,
                'contentType': 'application/x-www-form-urlencoded' if preserved else None})
    if events != expected:
        errors.append(f'wire request mismatch: expected {expected!r}, observed {events!r}')
    observations = result.get('observations')
    expected_urls = {case: f'{base}/post-probe?token={token}&case={case}&hop=' +
                     ('final' if case.startswith('redirect') else 'start') for case in CASES}
    expected_urls['nonNetwork'] = 'about:blank'
    if observations != expected_urls:
        errors.append('document URL inventory mismatch')
    callbacks = result.get('events')
    if not isinstance(callbacks, list) or any(not isinstance(e, dict) or e.get('owner') is not True or e.get('onUi') is not True for e in callbacks):
        errors.append('invalid callback identity/thread')
    elif any(not any(e.get('phase') == case and e.get('url') == url for e in callbacks) for case, url in expected_urls.items()):
        errors.append('missing finished callback')
    return errors


def run_post_scenario(device, extras, out, label, fixture_server, baseline=None):
    import provider_trial as trial
    result = device.run_instrumentation(trial.FRAMEWORK_PACKAGE,
        trial.FRAMEWORK_PACKAGE + '/.ProviderPostInstrumentation', extras, out, label, 100)
    with fixture_server.post_probe_lock:
        events = list(fixture_server.post_probe_events.get(result.get('token'), []))
    errors = validate(result, events, extras['baseUrl'])
    if baseline is not None and events != baseline.get('fixtureEvents'):
        errors.append('wire requests differ from stock baseline')
    result['fixtureEvents'] = events
    result['checks'] = {'postContract': {'passed': not errors, 'errors': errors}}
    result['passed'] = bool(result.get('passed')) and not errors
    if not result['passed']: result['status'] = 'failed'
    trial.write_report(out / f'{label}-result.json', result)
    return result
