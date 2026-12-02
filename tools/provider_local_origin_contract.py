"""Assertions for the inline document origin-policy fixture."""
from collections import Counter


def validate(result, events, extras, original_url):
    if result.get("status") != "passed":
        return ["instrumentation did not pass"]

    token = result["token"]
    root = f"/local-content/{token}"
    http, https = extras["baseUrl"], extras["httpsBaseUrl"]
    body = f"origin-policy-proof:{token}:"
    expected_probes = {
        "httpOriginPolicy": (http, "http-policy", {"same": body + "same", "allowed": body + "allow",
                                                    "denied": "blocked"}),
        "inlineCsp": (http, "csp-policy", {"same": body + "same", "blocked": "blocked"}),
        "opaqueOriginPolicy": (None, None, {"allowed": body + "allow-null", "denied": "blocked"}),
    }
    callbacks, errors = [], []
    for phase, (origin, suffix, responses) in expected_probes.items():
        url = origin + root + "/" + suffix + "/" if origin else "about:blank"
        realm = origin or "null"
        expected = {
            "url": url, "originalUrl": original_url, "callbackUrl": url,
            "document": {"href": url, "baseURI": url, "url": url, "origin": realm, "realmOrigin": realm,
                         "text": phase, "imageComplete": False, "imageNaturalWidth": 0},
        }
        expected["policy"] = {"responses": responses, "cspConnectBlocked": phase == "inlineCsp"}
        if result.get(phase) != expected:
            errors.append(f"inline origin-policy observation mismatch: {phase}")
        callbacks.extend({"phase": phase, "kind": kind, "url": url, "owner": True, "onUi": True}
                         for kind in ("pageStarted", "pageFinished"))
    if result.get("callbacks") != callbacks:
        errors.append("inline origin-policy callback trace mismatch")

    same_host = http.split("://", 1)[1]
    cross_host = https.split("://", 1)[1]
    expected_events = [
        ("GET", root + "/origin/same", same_host, None, None),
        ("GET", root + "/origin/same", same_host, None, None),
        ("OPTIONS", root + "/origin/allow", cross_host, http, "GET"),
        ("GET", root + "/origin/allow", cross_host, http, None),
        ("GET", root + "/origin/deny", cross_host, http, None),
        ("GET", root + "/origin/allow-null", cross_host, "null", None),
        ("GET", root + "/origin/deny", cross_host, "null", None),
    ]
    event_keys = ("method", "path", "host", "origin", "accessControlRequestMethod")
    if Counter(tuple(item.get(key) for key in event_keys) for item in events) != Counter(expected_events):
        errors.append("inline origin-policy requests, preflight or Origin headers differ")
    return errors
