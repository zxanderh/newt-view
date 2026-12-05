"""Validate the local inline-document history-cache reconstruction contract."""
import re


STOCK_PROVIDER = "com.google.android.webview"
_TOKEN = re.compile(r"[A-Za-z0-9_-]{1,96}\Z")


def validate(result, events, extras, original_url):
    """Return validation errors for an A + ten spacers + back(-10) trial."""
    errors = []
    if not isinstance(result, dict) or result.get("status") != "passed":
        return ["instrumentation did not pass"]

    token = result.get("token")
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        return ["missing fixture token"]
    if not isinstance(extras, dict):
        return ["missing fixture base URL"]
    use_https = extras.get("inlineCacheHttps") == "true"
    base_key = "httpsBaseUrl" if use_https else "baseUrl"
    if not isinstance(extras.get(base_key), str):
        return ["missing fixture base URL"]
    base = extras[base_key].rstrip("/")
    origin_match = re.match(r"^(https?://[^/]+)", base)
    if not origin_match:
        return ["invalid fixture base URL"]
    origin = origin_match.group(1)
    root = f"{base}/local-content/{token}"
    start_url = root + "/cache/start/"
    history_url = root + "/history-cache"

    def observation(label, expected_url, expected_text, app_url):
        item = result.get(label)
        if not isinstance(item, dict):
            errors.append(f"missing {label} observation")
            return
        if item.get("url") != app_url or item.get("originalUrl") != original_url:
            errors.append(f"{label} framework URL mismatch")
        if item.get("callbackUrl") != expected_url:
            errors.append(f"{label} callback URL mismatch")
        document = item.get("document")
        if not isinstance(document, dict):
            errors.append(f"missing {label} document observation")
            return
        for field in ("href", "url", "baseURI"):
            if document.get(field) != expected_url:
                errors.append(f"{label} document {field} mismatch")
        for field in ("origin", "realmOrigin"):
            if document.get(field) != origin:
                errors.append(f"{label} document {field} mismatch")
        if document.get("text") != expected_text:
            errors.append(f"{label} document text mismatch")
        if "imageComplete" in document and document.get("imageComplete") is not False:
            errors.append(f"{label} unexpectedly reports an image")
        if "imageNaturalWidth" in document and document.get("imageNaturalWidth") != 0:
            errors.append(f"{label} unexpectedly reports image pixels")

    observation("cacheInitial", start_url, "cold replay 世界", history_url)
    for index in range(10):
        spacer_url = root + f"/cache/spacer-{index}/"
        observation(f"cacheSpacer{index}", spacer_url, f"spacer {index}", spacer_url)
    observation("cacheRestored", start_url, "cold replay 世界", history_url)

    initial_state = result.get("cacheInitial", {}).get("cacheState")
    restored_state = result.get("cacheRestored", {}).get("cacheState")
    for label, state, initial in (("cacheInitial", initial_state, True),
                                  ("cacheRestored", restored_state, False)):
        if not isinstance(state, dict):
            errors.append(f"missing {label} cache state")
            continue
        if not isinstance(state.get("realmId"), str) or not state["realmId"].strip():
            errors.append(f"{label} realm ID is missing")
        if not isinstance(state.get("persisted"), bool) or state.get("persisted") is not False:
            errors.append(f"{label} pageshow must report persisted=false")
        if use_https and state.get("secureContext") is not True:
            errors.append(f"{label} HTTPS document is not a secure context")
        prior = state.get("priorPagehide")
        if initial and prior is not None:
            errors.append("initial document priorPagehide must be null")
        if not initial and not isinstance(prior, bool):
            errors.append("restored document priorPagehide must be boolean")
    if isinstance(initial_state, dict) and isinstance(restored_state, dict):
        if (isinstance(initial_state.get("realmId"), str)
                and initial_state.get("realmId") == restored_state.get("realmId")):
            errors.append("history traversal reused the initial document realm")
        if (extras.get("expectedProvider") != STOCK_PROVIDER
                and restored_state.get("priorPagehide") is not True):
            errors.append("Gecko restored document lacks prior pagehide evidence")

    expected_entries = [{"url": original_url, "originalUrl": original_url} for _ in range(11)]
    if result.get("history") != {"index": 0, "entries": expected_entries}:
        errors.append("final history list does not contain the 11 expected entries at index zero")

    expected_callbacks = []
    phases = [("cacheInitial", start_url)]
    phases.extend((f"cacheSpacer{index}", root + f"/cache/spacer-{index}/") for index in range(10))
    phases.append(("cacheRestored", start_url))
    for phase, callback_url in phases:
        for kind in ("pageStarted", "pageFinished"):
            expected_callbacks.append({"phase": phase, "kind": kind, "url": callback_url,
                                       "owner": True, "onUi": True})
    if result.get("callbacks") != expected_callbacks:
        errors.append("page start/finish callbacks differ from the expected UI owner trace")

    if events != []:
        errors.append("inline cache replay unexpectedly made fixture network requests")
    return errors


def validate_null(result, events, original_url, baseline=None):
    if not result.get("passed"):
        return [result.get("detail", "null-base cache instrumentation did not pass")]
    errors = []
    states = []
    blank = "about:blank"
    document = {"href": blank, "baseURI": blank, "url": blank, "origin": "null", "realmOrigin": "null",
                "text": "cold replay 世界", "imageComplete": False, "imageNaturalWidth": 0}
    for label in ("cacheNullInitial", "cacheNullWarmBack", "cacheNullRestored"):
        item = result.get(label, {})
        state = item.get("cacheState", {})
        states.append(state)
        if (item.get("document") != document or item.get("url") != blank
                or item.get("originalUrl") != original_url or item.get("callbackUrl") != blank):
            errors.append(f"{label} null-base URL, origin or payload mismatch")
        if (not isinstance(state.get("realmId"), str) or not state["realmId"]
                or not isinstance(state.get("persisted"), bool) or not isinstance(state.get("secureContext"), bool)):
            errors.append(f"{label} lost document identity or lifecycle evidence")
        if baseline is not None and state.get("secureContext") != baseline[label]["cacheState"]["secureContext"]:
            errors.append(f"{label} secure context differs from stock")
    initial, warm, cold = states
    if initial.get("persisted") is not False or cold.get("persisted") is not False:
        errors.append("fresh and cold null-base documents must report pageshow.persisted=false")
    if baseline is not None and (warm.get("persisted") is not True or warm.get("realmId") != initial.get("realmId")):
        errors.append("warm control did not establish Gecko's cached null-base realm before eviction")
    if cold.get("realmId") in (initial.get("realmId"), warm.get("realmId")):
        errors.append("cold replay reused a previous null-base realm")
    expected_entry = {"url": original_url, "originalUrl": original_url}
    if result.get("cacheNullHistory") != {"index": 0, "entries": [expected_entry] * 11}:
        errors.append("null-base replay did not return to the first of 11 inline history entries")
    callbacks = [event.get("kind") for event in result.get("callbacks", [])
                 if event.get("phase") == "cacheNullRestored" and event.get("url") == blank
                 and event.get("onUi") is True and event.get("owner") is True]
    if callbacks != ["pageStarted", "pageFinished"]:
        errors.append("cold null-base replay did not report the expected UI callback pair")
    if events:
        errors.append("null-base replay unexpectedly made a fixture request")
    return errors
