"""Single-window popup fixture and paired framework observations."""
import html
import json
import pathlib
import re
import urllib.parse

PACKAGE = "dev.geckowebview.frameworkhost"
COMPONENT = PACKAGE + "/.ProviderPopupReuseInstrumentation"
BODY = "payload=hello+world%26more"
CASES = ("link", "form", "script", "script-noopener")


def handle(handler, parsed, method):
    if parsed.path not in ("/popup-reuse-main", "/popup-reuse-target"):
        return False
    params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    if (set(params) != {"token", "case"} or any(len(v) != 1 for v in params.values())
            or not re.fullmatch(r"[a-f0-9]{32}", params["token"][0])
            or params["case"][0] not in CASES):
        handler._send(400, b"Invalid popup reuse fixture arguments")
        return True
    token, case = params["token"][0], params["case"][0]
    if method == "POST":
        try:
            length = int(handler.headers.get("Content-Length", "0"))
            if not 0 <= length <= 4096:
                raise ValueError()
            body = handler.rfile.read(length).decode("utf-8")
        except (ValueError, UnicodeError):
            handler._send(400, b"Invalid request body")
            return True
    else:
        body = ""
    with handler.server.popup_lock:
        handler.server.popup_requests.setdefault(token, []).append({
            "path": parsed.path, "case": case, "method": method, "body": body})
    target = html.escape("/popup-reuse-target?" + urllib.parse.urlencode({"token": token, "case": case}))
    if parsed.path.endswith("main") and method == "GET":
        if case == "link":
            control = '<a id="open" target="_blank" href="' + target + '">Open</a>'
        elif case == "form":
            control = ('<form action="' + target + '" method="post" target="_blank">'
                       '<input type="hidden" name="payload" value="hello world&amp;more">'
                       '<button id="open">Submit</button></form>')
        else:
            features = "noopener" if case == "script-noopener" else ""
            control = (
                f"""<button id="open" onclick="const popup=window.open('{target}','_blank','{features}'); """
                f"""sessionStorage.setItem('popupReturn-{case}',popup===null?'null':popup===window?'same':'other')">Open</button>"""
            )
        content = ("<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
                   + "<title>Popup reuse fixture</title>"
                   + "<style>#open{display:block;position:absolute;left:24px;top:24px;width:240px;height:80px}</style>"
                   + control
                   + "<script>document.getElementById('open').addEventListener('click',e=>{"
                   + "window.popupGesture={trusted:e.isTrusted,active:navigator.userActivation.isActive};"
                   + f"sessionStorage.setItem('popup-gesture-{case}',JSON.stringify(window.popupGesture));"
                   + "},true);"
                   + "requestAnimationFrame(()=>requestAnimationFrame(()=>window.fixtureReady=true));</script>")
    elif parsed.path.endswith("target"):
        content = "<!doctype html><title>Reuse target</title><p id=target>Reuse target loaded</p>"
    else:
        handler._send(405, b"Method not allowed")
        return True
    handler._send(200, content.encode(), content_type="text/html; charset=utf-8")
    return True


def validate_popup_reuse(result, requests, baseline=None):
    errors, differences = [], []
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token):
        errors.append("invalid reuse token")
    if result.get("status") != "passed":
        errors.append("reuse instrumentation did not pass")
    cases = result.get("cases", {})
    for case in CASES:
        row = cases.get(case, {})
        if row.get("defaultMultipleWindows") is not False or row.get("createCount") != 0:
            errors.append("single-window setting/callback mismatch: " + case)
        if row.get("targetLoaded") is not True or row.get("sameView") is not True:
            errors.append("target did not load in original WebView: " + case)
        if row.get("gesture") != {"trusted": True, "active": True}:
            errors.append("missing trusted active click: " + case)
        if case.startswith("script") and row.get("windowOpenReturn") not in ("null", "same", "other"):
            errors.append("missing window.open return observation: " + case)
    expected = [
        {"path": "/popup-reuse-main", "case": "link", "method": "GET", "body": ""},
        {"path": "/popup-reuse-target", "case": "link", "method": "GET", "body": ""},
        {"path": "/popup-reuse-main", "case": "form", "method": "GET", "body": ""},
        {"path": "/popup-reuse-target", "case": "form", "method": "POST", "body": BODY},
        {"path": "/popup-reuse-main", "case": "script", "method": "GET", "body": ""},
        {"path": "/popup-reuse-target", "case": "script", "method": "GET", "body": ""},
        {"path": "/popup-reuse-main", "case": "script-noopener", "method": "GET", "body": ""},
        {"path": "/popup-reuse-target", "case": "script-noopener", "method": "GET", "body": ""},
    ]
    actual = requests if isinstance(requests, list) else []
    if actual != expected:
        errors.append("reuse fixture request sequence/body mismatch")
    if baseline is not None:
        for case in CASES:
            if baseline.get("cases", {}).get(case) != cases.get(case):
                differences.append(case)
        if baseline.get("fixtureRequests") != actual:
            differences.append("fixtureRequests")
    return errors, differences


def run_popup_reuse_scenario(device, extras, out, label, fixture_server, baseline=None):
    result = device.run_instrumentation(PACKAGE, COMPONENT, extras, out, label, timeout=80)
    with fixture_server.popup_lock:
        requests = list(fixture_server.popup_requests.get(result.get("token") or "", []))
    errors, differences = validate_popup_reuse(result, requests, baseline)
    result.update(fixtureRequests=requests, reuseErrors=errors, reuseDifferences=differences,
                  checks={"popupReuse": {"passed": not errors and not differences,
                                         "errors": errors, "differences": differences}},
                  checksPassed=not errors and not differences)
    result["passed"] = bool(result.get("passed")) and not errors and not differences
    if not result["passed"]:
        result["status"] = "failed"
    pathlib.Path(out, f"{label}-result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
