# Test-only TLS material

These private keys and certificates are public repository test fixtures. They are not secrets and must never be used outside the local cookie-policy test. The framework-host test APK trusts this CA only for `localhost`; no system or device trust store is changed. The server certificate contains `localhost` and `127.0.0.1` subject alternative names. Replace the complete fixture and matching app resource before expiry.

`TEST_ONLY_localhost_only.pem` uses the same test key and CA but contains only a `DNS:localhost` subject alternative name. The opt-in hostname-mismatch scenario uses it with a separate host APK configuration that trusts the test CA for both loopback hostnames. It must not replace the existing dual-SAN certificate in the ordinary cookie fixture.
