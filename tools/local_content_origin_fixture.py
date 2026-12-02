"""Origin-policy endpoints shared by the local-content fixture server."""
import json
import re
import urllib.parse


_ROUTE = re.compile(r"/local-content/([A-Za-z0-9_-]{1,96})/origin/([a-z-]+)\Z")
_ENDPOINTS = {"same", "allow", "deny", "allow-null", "csp-blocked"}


def handle(handler, parsed, method=None):
    """Serve one local-content origin endpoint; return False for unrelated paths.

    `allow` reflects a browser-supplied Origin verbatim, with no credentials or
    wildcard. `allow-null` is the deliberately separate opaque-origin control.
    `same` relies on same-origin access and emits no ACAO. `deny` and
    `csp-blocked` never emit ACAO; the latter exists to detect a request that a
    caller's CSP was expected to block.
    """
    method = method or handler.command
    match = _ROUTE.fullmatch(urllib.parse.urlsplit(parsed.path).path)
    if not match:
        return False
    token, endpoint = match.groups()
    if endpoint not in _ENDPOINTS:
        _reply(handler, 404, b"Unknown local-content origin endpoint", "text/plain; charset=utf-8")
        return True
    if method not in ("GET", "OPTIONS"):
        _reply(handler, 405, b"Method not allowed", "text/plain; charset=utf-8", {"Allow": "GET, OPTIONS"})
        return True

    origin = handler.headers.get("Origin")
    requested_method = handler.headers.get("Access-Control-Request-Method")
    event = {
        "method": method,
        "path": urllib.parse.urlsplit(handler.path).path,
        "host": handler.headers.get("Host"),
        "referer": handler.headers.get("Referer"),
        "origin": origin,
        "accessControlRequestMethod": requested_method,
    }
    lock = getattr(handler.server, "local_content_lock", None)
    events = getattr(handler.server, "local_content_events", None)
    if lock is not None and events is not None:
        with lock:
            events.setdefault(token, []).append(event)

    cors_headers = {"Vary": "Origin"}
    if endpoint == "allow" and origin and origin != "null":
        cors_headers["Access-Control-Allow-Origin"] = origin
    elif endpoint == "allow-null" and origin == "null":
        cors_headers["Access-Control-Allow-Origin"] = "null"
    if method == "OPTIONS":
        if endpoint in ("allow", "allow-null"):
            cors_headers.update({"Access-Control-Allow-Methods": "GET, OPTIONS",
                                 "Access-Control-Max-Age": "0"})
            if handler.headers.get("Access-Control-Request-Headers"):
                cors_headers["Access-Control-Allow-Headers"] = handler.headers["Access-Control-Request-Headers"]
        _reply(handler, 204, b"", "application/json; charset=utf-8", cors_headers)
        return True

    payload = json.dumps({
        "fixture": "local-content-origin-v1",
        "token": token,
        "endpoint": endpoint,
        "body": f"origin-policy-proof:{token}:{endpoint}",
        "requestOrigin": origin,
    }, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    _reply(handler, 200, payload, "application/json; charset=utf-8", cors_headers)
    return True


def _reply(handler, status, body, content_type, headers=None):
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    for name, value in (headers or {}).items():
        handler.send_header(name, value)
    handler.end_headers()
    if body:
        handler.wfile.write(body)
