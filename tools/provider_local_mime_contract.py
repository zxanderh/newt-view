"""Assertions for WebView's inline MIME and encoding handling."""
from base64 import b64encode

from provider_load_data_scenario import comparable_urls


def mime_url(value):
    return comparable_urls({"url": value})["url"]


def validate(result, events, extras, original_url):
    if result.get("status") != "passed":
        return ["instrumentation did not pass"]
    token = result["token"]
    origin = extras["baseUrl"]
    root = origin + f"/local-content/{token}/"
    text = "café 世界"
    unicode_as_windows1252 = text.encode().decode("windows-1252")
    payload = f"<!doctype html><meta charset='utf-8'><p id='unicode'>{text}</p>"
    encoded = b64encode(payload.encode()).decode("ascii")
    data_url = "data:text/html;charset=utf-8;base64," + encoded

    # Values are suffix, original URL, media type, charset, rendered body and
    # the text of the element that proves HTML markup was actually parsed.
    cases = {
        "base64Inline": ("base64", original_url, "text/html", "UTF-8", encoded, ""),
        "plainUtf8Inline": ("plain", "data:text/plain;charset=utf-8;base64,", "text/plain",
                            "UTF-8", f"{text} + %26 <em>literal</em>", ""),
        "mimeCharsetInline": ("charset", "data:text/html;charset=windows-1252;charset=utf-8;base64,",
                              "text/html", "windows-1252", unicode_as_windows1252, unicode_as_windows1252),
        "base64DataBase": (None, data_url, "text/html", "UTF-8", text, text),
    }
    errors, callbacks = [], []
    observations = result.get("mimeCases", {})
    for name, (suffix, original, mime, charset, body, element) in cases.items():
        url = root + "mime/" + suffix + "/" if suffix else data_url
        history_url = root + "history-" + name if suffix else data_url
        realm = origin if suffix else "null"
        expected = {
            "url": history_url, "originalUrl": original, "callbackUrl": url,
            "document": {"href": url, "baseURI": url, "url": url, "origin": realm, "realmOrigin": realm,
                         "text": element, "imageComplete": False, "imageNaturalWidth": 0},
            "representation": {"body": body, "mime": mime, "charset": charset, "markup": False},
        }
        item = observations.get(name, {})
        actual = comparable_urls(item)
        if "callbackUrl" in actual:
            actual["callbackUrl"] = mime_url(actual["callbackUrl"])
        if isinstance(actual.get("document"), dict) and "baseURI" in actual["document"]:
            actual["document"]["baseURI"] = mime_url(actual["document"]["baseURI"])
        if actual != expected:
            errors.append(f"inline MIME, charset or URL mismatch: {name}")
        callbacks.extend({"phase": name, "kind": kind, "url": url, "owner": True, "onUi": True}
                         for kind in ("pageStarted", "pageFinished"))
    if comparable_urls(result.get("callbacks")) != callbacks:
        errors.append("inline MIME callback trace mismatch")
    if events:
        errors.append("inline MIME case made a fixture request")
    return errors
