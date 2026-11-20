# Test-only TLS material

These private keys and certificates are public repository test fixtures. They are not secrets and must never be used outside the local cookie-policy test. The framework-host test APK trusts this CA only for `localhost`; no system or device trust store is changed. The server certificate contains `localhost` and `127.0.0.1` subject alternative names. Replace the complete fixture and matching app resource before expiry.
