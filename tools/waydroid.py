#!/usr/bin/env python3
"""Run repeatable, provider-aware checks on Waydroid; never changes provider selection."""
import argparse
import base64
import contextlib
import datetime
import hashlib
import html
import http.server
import json
import pathlib
import re
import secrets
import shlex
import socket
import struct
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
import zipfile
import zlib
import local_content_origin_fixture
import provider_popup_reuse_scenario
import provider_post_scenario
import provider_download_scenario
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parents[1]
PACKAGES = {
    "framework-host": "dev.geckowebview.frameworkhost",
    "engine-probe": "dev.geckowebview.engineprobe",
    "external-host": "dev.geckowebview.externalhost",
    "external-host-b": "dev.geckowebview.externalhostb",
}

# A navigation fixture may be held while the instrumentation thread replaces or
# destroys a WebView. The wait is deliberately finite so a broken controller can
# never strand the fixture server indefinitely.
NAVIGATION_GATE_MAX_WAIT_SECONDS = 5


def probe_log_diagnostics(log_text):
    """Return only known startup blockers found in the probe UID's logcat."""
    diagnostics = []
    patterns = (
        ("missing_access_network_state", re.compile(r"SecurityException: ConnectivityService: .*android\.permission\.ACCESS_NETWORK_STATE")),
        ("gecko_child_service_bind_failed", re.compile(r"ServiceAllocator\$BindException: Cannot connect to process")),
    )
    lines = log_text.splitlines()
    for code, pattern in patterns:
        evidence = next((line.strip() for line in lines if pattern.search(line)), None)
        if evidence:
            diagnostics.append({"code": code, "evidence": evidence})
    return diagnostics


def _timeout_output(error):
    output = []
    for value in (getattr(error, "stdout", None), getattr(error, "stderr", None)):
        if value:
            output.append(value.decode(errors="replace") if isinstance(value, bytes) else value)
    return "".join(output)


def package_permission_inventory(dump):
    sections = {"requested permissions:": "requested", "install permissions:": "install",
                "runtime permissions:": "runtime"}
    section = None
    requested = {"android.permission.INTERNET": False, "android.permission.ACCESS_NETWORK_STATE": False}
    evidence = {permission: [] for permission in requested}
    grants = {}
    for line in dump.splitlines():
        stripped = line.strip()
        if stripped.lower() in sections:
            section = sections[stripped.lower()]
            continue
        if stripped.endswith(":") and stripped.lower() not in sections:
            section = None
        for permission in requested:
            if permission not in line:
                continue
            evidence[permission].append(stripped)
            if section == "requested" and stripped == permission:
                requested[permission] = True
            grant = re.search(r"granted=(true|false)", line)
            if grant:
                grants[permission] = grant[1] == "true"
    return {"requested": requested, "granted": grants, "evidence": evidence}


def host_build_inventory(module):
    module_dir = ROOT / module
    apk = module_dir / "build/outputs/apk/debug" / f"{module}-debug.apk"
    build_file = module_dir / "build.gradle"
    build_text = build_file.read_text()
    gecko_build_lines = [line.strip() for line in build_text.splitlines()
                         if re.search(r"geckoview|org\.mozilla\.gecko", line, re.I)]
    dex_references = []
    gecko_entries = []
    with zipfile.ZipFile(apk) as archive:
        for name in archive.namelist():
            if re.search(r"gecko|xul|mozglue", name, re.I):
                gecko_entries.append(name)
            if name.endswith(".dex"):
                contents = archive.read(name)
                if b"org/mozilla/gecko" in contents or b"org.mozilla.gecko" in contents:
                    dex_references.append(name)
    return {"module": module, "applicationId": PACKAGES[module],
            "apkSha256": hashlib.sha256(apk.read_bytes()).hexdigest(),
            "buildGradle": str(build_file.relative_to(ROOT)), "geckoBuildDeclarationLines": gecko_build_lines,
            "geckoDexReferenceFiles": dex_references, "geckoNamedApkEntries": gecko_entries,
            "noGeckoCompileDependencyEvidence": not gecko_build_lines and not dex_references and not gecko_entries,
            "evidenceMethod": "module Gradle declarations and packaged APK DEX strings/entry names"}


def command(argv, *, timeout=60, check=True, binary=False):
    result = subprocess.run(argv, capture_output=True, text=not binary, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(argv)}\n{result.stderr}")
    return result


class Device:
    def __init__(self, serial=None):
        if serial is None:
            devices = command(["adb", "devices"]).stdout.splitlines()[1:]
            candidates = [line.split()[0] for line in devices if line.endswith("\tdevice")]
            if len(candidates) != 1:
                raise RuntimeError("Supply --serial; exactly one authorized ADB device is required by default")
            serial = candidates[0]
        self.serial = serial
        device = self.adb("shell", "getprop", "ro.product.device").stdout.strip()
        if not device.startswith("waydroid"):
            raise RuntimeError(f"Refusing non-Waydroid device {device!r}")
        if self.adb("shell", "getprop", "sys.boot_completed").stdout.strip() != "1":
            raise RuntimeError("Android has not completed boot")

    def adb(self, *args, **kwargs):
        if args and args[0] == "shell":
            return command(["adb", "-s", self.serial, "shell", shlex.join(args[1:])], **kwargs)
        return command(["adb", "-s", self.serial, *args], **kwargs)

    def provider(self):
        dump = self.adb("shell", "dumpsys", "webviewupdate").stdout
        match = re.search(r"Current WebView package \(name, version\): \(([^,]+), ([^)]+)\)", dump)
        if not match:
            raise RuntimeError("Cannot determine current provider")
        return {"package": match[1], "version": match[2], "dump": dump}

    def install(self, module, out):
        apk = ROOT / module / "build/outputs/apk/debug" / f"{module}-debug.apk"
        if not apk.is_file():
            raise RuntimeError(f"Build APKs first: missing {apk}")
        result = self.adb("install", "-r", "-t", str(apk), timeout=120)
        (out / f"install-{module}.txt").write_text(result.stdout + result.stderr)
        return {"module": module, "sha256": hashlib.sha256(apk.read_bytes()).hexdigest()}

    def package_dump(self, package, out):
        dump = self.adb("shell", "dumpsys", "package", package).stdout
        (out / f"package-{package}.txt").write_text(dump)
        return package_permission_inventory(dump)

    def baseline(self, out):
        keys = ["ro.build.fingerprint", "ro.build.version.release", "ro.build.version.sdk",
                "ro.product.cpu.abilist", "ro.build.type", "ro.lineage.version", "persist.sys.timezone"]
        data = {key: self.adb("shell", "getprop", key).stdout.strip() for key in keys}
        data.update(serial=self.serial, provider=self.provider(),
                    selinux=self.adb("shell", "getenforce").stdout.strip(),
                    display=self.adb("shell", "wm", "size").stdout.strip())
        (out / "baseline.json").write_text(json.dumps(data, indent=2) + "\n")
        return data


