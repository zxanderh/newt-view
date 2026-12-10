"""Assertions for app-owned content URIs and the ordinary-page denial control."""

AUTHORITY = "dev.geckowebview.frameworkhost.inlinefixtures"
PAGE = f"content://{AUTHORITY}/page/index.html"


def content_observation():
    return {"url": PAGE, "originalUrl": PAGE, "callbackUrl": PAGE,
            "document": {"href": PAGE, "url": PAGE, "baseURI": PAGE, "origin": "content://",
                         "realmOrigin": "null", "text": "content provider 世界",
                         "imageComplete": True, "imageNaturalWidth": 1}}


def validate(result, events, extras):
    if result.get("status") != "passed":
        return ["instrumentation did not pass"]
    errors = []
    if result.get("contentUri") != content_observation():
        errors.append("app-owned content document URL, origin, body or relative image mismatch")
    if result.get("history") != {"index": 0, "entries": [{"url": PAGE, "originalUrl": PAGE}]}:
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
                 for phase, address in (("contentUri", PAGE), ("blockedContentImage", blocked))
                 for kind in ("pageStarted", "pageFinished")]
    if result.get("callbacks") != callbacks:
        errors.append("content URI callback trace mismatch")
    expected_events = [{"method": "GET", "path": f"/local-content/{result['token']}/blocked-content/",
                        "host": origin.split("://", 1)[1], "referer": None}]
    if events != expected_events:
        errors.append("content URI or network denial requests differ")
    return errors


def validate_inline_image(result, events, extras, original_url):
    if not result.get("passed"):
        return [result.get("detail", "inline content image instrumentation failed")]
    origin = extras["baseUrl"]
    path = f"/local-content/{result['token']}/blocked-content/"
    url = origin + path
    errors = []
    for phase, inline, title, original in (
        ("inlineContentImageAppInline", True, "app inline content 世界", original_url),
        ("inlineContentImageOrdinary", False, "network document", url),
    ):
        observation = result.get(phase, {})
        doc = observation.get("document") or {}
        if (observation.get("url") != url or observation.get("callbackUrl") != url
                or observation.get("originalUrl") != original or doc.get("href") != url
                or doc.get("origin") != origin or doc.get("realmOrigin") != origin or doc.get("text") != title):
            errors.append(f"{phase} did not retain the expected document and its metadata")
        opens = observation.get("providerImageOpens", -1)
        if doc.get("imageNaturalWidth") != int(inline) or (opens < 1 if inline else opens != 0):
            errors.append(f"{phase} did not enforce private image access")
    callbacks = [{"phase": phase, "kind": kind, "url": url, "owner": True, "onUi": True}
                 for phase in ("inlineContentImageAppInline", "inlineContentImageOrdinary")
                 for kind in ("pageStarted", "pageFinished")]
    if result.get("callbacks") != callbacks:
        errors.append("inline content image callback trace mismatch")
    expected = [{"method": "GET", "path": path, "host": origin.split("://", 1)[1], "referer": None}]
    if events != expected:
        errors.append("only the ordinary document should make a fixture request")
    return errors


def validate_access(result, events):
    if result.get("status") != "passed":
        return ["instrumentation did not pass"]
    errors = []
    if (result.get("initialAllowContentAccess") is not True
            or result.get("disabledAllowContentAccess") is not False
            or result.get("siblingAllowContentAccess") is not True
            or result.get("enabledAllowContentAccess") is not True):
        errors.append("content access getter or sibling settings mismatch")
    denied = result.get("contentDenied", {})
    if (result.get("deniedContentOpens") != 0 or denied.get("url") != PAGE
            or denied.get("originalUrl") != PAGE or denied.get("callbackUrl") != PAGE
            or denied.get("document", {}).get("text") != ""):
        errors.append("disabled content load opened the provider or reported the wrong result")
    opens = result.get("enabledContentOpens", {})
    if (result.get("contentEnabled") != content_observation()
            or any(not isinstance(opens.get(key), int) or opens[key] < 1 for key in ("page", "image"))):
        errors.append("content load was not restored after re-enabling access")
    callbacks = [{"phase": phase, "kind": kind, "url": PAGE, "owner": True, "onUi": True}
                 for phase, kinds in (("contentDenied", ("pageStarted", "pageError:-1", "pageFinished")),
                                      ("contentEnabled", ("pageStarted", "pageFinished")))
                 for kind in kinds]
    if result.get("callbacks") != callbacks:
        errors.append("content access callback trace mismatch")
    if events:
        errors.append("content access test unexpectedly made a fixture network request")
    return errors
