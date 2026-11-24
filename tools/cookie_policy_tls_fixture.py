"""Local TLS cookie fixture; its public test CA is scoped to the test APK."""
import contextlib
import http.server
import pathlib
import ssl
import subprocess
import threading

import waydroid

MATERIAL = pathlib.Path(__file__).resolve().parent / "fixtures/cookie-policy-tls"
CERTIFICATE = MATERIAL / "TEST_ONLY_server.pem"
LOCALHOST_ONLY_CERTIFICATE = MATERIAL / "TEST_ONLY_localhost_only.pem"
PRIVATE_KEY = MATERIAL / "TEST_ONLY_server.key"
CA_CERTIFICATE = MATERIAL / "TEST_ONLY_ca.pem"
THIRD_PARTY_TOPOLOGIES = ("cross-site", "scheme-change", "port-change")


def configure_topology(stack, device, base, server, https_server, topology):
    if topology == "scheme-change":
        base = base.replace("127.0.0.1", "localhost")
    elif topology == "port-change":
        base, server = stack.enter_context(fixtures(device))
        server.cookie_policy_top_tls = True
    server.cookie_policy_top_host = "127.0.0.1:" if topology == "cross-site" else "localhost:"
    server.cookie_policy_https_port = https_server.server_port
    return base, server


def new_server(certificate=CERTIFICATE):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), waydroid.Fixtures)
    try:
        waydroid.Fixtures.initialize_state(server)
        server.cookie_policy_tls = True
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate, PRIVATE_KEY)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        return server
    except BaseException:
        server.server_close()
        raise


@contextlib.contextmanager
def fixtures(device, certificate=CERTIFICATE):
    server = new_server(certificate)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    mapped = False
    try:
        device.adb("reverse", "--no-rebind", f"tcp:{port}", f"tcp:{port}")
        mapped = True
        yield f"https://localhost:{port}", server
    finally:
        if mapped:
            try:
                device.adb("reverse", "--remove", f"tcp:{port}", check=False, timeout=10)
            except (RuntimeError, subprocess.TimeoutExpired, OSError):
                pass
        server.shutdown(); server.server_close(); thread.join(timeout=5)
