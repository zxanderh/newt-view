# Gecko-backed Android WebView provider

The objective is an Android System WebView provider for unchanged applications. See [PLAN.md](PLAN.md) for architecture and release requirements.

The [implementation backlog](docs/implementation-backlog.md) specifies the remaining sequence, dependencies and acceptance tests. The [compatibility ledger](docs/compatibility.md) distinguishes prototype routes from validated behavior.

The repository contains a **selectable API33/x86_64 Gecko System WebView prototype**, plus cross-APK embedding and framework contract tests. A normal `android.webkit.WebView` now loads and paints through the provider. Page-world JavaScript evaluation and bounded WebStorage operations are implemented and tested. Java interfaces, cookies/global managers, framework interception and many settings remain unfinished. Google WebView remains selected outside guarded trials. See [prototype results and recovery](docs/provider-prototype.md).

## Build

Use Java 21, an Android SDK with `platforms;android-36`, `platforms;android-37.2`, and `build-tools;36.0.0`. Set `ANDROID_HOME` or provide an ignored `local.properties` with `sdk.dir`. The build script recognizes this machine's existing SDK and Java 21 installations. Gradle 9.6.0, Android Gradle Plugin 9.5.0, and GeckoView 159.0.20261022150525 are pinned. The wrapper verifies the Gradle distribution checksum.

```bash
./tools/build.sh
```

Build the real provider APK, loader-only host, and framework navigation test with:

```bash
./tools/build_provider.sh
```

This additionally requires the API33 public SDK and the recorded Waydroid framework capture described in [platform-api/README.md](platform-api/README.md). The output is `provider-app/build/outputs/apk/debug/provider-app-debug.apk`. The build verifies the APK factory ABI, native metadata, and exclusion of framework stubs. The APK runtime dependency resolution explicitly requires the patched Gecko artifact, including when it arrives through the adapter library.

The [JavaScript evaluation notes](docs/javascript-evaluation.md) describe the guarded `javascript` and `javascript-lifecycle` trials. [Java interface](docs/javascript-interface-feasibility.md) and [request interception](docs/interception-feasibility.md) diagnostics establish document-start synchronous Java and incremental binary engine transport paths; their [production plans](docs/implementation-backlog.md#immediate-next-batch) retain the remaining framework and stream contracts. After building the patched AAR, build `:engine-probe:assembleDebug` and run `python3 tools/engine_feasibility.py --probe all --serial <waydroid-serial>` to repeat the isolated diagnostics with the stock provider selected.

The default build prepares a patched Gecko AAR automatically from checksum-pinned upstream inputs and reviewed Java source overrides under `patches/geckoview/`. Native libraries remain upstream binaries. The changes make network-state permission optional and route isolated content services to the engine APK. See [network permissions](docs/gecko-network-permission-patch.md) and [process hosting](docs/process-hosting.md).

Build the upstream control with `./tools/build.sh -PgeckoNetworkPatch=stock`. Rebuild normally before testing the external host: the stock engine does not support that embedding arrangement. The property retains its existing name even though the patch set now also contains process-hosting changes.

The Gecko dependency needs compile SDK 37.2; the test applications retain min/target SDK 33 to exercise the installed Android 13 Waydroid image. The Gecko probe currently packages native x86_64 libraries only.

## Waydroid checks

An authorized, booted Waydroid ADB connection is required. These commands do not need sudo and refuse non-Waydroid devices. Specify `--serial` if multiple devices are connected.

```bash
./tools/waydroid.py baseline
./tools/waydroid.py smoke --expected-provider com.google.android.webview
./tools/waydroid.py probe
./tools/waydroid.py all --expected-provider com.google.android.webview
./tools/waydroid.py isolation --concurrent --hold-ms 20000
```

Every run writes results to a new directory under `artifacts/`, including the device fingerprint, selected provider version, JSON results, APK hashes, instrumentation output, and probe-UID-filtered logs. Results are local and ignored by Git. Failed probes return a nonzero exit status and include recognized startup errors from scoped logs. See [the bring-up findings](docs/waydroid-bringup.md).

The runner installs or replaces only these disposable project packages, then force-stops them after execution:

| APK | Purpose |
| --- | --- |
| `dev.geckowebview.frameworkhost` | Uses only `android.webkit` APIs. Tests provider identity, JS evaluation, synchronous annotated Java interfaces, synthetic subresource responses, and HttpOnly native cookie access. |
| `dev.geckowebview.engineprobe` | Contains the engine and provider-owned isolated service. Requires successful navigation, expected title, and first contentful paint. The stock-build property selects an unmodified engine control. |
| `dev.geckowebview.externalhost` | Has no Gecko dependency or service declarations. Loads the engine APK while retaining host identity and private storage. |
| `dev.geckowebview.externalhostb` | Second host with shared test source and a distinct application ID/UID. |

The external host uses an explicit query for the engine test package to permit this diagnostic load on Android 13. That test-only declaration is not proof of arbitrary-app provider loading. No engine services are added to the host, no extra host permissions are granted, and no renderer sandbox is disabled.

The `isolation` action visits one HTTP origin as A, B, then A again. It asserts separate cookies/localStorage and A's persistence after force-stop/relaunch. Cookies use `Max-Age` because session cookies need not survive runtime shutdown. `--concurrent` additionally overlaps held hosts and checks ActivityManager service attribution against live process PIDs/UIDs. It verifies that the hosts request no network-state permission and contain no Gecko implementation classes. These are bounded integration checks, not a complete isolation audit. Test manifests permit cleartext for loopback HTTP fixtures.

The tests use local HTTP fixtures through a temporary `adb reverse` mapping. The mapping is removed afterward and never overwrites an existing mapping. Cookie writes affect only the disposable framework host's own provider profile. Neither system provider selection nor installed user apps, OS images, root policy, SELinux settings or Waydroid persistent properties are modified by the runner. Failed/crashed probes remain failures; they are not counted as expected successes.

The separate `tools/provider_trial.py` controller verifies backup records, exact installed framework identity, APK signatures and linkage before an explicitly requested temporary provider selection. It restores the previous provider on completion/failure and arms an independent rollback watchdog. Its default mode is read-only verification. Installation as a regular system app in Waydroid's overlay was required on this instance because its effective build is `user`, not debuggable; no framework signature-check code or properties were changed. This is distinct from the embedding-only runner above.

To remove the test applications:

```bash
adb -s <waydroid-serial> uninstall dev.geckowebview.frameworkhost
adb -s <waydroid-serial> uninstall dev.geckowebview.externalhost
adb -s <waydroid-serial> uninstall dev.geckowebview.externalhostb
adb -s <waydroid-serial> uninstall dev.geckowebview.engineprobe
```

Read-only platform inventory and process inspection are documented in [platform-inventory.md](docs/platform-inventory.md) and [process-hosting.md](docs/process-hosting.md). The [platform ABI overlay](platform-api/README.md) is compile-only and must never be packaged into an APK.

## Existing backup

A verified cold backup and restore instructions are at `/home/zane/waydroid-backups/20261031-095143/`. It covers the original Waydroid images, overlays, configuration and Android user data. Keep that backup until provider installation, update and recovery are validated.

Record the unchanged stock Java-interface contract with `python3 tools/java_interface_baseline.py --serial <waydroid-serial>`. Its successful status means observation collection completed, not that a candidate passed conformance.
