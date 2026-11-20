# Gecko-backed Android System WebView provider

Status: revised proposal, October 31, 2026. Supersedes the application-wrapper plan.

Execution backlog added November 1, 2026: [ordered remaining implementation work](docs/implementation-backlog.md), [compatibility ledger](docs/compatibility.md), and [captured per-entry inventory](docs/api33-api-inventory.csv). Use those for task order and completion evidence; this file retains the architecture and release contract.

## Objective and first supported target

Deliver a fully functional Android System WebView provider backed by Mozilla Gecko. Existing APKs must continue using `android.webkit.WebView`, `WebViewClient`, `WebChromeClient`, `CookieManager` and related framework classes without rebuilding, changing imports, adding dependencies, or modifying layouts.

First development target: **the installed x86_64 Waydroid instance**, for rapid provider bring-up and automated regression testing. First physical release target supplied by the user: **OnePlus 7 Pro, LineageOS 24, Magisk**. LineageOS documents the device as [guacamole](https://lineageos.github.io/lineage_wiki/devices/guacamole/variant1/) and [LineageOS 24 as Android 17](https://lineageos.github.io/lineage_wiki/gapps/). Device properties and the exact installed ROM source revision remain authoritative; capture them before choosing platform interfaces. Verify enabled app ABIs, including 32-bit app support, rather than assuming an arm64 device runs only 64-bit applications.

Full functionality is the release objective. Early milestones will be incomplete engineering previews, not a reduced definition of success. Scope the first release to this ROM/platform family; add Android versions and ROMs through explicit ports and regression runs.

## Current implementation checkpoint

November 9: [document-start synchronous Java transport](docs/javascript-interface-feasibility.md) passes first-script, cross-origin/dynamic frame and CSP gates without prompts. [Binary response transport](docs/interception-feasibility.md) passes incremental byte identity, cancellation and a separate local pipe-pressure check. [Request routing](docs/request-routing.md) passes two-session ownership traces and records redirect/metadata limits. Production framework Java interfaces and interception remain open.

November 8 final regression: [the checkpoint](artifacts/evaluation-checkpoint-20261108-161629/validation-summary.json) records 130 passing host tests and thirteen passing guarded Waydroid scenarios on provider APK `9df819cbf3fd2d9e47c31df20920eb2f3581594cd9a12393f4d64939702a02c6`. This includes both JavaScript scenarios plus the prior storage, lifecycle, threading, profile, HTTP and paint checks. All 13 packaged Gecko native libraries match upstream; the source and artifact hashes are retained. Java interfaces and framework streaming interception remain open, with concrete implementation plans linked from the backlog.

November 8: [page-world evaluation](docs/javascript-evaluation.md) matches stock in 76 conversion/CSP cases and 100 ordered callbacks. [Standalone engine proofs](artifacts/engine-proofs-20261108-161129-701555/proof-results.json) pass synchronous Java scalar transport and script/main-document interception while preserving original URL/origin. Java interface and interception framework routes remain unfinished; [the backlog](docs/implementation-backlog.md) retains their implementation and compatibility gates.

The Gradle project, framework-only host, engine control, two external hosts and ADB instrumentation runner are implemented. Eight checksum-pinned Java overrides in Gecko's AAR cover optional network-state permission, provider-owned external content services, creator-Looper/lifecycle handling and storage/evaluation bridges. Five modified packaged script entries and five added modules/actors expose storage and evaluation bridges plus gated Java-interface, request-routing and streaming diagnostics. Native libraries remain upstream. Both external hosts load HTTP and paint without Gecko dependencies, host service declarations or network-state permission. A/B/A embedding tests verify separate localStorage and persistent cookies, including persistence after relaunch. Held concurrent hosts have distinct app UIDs and isolated renderer UIDs/PIDs attributed through live ActivityManager records.

The installed Android 13 framework has been inventoried and checksum-verified. Generated compile-only provider ABI stubs compile the real factory/private-access signatures in an isolated AGP probe, with no framework stubs in its AAR. The ABI-facing adapter requires the documented Java 8 bootclasspath overlay; the rest of the project uses Java 17 source with JDK 21.

An API33/x86_64 provider APK now implements the real framework factory and a limited per-view adapter. A guarded on-device trial selected `com.android.webview`, created an ordinary framework WebView with no Gecko dependency, and passed navigation/title/progress/callback and screenshot-pixel checks. The previous Google provider was restored and remains selected. The tested prototype is installed as a regular system app in Waydroid's existing overlay; no framework code, global signature policy or build properties were changed. A small freestanding native loader shim satisfies the platform's native-library metadata path; Gecko's own native libraries remain upstream.

November 1: the genuine-provider HTTP/lifecycle scenario passes against both providers, including HTTP A/B, back/forward/reload/redirect, sibling survival, detach/reattach, server-gated active stop/replacement/destruction, and Activity recreation after explicit old-view disposal. Disconnected main-frame GET errors reach modern and legacy clients with successful recovery. Sampled Gecko host/renderer identities disappear after host force-stop. The trials exposed a network-state JNI telemetry crash (fourth Java override) and an incorrect cancellation-to-error mapping (fixed adapter). Latest evidence is `artifacts/provider-trial-20261101-134311-617330/`; P01 remains open for TLS, full navigation/error metadata and ordering, retained/live-view recreation, and per-view resource measurements.

P02 profile work now honors the framework's data-directory suffix before runtime startup. Paired profile trial `artifacts/provider-trial-20261101-142449-852783/` verifies separate default/A/B live cookie namespaces, shared state on returning to the same process, three simultaneous host processes under one UID, and distinct native profile files through in-app descriptor evidence. The same APK passes HTTP/lifecycle regression `artifacts/provider-trial-20261101-142548-848566/`. See [profile ownership](docs/profile-ownership.md) for the exact scope; manager initialization, other loopers, localStorage and crash-durability contracts remain open.

The subsequent lock trial `artifacts/provider-trial-20261101-215739-152703/` verifies default/suffix conflict rejection before Gecko startup and retry in the same competitor process after owner exit. A process-held Java coordination lock complements Gecko's native profile lock. Distinct-profile and HTTP/lifecycle regressions pass on the rebuilt candidate (`220055-699776` and `220246-076277`). Manager initialization, supported loopers, post-creation fault handling and storage/resource contracts remain open.

November 2: [creator-Looper handling](docs/threading.md) now supports the tested cold background HandlerThread and unattached main-thread cases, with callbacks on the creator Looper. Both providers reject the tested subsequent main-thread view after background-first initialization. The earlier [final-build batch](artifacts/provider-trial-20261102-064424-917269/regression-batch.json) passes six scenarios, including profile setup failure/repair in the same PID and previous HTTP/profile/lock regressions. The provider now supplies process lifecycle state through framework Application callbacks without requiring AndroidX Startup in the host. The [new final regression batch](artifacts/provider-trial-20261102-072746-353525/final-regression-batch.json) passes strengthened main/background lifecycle trials plus seven regressions; all 102 Python tests pass. Each lifecycle case loads a fresh document after returning from HOME in the same PID. Rollback now requires settled current/preferred provider and RELRO state. P02 remains open for lifecycle edge cases involving late registration with unknown activities and foreground-service/intermediate process importance, global manager startup, other Loopers and window/input/media combinations, post-native faults, and storage/resource bounds.

The first manager slice implemented [WebStorage acquisition and real storage deletion](docs/storage-manager.md), including before first-view construction. The [November 2 storage checkpoint](artifacts/provider-trial-20261102-172204-665416/validation-summary.json) passed 110 Python tests and ten paired Waydroid scenarios on one final APK. IndexedDB survives a process restart, both pre-view and existing-view deletion remove it, and a same-process cookie survives the latter clear. That slice needed no additional engine patch, root action or system-overlay change.

November 6: the [origin-storage trial](artifacts/provider-trial-20261106-194511-106137/provider-trial-result.json) adds origin enumeration, real usage/quota callbacks and deletion that preserves another port on the same host. The quota setter follows the captured stock no-op behavior. [Warm-profile upgrades](artifacts/storage-origin-warm-20261106-195118/warm-profile-result.json) preserve IndexedDB and reload the patched protocol after old compiled caches; runtime startup currently purges those caches. [Input tests](artifacts/storage-origin-inputs-gecko-20261106-195404/input-matrix-result.json) cover missing/invalid origins and paths. The APIs currently cover default-context HTTP(S) origins and report Gecko's quota estimates. Other origin attributes/schemes, per-view DOM storage settings, manager-first/background-view policy, CookieManager and other managers remain open; P02 and P05 are not complete.

The [November 6 validation](artifacts/provider-trial-20261106-194511-106137/validation-summary.json) passes all eleven paired scenarios and 120 host tests on APK `6f89f5222a7017c73e938ae928f523e9eab417100dfc042cd49b3fdd6f2bf880`. Native APK libraries are byte-identical to the prior checkpoint. A stalled Android RELRO helper required restarting only Waydroid; an informational boot dialog then had to be dismissed before the unchanged paint check passed. Failed attempts and recovery records remain linked. Google WebView is selected and preferred, and the original backup remains intact.

Next: complete global managers/cookies, JavaScript evaluation and synchronous Java interfaces, request interception, remaining settings and lifecycle contracts, then broaden compatibility tests. This prototype is not a fully functional drop-in provider yet. GPU-service binding/fallback behavior, full scroll semantics, other ABIs/platforms and production security behavior remain open. See `docs/provider-prototype.md` for exact trial and recovery evidence.

The user freed disk space after backup. Approximately 93 GiB was available at the start of implementation and 89 GiB after toolchain/dependency downloads; the earlier space blocker is resolved. The original verified backup remains intact.

## Recommended design

Build a real **provider APK implementing Android's internal WebView backend**, with a narrow Gecko embedding layer and a Magisk integration module for the target ROM. Preserve stock GeckoView where practical, but budget for a small downstream Gecko patch set. A public-API-only GeckoView wrapper is a hypothesis to test, not a constraint that can override compatibility.

```text
Unchanged application APK
  android.webkit.WebView and framework managers
    platform-specific WebViewFactoryProvider implementation
      WebViewProvider + real framework callbacks/settings/managers
        Gecko embedding adapter, JNI and narrowly scoped engine hooks
          Gecko compositor / DOM / JS / networking / storage
          isolated child processes with authenticated per-host ownership

Magisk integration: provider eligibility, any required loader/process glue,
                   exact-ROM checks, installation, update and rollback
```

Keep the actual framework WebView as the object seen by applications and callbacks. Do not introduce replacement public classes or instantiate another framework WebView internally. Prototype attaching a Gecko rendering view to the existing framework view; retain that approach only if it satisfies drawing, input and lifecycle contracts. Otherwise adapt the compositor to the provider host directly.

The [AOSP WebViewProvider interface](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/core/java/android/webkit/WebViewProvider.java) defines per-view behavior and view/scroll delegates. The [factory interface](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/core/java/android/webkit/WebViewFactoryProvider.java) provides creation and global managers. These hidden contracts must be compiled against the exact target platform, with separate adapters where versions differ. Compile-time platform stubs must not be packaged as duplicate framework classes.

## 1. Device and framework baseline

### Waydroid first: automated development loop

Local inspection on October 31 confirmed an x86_64 MAINLINE/GAPPS image with ARM translation configured, Android 13 / API 33, and Google WebView 147.0.7727.111. The image is a userdebug/test-keys build and reports SELinux disabled; this is a pre-existing condition, not a project change. Passing isolation tests here will not validate enforcing SELinux on the phone. Noninteractive sudo is now available; the user explicitly restricts privileged work to necessary Waydroid changes.

Before changing Waydroid, a cold backup of `/var/lib/waydroid` and `/home/zane/.local/share/waydroid` was created in `/home/zane/waydroid-backups/20261031-095143/waydroid.tar.zst`. The archive completed successfully, its full compressed/tar stream was read and verified (66,171 members), and SHA-256 and restore instructions are recorded beside it. Its size is 52,124,066,033 bytes. It initially left approximately 4.7 GiB free on the host; the user subsequently freed space, resolving the build-storage blocker.

After backup verification, the container/session was started and this host's existing ADB public key was added to Android's previously absent `/data/misc/adb/adb_keys`. No private key was copied, existing authorizations were not replaced, and ADB authentication remains enabled. ADB connects to `192.168.240.112:5555`; rediscover the address after restarts. Persistent provider configuration, installed apps and image files were left unchanged. Baseline measurements and the exact change record are stored beside the archive. The automated provider test harness remains to be implemented.

Use native x86_64 Gecko artifacts for this target. ARM translation may be useful for later consumer-app checks, but must not be the primary provider validation path. Match platform interfaces to Waydroid's actual build; if it differs from the phone, maintain two explicit adapters and test both rather than assuming compatibility.

Establish this automated loop before broad implementation:

1. Start the Android session and establish an explicitly selected ADB connection. Waydroid documents [ADB over its instance IP](https://docs.waydro.id/faq/using-adb-with-waydroid). Confirm boot completion, build fingerprint, ABI and provider baseline.
2. Create an offline backup of the instance images, configuration and app data, with a proven restore procedure. Do not assume Waydroid provides atomic live snapshots. Prefer a separate disposable development instance/image where practical.
3. Provide an explicit, narrowly scoped privileged deployment path for image/config changes. Keep routine APK deployment, instrumentation and log collection on ADB. Do not require a broad passwordless sudo grant.
4. Build and install the provider, apply the Waydroid-specific provider integration, select it, then restart affected test-app processes. Assert the actual selected provider before every run.
5. Run unchanged framework-only host APKs and instrumented contract tests, local HTTP/HTTPS fixtures, multi-app isolation checks and relevant platform/AndroidX suites.
6. Collect machine-readable results, logcat, native crash artifacts where accessible, screenshots and timings, tagged with the exact image/engine/provider revisions. Compare against a recorded stock-provider run.
7. Restore the known-good provider/image after failed deployment and exercise clean-start and reboot scenarios. Gate promotion on repeatable passing results, not a single successful load.

Waydroid-specific integration replaces Magisk during initial development; keep it separate from the provider and Gecko adapter. Test app-private storage and security policies explicitly because container behavior must not accidentally conceal permission or sandbox defects. Keep phone validation running from the first viable provider build: ARM64/native linking, Qualcomm graphics, hardware codecs/DRM, cameras, sensors, audio, suspend, SELinux and Magisk/OTA behavior remain physical-device gates.

This sequencing reduces iteration cost and allows unattended tests; it does not remove the Java bridge, interception, process-hosting or complete-contract work. Confirm that useful test execution works unattended with the installed compositor/session setup; full headless graphics support is not assumed.

Before modifying the phone, collect a read-only baseline:

- Build fingerprint, Android release/SDK, Lineage build and source revisions, ABI list, security patch, Magisk version, enforcing status and enabled users/work profiles.
- `dumpsys webviewupdate`, selected provider package/version, provider candidates and their signatures, relevant ROM resource configuration and package metadata.
- Existing provider startup, package layout, native libraries, loader path, renderer services, SELinux domains and crash/update behavior.
- A representative installed-app test set, including JavaScript-heavy hybrid apps, third-party SDKs, authentication and media.

Pin matching Lineage/AOSP framework sources and engine sources in a reproducible manifest. Trace provider selection and loading on that revision; do not assume current AOSP main is identical to the installed ROM.

Android checks provider eligibility, including package/signature constraints; root does not make an arbitrary APK automatically eligible. The [provider requirements](https://chromium.googlesource.com/chromium/src/+/HEAD/android_webview/docs/webview-providers.md) describe these checks. Use a distinct project package and make a narrowly scoped ROM-specific configuration or framework adaptation as required. Do not depend on signing with Google's keys or merely renaming a package.

## 2. Provider loading and native initialization

Implement the target factory entry point, required creation method and provider interfaces. Some platform revisions expect class names containing `chromium`; preserve loader-required names as small compatibility entry points without using Chromium as the renderer.

Audit package resource loading, classloader boundaries, hidden-API access, native linker namespaces, library metadata, JNI registration, native-library preparation/RELRO and WebView zygote interactions. The [framework loader](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/core/java/android/webkit/WebViewFactory.java) is the starting point. Decide which expectations can be satisfied by the APK and which need a ROM-specific integration patch. A dummy native library is not evidence that engine startup is correct.

Build the smallest provider that loads in a separate unchanged test APK and renders a page through Gecko. Exercise static calls and manager acquisition before constructing a WebView, cold start, background initialization where supported, XML inflation and subclass construction. Verify operation without application manifest additions. All mandatory interface methods must link; temporary scaffolding implementations are recorded as incomplete and never count toward release acceptance.

Keep native loading and storage initialization lazy enough to respect framework startup rules and `setDataDirectorySuffix`. Account for arbitrary permitted application loopers, several application processes, and host apps already using their own GeckoView or other native engines. Detect native/classloader conflicts early.

## 3. Process hosting: first major feasibility gate

Stock GeckoView is normally embedded into an app at build time. Loading its classes from a provider APK does not merge its manifest into every host app. Audit the [Gecko manifest](https://searchfox.org/firefox-main/source/mobile/android/geckoview/src/main/AndroidManifest.xml) and [process manager](https://searchfox.org/firefox-main/source/mobile/android/geckoview/src/main/java/org/mozilla/gecko/process/GeckoProcessManager.java) against this provider model.

Prove that arbitrary unchanged hosts can launch and bind the required Gecko child processes. First test provider-owned isolated services with authenticated per-host allocation; investigate platform external-service or framework-assisted hosting where necessary. Service declarations, export rules, classloading, UID attribution, process limits and supported Android binding mechanisms must be resolved together. An application-wide browser service sharing all hosts' identity or storage is not acceptable.

Keep app-private profiles, permissions and credential access under the host application's security boundary. Any provider-owned broker must authenticate the caller UID and isolate sessions and file descriptors; it must not grant a host permissions it lacks. Isolated renderer identities and app identities are different concepts, as Mozilla's [isolated-process documentation](https://firefox-source-docs.mozilla.org/mobile/android/geckoview/project/isolated-process/overview.html) explains. Do not disable sandboxing or run browser/rendering processes as root to solve launch problems.

Exit gate: two unchanged apps run concurrently with independent cookies, files, permissions, network policy and crash recovery. Killing either app or renderer does not expose or corrupt the other. Repeat with two processes in one app, separate users and supported work profiles. This gate determines whether stock packaging suffices or a Gecko process-hosting patch is required.

## 4. Complete the framework behavior contract

Create `docs/compatibility.md` covering every platform entry point and overload, including deprecated behavior that still has a framework contract. Record implementation, engine hook, callback thread/order, target-SDK-dependent semantics, tests and completion state. Compile coverage is necessary but does not establish functional coverage.

Implement these workstreams:

| Workstream | Required behavior |
| --- | --- |
| View and compositor | Measurement, draw/capture, clipping, transforms, transparency, offscreen rendering, scrolling, zoom, hit testing, visual state, touch, focus and lifecycle. |
| Android UI integration | IME, editable fields, selection/action mode, accessibility tree, autofill, content capture/translation where required, configuration changes and nested scrolling. |
| Navigation and state | URL/header/POST/data loading, base URLs, redirects, history, back-forward lists, save/restore, popups, multiple windows, downloads and error callbacks. |
| Settings | Actual framework `WebSettings` implementation, per-view isolation, defaults, app-target compatibility, file/content access, mixed content, JavaScript, media and user agent policies. |
| JavaScript | Page-context evaluation, result conversion, `javascript:` loading, synchronous annotated Java interfaces, object lifecycle, frames and web message channels. |
| Networking | Synthetic interception responses, streaming, status/headers, redirects, authentication, TLS/client certificates, proxies, cleartext policy, app trust configuration and request attribution. |
| Local content | Host APK assets/resources, `file:` and `content:` handling, URI grants, `loadDataWithBaseURL`, origin/CORS/CSP/secure-context semantics and AndroidX asset-loader interception. |
| Persistent state | CookieManager, WebStorage, WebViewDatabase, geolocation permissions, auth/cert state, cache, service workers, data clearing and process data-directory suffixes. |
| Browser/OS features | JS dialogs, permission requests, file chooser, fullscreen/video, audio focus, printing, archives, find-in-page, safe-browsing contracts, renderer management and diagnostics. |

Do not replace missing required functionality with silent no-ops, unconditional success or migration instructions. Document platform-defined obsolete/no-op behavior separately from unfinished implementation. A missing mandatory feature blocks the full-functionality release.

### Native JavaScript bridge

Prototype `addJavascriptInterface` semantics early using Java objects passed by unchanged host apps. Verify annotation exposure, reflection restrictions, value conversion, synchronous return values, execution thread, frames, registration/removal timing and object retention. Preserve documented app-target-dependent behavior while testing its security boundary.

Mozilla's [evaluation test documentation](https://firefox-source-docs.mozilla.org/mobile/android/geckoview/contributor/junit.html) uses a support extension for evaluation. Do not assume its asynchronous messaging mechanism can implement the synchronous Java bridge. Use an internal embedding hook if needed. Design a reviewed IPC/JNI call path that can wait for a Java result on the appropriate thread without blocking the Android UI or introducing reentrant deadlocks. Handle Java exceptions, renderer crashes, navigation and object lifetime explicitly. A Promise proxy is not compatible.

### Request interception and local origins

Implement the framework's [request interception contract](https://developer.android.com/reference/android/webkit/WebViewClient#shouldInterceptRequest(android.webkit.WebView,%20android.webkit.WebResourceRequest)), including returning an application's stream as a browser response. Locate the appropriate Gecko network-channel hook; prove that public APIs suffice or patch the engine narrowly. Preserve callback threading, response ownership, cancellation, backpressure and error handling. Navigation delegates alone do not cover this behavior.

Use interception and loading fixtures for assets, API-driven synthetic pages, subresources, range requests, cache, service workers and concurrent requests. Avoid an independent HTTP client standing in for Gecko networking. Host APK asset access must use the host context; provider resources use the provider context. Do not substitute a loopback origin for the requested document origin.

### Settings, storage and application policy

Implement per-view settings even when stock Gecko exposes an option at runtime scope; add a session/document policy hook where necessary. Test conflicting settings in neighboring WebViews. Treat app-wide pause/timer operations according to their framework contract.

Native cookie operations must cover HttpOnly/Secure/SameSite and partitioning where required, synchronous reads, asynchronous writes, third-party policy, flush and clearing. Avoid DOM-only cookie emulation. Namespace profiles by host app/user and application-selected data suffix; use locking and documented process behavior to prevent corruption.

Translate Android app network security configuration, trust anchors, permission decisions and URI grants into engine enforcement. These are mandatory compatibility work, not deployment settings. Protect credentials and profiles across providers; preserve existing Chromium data and choose an explicit first-run migration strategy. Reauthentication may be necessary until a tested importer exists, and must be disclosed before installation. Never overwrite the stock profile in place.

## 5. AndroidX WebKit and Chromium-specific expectations

Inventory the AndroidX versions used by the test apps. Implement the support-library reflection entry point and cross-classloader boundary interfaces for declared features. Include web message ports/listeners, document-start scripts, proxy control, service-worker integration, tracing, process inspection and newer profile APIs where selected for support. Advertise feature flags only after end-to-end tests pass. Inventory unguarded callers as compatibility requirements rather than hiding them behind feature detection.

Separate framework functionality from optional provider features. Chrome DevTools Protocol, Chromium trace formats, MHTML and vendor/private SDK assumptions may require dedicated compatibility implementations. Inventory and test these explicitly; Gecko's native debugging protocol is not automatically interchangeable with Chrome remote debugging. Do not claim arbitrary private Chromium ABI compatibility.

The release claim must name the supported platform and AndroidX feature set. Full provider functionality does not imply identical rendering quirks or every website accepting a different browser engine. Track web compatibility and commercial DRM/device-service restrictions separately from missing provider APIs; report unresolved app failures honestly.

## 6. Magisk deployment for the target phone

Produce a signed provider APK and a versioned Magisk module. Choose the exact resource/configuration/framework integration mechanism only after inspecting this ROM. Plain overlays cannot be assumed to override all provider checks; broad certificate-verification bypasses are not an installation strategy.

The module should verify the ROM fingerprint or an explicitly supported interface signature, ABI, required packages and integration revision before activation. Keep root in installation/maintenance paths; apps use the provider without root prompts or elevated execution. Limit SELinux changes to demonstrated requirements and retain enforcing mode.

Retain the stock provider and record its selection. Implement explicit activation and recovery commands, a disable-from-recovery path and a tested uninstall/rollback procedure. Installation and upgrade must handle all enabled users, library preparation and host-process restarts. Do not silently switch back to Chromium on individual page loads or call that Gecko compatibility; rollback is an explicit operational action.

Validate boot, first unlock, reboot, module disable, uninstall, provider crash and ROM OTA mismatch. Fail closed on unsupported ROM changes so the integration cannot boot-loop the phone. Do initial loader experiments on a matching emulator/userdebug build, then use the physical phone for GPU, media, input and vendor behavior. Some failures may require a targeted Lineage framework build; Magisk availability does not guarantee every platform adaptation is safely deliverable as a module.

## 7. Verification and definition of done

Run target-release `CtsWebkitTestCases` and relevant host-side/startup tests, relevant AndroidX WebKit tests, Gecko embedding tests and project regression fixtures. AOSP's [WebViewStartupTest](https://android.googlesource.com/platform/cts/+/refs/heads/main/tests/tests/webkit/src/android/webkit/cts/WebViewStartupTest.java) illustrates why startup scenarios need fresh host processes. Pin actual test sources to the target ROM release.

Use two independent unchanged host APKs for all cross-app isolation tests. Include Java/Kotlin callers, XML inflation, WebView subclasses, multiple windows, background startup, multiple processes, 32-bit hosts if supported, work profiles and R8-built apps. Run representative installed apps without dependency injection or rebuilding them against project APIs.

Maintain a results ledger: every test executed, baseline result on the same ROM's stock provider, Gecko result and root cause. Pre-existing ROM failures and demonstrably engine-specific test assumptions may be documented individually; do not discard whole suites to produce a passing percentage. Passing WebView tests alone does not establish whole-device CTS/GMS certification.

Release acceptance:

1. Every required provider entry point works on the declared ROM; no unimplemented production paths.
2. No unexplained failures in the applicable contract suites; any justified exceptions published individually and consistent with the release claim.
3. Representative unchanged apps pass end-to-end flows, including synchronous JS bridges, asset-loader interception, authentication, file upload, accessibility and media.
4. Independent apps/processes/users preserve storage, permission and crash isolation; no root execution or disabled sandbox required.
5. Performance budgets established from device measurements pass for startup, rendering, memory, responsiveness, process churn and battery impact.
6. Provider update, uninstall, failed update, ROM OTA rejection and recovery are tested; source/licensing and security-update ownership are documented.

## 8. Repository and build outputs

```text
provider/                 APK, target factory entry points and framework adapters
platform-api/             Generated compile-only interfaces for pinned ROM revisions
gecko-adapter/            Runtime, session, compositor and callback integration
gecko-patches/            Minimal versioned patch series and upstream references
native/                   JNI, loader and bridge integration as required
androidx-boundary/        Feature negotiation and support-library compatibility
magisk/                   Target-specific installer, checks and recovery paths
tests/                    Unchanged host APKs, adversarial fixtures and device suites
test-pages/               Local deterministic HTTP/HTTPS scenarios
tools/                    Source pinning, builds, deployment and results collection
docs/                     Contract matrix, design decisions and maintenance policy
```

Build reproducibly from pinned platform/Gecko revisions with signed artifacts, symbols and notices. Engine modifications must retain their source and licensing obligations. Ship incremental engine security updates with compatibility smoke tests and a known-good rollback artifact. Own framework ports when Lineage updates its provider contract.

## 9. Milestones and realistic sizing

These are provisional engineering estimates, not evidence that complete parity is solved. Revise after process-hosting, bridge and interception prototypes. The earlier 10–16 week wrapper estimate does not apply.

| Milestone | Planning range | Exit evidence |
| --- | --- | --- |
| M0: target audit and architecture | 2–4 weeks | Pinned ROM interfaces; test baselines; loader/process/bridge design and build setup. |
| M1: genuine provider bring-up | 4–8 additional weeks | Unchanged APK renders Gecko; factory/managers load; isolated concurrent hosts work; recovery tested. |
| M2: hardest compatibility hooks | 2–4 additional months | Synchronous Java bridge, interception, local origins, cookies, per-view settings and app policy demonstrated. |
| M3: complete framework and AndroidX implementation | 4–8 additional months | All mandatory surfaces implemented with contract coverage; device app matrix substantially passing. |
| M4: stabilization and release | 2–4 additional months | Acceptance gates pass, performance tuned, OTA/update/recovery validated. |

For planning, allocate approximately **12–24 months with 4–6 experienced Android/Gecko/native engineers plus dedicated QA**, with substantial uncertainty. This is a staffing estimate, not a promise of universal app compatibility. A single developer should expect a multi-year effort for the complete objective. Early provider rendering can happen much sooner and must not be confused with completion.

First implementation slice: capture the live Waydroid baseline, establish its automated test/deploy/recovery loop, then implement provider selection and factory loading and render a local page inside an unchanged test APK. Investigate process hosting before expanding API coverage. Capture the OnePlus ROM baseline alongside this work and port the first viable build early. If a gate requires engine/framework patches, implement them and revise estimates; do not lower the full-functionality objective to an app wrapper.

November 9 final validation: [the checkpoint](artifacts/bridge-stream-checkpoint-20261109-191553/validation-summary.json) passes 132 host tests, thirteen guarded provider scenarios and four standalone engine probes on APK `2edf9976fe7ef3c5c87b8a548ce66a069229bfdb560fc6ee00c4de0c794264a3`. All thirteen packaged Gecko native libraries match upstream. Document-start synchronous scalar calls, binary streaming/cancellation, local pipe pressure and two-session routing are demonstrated; production Java object registration/dispatch and framework interception remain open. Google WebView is selected/preferred with settled RELRO state, and the original backup is preserved.