class Fixtures(http.server.BaseHTTPRequestHandler):
    @staticmethod
    def initialize_state(server):
        provider_post_scenario.initialize(server)
        provider_download_scenario.initialize(server)
        server.storage_reports = {}
        server.storage_report_condition = threading.Condition()
        server.origin_storage_reports = {}
        server.interception_probe_lock = threading.Lock()
        server.interception_probe_requests = {}
        server.cookie_probe_lock = threading.Lock()
        server.cookie_probe_requests = {}
        server.https_trust_lock = threading.Lock()
        server.https_trust_requests = {}
        server.cookie_policy_lock = threading.Lock()
        server.cookie_policy_events = {}
        server.settings_probe_lock = threading.Lock()
        server.settings_probe_requests = {}
        server.image_lifecycle_lock = threading.Lock()
        server.image_lifecycle_events = {}
        server.load_headers_lock = threading.Lock()
        server.load_headers_requests = {}
        server.load_header_status_lock = threading.Lock()
        server.load_header_status_requests = {}
        server.header_redirect_study_lock = threading.Lock()
        server.header_redirect_study_requests = {}
        server.navigation_gate_lock = threading.RLock()
        server.navigation_gates = {}
        server.navigation_disconnects = {}
        server.navigation_gate_events = []
        server.http_auth_lock = threading.Lock()
        server.http_auth_requests = {}
        server.popup_lock = threading.Lock()
        server.popup_requests = {}
        server.local_content_lock = threading.Lock()
        server.local_content_events = {}

    @staticmethod
    def gate_evidence(server):
        """Return a thread-safe JSON-ready snapshot for the run report."""
        with server.navigation_gate_lock:
            states = {}
            for token, gate in server.navigation_gates.items():
                states[token] = {key: value for key, value in gate["state"].items()
                                 if key != "responseCompleteEvent"}
            return {"gates": states, "events": [dict(event) for event in server.navigation_gate_events]}

    @staticmethod
    def disconnect_evidence(server):
        """Return retry counts and close events for failed navigation requests."""
        with server.navigation_gate_lock:
            return {"requests": {token: dict(state) for token, state in server.navigation_disconnects.items()},
                    "events": [dict(event) for event in server.navigation_gate_events
                               if event.get("event", "").startswith("disconnect-")]}

    def do_OPTIONS(self):
        parsed = urllib.parse.urlsplit(self.path)
        if not local_content_origin_fixture.handle(self, parsed):
            self.send_error(501, f"Unsupported method ({self.command!r})")

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        if provider_download_scenario.handle(self, parsed):
            return
        if parsed.path == "/android-packaged-frame-control":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token"} or len(params["token"]) != 1
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])):
                self._send(400, b"Invalid packaged frame control arguments")
                return
            token = params["token"][0]
            body = ("<!doctype html><meta charset=utf-8><title>Packaged frame network control</title>"
                    "<iframe id=frame></iframe><script>const frame=document.getElementById('frame');"
                    "addEventListener('message', e=>{if(e.source===frame.contentWindow)window.__frameReport=e.data;});"
                    f"frame.src='file:///android_asset/p07/frames/child.html?token={token}';</script>")
            self._send(200, body.encode())
            return
        if parsed.path == "/android-packaged-active-control":
            if parsed.query or parsed.fragment:
                self._send(400, b"Invalid packaged resource control arguments")
                return
            body = ("<!doctype html><meta charset='utf-8'><title>Packaged resource HTTP control</title>"
                "<style>#styleProbe { color: rgb(1, 2, 3); }</style>"
                "<link rel='stylesheet' href='file:///android_asset/p07/active/active.css'>"
                "<p id='styleProbe'>HTTP packaged resource control</p>"
                "<script src='file:///android_asset/p07/active/active.js'></script>").encode()
            self._send(200, body, content_type="text/html; charset=utf-8")
            return
        if local_content_origin_fixture.handle(self, parsed):
            return
        path = parsed.path
        local = re.fullmatch(r"/local-content/([A-Za-z0-9_-]{1,96})/(.*)", path)
        if local:
            token, resource = local.groups()
            with self.server.local_content_lock:
                self.server.local_content_events.setdefault(token, []).append({
                    "method": self.command, "path": path, "host": self.headers.get("Host"),
                    "referer": self.headers.get("Referer")})
            if resource == "base/relative.png":
                png = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c636000020000050001a5f645400000000049454e44ae426082")
                self._send(200, png, content_type="image/png")
            elif resource == "blocked-content/":
                self._send(200, b"<!doctype html><p id='unicode'>network document</p>"
                    b"<img id='relative' src='content://dev.geckowebview.frameworkhost.inlinefixtures/page/relative.png'>")
            else:
                self._send(404, b"Inline documents and history URLs must not reach the server")
            return
        if provider_popup_reuse_scenario.handle(self, parsed, "GET"):
            return
        if provider_post_scenario.handle(self, parsed, "GET"):
            return
        auth_match = re.fullmatch(r"/http-auth-(accept|cancel|retry|replace)/([a-f0-9]{32})/resource", path)
        if auth_match:
            case, token = auth_match.groups()
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if params:
                self._send(400, b"Invalid HTTP auth fixture arguments")
                return
            authorization = self.headers.get("Authorization", "")
            credential_class = "none"
            accepted = False
            if authorization.startswith("Basic "):
                try:
                    decoded = base64.b64decode(authorization[6:], validate=True).decode("utf-8")
                    if decoded == "auth-user:auth-pass":
                        credential_class, accepted = "correct", True
                    else:
                        credential_class = "other"
                except (ValueError, UnicodeDecodeError):
                    credential_class = "malformed"
            with self.server.http_auth_lock:
                self.server.http_auth_requests.setdefault(token, []).append({
                    "case": case, "credentialClass": credential_class, "accepted": accepted,
                    "path": path, "time": time.monotonic()})
            if accepted and case != "cancel":
                body = ("<!doctype html><title>HTTP auth " + case + " accepted</title>"
                        "<p>Authenticated fixture response</p>").encode()
                self._send(200, body, content_type="text/html; charset=utf-8")
                return
            realm = "fixture-" + case
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="' + realm + '"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path in ("/popup-main", "/popup-target"):
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token", "phase"} or any(len(value) != 1 for value in params.values())
                    or not re.fullmatch(r"[a-f0-9]{32}", params["token"][0])
                    or params["phase"][0] not in ("accept", "reject")):
                self._send(400, b"Invalid popup fixture arguments")
                return
            token, phase = params["token"][0], params["phase"][0]
            with self.server.popup_lock:
                self.server.popup_requests.setdefault(token, []).append({"path": path, "phase": phase})
            if path == "/popup-main":
                target = "/popup-target?" + urllib.parse.urlencode({"token": token, "phase": phase})
                body = ("<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
                    "<title>Popup fixture</title><button id=open style='position:absolute;left:24px;top:24px;width:240px;height:80px'>"
                    "Open window</button>"
                    "<script>window.popupMessage=null;window.popupSourceOk=false;"
                    "requestAnimationFrame(()=>requestAnimationFrame(()=>{window.popupPainted=true;}));"
                    "const openPopup=event=>{window.trustedClick=event.isTrusted;window.popupActivation=navigator.userActivation.isActive;"
                    "window.popupRef=window.open('" + target + "','fixture-popup');"
                    "window.openResult=window.popupRef===null?'null':'opened';};"
                    "const button=document.getElementById('open');button.addEventListener('click',openPopup);"
                    "button.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();openPopup(event);}});"
                    "addEventListener('message',e=>{if(e.origin===location.origin&&e.source===window.popupRef){"
                    "window.popupMessage=e.data;window.popupSourceOk=true;}});</script>").encode()
                self._send(200, body, content_type="text/html; charset=utf-8")
            else:
                body = ("<!doctype html><title>Popup target</title><script>"
                    "let storage=false;"
                    "try{localStorage.setItem('popup-fixture','ready');storage=localStorage.getItem('popup-fixture')==='ready';"
                    "localStorage.removeItem('popup-fixture');}catch{}"
                    "if(window.opener){window.opener.postMessage({token:" + json.dumps(token)
                    + ",href:location.href,storage},location.origin);}"
                    "setTimeout(()=>window.close(),350);</script><p>Popup target loaded</p>").encode()
                self._send(200, body, content_type="text/html; charset=utf-8")
            return
        if path in ("/image-lifecycle", "/image-lifecycle-image", "/image-lifecycle-phase"):
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            expected = ({"token", "css"} if "css" in params else {"token"}) if path == "/image-lifecycle" else {"token", "case"}
            if (set(params) != expected or any(len(v) != 1 for v in params.values())
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])
                    or ("css" in params and params["css"] != ["1"])
                    or ("case" in params and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", params["case"][0]))):
                self._send(400, b"Invalid image lifecycle arguments")
                return
            token = params["token"][0]
            with self.server.image_lifecycle_lock:
                self.server.image_lifecycle_events.setdefault(token, []).append({
                    "path": path, "case": params.get("case", [None])[0], "time": time.monotonic()})
            if path == "/image-lifecycle":
                body = (pathlib.Path(__file__).resolve().parent / "fixtures/image-lifecycle.html").read_bytes()
                if params.get("css") == ["1"]:
                    image_url = "/image-lifecycle-image?token=" + token + "&amp;case=css-initial"
                    body += ('<div id="css-initial" style="width:20px;height:20px;background-image:url(&quot;' + image_url + '&quot;)"></div>').encode()
                self._send(200, body, content_type="text/html; charset=utf-8")
            elif path == "/image-lifecycle-image":
                gif = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x01L\x00;"
                self._send(200, gif, content_type="image/gif")
            else:
                self._send(200, b"recorded", content_type="text/plain")
            return
        if path == "/header-redirect-study":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token", "case", "route", "hop"} or any(len(value) != 1 for value in params.values())
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])
                    or params["case"][0] not in ("xprobe", "authorization", "cookie", "referer", "referersame", "useragent", "combined", "accept", "acceptlanguage", "xsecond", "xempty")
                    or params["route"][0] not in ("same", "cross", "chain", "httpssame", "httpsport", "scheme", "schemeback") or params["hop"][0] not in ("start", "middle", "final")
                    or (params["route"][0] == "chain" and params["case"][0] not in ("combined", "referersame"))
                    or (params["route"][0] not in ("chain", "httpsport") and params["hop"][0] == "middle")):
                self._send(400, b"Invalid header redirect study arguments")
                return
            token, case, route, hop = (params[key][0] for key in ("token", "case", "route", "hop"))
            transport = "https" if isinstance(self.connection, ssl.SSLSocket) else "http"
            with self.server.header_redirect_study_lock:
                self.server.header_redirect_study_requests.setdefault(token, []).append({
                    "path": path, "case": case, "route": route, "hop": hop, "scheme": transport,
                    "method": self.command,
                    "headers": list(self.headers.raw_items()), "time": time.monotonic()})
            if hop in ("start", "middle"):
                next_hop = "middle" if route in ("chain", "httpsport") and hop == "start" else "final"
                query = urllib.parse.urlencode({"token": token, "case": case, "route": route, "hop": next_hop})
                hostname = "localhost" if route in ("cross", "httpssame", "httpsport", "scheme", "schemeback") or (route == "chain" and hop == "start") else "127.0.0.1"
                scheme = "https" if route in ("httpssame", "httpsport", "scheme") else "http"
                port_field = "header_redirect_" + scheme + "_port"
                if route == "httpsport" and next_hop == "middle":
                    port_field = "header_redirect_https_alt_port"
                port = getattr(self.server, port_field, self.server.server_port)
                self.send_response(302)
                self.send_header("Location", f"{scheme}://{hostname}:{port}/header-redirect-study?{query}")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                echo = html.escape(json.dumps({"method": self.command, "headers": list(self.headers.raw_items())}))
                self._send(200, f"<!doctype html><title>Header redirect {route} {case}</title><pre>{echo}</pre>".encode())
            return
        if path == "/load-headers":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token", "case"} or any(len(value) != 1 for value in params.values())
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])
                    or params["case"][0] not in ("custom", "sibling", "next", "redirect", "redirect-final")):
                self._send(400, b"Invalid load headers fixture arguments")
                return
            token, case = params["token"][0], params["case"][0]
            with self.server.load_headers_lock:
                self.server.load_headers_requests.setdefault(token, []).append({
                    "path": path, "case": case, "method": self.command,
                    "headers": list(self.headers.raw_items()), "time": time.monotonic()})
            if case == "redirect":
                query = urllib.parse.urlencode({"token": token, "case": "redirect-final"})
                self.send_response(302)
                self.send_header("Location", "/load-headers?" + query)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                echo = html.escape(json.dumps({"method": self.command, "headers": list(self.headers.raw_items())}))
                self._send(200, f"<!doctype html><title>Headers {case}</title><pre id='headers'>{echo}</pre>".encode())
            return
        if path == "/load-header-image":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token", "hop"} or any(len(value) != 1 for value in params.values())
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])
                    or params["hop"][0] not in ("main", "start", "final")):
                self._send(400, b"Invalid load header image arguments")
                return
            token, hop = params["token"][0], params["hop"][0]
            response_status = 302 if hop == "start" else 200
            with self.server.load_headers_lock:
                self.server.load_headers_requests.setdefault(token, []).append({
                    "path": path, "case": "image-" + hop, "hop": hop, "method": self.command,
                    "responseStatus": response_status, "host": self.headers.get("Host"),
                    "headers": list(self.headers.raw_items())})
            if hop == "start":
                query = urllib.parse.urlencode({"token": token, "hop": "final"})
                self.send_response(response_status)
                self.send_header("Location", "/load-header-image?" + query)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif hop == "final":
                png = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c636000020000050001a5f645400000000049454e44ae426082")
                self._send(200, png, content_type="image/png")
            else:
                echo = html.escape(json.dumps({"method": self.command, "headers": list(self.headers.raw_items())}))
                image = html.escape("/load-header-image?" + urllib.parse.urlencode({"token": token, "hop": "start"}), quote=True)
                body = ("<!doctype html><title>Header image redirect</title><pre id='headers'>" + echo
                    + "</pre><img id='redirected' src='" + image + "'>").encode()
                self._send(200, body, content_type="text/html; charset=utf-8")
            return
        if path == "/load-header-worker":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token", "hop"} or any(len(value) != 1 for value in params.values())
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])
                    or params["hop"][0] not in ("main", "script", "start", "final")):
                self._send(400, b"Invalid load header worker arguments")
                return
            token, hop = params["token"][0], params["hop"][0]
            response_status = 302 if hop == "start" else 200
            with self.server.load_headers_lock:
                self.server.load_headers_requests.setdefault(token, []).append({
                    "path": path, "case": "worker-" + hop, "hop": hop, "method": self.command,
                    "responseStatus": response_status, "host": self.headers.get("Host"),
                    "headers": list(self.headers.raw_items())})
            if hop == "start":
                query = urllib.parse.urlencode({"token": token, "hop": "final"})
                self.send_response(response_status)
                self.send_header("Location", "/load-header-worker?" + query)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif hop == "final":
                self._send(200, "worker redirect 世界".encode("utf-8"), content_type="text/plain; charset=utf-8")
            elif hop == "script":
                query = urllib.parse.urlencode({"token": token, "hop": "start"})
                script = ("fetch('/load-header-worker?" + query + "').then(r=>r.text())"
                    ".then(value=>postMessage(value)).catch(()=>postMessage('worker fetch failed'));")
                self._send(200, script.encode("utf-8"), content_type="application/javascript; charset=utf-8")
            else:
                echo = html.escape(json.dumps({"method": self.command, "headers": list(self.headers.raw_items())}))
                script = json.dumps("/load-header-worker?" + urllib.parse.urlencode({"token": token, "hop": "script"}))
                body = ("<!doctype html><title>Header worker redirect</title><pre id='headers'>" + echo
                    + "</pre><script>window.workerResult={done:false};const w=new Worker(" + script
                    + ");w.onmessage=e=>window.workerResult={done:true,body:e.data};"
                    + "w.onerror=()=>window.workerResult={done:true,body:'worker script failed'};</script>").encode()
                self._send(200, body, content_type="text/html; charset=utf-8")
            return
        service_worker_header = re.fullmatch(r"/load-header-sw/([A-Za-z0-9_-]{1,96})/(setup|sw\.js|main|report|final)", path)
        if service_worker_header:
            token, hop = service_worker_header.groups()
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if hop == "report":
                valid = (set(params) == {"token", "event", "header"} and params["token"] == [token]
                         and params["event"] == ["fetch-main"] and len(params["header"]) == 1
                         and len(params["header"][0]) <= 256)
            else:
                valid = params == {"token": [token]}
            if not valid:
                self._send(400, b"Invalid service worker redirect arguments")
                return
            with self.server.load_headers_lock:
                self.server.load_headers_requests.setdefault(token, []).append({
                    "path": path, "case": "service-worker-" + hop, "hop": hop, "method": self.command,
                    "host": self.headers.get("Host"), "headers": list(self.headers.raw_items())})
            if hop == "sw.js":
                script = ("self.addEventListener('install',e=>self.skipWaiting());"
                    "self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));"
                    "self.addEventListener('fetch',e=>{const u=new URL(e.request.url);"
                    "if(u.pathname.endsWith('/main')){e.respondWith((async()=>{"
                    "const h=e.request.headers.get('X-Probe-Header')||'';"
                    "await fetch('report?token=" + token + "&event=fetch-main&header='+encodeURIComponent(h),{cache:'no-store'});"
                    "return Response.redirect('final?token=" + token + "',302);})());}});")
                self._send(200, script.encode(), content_type="application/javascript; charset=utf-8")
            elif hop == "setup":
                script_url = "/load-header-sw/" + token + "/sw.js?token=" + token
                scope = "/load-header-sw/" + token + "/"
                body = ("<!doctype html><meta charset=utf-8><title>Service worker setup</title><script>"
                    "window.swReady=false;const ready=()=>{if(navigator.serviceWorker.controller)window.swReady=true};"
                    "navigator.serviceWorker.addEventListener('controllerchange',ready);"
                    "navigator.serviceWorker.register(" + json.dumps(script_url) + ",{scope:" + json.dumps(scope) + "})"
                    ".then(()=>navigator.serviceWorker.ready).then(ready).catch(e=>document.title='SW setup failed '+e);"
                    "</script>").encode()
                self._send(200, body, content_type="text/html; charset=utf-8")
            elif hop == "report":
                event_name, observed_header = params["event"][0], params["header"][0]
                with self.server.load_headers_lock:
                    self.server.load_headers_requests[token].append({
                        "path": path, "case": "service-worker-fetch-event", "event": event_name,
                        "observedHeader": observed_header, "method": self.command,
                        "host": self.headers.get("Host"), "headers": list(self.headers.raw_items())})
                self._send(200, b"recorded", content_type="text/plain; charset=utf-8")
            elif hop == "main":
                body = b"<!doctype html><title>Uncontrolled service worker target</title><p>service-worker-not-controlled</p>"
                self._send(200, body, content_type="text/html; charset=utf-8")
            elif hop == "final":
                body = b"<!doctype html><meta charset=utf-8><title>Service worker redirect final</title><p id='sw-final'>service-worker-redirect-final</p>"
                self._send(200, body, content_type="text/html; charset=utf-8")
            return
        if path == "/load-header-status":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token", "case", "status", "hop"}
                    or any(len(value) != 1 for value in params.values())
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])
                    or params["case"][0] not in ("xprobe", "xempty")
                    or params["status"][0] not in ("301", "303", "307", "308")
                    or params["hop"][0] not in ("start", "final")):
                self._send(400, b"Invalid load header status fixture arguments")
                return
            token, case, status, hop = (params[key][0] for key in ("token", "case", "status", "hop"))
            response_status = int(status) if hop == "start" else 200
            with self.server.load_header_status_lock:
                self.server.load_header_status_requests.setdefault(token, []).append({
                    "path": path, "case": case, "status": int(status), "hop": hop, "method": self.command,
                    "responseStatus": response_status, "host": self.headers.get("Host"),
                    "headers": list(self.headers.raw_items())})
            if hop == "start":
                query = urllib.parse.urlencode({"token": token, "case": case, "status": status, "hop": "final"})
                self.send_response(response_status)
                self.send_header("Location", "/load-header-status?" + query)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                echo = html.escape(json.dumps({"method": self.command, "headers": list(self.headers.raw_items())}))
                self._send(200, f"<!doctype html><title>Header status {status} {case}</title><pre id='headers'>{echo}</pre>".encode())
            return
        if path == "/settings-phase":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token", "phase"} or any(len(value) != 1 for value in params.values())
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])
                    or params["phase"][0] not in ("disabled-complete", "reenabling", "reenabled-complete")):
                self._send(400, b"Invalid settings phase arguments")
                return
            with self.server.settings_probe_lock:
                self.server.settings_probe_requests.setdefault(params["token"][0], []).append({
                    "path": path, "phase": params["phase"][0], "time": time.monotonic()})
            self._send(200, b"recorded", content_type="text/plain")
            return
        if path in ("/settings-image-a", "/settings-image-b", "/settings-image-c"):
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token"} or len(params["token"]) != 1
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])):
                self._send(400, b"Invalid settings fixture token")
                return
            token = params["token"][0]
            with self.server.settings_probe_lock:
                self.server.settings_probe_requests.setdefault(token, []).append({"path": path, "time": time.monotonic()})
            gif = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x01L\x00;"
            self._send(200, gif, content_type="image/gif")
            return
        if path == "/history":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token", "entry"} or any(len(value) != 1 for value in params.values())
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])
                    or params["entry"][0] not in ("A", "B", "C", "D", "E")):
                self._send(400, b"Invalid history fixture arguments")
                return
            entry = params["entry"][0]
            self._send(200, f"<!doctype html><title>History {entry}</title><body>History {entry}</body>".encode())
            return
        if path == "/history-icon":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token", "entry", "marker"} or any(len(value) != 1 for value in params.values())
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])
                    or params["entry"][0] not in ("A", "B", "none")
                    or params["marker"][0] != "history-favicon"):
                self._send(400, b"Invalid history icon fixture arguments")
                return
            token, entry = params["token"][0], params["entry"][0]
            icon = (f"<link rel='icon' type='image/png' href='/history-icon-asset?token={token}"
                    f"&amp;entry={entry}&amp;marker=history-favicon'>" if entry != "none" else "")
            body = (f"<!doctype html><html><head><title>History icon {entry}</title>{icon}</head>"
                    f"<body data-marker='history-favicon'>History icon {entry}</body></html>").encode()
            self._send(200, body)
            return
        if path == "/history-icon-asset":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token", "entry", "marker"} or any(len(value) != 1 for value in params.values())
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])
                    or params["entry"][0] not in ("A", "B")
                    or params["marker"][0] != "history-favicon"):
                self._send(400, b"Invalid history icon asset arguments")
                return
            red, green, blue = ((230, 30, 30) if params["entry"][0] == "A" else (20, 190, 50))
            def chunk(kind, data):
                return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
            scanline = b"\x00" + bytes((red, green, blue)) * 16
            png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0))
                   + chunk(b"IDAT", zlib.compress(scanline * 16)) + chunk(b"IEND", b""))
            self._send(200, png, content_type="image/png")
            return
        if path == "/saved-state-presentation":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token", "entry"} or any(len(value) != 1 for value in params.values())
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])
                    or params["entry"][0] not in ("A", "B", "C")):
                self._send(400, b"Invalid saved-state presentation arguments")
                return
            entry = params["entry"][0]
            body = ("<!doctype html><meta charset=utf-8><title>Presentation " + entry + "</title>"
                    + "<style>body{min-height:1800px}label{position:fixed;top:50%;left:50%;"
                    + "transform:translate(-50%,-50%)}input{width:240px;height:48px}</style>"
                    + ("<label>Note <input id=note name=note type=text></label>" if entry == "B" else "")
                    + "<p>Saved state presentation fixture " + entry + "</p>"
                    + "<script>document.getElementById('note')?.addEventListener('click', e => {"
                    + "if(e.isTrusted) window.noteTapped = true; });"
                    + "requestAnimationFrame(() => requestAnimationFrame(() => window.notePainted = true));</script>")
            self._send(200, body.encode("utf-8"))
            return
        if path in ("/interception-lifecycle", "/interception-sw.js", "/interception-fail", "/interception-pending", "/interception-shared", "/sw-synthetic", "/sw-network-fallback", "/sw-app-override"):
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token"} or len(params["token"]) != 1
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])):
                self._send(400, b"Invalid interception lifecycle token")
                return
            token = params["token"][0]
            with self.server.interception_probe_lock:
                self.server.interception_probe_requests.setdefault(token, []).append({"path": path, "time": time.monotonic()})
            if path == "/interception-lifecycle":
                self._send(200, b"<!doctype html><title>Interception lifecycle</title><body>Ready</body>")
            elif path == "/sw-network-fallback":
                self._send(200, b"network-fallback-marker", content_type="text/plain")
            elif path == "/interception-sw.js":
                body = ("self.addEventListener('install',e=>e.waitUntil(self.skipWaiting()));"
                        "self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));"
                        "self.addEventListener('fetch',e=>{if(new URL(e.request.url).pathname==='/sw-synthetic')"
                        "e.respondWith(new Response('service-worker-marker',{headers:{'Content-Type':'text/plain'}}))});").encode()
                self._send(200, body, content_type="application/javascript; charset=utf-8")
            else:
                self._send(404, b"Interception or service worker must supply this response")
            return
        if path == "/cookie-policy-set-response":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token", "phase"} or any(len(values) != 1 for values in params.values())
                    or not re.fullmatch(r"[0-9a-f]{32}", params["token"][0])
                    or params["phase"][0] not in ("enabled", "disabled", "reenabled")):
                self._send(400, b"Invalid cookie response fixture arguments")
                return
            token, phase = params["token"][0], params["phase"][0]
            with self.server.cookie_probe_lock:
                self.server.cookie_probe_requests.setdefault(token, []).append({"path": path, "phase": phase,
                    "cookie": self.headers.get("Cookie", "")})
            self.send_response(200)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Set-Cookie", f"p{token}_response_{phase}=written; Path=/; SameSite=Lax")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path in ("/cookie-policy-top", "/cookie-policy-frame", "/cookie-policy-echo",
                    "/cookie-chips-top", "/cookie-chips-frame", "/cookie-chips-echo"):
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token", "view"} or len(params["token"]) != 1 or len(params["view"]) != 1
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])
                    or params["view"][0] not in ("allow", "block")):
                self._send(400, b"Invalid cookie policy fixture arguments")
                return
            token, view = params["token"][0], params["view"][0]
            route, kind = path.rsplit("-", 1)
            chips = route == "/cookie-chips"
            is_tls = bool(getattr(self.server, "cookie_policy_tls", False))
            top_tls = bool(getattr(self.server, "cookie_policy_top_tls", False))
            if is_tls != (top_tls if kind == "top" else True):
                self._send(400, b"Wrong listener for cookie policy fixture route")
                return
            host = self.headers.get("Host", "")
            expected_host = getattr(self.server, "cookie_policy_top_host", "127.0.0.1:") if kind == "top" else "localhost:"
            if not host.startswith(expected_host):
                self._send(400, b"Wrong host for cookie policy fixture route")
                return
            with self.server.cookie_policy_lock:
                self.server.cookie_policy_events.setdefault(token, []).append({"path": path, "view": view,
                    "host": host, "cookie": self.headers.get("Cookie", "")})
            query = urllib.parse.urlencode({"token": token, "view": view})
            if kind == "top":
                https_port = getattr(self.server, "cookie_policy_https_port", None)
                if not isinstance(https_port, int) or not 1 <= https_port <= 65535:
                    self._send(503, b"HTTPS cookie policy fixture is not configured")
                    return
                frame_origin = "https://localhost:" + str(https_port)
                observation = "window.chipsResult" if chips else "window.thirdPartyResult"
                body = ("<!doctype html><title>Cookie policy top</title><script>" + observation + "={done:false};"
                        "window.addEventListener('message',e=>{if(e.source===document.querySelector('iframe').contentWindow&&e.origin===" + json.dumps(frame_origin)
                        + "&&e.data&&e.data.token===" + json.dumps(token) + "&&e.data.view===" + json.dumps(view)
                        + ")" + observation + "=e.data});"
                        + "window.cookiePolicyProbe=(step)=>{" + observation + "={done:false};document.querySelector('iframe').contentWindow.postMessage({token:"
                        + json.dumps(token) + ",view:" + json.dumps(view) + ",step}," + json.dumps(frame_origin) + ")};</script><iframe src='" + frame_origin
                        + route + "-frame?" + query + "'></iframe>").encode()
                self._send(200, body)
            elif kind == "frame":
                config = json.dumps({"token": token, "view": view})
                echo = json.dumps(route + "-echo?" + query)
                attributes = "; Path=/; SameSite=None; Secure" + ("; Partitioned" if chips else "")
                server_name = f"p{token}_{'chips' if chips else 'set'}_{view}"
                js_prefix = f"p{token}_{'chips_js' if chips else 'js'}_{view}_"
                cleanup = ("finally{for(const name of [" + json.dumps(server_name) + ",jsName])"
                           "document.cookie=name+'=; Max-Age=0'+attrs;}") if chips else ""
                script = ("<!doctype html><title>Cookie policy frame</title><script>const c=" + config
                          + ";const parentOrigin=new URL(document.referrer).origin;"
                          + "const attrs=" + json.dumps(attributes) + ";"
                          + "async function probe(step){let before='',after='',network='',error=null;"
                          + "const jsName=" + json.dumps(js_prefix) + "+step;try{before=document.cookie;"
                          + "document.cookie=jsName+'=written'+attrs;"
                          + "after=document.cookie;let r=await fetch(" + echo + ",{cache:'no-store'});network=(await r.json()).cookie;"
                          + "}catch(e){error=String(e)}" + cleanup + "parent.postMessage({done:true,token:c.token,view:c.view,step,"
                          + "origin:location.origin,before,after,network,error},parentOrigin)}"
                          + "addEventListener('message',e=>{if(e.source===parent&&e.origin===parentOrigin&&e.data&&e.data.token===c.token&&e.data.view===c.view&&['blockedLive','reenabledLive'].includes(e.data.step))probe(e.data.step)});"
                          + "probe('initial');</script>")
                body = script.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Set-Cookie", server_name + ("=server" if chips else "=written") + attributes)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers(); self.wfile.write(body)
            else:
                self._send(200, json.dumps({"cookie": self.headers.get("Cookie", "")}).encode(), content_type="application/json")
            return
        if path in ("/cleartext-policy-redirect", "/cleartext-policy-page", "/cleartext-policy-worker", "/https-trust-redirect"):
            self._host_network_policy_fixture(parsed)
            return
        if path in ("/cookie-probe", "/cookie-probe-image", "/cookie-echo", "/cookie-synthetic"):
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token"} or len(params["token"]) != 1
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])):
                self._send(400, b"Invalid cookie probe token")
                return
            token = params["token"][0]
            with self.server.cookie_probe_lock:
                self.server.cookie_probe_requests.setdefault(token, []).append({"path": path, "cookie": self.headers.get("Cookie", "")})
            if path == "/cookie-synthetic":
                self._send(404, b"Cookie API channels must never reach the network")
            elif path == "/cookie-probe-image":
                gif = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x00\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
                self._send(200, gif, content_type="image/gif")
            elif path == "/cookie-echo":
                self._send(200, json.dumps({"cookie": self.headers.get("Cookie", "")}).encode(), content_type="application/json")
            else:
                script = ("<!doctype html><script>fetch('/cookie-echo?token=" + token + "').then(r=>r.json())"
                          ".then(v=>{window.cookieProbeEcho=v;document.title='Cookie probe done'})"
                          ".catch(e=>{window.cookieProbeError=String(e);document.title='Cookie probe error'});</script>")
                self._send(200, script.encode())
            return
        if path in ("/java-interface-main", "/java-interface-frame"):
            self._java_interface_fixture(parsed)
            return
        if path in ("/routing-main", "/routing-frame", "/routing-fetch", "/routing-redirect", "/routing-final"):
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token"} or len(params["token"]) != 1
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])):
                self._send(400, b"Invalid routing fixture token")
                return
            token = params["token"][0]
            query = urllib.parse.urlencode({"token": token})
            if path == "/routing-redirect":
                self.send_response(302)
                self.send_header("Location", "/routing-final?" + query)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif path in ("/routing-fetch", "/routing-final"):
                self._send(200, json.dumps({"token": token, "path": path}).encode(), content_type="application/json")
            elif path == "/routing-frame":
                self._send(200, ("<!doctype html><script>parent.postMessage({kind:'routingFrame',token:"
                                 + json.dumps(token) + "},'*');</script>").encode())
            else:
                body = """<!doctype html><title>Routing pending</title><script>
const token=TOKEN;
window.routingDone=false;
const frame=new Promise(resolve=>addEventListener('message',e=>{
  if(e.data&&e.data.kind==='routingFrame'&&e.data.token===token)resolve();
}));
const headers={'X-Routing-Token':token};
Promise.all([frame,fetch('/routing-fetch?token='+token,{headers}).then(r=>r.json()),
  fetch('/routing-redirect?token='+token,{headers}).then(r=>r.json())]).then(values=>{
  if(values.slice(1).some(value=>value.token!==token))throw Error('Wrong token');
  window.routingDone=true;document.title='Routing done';
}).catch(e=>{window.routingError=String(e);document.title='Routing error';});
</script><iframe src='/routing-frame?QUERY'></iframe>""".replace("TOKEN", json.dumps(token)).replace("QUERY", query)
                self._send(200, body.encode())
            return
        if path in ("/interception-probe", "/probe-intercepted.js", "/probe-fallthrough.js", "/probe-synthetic-main", "/probe-binary", "/probe-binary-cancel", "/probe-metadata"):
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if set(params) != {"token"} or len(params["token"]) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0]):
                self._send(400, b"Invalid interception probe token")
                return
            token = params["token"][0]
            with self.server.interception_probe_lock:
                self.server.interception_probe_requests.setdefault(token, []).append({"path": path, "time": time.monotonic()})
            if path == "/interception-probe":
                query = urllib.parse.urlencode({"token": token})
                self._send(200, ("<!doctype html><title>Interception probe</title><script src='/probe-intercepted.js?" + query + "'></script><script src='/probe-fallthrough.js?" + query + "'></script>").encode())
            elif path == "/probe-fallthrough.js":
                self._send(200, b"window.fallthrough=91;", content_type="application/javascript; charset=utf-8")
            else:
                self._send(404, b"Interception must supply this response; no network payload exists")
            return
        if path == "/javascript-page":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if params not in ({}, {"csp": ["1"]}):
                self._send(400, b"Invalid JavaScript fixture parameters")
                return
            body = ("<!doctype html><title>JavaScript pending</title><body id='marker'>Page global fixture"
                    "<iframe src='/javascript-frame'></iframe><script src='/javascript-page.js'></script></body>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            if params:
                self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; frame-src 'self'; connect-src 'self'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/javascript-page.js":
            self._send(200, b"let lexicalFixture=19; window.fixture='fixture'; window.pageGlobal=41; window.pageOnly=41; window.cspEvalBlocked=false; try { window.eval('window.pageEvalRan=true'); } catch(e) { window.cspEvalBlocked=e.name==='EvalError'; } document.title='JavaScript fixture';", content_type="application/javascript; charset=utf-8")
            return
        if path == "/javascript-frame":
            self._send(200, b"<!doctype html><title>Frame fixture</title><script src='/javascript-frame.js'></script>")
            return
        if path == "/javascript-frame.js":
            self._send(200, b"window.frameGlobal=733;", content_type="application/javascript; charset=utf-8")
            return
        if path == "/storage-origin":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if set(params) not in ({"runId", "step", "token"}, {"runId", "step", "token", "persist"}) or any(len(v) != 1 for v in params.values()):
                self._send(400, b"Invalid origin storage parameters")
                return
            run_id, step, token = (params[k][0] for k in ("runId", "step", "token"))
            if (step not in ("seedA", "seedB", "verifyA", "verifyB", "rewriteA")
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", run_id)
                    or not run_id.endswith("-" + step)
                    or token != run_id[:-(len(step) + 1)] + "-" + step[-1]
                    or ("persist" in params and (params["persist"] != ["1"] or not step.startswith("seed")))):
                self._send(400, b"Invalid origin storage parameters")
                return
            config = json.dumps({"runId": run_id, "step": step, "token": token, "persist": "persist" in params})
            script = """<!doctype html><title>Origin storage pending</title><script>
const config = CONFIG;
(async () => {
  let db, before = null, after = null, cookieBefore = null, cookieAfter = null;
  let matches = false, errorString = null;
  const name = 'origin_storage_' + config.token;
  const readCookie = () => {
    const entry = document.cookie.split('; ').find(item => item.startsWith(name + '='));
    return entry === undefined ? null : entry.slice(name.length + 1);
  };
  const seed = config.step.startsWith('seed');
  try {
    cookieBefore = readCookie();
    if (seed) document.cookie = name + '=' + config.token + '; Max-Age=86400; Path=/; SameSite=Lax';
    cookieAfter = readCookie();
    db = await new Promise((resolve, reject) => {
      const r = indexedDB.open('provider-origin-storage-fixture', 1);
      r.onupgradeneeded = () => r.result.createObjectStore('values');
      r.onsuccess = () => resolve(r.result);
      r.onerror = () => reject(r.error);
      r.onblocked = () => reject(new Error('database blocked'));
    });
    const read = () => new Promise((resolve, reject) => {
      const tx = db.transaction('values', 'readonly');
      const r = tx.objectStore('values').get(config.token);
      let value = null;
      r.onsuccess = () => { value = r.result ?? null; };
      tx.oncomplete = () => resolve(value);
      tx.onabort = tx.onerror = () => reject(tx.error);
    });
    before = await read();
    if (seed || config.step === 'rewriteA') {
      await new Promise((resolve, reject) => {
        const tx = db.transaction('values', 'readwrite');
        tx.objectStore('values').put(config.token, config.token);
        tx.oncomplete = resolve;
        tx.onabort = tx.onerror = () => reject(tx.error);
      });
    }
    after = await read();
    const expectedBefore = config.step === 'verifyB' || (seed && config.persist) ? config.token : null;
    const expectedAfter = config.step === 'verifyA' ? null : config.token;
    const cookieMatches = seed && config.persist
      ? (cookieBefore === null || cookieBefore === config.token)
      : cookieBefore === (seed ? null : config.token);
    matches = before === expectedBefore && after === expectedAfter &&
      cookieMatches && cookieAfter === config.token;
  } catch (error) { errorString = String(error).slice(0, 512); }
  finally { if (db) db.close(); }
  const report = {runId: config.runId, step: config.step, origin: location.origin,
    idbBefore: before, idbAfter: after, cookieBefore, cookieAfter, matches};
  if (errorString !== null) report.errorString = errorString;
  try {
    const response = await fetch('/storage-origin/report?runId=' + encodeURIComponent(config.runId), {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(report)
    });
    document.title = 'ORIGIN_STORAGE:' + config.step + ':' + (response.ok && matches ? 'PASS' : 'FAIL');
  } catch (error) { document.title = 'ORIGIN_STORAGE:' + config.step + ':FAIL'; }
})();
</script>""".replace("CONFIG", config)
            self._send(200, script.encode())
            return
        if path == "/storage":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"runId", "phase", "token"}
                    or any(len(v) != 1 for v in params.values())):
                self._send(400, b"Invalid storage parameters")
                return
            run_id, phase, token = (params[k][0] for k in ("runId", "phase", "token"))
            if (phase not in ("seed", "verify", "clear", "usable")
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", run_id)
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", token)
                    or not run_id.endswith("-" + phase)
                    or token != run_id[:-(len(phase) + 1)] + "-storage"):
                self._send(400, b"Invalid storage parameters")
                return
            config = json.dumps({"runId": run_id, "phase": phase, "token": token})
            body = """<!doctype html><title>Storage pending</title><script>
const config = CONFIG;
async function run() {
  let db, before = null, after = null, matches = false, errorString = null;
  let cookieBefore = null, cookieAfter = null;
  const cookieName = 'provider_storage_' + config.token;
  const readCookie = () => {
    const entry = document.cookie.split('; ').find(item => item.startsWith(cookieName + '='));
    return entry === undefined ? null : entry.slice(cookieName.length + 1);
  };
  try {
    cookieBefore = readCookie();
    if (config.phase === 'clear') {
      document.cookie = cookieName + '=' + config.token + '; Max-Age=86400; Path=/; SameSite=Lax';
    }
    cookieAfter = readCookie();
    db = await new Promise((resolve, reject) => {
      const request = indexedDB.open('provider-storage-fixture', 1);
      request.onupgradeneeded = () => request.result.createObjectStore('values');
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
      request.onblocked = () => reject(new Error('database blocked'));
    });
    const read = () => new Promise((resolve, reject) => {
      const tx = db.transaction('values', 'readonly');
      const request = tx.objectStore('values').get(config.token);
      let value;
      request.onsuccess = () => { value = request.result ?? null; };
      tx.oncomplete = () => resolve(value);
      tx.onerror = tx.onabort = () => reject(tx.error);
    });
    before = await read();
    if (config.phase === 'seed' || config.phase === 'clear' || config.phase === 'usable') {
      await new Promise((resolve, reject) => {
        const tx = db.transaction('values', 'readwrite');
        tx.objectStore('values').put(config.token, config.token);
        tx.oncomplete = resolve;
        tx.onerror = tx.onabort = () => reject(tx.error);
      });
    }
    after = await read();
    const expectedBefore = config.phase === 'verify' ? config.token : null;
    const expectedCookieBefore = config.phase === 'usable' ? config.token : null;
    const expectedCookieAfter = (config.phase === 'clear' || config.phase === 'usable') ? config.token : null;
    matches = before === expectedBefore && after === config.token &&
              cookieBefore === expectedCookieBefore && cookieAfter === expectedCookieAfter;
  } catch (error) { matches = false; errorString = String(error).slice(0, 512); }
  finally { if (db) db.close(); }
  const report = {runId: config.runId, phase: config.phase, origin: location.origin,
                  idbBefore: before, idbAfter: after, cookieBefore, cookieAfter, matches};
  if (errorString !== null) report.errorString = errorString;
  try {
    const response = await fetch('/storage/report?runId=' + encodeURIComponent(config.runId), {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(report)
    });
    document.title = 'STORAGE:' + config.phase + ':' + (response.ok && matches ? 'PASS' : 'FAIL');
  } catch (error) { document.title = 'STORAGE:' + config.phase + ':FAIL'; }
}
run();
</script>""".replace("CONFIG", config)
            self._send(200, body.encode())
            return
        navigation_pages = {
            "/navigation/a": ("Navigation A", "navigation-marker-a"),
            "/navigation/b": ("Navigation B", "navigation-marker-b"),
            "/navigation/c": ("Navigation C", "navigation-marker-c"),
        }
        navigation_redirects = {
            "/navigation/redirect": "/navigation/b",
            "/navigation/redirect-chain": f"http://localhost:{self.server.server_port}/navigation/redirect-chain-hop",
            "/navigation/redirect-chain-hop": "/navigation/c",
        }
        if path in navigation_redirects:
            self.send_response(302)
            self.send_header("Location", navigation_redirects[path])
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/navigation/gated":
            token = urllib.parse.parse_qs(parsed.query).get("token", [""])[0]
            gate = self._navigation_gate(token)
            if gate is None:
                self._send(400, b"Missing or invalid gate token")
                return
            lock = self.server.navigation_gate_lock
            with lock:
                if token in self.server.navigation_gates:
                    self.server.navigation_gate_events.append({"token": token, "event": "duplicate", "time": time.monotonic()})
                    self._send(409, b"Gate token already used")
                    return
                state = {"token": token, "arrived": True, "released": False, "timedOut": False,
                         "responseComplete": False, "clientDisconnected": False,
                         "responseCompleteEvent": threading.Event(),
                         "createdAt": time.monotonic(), "releasedAt": None}
                self.server.navigation_gates[token] = {"event": threading.Event(), "state": state}
                self.server.navigation_gate_events.append({"token": token, "event": "arrived", "time": state["createdAt"]})
            # Hold before sending headers: the request is known to have reached
            # this server even when the WebView has not emitted onPageStarted.
            released = self.server.navigation_gates[token]["event"].wait(NAVIGATION_GATE_MAX_WAIT_SECONDS)
            with lock:
                state["released"] = released
                state["timedOut"] = not released
                state["releasedAt"] = time.monotonic()
                self.server.navigation_gate_events.append({
                    "token": token, "event": "released" if released else "timeout", "time": state["releasedAt"]})
            body = ("<!doctype html><html><head><title>Navigation Held</title></head>"
                    "<body><h1>Navigation Held</h1><p>navigation-marker-held</p></body></html>")
            disconnected = False
            try:
                self._send(200, body.encode())
            except OSError:
                disconnected = True
            finally:
                with lock:
                    state["clientDisconnected"] = disconnected
                    state["responseComplete"] = True
                    state["responseCompleteEvent"].set()
                    self.server.navigation_gate_events.append({
                        "token": token,
                        "event": "client-disconnected" if disconnected else "responded",
                        "time": time.monotonic()})
            return
        if path == "/load-header-gated-redirect":
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token"} or len(params["token"]) != 1
                    or self._navigation_gate(params["token"][0]) is None):
                self._send(400, b"Missing or invalid header redirect gate token")
                return
            token = params["token"][0]
            lock = self.server.navigation_gate_lock
            with lock:
                if token in self.server.navigation_gates:
                    self.server.navigation_gate_events.append({"token": token, "event": "duplicate", "time": time.monotonic()})
                    self._send(409, b"Header redirect gate token already used")
                    return
                state = {"token": token, "arrived": False, "released": False, "timedOut": False,
                         "responseComplete": False, "clientDisconnected": False,
                         "responseCompleteEvent": threading.Event(),
                         "createdAt": time.monotonic(), "releasedAt": None}
                self.server.navigation_gates[token] = {"event": threading.Event(), "state": state}
            with self.server.load_headers_lock:
                self.server.load_headers_requests.setdefault(token, []).append({
                    "path": path, "case": "cancel-source", "method": "GET", "hop": "source",
                    "responseStatus": 302, "host": self.headers.get("Host"),
                    "headers": list(self.headers.raw_items())})
            with lock:
                state["arrived"] = True
                self.server.navigation_gate_events.append({"token": token, "event": "arrived", "time": state["createdAt"]})
            released = self.server.navigation_gates[token]["event"].wait(NAVIGATION_GATE_MAX_WAIT_SECONDS)
            with lock:
                state["released"] = released
                state["timedOut"] = not released
                state["releasedAt"] = time.monotonic()
                self.server.navigation_gate_events.append({
                    "token": token, "event": "released" if released else "timeout", "time": state["releasedAt"]})
            disconnected = False
            try:
                query = urllib.parse.urlencode({"token": token})
                self.send_response(302)
                self.send_header("Location", "/load-header-redirect-target?" + query)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
            except OSError:
                disconnected = True
            finally:
                with lock:
                    state["clientDisconnected"] = disconnected
                    state["responseComplete"] = True
                    state["responseCompleteEvent"].set()
                    self.server.navigation_gate_events.append({
                        "token": token, "event": "client-disconnected" if disconnected else "responded",
                        "time": time.monotonic()})
            return
        if path in ("/load-header-replacement", "/load-header-redirect-target"):
            params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) != {"token"} or len(params["token"]) != 1
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params["token"][0])):
                self._send(400, b"Invalid header cancellation fixture arguments")
                return
            token = params["token"][0]
            target = path == "/load-header-redirect-target"
            with self.server.load_headers_lock:
                self.server.load_headers_requests.setdefault(token, []).append({
                    "path": path, "case": "cancel-target" if target else "replacement",
                    "method": "GET", "hop": "target" if target else "replacement",
                    "responseStatus": 200, "host": self.headers.get("Host"),
                    "headers": list(self.headers.raw_items())})
            title, text = (("Stale redirect target", "stale-redirect-target") if target
                           else ("Header replacement", "header-replacement"))
            self._send(200, f"<!doctype html><title>{title}</title><p>{text}</p>".encode())
            return
        if path == "/navigation/disconnect":
            token = self._navigation_gate(urllib.parse.parse_qs(parsed.query).get("token", [""])[0])
            if token is None:
                self._send(400, b"Missing or invalid disconnect token")
                return
            lock = self.server.navigation_gate_lock
            with lock:
                state = self.server.navigation_disconnects.setdefault(token, {"token": token, "arrivals": 0})
                state["arrivals"] += 1
                attempt = state["arrivals"]
                state["lastArrivalAt"] = time.monotonic()
                self.server.navigation_gate_events.append({
                    "token": token, "event": "disconnect-arrived", "attempt": attempt,
                    "time": state["lastArrivalAt"]})
            # Deliberately close without writing an HTTP status line or headers.
            # Each retry is recorded independently under the same token.
            # A reader may see EOF as soon as shutdown returns. Publish the
            # close under the lock used by evidence readers.
            with lock:
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                finally:
                    self.close_connection = True
                    self.server.navigation_gate_events.append({
                        "token": token, "event": "disconnect-closed", "attempt": attempt,
                        "time": time.monotonic()})
            return
        if path == "/navigation/gate-status":
            token = urllib.parse.parse_qs(parsed.query).get("token", [""])[0]
            with self.server.navigation_gate_lock:
                gate = self.server.navigation_gates.get(token)
                if not gate or not gate["state"]["arrived"]:
                    status = "pending"
                elif not gate["state"]["responseComplete"]:
                    status = "arrived"
                else:
                    status = "disconnected" if gate["state"]["clientDisconnected"] else "responded"
                body = status.encode()
            self._send(200, body, content_type="text/plain; charset=utf-8")
            return
        if path == "/navigation/gate-release":
            token = urllib.parse.parse_qs(parsed.query).get("token", [""])[0]
            with self.server.navigation_gate_lock:
                gate = self.server.navigation_gates.get(token)
                if gate is not None:
                    gate["state"]["releaseRequested"] = True
                    gate["event"].set()
                    self.server.navigation_gate_events.append({"token": token, "event": "release-requested", "time": time.monotonic()})
            self._send(200, b"released" if gate is not None else b"unknown")
            return
        if path in navigation_pages:
            title, marker = navigation_pages[path]
            body = f"<!doctype html><html><head><title>{title}</title></head><body><h1>{title}</h1><p>{marker}</p></body></html>"
            self._send(200, body.encode())
            return
        if path == "/profile-cookie":
            args = urllib.parse.parse_qs(parsed.query)
            config = {key: args.get(key, [""])[0] for key in
                      ("runId", "host", "cookieName", "token", "expectedCookie")}
            if config["expectedCookie"] == "__null__":
                config["expectedCookie"] = None
            script = """(() => {
  const config = CONFIG;
  const readCookie = () => {
    const prefix = config.cookieName + '=';
    const item = document.cookie.split('; ').find(value => value.startsWith(prefix));
    return item ? decodeURIComponent(item.slice(prefix.length)) : null;
  };
  const cookieBefore = readCookie();
  document.cookie = config.cookieName + '=' + encodeURIComponent(config.token)
    + '; path=/; SameSite=Lax; Max-Age=3600';
  const payload = {runId: config.runId, host: config.host, origin: location.origin,
    online: navigator.onLine, expectedCookie: config.expectedCookie, cookieBefore,
    writtenToken: config.token, cookieAfter: readCookie(),
    matches: cookieBefore === config.expectedCookie};
  fetch('/report?runId=' + encodeURIComponent(config.runId), {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
  });
})();""".replace("CONFIG", json.dumps(config))
            self._send(200, ("<!doctype html><title>Profile cookie fixture</title><h1>Profile cookie fixture</h1><script>"
                             + script + "</script>").encode())
            return
        if path == "/isolation":
            args = urllib.parse.parse_qs(parsed.query)
            values = {key: args.get(key, [""])[0] for key in
                      ("runId", "host", "key", "cookieName", "token", "expectedLocal", "expectedCookie")}
            expected_local = None if values["expectedLocal"] == "__null__" else values["expectedLocal"]
            expected_cookie = None if values["expectedCookie"] == "__null__" else values["expectedCookie"]
            script = """(() => {
  const config = CONFIG;
  const readCookie = name => {
    const prefix = name + '=';
    const item = document.cookie.split('; ').find(value => value.startsWith(prefix));
    return item ? decodeURIComponent(item.slice(prefix.length)) : null;
  };
  const localBefore = localStorage.getItem(config.key);
  const cookieBefore = readCookie(config.cookieName);
  localStorage.setItem(config.key, config.token);
  document.cookie = config.cookieName + '=' + encodeURIComponent(config.token) + '; path=/; SameSite=Lax; Max-Age=3600';
  const payload = {
    runId: config.runId, host: config.host, origin: location.origin, title: document.title,
    online: navigator.onLine,
    expectedLocal: config.expectedLocal, expectedCookie: config.expectedCookie,
    localBefore, cookieBefore, writtenToken: config.token, cookieAfter: readCookie(config.cookieName),
    matches: localBefore === config.expectedLocal && cookieBefore === config.expectedCookie
  };
  fetch('/report?runId=' + encodeURIComponent(config.runId), {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
  });
})();""".replace("CONFIG", json.dumps({
                "runId": values["runId"], "host": values["host"], "key": values["key"],
                "cookieName": values["cookieName"], "token": values["token"],
                "expectedLocal": expected_local, "expectedCookie": expected_cookie,
            }))
            page = "<!doctype html><title>Gecko provider probe</title><h1>Gecko provider probe</h1><script>" + script + "</script>"
            self._send(200, page.encode())
            return
        if path == "/page":
            body = "<!doctype html><title>Provider fixture</title><script>window.fixture='fixture'</script><h1>Framework WebView contract test</h1>"
        elif path == "/interception":
            body = "<!doctype html><title>Interception fixture</title><script src='/synthetic.js'></script>"
        else:
            body = None
        # There is deliberately no network version of synthetic.js: the app must provide it.
        self._send(200 if body is not None else 404, (body or "Missing fixture").encode())

    def do_POST(self):
        parsed = urllib.parse.urlsplit(self.path)
        if provider_popup_reuse_scenario.handle(self, parsed, "POST"):
            return
        if provider_post_scenario.handle(self, parsed, "POST"):
            return
        if parsed.path == "/storage-origin/report":
            try:
                params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
                length = int(self.headers.get("Content-Length", "0"))
                if set(params) != {"runId"} or len(params["runId"]) != 1 or not 0 < length <= 4096:
                    raise ValueError("invalid request")
                run_id = params["runId"][0]
                report = json.loads(self.rfile.read(length))
                if (not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", run_id)
                        or not isinstance(report, dict) or report.get("runId") != run_id
                        or report.get("step") not in ("seedA", "seedB", "verifyA", "verifyB", "rewriteA")
                        or not run_id.endswith("-" + report["step"])
                        or not isinstance(report.get("origin"), str) or len(report["origin"]) > 256
                        or type(report.get("matches")) is not bool
                        or not {"idbBefore", "idbAfter", "cookieBefore", "cookieAfter"}.issubset(report)
                        or any(report[k] is not None and (not isinstance(report[k], str) or len(report[k]) > 96)
                               for k in ("idbBefore", "idbAfter", "cookieBefore", "cookieAfter"))
                        or ("errorString" in report and (not isinstance(report["errorString"], str)
                                                         or len(report["errorString"]) > 512))):
                    raise ValueError("invalid report")
                with self.server.storage_report_condition:
                    self.server.origin_storage_reports[run_id] = report
                    self.server.storage_report_condition.notify_all()
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
            except (ValueError, TypeError, json.JSONDecodeError):
                self._send(400, b"Invalid report")
            return
        if parsed.path == "/storage/report":
            try:
                params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
                length = int(self.headers.get("Content-Length", "0"))
                if set(params) != {"runId"} or len(params["runId"]) != 1 or not 0 < length <= 4096:
                    raise ValueError("invalid request")
                run_id = params["runId"][0]
                report = json.loads(self.rfile.read(length))
                if (not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", run_id)
                        or not isinstance(report, dict) or report.get("runId") != run_id
                        or report.get("phase") not in ("seed", "verify", "clear", "usable")
                        or not run_id.endswith("-" + report["phase"])
                        or not isinstance(report.get("origin"), str) or len(report["origin"]) > 256
                        or type(report.get("matches")) is not bool
                        or any(report.get(k) is not None and (not isinstance(report[k], str) or len(report[k]) > 96)
                               for k in ("idbBefore", "idbAfter", "cookieBefore", "cookieAfter"))
                        or not {"idbBefore", "idbAfter", "cookieBefore", "cookieAfter"}.issubset(report)
                        or ("errorString" in report and (not isinstance(report["errorString"], str)
                                                         or len(report["errorString"]) > 512))):
                    raise ValueError("invalid report")
                with self.server.storage_report_condition:
                    self.server.storage_reports[run_id] = report
                    self.server.storage_report_condition.notify_all()
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
            except (ValueError, TypeError, json.JSONDecodeError):
                self._send(400, b"Invalid report")
            return
        if parsed.path != "/report":
            self._send(404, b"Not found")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            report = json.loads(self.rfile.read(length))
            run_id = urllib.parse.parse_qs(parsed.query).get("runId", [""])[0]
            if not run_id or report.get("runId") != run_id:
                raise ValueError("report runId mismatch")
            self.server.isolation_reports[run_id] = report
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
        except (ValueError, TypeError, json.JSONDecodeError):
            self._send(400, b"Invalid report")

    @staticmethod
    def _navigation_gate(token):
        if not token or len(token) > 128 or not re.fullmatch(r"[A-Za-z0-9_-]+", token):
            return None
        return token

    def _java_interface_fixture(self, parsed):
        params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        frame = parsed.path == "/java-interface-frame"
        required = {"token", "label"} if frame else {"token"}
        if (set(params) not in (required, required | {"csp"})
                or any(len(value) != 1 for value in params.values())
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", params.get("token", [""])[0])
                or (frame and params.get("label") not in (["same"], ["cross"], ["dynamic"]))
                or ("csp" in params and params["csp"] != ["1"])):
            self._send(400, b"Invalid Java interface fixture parameters")
            return
        config = {"token": params["token"][0], "label": params.get("label", ["main"])[0]}
        script = """
const config = CONFIG;
window.firstBridge = {type:typeof window.nativeProbe,value:null};
try { if (typeof window.nativeProbe === 'object') window.firstBridge.value = window.nativeProbe.add(20,22); }
catch(e) { window.firstBridge.error = String(e); }
window.cspEvalBlocked = false;
try { window.eval('1'); } catch(e) { window.cspEvalBlocked = e.name === 'EvalError'; }
""".replace("CONFIG", json.dumps(config))
        if frame:
            script += "parent.postMessage(Object.assign({kind:'javaInterfaceFrame',token:config.token,label:config.label,origin:location.origin},window.firstBridge),'*');"
            frames = ""
        else:
            script += """
window.frameResults = [];
addEventListener('message',event => {
  if (event.data && event.data.kind === 'javaInterfaceFrame' && event.data.token === config.token)
    window.frameResults.push(event.data);
});
"""
            def frame_url(label):
                query = {"token": config["token"], "label": label}
                if "csp" in params:
                    query["csp"] = "1"
                return "/java-interface-frame?" + urllib.parse.urlencode(query)
            frames = ("<iframe id='same' src='" + frame_url("same") + "'></iframe>"
                      "<iframe id='cross' src='http://localhost:" + str(self.server.server_port)
                      + frame_url("cross") + "'></iframe>")
        body = ("<!doctype html><title>Java interface fixture</title><script nonce='java-interface-fixture'>"
                + script + "</script><body>" + frames + "</body>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        if "csp" in params:
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'nonce-java-interface-fixture'; frame-src 'self' http://localhost:" + str(self.server.server_port))
        self.end_headers()
        self.wfile.write(body)

    def _host_network_policy_fixture(self, parsed):
        params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        tokens = params.get("token", [])
        token = tokens[0] if len(tokens) == 1 else ""
        is_tls_redirect = parsed.path == "/https-trust-redirect"
        http_port = getattr(self.server, "https_trust_http_port", None) if is_tls_redirect else self.server.server_port
        expected = {"token": [token]}
        if is_tls_redirect:
            expected["port"] = [str(http_port)]
        if not re.fullmatch(r"[0-9a-f]{32}", token) or http_port is None or params != expected:
            self._send(400, b"Invalid host network policy fixture arguments")
            return
        blocked_origin = f"http://localhost:{http_port}"
        if is_tls_redirect:
            with self.server.https_trust_lock:
                self.server.https_trust_requests.setdefault(token, []).append({"path": parsed.path})
            destination = blocked_origin + "/cookie-probe?token=" + token + "redirect"
        else:
            suffix = {"/cleartext-policy-page": "page", "/cleartext-policy-worker": "worker",
                      "/cleartext-policy-redirect": "httpredirect-start"}[parsed.path]
            with self.server.cookie_probe_lock:
                self.server.cookie_probe_requests.setdefault(token + suffix, []).append({"path": parsed.path})
            if suffix == "page":
                self._send(200, ("<!doctype html><title>Cleartext policy page</title>"
                    f'<img id="allowed" src="/cookie-probe-image?token={token}allowedimage">'
                    f'<img id="denied" src="{blocked_origin}/cookie-probe-image?token={token}subresource">'
                    '<output id="worker-result">pending</output><script>'
                    f'const worker = new Worker("/cleartext-policy-worker?token={token}");'
                    'worker.onmessage = event => document.getElementById("worker-result").textContent = event.data;'
                    'worker.onerror = () => document.getElementById("worker-result").textContent = "worker-error";'
                    '</script>').encode())
                return
            if suffix == "worker":
                urls = json.dumps([f"/cookie-probe?token={token}workerallowed",
                                   f"{blocked_origin}/cookie-probe?token={token}workerdenied"])
                self._send(200, (f"Promise.all({urls}.map(url => fetch(url, {{mode: 'no-cors'}})"
                    ".then(() => 'loaded', () => 'blocked')))"
                    ".then(results => postMessage(results.join(',')));".encode()),
                    content_type="text/javascript; charset=utf-8")
                return
            destination = blocked_origin + "/cookie-probe?token=" + token + "httpredirect"
        self.send_response(302)
        self.send_header("Location", destination)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send(self, status, payload, *, content_type="text/html; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_):
        pass


@contextlib.contextmanager
def fixtures(device):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fixtures)
    server.isolation_reports = {}
    Fixtures.initialize_state(server)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    mapped = False
    try:
        # --no-rebind ensures existing user forwarding is never overwritten.
        device.adb("reverse", "--no-rebind", f"tcp:{port}", f"tcp:{port}")
        mapped = True
        yield f"http://127.0.0.1:{port}", server
    finally:
        # Release held request threads before stopping the accept loop.
        release_navigation_gates(server)
        if mapped:
            try:
                device.adb("reverse", "--remove", f"tcp:{port}", check=False, timeout=10)
            except (RuntimeError, subprocess.TimeoutExpired, OSError):
                pass
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def release_navigation_gates(server):
    """Unblock every held navigation before stopping the fixture server."""
    with server.navigation_gate_lock:
        for gate in server.navigation_gates.values():
            gate["event"].set()


def smoke(device, out, expected_provider):
    before = device.provider()
    if before["package"] != expected_provider:
        raise RuntimeError(f"Expected {expected_provider}, selected {before['package']}")
    artifact = device.install("framework-host", out)
    package = PACKAGES["framework-host"]
    try:
        device.adb("shell", "am", "force-stop", package)
        with fixtures(device) as (url, _server):
            result = device.adb("shell", "am", "instrument", "-w", "-r",
                                "-e", "expectedProvider", expected_provider,
                                "-e", "baseUrl", url,
                                package + "/.SmokeInstrumentation", timeout=180)
        output = result.stdout + result.stderr
        (out / "framework-instrumentation.txt").write_text(output)
        match = re.search(r"^INSTRUMENTATION_RESULT: checks=(.*)$", output, re.M)
        success = re.search(r"^INSTRUMENTATION_RESULT: status=passed\r?$", output, re.M)
        success_code = re.search(r"^INSTRUMENTATION_CODE: -1\r?$", output, re.M)
        report = {"status": "passed" if success and success_code else "failed",
                  "artifact": artifact, "provider": before,
                  "checks": json.loads(match[1]) if match else []}
        if len(report["checks"]) != 5 or any(check.get("status") != "passed" for check in report["checks"]):
            report["status"] = "failed"
        if device.provider() != before:
            report["status"] = "failed"
            report["error"] = "Provider changed during the run"
        (out / "framework-result.json").write_text(json.dumps(report, indent=2) + "\n")
        print(f"Framework checks: {report['status']} ({len(report['checks'])} checks)", flush=True)
        return report["status"] == "passed"
    finally:
        device.adb("shell", "am", "force-stop", package, check=False)


def run_probe(device, out, module, activity, *, probe_url=None, hold_ms=0):
    package = PACKAGES[module]
    device.adb("shell", "am", "force-stop", package)
    uid_info = device.adb("shell", "pm", "list", "packages", "-U", package).stdout
    uid_match = re.search(r"uid:(\d+)", uid_info)
    if not uid_match:
        raise RuntimeError("Cannot identify probe UID for scoped logs")
    log_file = (out / f"{module}-logcat.txt").open("w")
    logger = subprocess.Popen(["adb", "-s", device.serial, "logcat", "-T", "1",
        "-v", "threadtime", "--uid=" + uid_match[1]], stdout=log_file, stderr=subprocess.STDOUT)
    logger_stopped = False

    def stop_logger():
        nonlocal logger_stopped
        if logger_stopped:
            return
        logger.terminate()
        try:
            logger.wait(timeout=5)
        except subprocess.TimeoutExpired:
            logger.kill()
            logger.wait()
        logger_stopped = True

    try:
        timed_out = False
        instrument_args = ["shell", "am", "instrument", "-w", "-r", "-e", "activity", activity]
        if probe_url is not None:
            instrument_args += ["-e", "probeUrl", probe_url]
        if hold_ms > 0:
            instrument_args += ["-e", "holdMs", str(hold_ms)]
        instrument_args.append(package + "/dev.geckowebview.testing.ProbeInstrumentation")
        timeout = 90 + (hold_ms + 999) // 1000
        try:
            execution = device.adb(*instrument_args, timeout=timeout)
            output = execution.stdout + execution.stderr
        except subprocess.TimeoutExpired as error:
            timed_out = True
            output = _timeout_output(error)
        except RuntimeError as error:
            output = str(error) + "\n"
        (out / f"{module}-instrumentation.txt").write_text(output)
        stop_logger()
        match = re.search(r"^INSTRUMENTATION_RESULT: result=(.*)$", output, re.M)
        try:
            result = json.loads(match[1]) if match else {
                "status": "failed", "detail": "Instrumentation crashed or returned no result"}
        except json.JSONDecodeError:
            result = {"status": "failed", "detail": "Instrumentation returned invalid JSON"}
        if timed_out:
            result.update(status="failed", detail=f"Instrumentation timed out after {timeout} seconds")
        elif not re.search(r"^INSTRUMENTATION_CODE: -1\r?$", output, re.M):
            result["status"] = "failed"
        log_file.flush()
        diagnostics = probe_log_diagnostics(pathlib.Path(log_file.name).read_text(errors="replace"))
        if diagnostics:
            result["diagnostics"] = diagnostics
            if result.get("status") != "passed":
                summary = "; ".join(item["code"] for item in diagnostics)
                if result.get("detail"):
                    result["detail"] += f"; scoped log diagnostics: {summary}"
                else:
                    result["detail"] = summary
        (out / f"{module}-result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(f"{module}: {result['status']} — {result.get('detail', '')[:200]}", flush=True)
        return result["status"] == "passed"
    finally:
        stop_logger()
        log_file.close()
        try:
            device.adb("shell", "am", "force-stop", package, check=False, timeout=10)
        except (RuntimeError, subprocess.TimeoutExpired, OSError):
            pass


def isolation_plan(base_url, nonce):
    key = f"gecko-provider-isolation:{nonce}"
    cookie_name = f"gpi_{nonce}"
    token_a, token_b = f"{nonce}-A", f"{nonce}-B"
    values = [
        ("A-first", "external-host", "dev.geckowebview.externalhost.ExternalActivity", "A", token_a, None),
        ("B", "external-host-b", "dev.geckowebview.externalhost.ExternalActivity", "B", token_b, None),
        ("A-again", "external-host", "dev.geckowebview.externalhost.ExternalActivity", "A", token_a, token_a),
    ]
    plan = []
    for label, module, activity, host, token, expected in values:
        run_id = f"{nonce}-{label}"
        query = urllib.parse.urlencode({
            "runId": run_id, "host": host, "key": key, "cookieName": cookie_name, "token": token,
            "expectedLocal": "__null__" if expected is None else expected,
            "expectedCookie": "__null__" if expected is None else expected,
        })
        plan.append({"label": label, "module": module, "activity": activity, "host": host,
                     "token": token, "expected": expected, "run_id": run_id,
                     "url": f"{base_url}/isolation?{query}"})
    return plan


def validate_isolation_reports(events):
    checks = []
    expected_origin = (events[0].get("browser") or {}).get("origin") if events else None
    for event in events:
        plan = event["plan"]
        instrumentation = event.get("instrumentation") or {}
        browser = event.get("browser") or {}
        expected = plan["expected"]
        problems = []
        if instrumentation.get("status") != "passed":
            problems.append("probe did not report passed")
        if instrumentation.get("externalHost") is not True:
            problems.append("result is not identified as an external host")
        if not browser:
            problems.append("fixture received no browser state report")
        else:
            if browser.get("runId") != plan["run_id"]:
                problems.append("browser report runId mismatch")
            if browser.get("host") != plan["host"]:
                problems.append("browser report host mismatch")
            if browser.get("origin") != expected_origin:
                problems.append("browser origin mismatch")
            if browser.get("title") != "Gecko provider probe":
                problems.append("browser page title mismatch")
            if browser.get("expectedLocal") != expected or browser.get("expectedCookie") != expected:
                problems.append("browser report expected-state mismatch")
            if browser.get("localBefore") != expected:
                problems.append("localStorage leaked across hosts or lost host state")
            if browser.get("cookieBefore") != expected:
                problems.append("cookie leaked across hosts or lost host state")
            if browser.get("writtenToken") != plan["token"] or browser.get("cookieAfter") != plan["token"]:
                problems.append("host failed to write its own state")
            if browser.get("matches") is not True:
                problems.append("browser-side state assertion failed")
        checks.append({"label": plan["label"], "host": plan["host"], "status": "passed" if not problems else "failed",
                       "problems": problems, "instrumentation": instrumentation, "browser": browser})
    return checks


def validate_process_ownership(inventory):
    reports = inventory.get("reports", [])
    by_package = {report.get("package"): report for report in reports}
    package_a, package_b = PACKAGES["external-host"], PACKAGES["external-host-b"]
    a, b = by_package.get(package_a), by_package.get(package_b)
    problems = []
    if not a or not b:
        return {"status": "failed", "problems": ["process inventory missing one or both hosts"]}
    if a.get("parentUid") == b.get("parentUid"):
        problems.append("host application UIDs are not distinct")
    children_a = a.get("isolatedContentChildren", [])
    children_b = b.get("isolatedContentChildren", [])
    if not children_a or not children_b:
        problems.append("isolated content child was not observed for both hosts")
    pids_a = {child.get("pid") for child in children_a}
    pids_b = {child.get("pid") for child in children_b}
    if pids_a & pids_b:
        problems.append("hosts share an isolated child PID")
    uids_a = {child.get("uid") for child in children_a}
    uids_b = {child.get("uid") for child in children_b}
    if uids_a & uids_b:
        problems.append("hosts share an isolated child UID")
    for package, host, children in ((package_a, a, children_a), (package_b, b, children_b)):
        related_processes = {(process.get("pid"), process.get("uid")) for process in host.get("relatedProcesses", [])}
        if any(child.get("uid") == host.get("parentUid") for child in children):
            problems.append(f"{package} content child is running under the host app UID")
        if any(child.get("isolatedUidRange") is not True for child in children):
            problems.append(f"{package} child UID is outside the isolated UID range")
        for child in children:
            if (child.get("pid"), child.get("uid")) not in related_processes:
                problems.append(f"{package} child PID/UID does not match a live ps entry")
            if "isolatedTab" not in str(child.get("name", "")):
                problems.append(f"{package} child process is not identified as isolatedTab")
            service_name = str(child.get("serviceProcessName", ""))
            attributed = (
                child.get("attributedToClient") is True
                and child.get("servicePackage") == package
                and child.get("serviceCallerPackage") == package
                and child.get("serviceCallerUid") == host.get("parentUid")
                and "GeckoChildProcessServices$isolatedTab" in service_name
            )
            if not attributed:
                problems.append(f"{package} provider-prefixed child lacks matching service/client attribution")
    return {"status": "passed" if not problems else "failed", "problems": problems,
            "hostUidsDistinct": a.get("parentUid") != b.get("parentUid"),
            "isolatedChildUidsDistinct": bool(uids_a and uids_b and not (uids_a & uids_b)),
            "isolatedChildPidsDistinct": bool(pids_a and pids_b and not (pids_a & pids_b))}


def wait_for_origin_storage_report(server, run_id, timeout=15):
    deadline = time.monotonic() + timeout
    with server.storage_report_condition:
        while run_id not in server.origin_storage_reports:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            server.storage_report_condition.wait(remaining)
        return server.origin_storage_reports[run_id]


def wait_for_storage_report(server, run_id, timeout=15):
    deadline = time.monotonic() + timeout
    with server.storage_report_condition:
        while run_id not in server.storage_reports:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            server.storage_report_condition.wait(remaining)
        return server.storage_reports[run_id]


def wait_for_fixture_report(server, run_id, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        report = server.isolation_reports.get(run_id)
        if report is not None:
            return report
        time.sleep(0.1)
    return None


def run_concurrent_inspection(device, out, base_url, fixture_server, hold_ms):
    from concurrent.futures import ThreadPoolExecutor

    concurrent_out = out / "concurrent"
    concurrent_out.mkdir(exist_ok=True)
    plan = isolation_plan(base_url, secrets.token_hex(8))[:2]
    jobs = {}
    observations = {}
    worker_timeout = 120 + (hold_ms + 999) // 1000
    executor = ThreadPoolExecutor(max_workers=2)
    try:
        a = plan[0]
        a_out = concurrent_out / a["module"]
        a_out.mkdir(exist_ok=True)
        jobs[a["label"]] = (a, a_out, executor.submit(
            run_probe, device, a_out, a["module"], a["activity"], probe_url=a["url"], hold_ms=hold_ms))
        observations[a["label"]] = wait_for_fixture_report(fixture_server, a["run_id"])
        if observations[a["label"]] is None:
            raise RuntimeError("First held host did not reach the fixture")
        if jobs[a["label"]][2].done():
            raise RuntimeError("First host probe finished before the second host could overlap")

        b = plan[1]
        b_out = concurrent_out / b["module"]
        b_out.mkdir(exist_ok=True)
        jobs[b["label"]] = (b, b_out, executor.submit(
            run_probe, device, b_out, b["module"], b["activity"], probe_url=b["url"], hold_ms=hold_ms))
        observations[b["label"]] = wait_for_fixture_report(fixture_server, b["run_id"])
        if observations[b["label"]] is None:
            raise RuntimeError("Second held host did not reach the fixture")
        if jobs[b["label"]][2].done():
            raise RuntimeError("Second host probe finished before process inspection")

        inspector = ROOT / "tools" / "inspect_probe_processes.py"
        result = subprocess.run([sys.executable, str(inspector), "--serial", device.serial,
                                 "--package", PACKAGES["external-host"],
                                 "--package", PACKAGES["external-host-b"]],
                                capture_output=True, text=True, timeout=30)
        inspector_output = result.stdout
        try:
            process_inventory = json.loads(inspector_output)
        except json.JSONDecodeError:
            process_inventory = {"error": result.stderr or "Process inspector returned invalid JSON",
                                 "rawOutput": inspector_output}
        process_checks = validate_process_ownership(process_inventory)
        process_checks["inspectorExitCode"] = result.returncode
        if result.returncode != 0:
            process_checks["status"] = "failed"
        (out / "concurrent-process-ownership.json").write_text(
            json.dumps({"inventory": process_inventory, "checks": process_checks}, indent=2) + "\n")

        instrumentation = {}
        for label, (item, item_out, future) in jobs.items():
            passed = future.result(timeout=worker_timeout)
            try:
                detail = json.loads((item_out / f"{item['module']}-result.json").read_text())
            except (OSError, json.JSONDecodeError):
                detail = {"status": "failed", "detail": "Missing or invalid held probe result"}
            instrumentation[label] = {"passed": passed, "result": detail}
        state_events = [{"plan": item, "instrumentation": instrumentation[item["label"]]["result"],
                         "browser": observations[item["label"]]} for item in plan]
        state_checks = validate_isolation_reports(state_events)
        status = "passed" if process_checks["status"] == "passed" and all(
            check["status"] == "passed" for check in state_checks) else "failed"
        report = {"status": status, "holdMs": hold_ms, "observations": observations,
                  "instrumentation": instrumentation, "stateChecks": state_checks,
                  "processChecks": process_checks}
        (out / "concurrent-isolation.json").write_text(json.dumps(report, indent=2) + "\n")
        return report
    except Exception as error:
        report = {"status": "failed", "holdMs": hold_ms, "error": str(error),
                  "observations": observations}
        (out / "concurrent-isolation.json").write_text(json.dumps(report, indent=2) + "\n")
        return report
    finally:
        for _label, (_item, _item_out, future) in jobs.items():
            if not future.done():
                try:
                    future.result(timeout=worker_timeout)
                except Exception:
                    pass
        executor.shutdown(wait=True)


def isolation(device, out, hold_ms=0, concurrent=False):
    modules = ("engine-probe", "external-host", "external-host-b")
    installed = {module: device.install(module, out) for module in modules}
    nonce = secrets.token_hex(8)
    provider_before = device.provider()
    host_metadata = {}
    host_contract_ok = True
    for module in ("external-host", "external-host-b"):
        package = PACKAGES[module]
        build = host_build_inventory(module)
        permissions = device.package_dump(package, out)
        build["devicePermissions"] = permissions
        build["hostContractPassed"] = (
            permissions["requested"]["android.permission.INTERNET"]
            and not permissions["requested"]["android.permission.ACCESS_NETWORK_STATE"]
            and not permissions["granted"].get("android.permission.ACCESS_NETWORK_STATE", False)
            and build["noGeckoCompileDependencyEvidence"]
        )
        host_contract_ok = host_contract_ok and build["hostContractPassed"]
        host_metadata[module] = build
    events = []
    concurrent_report = None
    with fixtures(device) as (base_url, fixture_server):
        plan = isolation_plan(base_url, nonce)
        for item in plan:
            run_probe(device, out, item["module"], item["activity"], probe_url=item["url"], hold_ms=hold_ms)
            result_path = out / f"{item['module']}-result.json"
            try:
                instrumentation = json.loads(result_path.read_text())
            except (OSError, json.JSONDecodeError):
                instrumentation = {"status": "failed", "detail": "Missing or invalid instrumentation result"}
            report = None
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                report = fixture_server.isolation_reports.get(item["run_id"])
                if report is not None:
                    break
                time.sleep(0.1)
            event = {"plan": item, "instrumentation": instrumentation, "browser": report}
            events.append(event)
            (out / f"isolation-{item['label']}.json").write_text(json.dumps(event, indent=2) + "\n")
        if concurrent:
            concurrent_report = run_concurrent_inspection(
                device, out, base_url, fixture_server, max(15_000, hold_ms))
    checks = validate_isolation_reports(events)
    provider_after = device.provider()
    provider_unchanged = (provider_after["package"], provider_after["version"]) == (
        provider_before["package"], provider_before["version"])
    concurrent_ok = not concurrent or (concurrent_report and concurrent_report["status"] == "passed")
    report = {"status": "passed" if provider_unchanged and host_contract_ok and concurrent_ok
              and all(c["status"] == "passed" for c in checks) else "failed",
              "provider_before": {key: value for key, value in provider_before.items() if key != "dump"},
              "provider_after": {key: value for key, value in provider_after.items() if key != "dump"},
              "provider_unchanged": provider_unchanged, "installed": installed,
              "hostMetadata": host_metadata, "hostContractPassed": host_contract_ok,
              "fixture_origin": base_url, "checks": checks, "concurrent": concurrent_report}
    (out / "isolation-result.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"Host state isolation: {report['status']} ({sum(c['status'] == 'passed' for c in checks)}/{len(checks)} runs)", flush=True)
    return report["status"] == "passed"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["baseline", "smoke", "probe", "isolation", "all"])
    parser.add_argument("--serial")
    parser.add_argument("--expected-provider", help="Required for smoke/all; prevents accidental fallback")
    parser.add_argument("--output", type=pathlib.Path)
    parser.add_argument("--hold-ms", type=int, default=0,
                        help="Keep a successful probe Activity alive this many milliseconds (max 600000)")
    parser.add_argument("--concurrent", action="store_true",
                        help="After sequential isolation, overlap both hosts for process ownership inspection")
    args = parser.parse_args()
    if args.action in ("smoke", "all") and not args.expected_provider:
        parser.error("--expected-provider is required for smoke/all")
    if not 0 <= args.hold_ms <= 600_000:
        parser.error("--hold-ms must be between 0 and 600000")
    stamp = datetime.datetime.now(ZoneInfo("America/Phoenix")).strftime("%Y%m%d-%H%M%S-%f")
    out = args.output or ROOT / "artifacts" / stamp
    out.mkdir(parents=True, exist_ok=False)
    print(f"Artifacts: {out}", flush=True)
    try:
        device = Device(args.serial)
        baseline = device.baseline(out)
        print(f"Android API {baseline['ro.build.version.sdk']}, provider {baseline['provider']['package']} {baseline['provider']['version']}", flush=True)
        ok = True
        if args.action in ("smoke", "all"):
            ok = smoke(device, out, args.expected_provider) and ok
        if args.action in ("probe", "all"):
            for module in ("engine-probe", "external-host"):
                device.install(module, out)
            control = run_probe(device, out, "engine-probe", "ProbeActivity", hold_ms=args.hold_ms)
            external = run_probe(device, out, "external-host", "ExternalActivity", hold_ms=args.hold_ms)
            ok = control and external and ok
        if args.action == "isolation":
            ok = isolation(device, out, args.hold_ms, args.concurrent) and ok
        (out / "summary.json").write_text(json.dumps({"passed": ok}, indent=2) + "\n")
        return 0 if ok else 1
    except (RuntimeError, TimeoutError, subprocess.TimeoutExpired, OSError) as error:
        (out / "error.txt").write_text(str(error) + "\n")
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
