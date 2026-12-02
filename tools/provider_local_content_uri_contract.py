"""Assertions for app-owned content URIs and the ordinary-page denial control."""

AUTHORITY = "dev.geckowebview.frameworkhost.inlinefixtures"


def validate(result, events, extras):
    if result.get("status") != "passed":
        return ["instrumentation did not pass"]
    url = f"content://{AUTHORITY}/page/index.html"
    expected = {"url": url, "originalUrl": url, "callbackUrl": url,
                "document": {"href": url, "url": url, "baseURI": url, "origin": "content://",
                             "realmOrigin": "null", "text": "content provider 世界",
                             "imageComplete": True, "imageNaturalWidth": 1}}
    errors = []
    if result.get("contentUri") != expected:
        errors.append("app-owned content document URL, origin, body or relative image mismatch")
    if result.get("history") != {"index": 0, "entries": [{"url": url, "originalUrl": url}]}:
        errors.append("app-owned content history mismatch")
    opens = result.get("providerOpens", {})
    if any(not isinstance(opens.get(key), int) or opens[key] < 1 for key in ("page", "image")):
        errors.append("app-owned content page and image must both reach the Android provider")

    origin = extras["baseUrl"]
    blocked = origin + f"/local-content/{result['token']}/blocked-content/"
    control = result.get("blockedContentImage", {})
    document = control.get("document", {})
    if (control.get("url") != blocked or control.get("callbackUrl") != blocked
            or control.get("originalUrl") != blocked or document.get("origin") != origin
            or document.get("text") != "network document" or document.get("imageNaturalWidth") != 0
            or result.get("blockedProviderOpens") != 0):
        errors.append("HTTP document did not deny the app-owned content image")

    callbacks = [{"phase": phase, "kind": kind, "url": address, "owner": True, "onUi": True}
                 for phase, address in (("contentUri", url), ("blockedContentImage", blocked))
                 for kind in ("pageStarted", "pageFinished")]
    if result.get("callbacks") != callbacks:
        errors.append("content URI callback trace mismatch")
    expected_events = [{"method": "GET", "path": f"/local-content/{result['token']}/blocked-content/",
                        "host": origin.split("://", 1)[1], "referer": None}]
    if events != expected_events:
        errors.append("content URI or network denial requests differ")
    return errors
