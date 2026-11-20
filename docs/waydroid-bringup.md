# Waydroid bring-up findings

Date: October 31, 2026 (America/Phoenix).

## Current result after embedding patches

The initial startup failures described below are resolved for the bounded page tests by three Java overrides: permission-aware `GeckoNetworkManager`, separate provider-service lookup in `ServiceUtils`, and external isolated-content binding in `ServiceAllocator`. Gecko's native libraries are unchanged. Engine resources/code come from the engine APK while application identity, permissions and private storage remain with each host.

The data-page probe passes in the engine and external host. HTTP state tests pass for host A, host B, then A after relaunch: localStorage and persistent cookies remain separate and A retains its values. Both hosts report `ACCESS_NETWORK_STATE` ungranted and contain no Gecko implementation dependency. The fixtures explicitly permit loopback cleartext and report `navigator.onLine=true`. Initial tests accidentally used session cookies; those correctly disappeared on runtime restart, so persistence tests now use `Max-Age`.

Live concurrent tests pass with distinct app UIDs and distinct isolated renderer PIDs/UIDs. The inspector uses client-owned service records and caller UID attribution rather than process-name prefixes, because external renderer names retain the provider prefix. Sequential evidence: `artifacts/20261031-112227-882652/`; corrected concurrent attribution recheck: `artifacts/concurrent-recheck-20261031-112612/`. Earlier failed runner checks are retained as evidence and are not relabeled as passes.

The unmodified Gecko control still passes (`artifacts/stock-control-20261031-111733/`). GPU-service binding errors remain in external-host logs while tested pages paint; broader graphics/media/process behavior is not established. SELinux remains disabled in this pre-existing instance. The embedding tests were followed by a successful genuine framework-provider navigation trial, documented in [provider-prototype.md](provider-prototype.md).

The installed framework capture is `artifacts/platform-inventory-20261031-111308-644139/`, SHA-256 `aad6cda42d6849f719f32ddbd6e9629b95b65e117626c9879b355a746759f130`. The generated API33 overlay compiles the actual factory/private-access method signatures through an AGP 9.5/JDK21 probe. It requires a Java8 ABI adapter with an explicit bootclasspath overlay; plain `compileOnly` is insufficient. Inspection of the compiled AAR confirmed no `android.webkit` stubs are packaged. See [the integration instructions](../platform-api/README.md).

Final-source verification: all four debug APKs build; the five framework checks and both engine/external paint probes pass in `artifacts/20261031-112926-897953/`. Full HTTP A/B/A persistence plus held concurrent identity checks pass in `artifacts/20261031-113030-067066/`, with `embeddingPatched=true`, distinct host and isolated-renderer identities, no granted network-state permission and unchanged system provider. All 17 Python unit tests pass. The final generated ABI JAR hash is `88f90eca1c11cb8816335715f49735ba60a2caea78598190b256cbaa243cdf42`; its compiler-probe AAR contains only the probe class. Byte comparison confirms the patched Gecko AAR changes only `classes.jar`, retaining every native binary, manifest, asset and resource entry unchanged. The original verified backup remains 52,124,066,033 bytes; about 87 GiB remains free on the host.

## Environment

- Device fingerprint: `waydroid/lineage_waydroid_x86_64/waydroid_x86_64:13/TQ3A.230901.001/eng.aleast.20260403.113748:userdebug/test-keys`.
- Android 13, API 33, native x86_64; ARM translation is also configured.
- Effective build properties are `user` and `ro.debuggable=0`, despite the fingerprint label. This required regular system-app placement for provider eligibility.
- Selected provider at test time: `com.google.android.webview`, version `156.0.8078.47`. This is newer than the earlier backup-time observation; the project did not update it.
- SELinux reports `Disabled`, a pre-existing instance setting. Security results here cannot establish phone behavior under enforcing SELinux.
- Host free space at the start of this implementation session: approximately 93 GiB.
- The runner uses authenticated ADB and instrumentation. Waydroid's `run-as` fails with `setegid(AID_PACKAGE_INFO) failed: Operation not permitted`, so test results are returned by instrumentation within each test app's own UID.

## Framework baseline

All five checks passed against the selected stock provider:

1. Expected provider package identity.
2. Navigation to a local HTTP page and page-global JavaScript evaluation.
3. Synchronous `@JavascriptInterface` return values off the UI thread, with unannotated methods excluded.
4. Synthetic JavaScript subresource response from `shouldInterceptRequest`, invoked off the UI thread.
5. Native HttpOnly cookie write/read, with the cookie excluded from `document.cookie`.

The same host APK is intended to run against the future provider. These are initial high-value smoke checks, not complete WebView coverage, CTS, cross-app isolation or proof of full functionality.

## Initial Gecko control and external-host failure

Pinned engine: `org.mozilla.geckoview:geckoview:159.0.20261022150525`. The published POM identifies source revision `5add844c26613d7e4d84c799d6e23cf987b1240d`; the matching source JAR was inspected during diagnosis.

Stock Gecko successfully loads the data document in its own APK. The final control additionally verifies the expected title and first contentful paint. Loading Gecko's classes/native libraries from that APK into the external test host also starts native initialization. A provider context is required so engine resources and the `-greomni` path refer to the engine APK while identity and app-private directories remain those of the host.

The external-host run then shows two concrete failures:

- Gecko service binding fails with `ServiceAllocator$BindException: Cannot connect to process`, including the GPU process. The external host does not declare Gecko's services, and stock engine services are not exported for cross-package use.
- The host crashes with `SecurityException: ConnectivityService: Neither user ... nor current process has android.permission.ACCESS_NETWORK_STATE`, originating from `GeckoNetworkManager.updateNetworkStateAndConnectionType`. The external host intentionally has only `INTERNET`, which is a valid WebView host configuration.

Local evidence from the resource-context experiment is under `artifacts/20261031-102122-701127/`, particularly `external-host-logcat.txt`. The runner records the external probe as a failure, not a passing migration.

The final verification run is `artifacts/20261031-102459-274091/`: five framework checks passed, the stricter stock Gecko control passed (approximately 10.4 seconds), and the external host failed with the same startup issues. A negative provider-identity check in `artifacts/20261031-102500-469133/` correctly refused to run against an unexpected provider before any APK installation. All three APKs built successfully using the final toolchain. Python and shell syntax checks also passed. Approximately 89 GiB remains free.

These observations justify the embedding/process-hosting work in the plan. They do not establish that a complete Gecko native fork is necessary: the permissions failure may be fixable with a narrow Java-layer patch; the correct child-process topology still needs prototyping and security review.

## Next implementation gate

Implement the actual framework factory/per-view adapter and provider APK, using the now-demonstrated embedding path and captured platform ABI. Preserve app identity and private storage, keep content renderers isolated, and review cross-package bindings. Do not grant permissions or add service declarations to existing consumer apps.

The bounded external-host load/paint, persistent-state and simultaneous-host identity checks now pass. Expand security and behavioral coverage as the real provider is implemented, then perform controlled provider selection with rollback. The current package-context loading remains diagnostic: actual framework loading has separate factory names, classloader, native preparation and resource registration requirements.
