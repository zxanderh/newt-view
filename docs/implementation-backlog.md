# Remaining provider implementation backlog

Updated November 21, 2026. This is the execution order for completing the API33 Waydroid provider, followed by the phone port. [PLAN.md](../PLAN.md) remains the architecture and release contract. [provider-prototype.md](provider-prototype.md) records what currently works. [compatibility.md](compatibility.md) and its CSV are the per-entry work ledger.

## November 21 working state

The 13-patch build passes the paired global CookieManager scenario, the cookie core regression and the 24-case HTTP redirect matrix. The full cookie scenario matches stock through the global phases and stops at the unsupported per-view getter. All 240 host tests pass. The six guarded trials restored Google WebView 157.0.8103.50 and settled both RELRO jobs. The original backup is preserved and the phone was untouched. [Validation and artifact hashes](../artifacts/cookie-global-checkpoint-20261121/validation-summary.json)

The expanded CookieManager fixture measures global HTTP and document behavior separately, then checks ordinary and partitioned cookies in two views with opposing third-party settings. Stock Google WebView 157.0.8103.50 passes. The previous Gecko APK stops at its unsupported global getter before it creates the first view. [Paired control](../artifacts/cookie-policy-control-20261121/cookie-global-policy/provider-trial-result.json) · [Stock HTTPS policy](../artifacts/cookie-third-party-stock-20261121/target-33-confirmed/cookie-policy-result.json)

## November 20 working state

The twelve-patch build passes the paired HTTPS network check. Gecko accepts the app's configured CA for `localhost`, rejects the same leaf for the IP host and blocks the denied HTTP destination of a trusted HTTPS redirect. The app's SSL error callback and failed-page completion still differ from stock. [HTTPS validation](../artifacts/host-trust-checkpoint-20261120/validation-summary.json)

The eleven-patch build enforces the app's cleartext policy on tested HTTP loads, redirect targets, parser images and worker fetches. The network checks match stock for target SDKs 33 and 25. The default-config redirect matrix and interception lifecycle still pass, as do all 234 host tests. Page callback parity and app-specific TLS trust remain open. [Host network validation](../artifacts/host-network-checkpoint-20261120/validation-summary.json)

The latest APK reuses the ten-patch engine. This batch exercises JavaScript URL replacements, legacy and conflicting WebSettings, target-28 and target-33 data loading, and cross-origin redirect history. [Validation summary](../artifacts/remaining-easy-r2-20261120/validation-summary.json)

The follow-up APK reuses the ten-patch engine. Paired trials passed for encoded data loads and HTTP 302 history, and both providers tracked the same dynamic content height. The viewport and physical scroll measurements still differ. [Follow-up validation](../artifacts/easy-deferred-final-20261120/validation-summary.json)

The seven-patch x86_64 AAR and packaged provider APK passed the paired image lifecycle trial, including dynamic image preload, and the paired settings trial. The settings fixture now waits for the top document and iframe to reach the same geometry threshold after the zoom setter. Two earlier runs sampled the stock iframe before the updated zoom reached it and stopped before candidate selection. All three settings records and APK, framework and engine hashes are retained. [Seven-patch validation](../artifacts/native7-checkpoint-20261120/validation-summary.json)

The frozen ten-patch x86_64 build adds navigation headers, empty POST and explicit referrer provenance. It passes 220 host tests and 14 of 15 guarded paired Waydroid trials. The remaining trial measures a stock-versus-Gecko density mismatch in scroll metrics. All 13 native libraries in the packaged APK match the retained AAR. The build report records the pinned source revision, changed-source and patch hashes, and engine build ID. The original failed compile is retained in `.tools/gecko-native/build-x86_64-redirect-eight-patch.log`. [Ten-patch build report](../.tools/gecko-native/artifacts/geckoview-navigation-ten-patch-20261022150525-x86_64.json) · [Provider validation](../artifacts/native10-checkpoint-20261120/validation-summary.json)

The ten-patch APK matches stock across 50 requests in 24 HTTP 302 cases. Both providers preserve ordinary custom headers, empty custom values, Authorization and Accept-Language on same-origin redirects, and strip those app values on an origin change. Neither custom headers nor Authorization reappear when the chain returns. Gecko now filters supplied Cookie, User-Agent and Accept before the first request. A same-origin Referer retains its path and query until crossing origins, and returning does not restore that path. The nine-patch candidate had three prematurely trimmed Referer values. A parent-channel provenance marker lets Gecko compare the explicit app referrer with each request URL and retain its other referrer policy checks. HTTPS, port and scheme changes, service-worker redirects and the wider reserved-header matrix remain open. [Expanded stock redirect study](../artifacts/header-redirect-stock-v4-20261120/baseline-result.json) · [Nine-patch failure](../artifacts/native9-checkpoint-20261120/redirect-matrix/provider-trial-result.json) · [Ten-patch redirect trial](../artifacts/native10-checkpoint-20261120/redirect-matrix/provider-trial-result.json)

Production Java interface registration/dispatch and basic framework interception passed the paired November 9 trials [P04](../artifacts/provider-trial-20261109-195455-908077/provider-trial-result.json) and [P06](../artifacts/provider-trial-20261109-200207-117263/provider-trial-result.json). The older checkpoint descriptions below predate those integrations. Their full lifetime, fault, service-worker and scheme contracts remain open.

The original [interception lifecycle failure](../artifacts/provider-trial-20261112-185250-364650/provider-trial-result.json) remains recorded. The coherent four-patch native build fixes worker precedence and gives actual worker network fallback one app interception opportunity. The [expanded paired lifecycle trial](../artifacts/provider-trial-20261114-081106-486737/provider-trial-result.json) passes two-view routing, stream-read rejection, close/stop/destroy checks, synthetic-worker callback bypass, null network fallback, and an app-supplied fallback response with exact metadata, one callback, one close and no network request. Wider schemes, security policy and stream-resource bounds remain open.

The [weak-reference engine probe](../artifacts/engine-proofs-20261112-184949-368671/proof-results.json) passes wrapper release notification; it explicitly does not establish production registered-object GC semantics. [CookieManager work](cookie-manager.md) now has passing native acceptance, process-restart persistence, and WAL checkpoint failure/recovery probes, plus a genuine stock global/third-party policy baseline. The [paired framework core trial](../artifacts/provider-trial-20261119-191407-413576/provider-trial-result.json) passes manager-before-view startup, UI synchronous calls, creator-Looper callbacks, HttpOnly visibility and deletion; global/per-view policy remains unfinished.

The six-patch native build passes compilation and artifact/source verification ([manifest](../.tools/gecko-native/artifacts/geckoview-six-patch-20261022150525-x86_64.manifest.json)). [Paired settings](../artifacts/provider-trial-20261119-191325-534799/provider-trial-result.json) now pass bounded JavaScript/UA/text/image cases, including pending image resume. [DOM storage](../artifacts/provider-trial-20261119-192050-126374/provider-trial-result.json) matches stock localStorage defaults/live changes/held references, sessionStorage, IndexedDB and cookie behavior. That trial also verifies the bootstrap callback fix preserves explicit about:blank in existing and fresh views; the earlier failed callback trial remains recorded. The [lifecycle diagnostic](../artifacts/engine-proofs-20261119-192141-909629/lifecycle-analysis.json) observes detached/shadow/frame/adopted images resume, but exposes an image-preload request while disabled; the [matching stock baseline](../artifacts/image-lifecycle-stock-20261119-192654-903477/baseline-result.json) defers that request until re-enable, confirming the preload difference. CSS and further lifecycle cases remain open.

The [strict history regression](../artifacts/provider-trial-20261119-191842-810954/provider-trial-result.json) passes the existing arbitrary-offset, clear and extreme-offset scope. [Expanded Java bridge](../artifacts/provider-trial-20261119-191946-272997/provider-trial-result.json) passes UI round-trip, slow-call responsiveness and registration continuity through two data URLs and HTTP. No API ledger row is fully verified; P00–P17 completion gates remain required.

The [frozen r2 checkpoint](../artifacts/native6-checkpoint-20261119/validation-summary.json) records seven passing paired regressions plus the expanded DOM-storage trial on APK `083f8f3cf8a7e9301c89804c3ae56943e34c947a69b9c5ad17a3486ec0c3a404`. Native cookie process-restart durability and WAL contention/recovery also pass on the six-patch engine. This remains a bounded checkpoint, not release completion.

The original Waydroid backup archive passed a full SHA-256 verification. All 15 final trials verified rollback. A separate final device read confirmed Google WebView 157.0.8103.40 selected and preferred with both RELRO jobs finished. [Offline loader artifacts](../artifacts/loader-abi-20261112/manifest.json) cover ARM64/ARMv7 and x86/x86_64 with NDK builds and ELF inspection. Phone runtime verification remains open.

The network worker control selected Google WebView on rollback, but its 32-bit RELRO job failed to attach. The watchdog also left that job unsettled. A Waydroid container restart restored the expected package and both RELRO completions before further trials. [Recovery record](../artifacts/host-network-worker-control-20261120/rollback-recovery.json)

## Baseline and completion rules

The genuine-provider smoke currently proves one framework WebView can load a data document, deliver its title/progress/completion callback, paint expected pixels, and restore the original system provider afterward. Earlier cross-APK tests prove bounded HTTP, cookie/localStorage persistence and isolated-process attribution. They do not prove the unfinished framework manager APIs or arbitrary-app compatibility.

Every item below needs production code, framework-only consumer fixtures, and results against both providers on the same ROM. Record engine/provider/framework hashes and callback traces. Keep failed cases visible. Mark an API complete only when its documented behavior is covered; a signature, successful setter call, cached value, or silent no-op is insufficient. Preserve the stock provider and guarded rollback workflow throughout.

An implementation decision can select a narrow engine patch when supported embedding APIs are insufficient. The preference for a wrapper does not permit changing a required synchronous API into an asynchronous migration API. Do not reduce the required framework surface to make tests pass.

## Execution order

| Order | Item | Depends on | Completion evidence |
| --- | --- | --- | --- |
| 1 | P00: contract ledger and genuine-provider test scenarios | Existing prototype | Every captured declaration assigned; tests distinguish framework/engine ownership and overloads. |
| 2 | P01: genuine-provider HTTP/navigation/lifecycle baseline | P00 | HTTP/HTTPS, callbacks, history, recreation and cleanup pass through actual framework WebViews. |
| 3 | P02: runtime, threading and profile ownership | P00; exercise with P01 | Manager-before-view startup, data suffixes, multiple views/processes and destruction have defined behavior. |
| 4a | P03: page JavaScript evaluation | P01–P02 | Page-world evaluation and framework callback semantics pass, including restrictive CSP. |
| 4b | P04: synchronous Java bridge feasibility, then implementation | P00–P02; can start alongside P03 | Annotated calls synchronously return real Java values without blocking Android UI or crossing host boundaries. |
| 4c | P06: request-channel interception feasibility | P00–P02; begin before broad API implementation | A host stream becomes an actual synthetic browser response with cancellation and correct threading. |
| 5 | P05: cookies and storage managers | P02; reuse P03 infrastructure only if its semantics fit | Native/network/JS state agrees; synchronous getters and clear/flush completion are correct. |
| 6 | P06 complete, then P07: local content and origins | P06 feasibility; P05 for state cases | Interception, assets, content URIs and base-URL loading work without substituting document origins. |
| 7 | P08: Android network/security policy | P02, P05–P07 | Host trust configuration, cleartext rules, TLS/auth callbacks and permission boundaries are enforced. |
| 8 | P09: complete WebSettings | P02; advance individual settings alongside their owning feature | Every setting/default/scope has an engine mapping and paired test. |
| 9 | P10: complete navigation/window/session state | P01–P09 as applicable | Redirect/error traces, POST/headers, full history, restore and popup behavior pass. |
| 10 | P11: compositor, scrolling and view contracts | P01–P02; work can overlap later API items | Actual scroll metrics, visual-state ordering, drawing, layout and input work. |
| 11 | P12: Android UI and permission integration | P07–P11 as applicable | IME, accessibility, dialogs, file inputs and permission lifecycle pass. |
| 12 | P13: media, downloads, printing and archives | P08, P10–P12 | End-to-end native integrations and output formats pass. |
| 13 | P14: remaining global managers/renderer APIs | P02, P05, P08, P10 | Required manager and process contracts pass, including startup without a WebView. |
| 14 | P15: AndroidX and consumer compatibility | Start inventory in P00; implement on owning APIs | Declared feature boundaries and representative unchanged apps pass. |
| 15 | P16: process hardening, performance and Waydroid release gate | Continuous; closes after P01–P15 | Required API rows close, security/recovery tests pass, measured performance meets agreed budgets. |
| 16 | P17: additional ABIs and LineageOS 24/Magisk port | Early ABI smoke possible; release depends on P16 | Exact phone framework/ABI integration and recovery pass on device. |

Run the P04 and P06 feasibility work early. Their outcome determines whether the native Gecko build/patch pipeline is needed before spending time on the easier breadth work. A failed feasibility experiment produces a reproducer, proposed engine hook and implementation task, not an unsupported-method exemption.

## P00 — Contract ledger and scenario runner

- Expand the captured ABI ledger to cover public overloads, nested request/response types, inherited/default behavior, target-SDK branches, callback threads and ordering. Distinguish provider implementation work from methods already implemented by Android itself. The initial CSV is a declaration inventory, not a conformance report.
- Add named genuine-provider scenarios to the framework-only host and controller. Reuse local HTTP/HTTPS fixtures and preserve the selected-provider assertion, per-app logs, screenshot evidence and rollback watchdog. Size the watchdog to the bounded scenario run; do not leave an incomplete provider selected between runs.
- Link each row to a scenario/result artifact. Keep a list of explicit unsupported throws and approximate behaviors, including viewport-based scroll ranges.

**Exit:** all captured rows have an owner and disposition; newly implemented APIs cannot be marked complete without their tests. Expected framework-defined deprecated/null/no-op behavior is established from the pinned platform baseline, rather than guessed.

## P01 — Real-provider HTTP, navigation and lifecycle foundation

Files: `GeckoViewBackend.java`, framework-host instrumentation, fixture server, `provider_trial.py`.

**Initial progress, November 1:** `--navigation-trial --scenario http-lifecycle` passes against both original and candidate providers in `artifacts/provider-trial-20261101-132236-772780/`. Covered: HTTP A/B, back/forward/reload/redirect, sibling survival, detach/reattach with pause/resume, and fresh construction after destruction. The trial found and fixed a permission-sensitive JNI telemetry crash. No required API is promoted to verified by this smoke.

**Expanded evidence:** `artifacts/provider-trial-20261101-134311-617330/` adds server-gated active stop/replacement/destruction, recreation after explicit old-view disposal, modern and legacy main-frame GET failure/recovery, and disappearance of the sampled host/two attributed Gecko renderers after host force-stop. Errors now come from URI-bearing `onLoadError`, not cancellation-sensitive `onPageStop(false)`. Still open: HTTPS/trust; full error/request metadata and ordering under overlap; live-view recreation/state retention; per-view pool/memory/resource bounds; and the teardown session-store warning. Force-stop cleanup is not proof of those resource contracts.

- Move HTTP/HTTPS load and isolation fixtures onto actual `android.webkit.WebView` consumers; the external-code-loading host remains an embedding diagnostic.
- Fix callback capture/generation handling so late replies cannot report a different navigation's URL or access a destroyed view. Match app-initiated loads, redirects, subframes, cancellation and failures to baseline traces.
- Test reload, stop, back/forward, sequential documents, two live WebViews, Activity rotation, detach/reattach and repeated create/destroy. Inspect renderer cleanup and host callback identity.

**Exit:** genuine-provider HTTP and data-page scenarios pass; closing one view preserves its sibling; no post-destroy callback or process/resource leak is unexplained.

## P02 — Runtime, threading and profiles

Files: `GeckoRuntimeHost.java`, `ProviderProcessContext.java`, factory/global adapters; add a profile/thread coordinator.

**Initial progress, November 1:** [profile ownership](profile-ownership.md) records the implemented factory-to-runtime suffix handoff and `-profile` selection. Paired trial `artifacts/provider-trial-20261101-142449-852783/` passes default/A/B/A/default cookie checks with three concurrent processes under one UID. Repeat visits reuse the default/A PIDs; in-app open-file evidence confirms distinct native suffix-profile directories. Default-user-agent acquisition precedes each process's first WebView, and late suffix changes are rejected. HTTP/lifecycle regression `artifacts/provider-trial-20261101-142548-848566/` also passes on the same provider APK. This does not close P02.

**Lock/recovery evidence:** `artifacts/provider-trial-20261101-215739-152703/` passes default and suffixed profile contention with a process-held coordination lock before Gecko startup. The denied competitor receives a Java exception, stays alive, and loads in the same PID after the owner exits. Captured PID-scoped log order shows native startup only during recovery. Stock WebView rejects the conflict but requires a competitor restart; its failed in-place attempt is preserved as a reference observation. Distinct-profile and HTTP/lifecycle regressions pass in `artifacts/provider-trial-20261101-220055-699776/` and `artifacts/provider-trial-20261101-220246-076277/`. Competing lock protection and this pre-native retry path have bounded coverage; other startup fault injection, manager initialization, loopers, storage policy/durability and resource/crash handling remain open.

**November 2 evidence:** the [final-build batch](../artifacts/provider-trial-20261102-064424-917269/regression-batch.json) passes background-first and main-thread unattached view probes, a profile-directory failure after lock acquisition followed by same-PID repair/retry, HTTP/lifecycle, distinct profiles and contention/recovery. [Threading](threading.md) describes the one-time UI-Looper binding and Android-main lifecycle registration; assertions remain enabled. The tested background-to-main mixed sequence is rejected by both providers. Basic Looper success does not close P02.

**Lifecycle progress, November 2:** The provider now supplies process lifecycle state to Gecko through framework Application callbacks; an unchanged host does not need AndroidX Startup. The [final regression batch](../artifacts/provider-trial-20261102-072746-353525/final-regression-batch.json) passes strengthened main/background creator lifecycle cases and seven regression scenarios on the same provider APK. Lifecycle checks require the expected document URL and title initially and after HOME in the same PID, with no spurious background transition during an internal Activity handoff. All 102 Python tests pass. Rollback now requires settled current/preferred provider and RELRO state, after a retained failed trial exposed a pending-selection false positive. P02 remains open for lifecycle edge cases including late registration with unknown activities and foreground-service/intermediate process importance, global manager startup, other Loopers and window/input/media combinations, faults after native creation, and storage/resource bounds.

**First manager slice, November 2:** [WebStorage](storage-manager.md) acquisition and `deleteAllData()` now operate on the real Gecko profile before the first WebView. The [paired storage trial](../artifacts/provider-trial-20261102-172416-350340/provider-trial-result.json) passes three fresh main-thread host processes: IndexedDB seed, restart verification, and clear/reuse. It also checks a second clear with an existing view and preservation of a cookie established in that process. Navigation waits asynchronously for the requested clearing, with cancellation on stop/destruction. This does not close manager startup: acquisition and clearing across other Loopers, additional managers, error injection and storage policy remain open.

- Respect data-directory suffix configuration before any engine or manager initialization. Define profile locks and supported multi-process behavior; never open one profile concurrently in incompatible runtimes.
- Support factory/static/manager calls before a WebView exists. Avoid holding an Activity in process-wide state. Validate the framework's permitted creation/callback loopers against Gecko's thread requirements and marshal operations explicitly.
- Establish per-view operation queues, navigation/document generations, destroyed state and cancellation. Define synchronous getter consistency without UI-thread waits on work requiring that same thread.

**Exit:** first-call manager/static tests, suffix-separated processes, multiple views and cold/background startup pass; independent app/user profiles remain separate. Renderer crashes and host death release their own resources.

## P03 — `evaluateJavascript` and web messages

**November 8 progress:** [Page-world evaluation](javascript-evaluation.md) passes a guarded stock/candidate comparison with 76 raw conversion cases, strict CSP, 100 ordered calls, disabled JavaScript and null-callback execution. The engine uses pinned privileged actor/module overrides with unchanged native libraries. A [paired lifecycle trial](../artifacts/provider-trial-20261108-161537-726339/provider-trial-result.json) additionally matches settings transitions, two-view globals, null/Unicode source and the tested pending navigation/destruction callbacks. Renderer faults, harder document races and wider schemes/frames remain open; P03 is not complete.

**November 20 JavaScript URLs.** The first paired trial matches stock for one void-result DOM/title change, committed URL and original URL retention, blocked execution with JavaScript disabled, and the callback trace. Explicit app loads bypass `shouldOverrideUrlLoading`. [Paired JavaScript URL trial](../artifacts/native10-checkpoint-20261120/javascript-url/provider-trial-result.json)

The expanded trial covers percent-encoded source and a string result that replaces the HTTP document with HTML. Gecko already retained the document URL and origin and delivered the new title. The previous wrapper overwrote `getOriginalUrl()` and dispatched page start and finish callbacks. The wrapper now preserves navigation state during Gecko's JavaScript-document replacement. Both providers deliver progress through completion, with recorded sequences of 70 → 100 for stock and 15 → 55 → 100 for Gecko. An earlier fixture assumed no progress callbacks and stopped before candidate selection. The subsequent HTTP load emits its normal callbacks. CSP, frames and message channels remain open. [Expanded trial](../artifacts/remaining-easy-r2-20261120/javascript-url-33/provider-trial-result.json) · [Previous APK control](../artifacts/remaining-easy-20261120/javascript-url-33/provider-trial-result.json) · [Stock progress control](../artifacts/remaining-easy-final-20261120/javascript-url-33/provider-trial-result.json)

Files: backend script adapter; new bundled extension/native messaging layer if suitable; engine hooks only where demonstrated necessary.

- First prove supported page-world execution against the pinned engine. Test actual page globals, strict CSP, frames, restricted/local schemes and document-start timing; an isolated extension world is not equivalent.
- Implement evaluation/result callbacks, `javascript:` loading and message channels as distinct contracts. Use correlation/document IDs and teardown rules. Record platform results for strings, objects, null/undefined, exceptional values, thrown code, cyclic values and Promise-valued expressions before implementing conversion.
- Preserve callback thread and behavior when navigating, destroying, replacing clients or crashing the renderer during evaluation. Test JavaScript-disabled views explicitly rather than assuming evaluation follows the same policy as page scripts.

**Exit:** the existing framework JS smoke passes under the candidate plus conversion, CSP, race and origin tests. No success depends on permissive script-tag injection or a Promise-based API replacement.

## P04 — Synchronous `addJavascriptInterface`

**November 9 gate:** A [privileged document-start actor](javascript-interface-feasibility.md) now returns Java worker results synchronously before first inline script in top-level, same-origin, cross-origin and dynamic frames, including restrictive CSP. Opt-in is session-scoped, parent authorization uses actor identities and an unopted second session remains unexposed. [Stock framework observations](../artifacts/java-interface-stock-20261109-191051-021710/baseline-result.json) record method visibility/coercion and registration changes taking effect on reload. This is still a fixed-method diagnostic, not the production object registry or general dispatcher.

**November 8 feasibility:** The [standalone prompt transport](javascript-interface-feasibility.md) synchronously returns a Java worker result of 42 to page JavaScript. The [recorded engine proof](../artifacts/engine-proofs-20261108-161129-701555/proof-results.json) keeps the original system provider selected. This establishes a scalar diagnostic transport, not secure framework injection or a production Java interface. The framework route still throws; annotation dispatch, frames, object lifetime, reentrancy and teardown remain required. The [production implementation plan](javascript-interface-implementation.md) specifies the registry, privileged injection/transport gates and paired acceptance cases.

Files: new bridge registry/Java dispatcher; content/parent IPC and JNI changes if required; versioned engine patch/build inputs.

- Build a minimal annotated Java method returning a primitive synchronously from page JS. Establish the required Java thread, frame exposure, registration/removal timing, coercion/overload behavior and exception behavior using platform fixtures.
- If public extension messaging cannot preserve synchronous return values, implement a reviewed privileged embedding transport. Keep Android UI independent of the content-thread wait; analyze reentrancy and crash/disconnect handling before expanding types.
- Implement annotation filtering, object retention/GC, method dispatch, view/document ownership, renderer restart and removal. Recognize the framework annotation in unchanged consumer code.

**Exit:** return-value, annotation/Object-method boundary, threading, iframe, conversion, GC, navigation and teardown tests pass. No bridge route exposes another host/view's registered objects. An asynchronous JS proxy does not close this item.

## P05 — Cookies and storage

Files: `GeckoFactory.java`; new CookieManager/WebStorage/WebViewDatabase adapters and engine storage bridge.

**Initial implementation, November 2:** `GeckoWebStorage` supplies singleton acquisition and real `DOM_STORAGES` clearing through Gecko's `StorageController`, with a navigation completion barrier. The [storage trial](../artifacts/provider-trial-20261102-172416-350340/provider-trial-result.json) verifies IndexedDB persistence across host process restarts, clearing before first-view construction, a second clear after new data is written, and successful reuse without deleting the same-process cookie. The earlier [failed baseline](../artifacts/provider-trial-20261102-075305-993831/provider-trial-result.json) retained IndexedDB but lost an immediately written cookie after force-stop; the revised fixture deliberately avoids a cookie-flush claim. LocalStorage/per-view enablement, other storage clients, origin/quota methods, CookieManager and manager-only completion/failure cases remain open. See [storage-manager.md](storage-manager.md).

**Origin operations, November 6:** `getOrigins`, usage/quota queries and principal-scoped `deleteOrigin` now use real Gecko quota-manager data for HTTP(S) origins in the default context. The [paired origin trial](../artifacts/provider-trial-20261106-194511-106137/provider-trial-result.json) checks fifteen callbacks before/after the ignored quota setter and deletion, two ports on the same host, IndexedDB reuse, and cookie preservation. A retained [failed baseline](../artifacts/provider-trial-20261106-194222-646948/provider-trial-result.json) established that stock can retain the deleted origin in its map at zero usage; removal from the map is not required for the tested deletion. The [input matrix](../artifacts/storage-origin-inputs-gecko-20261106-195404/input-matrix-result.json) adds unknown/null/empty/malformed origins and URI paths. The [warm-cache test](../artifacts/storage-origin-warm-20261106-195118/warm-profile-result.json) verifies protocol loading across upgrade, restart, downgrade and re-upgrade with an old compiled module cache; data retention is checked on the forward transitions and warm restart, while downgrade deliberately clears and reseeds the test profile. The engine adds one Java override and two JavaScript module overrides; native libraries are unchanged. Quotas reflect Gecko's group limit, not Chromium's global budget; malformed-input quota uses a reserved default-group principal. Other schemes, origin attributes, localStorage enablement, service-worker/cache coverage and failure injection remain open. This does not close P05.

**November 21 global acceptance.** `setAcceptCookie` and `acceptCookie` synchronously change and read a process-local Gecko preference. Disabled HTTP loads omit request cookies and skip storing response cookies. Already loaded documents retain their DOM cookie access. A document opened with acceptance off keeps DOM access disabled after re-enabling, while its outgoing requests resume sending cookies. Direct CookieManager operations continue using the same native store throughout. The first policy trials timed out at the fixture's eight-second guard. Gecko took about ten seconds to reach profile readiness, as it did on earlier builds. A twenty-second startup allowance confirmed parity on the same candidate APK. Cold startup latency, in-flight changes and wider scheme coverage remain open. [Global policy trial](../artifacts/cookie-global-checkpoint-20261121/cookie-global-policy-retry/provider-trial-result.json) · [Full policy trial](../artifacts/cookie-global-checkpoint-20261121/cookie-policy-retry/provider-trial-result.json)

**November 21 third-party contract.** The target-33 stock fixture starts both views with ordinary third-party cookies disabled. The blocked view still stores, reads and sends explicit `Partitioned` cookies. The same host across HTTP and HTTPS counts as third-party, while HTTPS on two different ports counts as first-party. A separate target-19 APK was blocked by Play Protect before it ran, leaving the older default unmeasured on this image. [Cross-site result](../artifacts/cookie-third-party-stock-20261121/topology-cross-site/cookie-policy-result.json) · [Scheme change](../artifacts/cookie-third-party-stock-20261121/topology-scheme-change/cookie-policy-result.json) · [Port change](../artifacts/cookie-third-party-stock-20261121/topology-port-change/cookie-policy-result.json) · [Legacy attempt](../artifacts/cookie-third-party-stock-20261121/target-19-isolated/cookie-policy-result.json)

Carry live third-party policy on the top browsing context and enforce it on both network and document cookie paths. The staged cookie-jar clone takes a snapshot, while the stock fixture changes policy on a live iframe. Gecko also requires compatible cookie behavior values when merging jars. The per-view change needs frame and worker attribution, the stock site decision across redirects and nested frames, and filtering that preserves explicitly partitioned cookies. [Chromium cookie access policy](https://chromium.googlesource.com/chromium/src/+/refs/heads/main/android_webview/browser/aw_cookie_access_policy.cc)

Gecko's embedding probe recorded cookie behavior 5, which automatically partitions third-party state. The per-view allow case must expose the ordinary manager-seeded cookie without carrying that change into the blocked view or changing the wider storage policy. The early network, document and embedding prototypes are retained under `.tools/gecko-native/staged-third-party-cookies`. They still need a shared context carrier and a setter that orders subsequent requests and document access. [Gecko runtime cookie evidence](../artifacts/engine-proofs-20261119-192555-103048/proof-results.json)

The [final checkpoint](../artifacts/provider-trial-20261106-194511-106137/validation-summary.json) passes 120 Python tests, eleven paired scenarios, the 45-callback input matrix and the warm-profile protocol checks. Android's RELRO helper stalled during one restoration; only Waydroid was restarted to recover it. A boot-warning dialog caused one paint failure by dimming the correctly rendered document; after acknowledging it, all 17,052 samples matched. Failed trial records remain preserved. Every final trial restored settled Google WebView state and cancelled its watchdog.

- Establish a privileged API to the engine's actual cookie store. Implement singleton acquisition before a view, synchronous reads, writes/callbacks, session versus persistent cookies, flush, removal and per-view third-party policy. Exercise HttpOnly, Secure, SameSite, partitioned-cookie behavior required by the target, expiry and redirects.
- Prove consistency across native setters/getters, server `Set-Cookie`, HTTP requests and JS reads. Do not create a separate cookie jar or implement native cookies through `document.cookie`.
- Implement storage/origin enumeration and deletion, quota callbacks and required auth/database state against the same host profile. Define when clearing completes and test active sessions repopulating state.
- Preserve stock Chromium data. Keep any migration/importer separate and tested; explicitly report reauthentication requirements until migration works.

**Exit:** framework native-cookie smoke passes against the provider; persistent/session behavior, profile suffixes, clear/flush, restart and cross-host tests pass. Earlier page-cookie isolation tests alone do not close CookieManager parity.

## P06 — Request interception

**November 9 gate:** [Binary streaming and cancellation](interception-feasibility.md) pass for a 256 KiB response with byte identity, incremental receipt before EOF, exactly-once Java closure and an aborted response with a failing Gecko status. A separate local 8 KiB pipe pressure test passes; this does not measure end-to-end IPC buffering. [Read-only routing](request-routing.md) associates eighteen opening/modify observations with two correct sessions, while recording redirect-final opening gaps and metadata differences. Framework callback integration, stream faults/blocking-read bounds, service-worker composition and wider coverage remain open.

**November 8 feasibility:** The [native-channel diagnostic](interception-feasibility.md) passes script and main-document synthesis from bounded Java streams without replacing the requested URL/origin. It verifies worker-thread reads, stream closure, null fallthrough and server counters. This uses scriptable interfaces in the pinned engine without a native rebuild. Framework routing, streaming/backpressure, cancellation, metadata, HTTPS/security and service-worker interaction remain open. The [production implementation plan](interception-implementation.md) specifies routing, streaming ownership, native-hook gates and paired acceptance cases.

**November 20 resource cleanup.** A rejected stream read now removes its stream and schedules close. Close workers time out while idle, and pending closes stay bounded by the existing response-slot limit. Basic interception and the existing worker precedence, fallback, two-view and stream-closure lifecycle scenarios pass. Saturation, blocked client reads and closes, process-wide resource bounds and teardown races still need dedicated coverage. [Paired interception lifecycle](../artifacts/native10-checkpoint-20261120/interception-lifecycle/provider-trial-result.json)

Files: backend request adapter; new synthetic-response stream transport and Gecko network-channel hook as necessary.

- Feasibility first: feed a host-owned InputStream into a script subresource, then a main document, retaining browser URL/origin. Prove the callback runs on the required non-UI thread.
- Implement request fields, null-response fallthrough, MIME/charset/status/reason/headers and stream ownership. Support bounded buffering/backpressure, cancellation, stream exceptions and close behavior.
- Compare baseline behavior for redirects, frames, supported schemes, fetch/XHR, range responses, cached requests and service workers. Distinguish `shouldOverrideUrlLoading` navigation policy from resource interception.

**Exit:** synthetic-response framework smoke plus streaming/error/cancellation fixtures pass. Network traffic is not recreated wholesale through an unrelated application HTTP client.

## P07 — Local content and document origins

**November 20 encoded data.** `loadData()` sends the supplied payload to Gecko's `data:` loader. The paired target-33 trial matches stock for percent escapes, literal `+`, the fragment boundary, UTF-8 Base64, opaque origins and lowercase `data:` bases. A data base accepts a Windows-1252 charset and ignores the supplied history URL. Gecko omits one optional space before `charset=` in the Base64 URL it exposes to the app. The comparison preserves that raw URL evidence and ignores that whitespace only in MIME metadata. The previous APK failed the percent, fragment and data-base controls. [Paired data-load trial](../artifacts/easy-deferred-final-20261120/load-data/provider-trial-result.json) · [Previous APK control](../artifacts/easy-deferred-20261120/load-data-control/provider-trial-result.json) · [Chromium loadData source](https://chromium.googlesource.com/chromium/src/+/refs/heads/main/android_webview/java/src/org/chromium/android_webview/AwContents.java#2783)

The same fixture now runs as target 28 and target 33 on API 33 Waydroid. Build the target-28 fixture with `-PframeworkHostTargetSdk=28`. Target 28 keeps unescaped hashes in the document and duplicates a single valid selector as the fragment. Target 33 uses the first hash as the fragment boundary. Both targets match stock when direct `loadData` receives a non-Base64 encoding argument. [Target 28 trial](../artifacts/remaining-easy-r2-20261120/load-data-28/provider-trial-result.json) · [Target 33 trial](../artifacts/remaining-easy-r2-20261120/load-data-33/provider-trial-result.json)

**November 20 stock capture.** With an HTTP base, stock assigns the base to the document and callback URLs and gives it the base origin. The app-visible `getUrl()` returns the supplied history URL, while `getOriginalUrl()` reports the data URL placeholder. The fixture observes a single request for the relative PNG, with no fetch of the history URL. A null base yields `about:blank` with an opaque origin. Defer production inline loading until one engine load can carry these distinct URL and principal values through `DocumentLoadListener` and session history. Reuse the shared input-stream channel creation path and preserve its policy checks. That keeps the storage, trust and session-history work on the real document and channel. [Exact-framework stock capture](../artifacts/wrapper-checkpoint-20261120/local-content-stock/baseline-result.json)

- Implement `loadData`, `loadDataWithBaseURL`, host `android_asset`/`android_res` content, permitted files and `content:` URIs with correct base URL, origin, encoding, history and relative resource resolution.
- Use the consuming app's resources/URI grants; keep engine resources separate. Validate traversal, CORS, CSP, secure-context and file-access policies, including AndroidX asset-loader interception.

**Exit:** assets, base-URL pages, Unicode/binary resources, denied paths and cross-origin fixtures match the target contract. No loopback-origin substitution is used to mask incompatibility.

## P08 — Host network and trust policy

**November 20 HTTPS gate.** Stock trusted the test CA for `localhost`, then reported `SSL_UNTRUSTED` for the IP control with the same certificate and no HTTP request. The seven-patch candidate sent no HTTPS request for either URL. Both loads reported a generic main-frame error without the SSL callback. The fixture therefore establishes a host-domain trust and callback gap on the existing provider. [Guarded HTTPS trial](../artifacts/native7-checkpoint-20261120/https-trust-evidence/provider-trial-result.json)

The paired fixture now gives the host app a test CA for `localhost` and denies HTTP there while allowing HTTP to `127.0.0.1`. Stock blocks the denied direct load, HTTP redirect target, parser image and worker fetch. The previous candidate sent all four requests. Stock also reached the HTTPS redirect source and blocked its HTTP destination. The previous candidate could not reach the HTTPS source. [Cleartext worker control](../artifacts/host-network-worker-control-20261120/cleartext-policy/provider-trial-result.json) · [HTTPS control](../artifacts/host-network-control-20261120/https-trust/provider-trial-result.json)

The cleartext patch checks Android's process policy for the actual HTTP hostname in the parent channel, after HTTPS upgrade handling and before using the HTTP cache or connection. The WebView runtime enables it for hosts targeting API 26 or later, matching Chromium's compatibility threshold. The host process already owns the Android policy, including the domain rules declared in its network configuration. [Native patch](../patches/geckoview-native/0012-webview-cleartext-policy.patch) · [Chromium HTTP job](https://chromium.googlesource.com/chromium/src/+/master/net/url_request/url_request_http_job.cc) · [Chromium target threshold](https://chromium.googlesource.com/chromium/src/+/c4b25e4117ed709d8161952aad331f7309458329/android_webview/browser/aw_content_browser_client.cc)

On target 33 the patched APK sends zero requests for all four denied cases and sends each allowed request once. The worker reports `loaded,blocked`. Target 25 permits both hosts, matching stock's earlier target behavior. The strict paired results still fail. Gecko reports the correct failed URL and `ERROR_UNKNOWN` for denied main frames, omits `onPageFinished` after those failures, and starts the tested redirect at its source URL. Keep that raw trace. Fix failed-load completion and redirect start ordering with navigation ownership and cancellation coverage. Cache replay, HSTS, WebSockets and stricter service-worker controls also need coverage. [Target 33 trial](../artifacts/host-network-checkpoint-20261120/cleartext-policy-restricted/provider-trial-result.json) · [Target 25 trial](../artifacts/host-network-checkpoint-20261120/cleartext-policy-legacy/provider-trial-result.json)

HTTPS trust needs a separate per-handshake check on Gecko's certificate-verification worker. The Android trust manager needs the actual hostname and peer chain. Its accepted private anchor belongs to that verification, with Gecko's hostname, pinning, revocation and distrust checks still applied. An Android policy rejection must fail before Gecko's certificate-override path. Gecko's current Android enterprise-root import provides global user roots and does not apply the host's domain rules. [Certificate verification job](../.tools/gecko-native/source/security/manager/ssl/SSLServerCertVerification.cpp#L783) · [Gecko trust-domain checks](../.tools/gecko-native/source/security/certverifier/NSSCertDBTrustDomain.cpp#L432)

The host fixture feeds the TLS server's actual leaf to Android's default `X509TrustManagerExtensions`. In both provider processes it accepts the certificate for `localhost`, returns the app-configured CA at the end of the chain and rejects the same leaf for `127.0.0.1`. The eleven-patch WebView load still failed before Gecko consumed that decision. [Trust-manager trial](../artifacts/host-network-trust-oracle-20261120/https-trust/provider-trial-result.json)

The twelve-patch build uses that decision on the parent certificate-verification worker, including jobs sent from the socket process. It requires Gecko's verified chain to end at the exact Android-approved anchor. Existing Gecko hostname, path, pinning and distrust checks still run. In app-policy mode a verification failure stops TLS before the certificate-override path. The Android variant conservatively refuses cross-host HTTP/2 and HTTP/3 joins, while same-host reuse still takes the existing fast path. This build-wide choice may cause extra connections. Runtime coalescing, same-host resumption after trust-store changes, public and user roots, expiry, wrong-host and app-pin controls still need coverage. The incremental build reused the configured object tree and finished in under four minutes. [Native TLS patch](../patches/geckoview-native/0013-webview-tls-policy.patch) · [Connection check](../.tools/gecko-native/source/security/manager/ssl/CommonSocketControl.cpp#L187) · [Chromium Android verifier](https://chromium.googlesource.com/chromium/src/+/HEAD/net/cert/cert_verify_proc_android.cc)

Both WebViews completed the trusted HTTPS page and reached its redirect source exactly once. Neither sent an HTTP request on the disallowed TLS connection or to the denied redirect destination. The strict pair remains red. Gecko reports `ERROR_FAILED_SSL_HANDSHAKE` for the disallowed TLS host and omits stock's `SSL_UNTRUSTED` callback and failed-page finish. The cleartext callback differences remain. SSL callback and retry work needs request-scoped handling and coverage for cancellation, redirect order and cases where app policy must stay final. [Paired TLS result](../artifacts/host-trust-checkpoint-20261120/https-trust-restricted/provider-trial-result.json)

- Integrate host cleartext/domain policy, network security configuration/trust anchors, Android CA/client-key decisions, auth/TLS callbacks and proxy behavior into actual Gecko requests.
- Handle hosts with INTERNET only, with denied/missing permissions, and with custom trust configurations. Audit NSS/Android trust differences rather than assuming browser defaults satisfy app policy.

**Exit:** allowed and denied HTTP/TLS cases are enforced in the engine, including subresources and redirects; callback cancellation/proceed decisions match baseline and do not affect another host.

## P09 — WebSettings completion

Files: `GeckoWebSettings.java`, session/runtime policy integration.

**November 20 CSS gap.** Stock deferred initial and dynamic CSS backgrounds and a background in an inserted `srcdoc` frame until after the re-enable marker. The seven-patch candidate requested all three before the marker. The scoped image-object and preload checks still match. `StyleComputedUrl::ResolveImage` sets its attempted flag before `css::ImageLoader::LoadImage`. Returning early from the loader would leave the shared URL resolved without an image and could prevent a later retry. Defer the CSS change until a document-owned queue can replay style-image work and preserve sibling views with different settings and document teardown. [Paired CSS trial](../artifacts/wrapper-checkpoint-20261120/css-images/provider-trial-result.json)

The expanded settings scenario swaps JavaScript settings in two existing WebViews in the same UI task and loads a fresh parser script in each. Their getters and opposing page effects match stock after the swap. The framework also retains obsolete form-data, password, light-touch, default-zoom and database-path settings with fixed results. The legacy plugin state is stored per view and follows each enum value without enabling plugins. [Paired settings trial](../artifacts/remaining-easy-r2-20261120/settings-33/provider-trial-result.json) · [Chromium settings adapter](https://chromium.googlesource.com/chromium/src/android_webview/glue/+/refs/heads/main/java/src/com/android/webview/chromium/ContentSettingsAdapter.java)

- Triage every captured getter/setter pair: default, target-SDK dependency, mutable/immutable timing, session/document/runtime scope, mapping, test and remaining hook. Begin with UA, DOM storage, image loading, viewport/text/zoom and media gesture policies alongside their owning work items.
- Keep per-view options independent. Extend the conflicting-view fixture to other settings and changes that affect existing documents.
- Implement security settings with engine enforcement. A stored Java value is not an implementation of file access, mixed content, network blocking or safe browsing. Verify platform-defined obsolete behavior separately.

**Exit:** all required settings rows close, getters reflect effective state, two-view conflicting-policy cases pass, and no required setter remains an unsupported throw.

## P10 — Full navigation and session state

**November 20 POST.** Gecko's document channel sends the app's form bytes as an upload stream. The ten-patch APK matches stock for binary and empty `postUrl` bodies, form Content-Type, 302 conversion to GET, 307 method and body preservation, and framework fallback to `about:blank`. HTTPS, cancellation, resubmission and wider callback semantics remain open. [Paired POST trial](../artifacts/native10-checkpoint-20261120/post-url/provider-trial-result.json)

The custom-header regression passes app map snapshotting, sibling-view and next-load isolation, same-origin forwarding, and removal of the app header on reload. The larger matrix exercises authorization, referrers and cross-origin routing separately. [Custom-header regression](../artifacts/native10-checkpoint-20261120/load-headers/provider-trial-result.json)

**November 20 history snapshot.** `copyBackForwardList()` reads an immutable snapshot of Gecko's session history. The paired scenario passes empty and populated lists, URL/original URL/title, arbitrary-offset traversal, retained snapshot immutability, out-of-range access, and branch replacement. `clearHistory()` immediately trims the app-visible snapshot and ignores stale engine publications until the purge is reflected. The follow-up load confirms that the removed entries stay gone. The expanded trial also matches stock for the final URL, original URL and title of a single same-origin HTTP 302 entry. Favicon acquisition and storage, saved state and popups remain open. [Expanded history list trial](../artifacts/easy-deferred-final-20261120/history-list/provider-trial-result.json) · [Offset regression](../artifacts/native10-checkpoint-20261120/history/provider-trial-result.json)

Two HTTP 302 responses with a transition from `127.0.0.1` to `localhost` also produce one history entry. The entry retains the starting URL, final URL and final title on both providers. HTTPS and wider history behaviors remain open. [Cross-origin history trial](../artifacts/remaining-easy-r2-20261120/history-list-33/provider-trial-result.json)

Gecko's session-state flush is asynchronous and its serialized state can include form values and scroll offsets. Capture the stock `Bundle` and immediate return values before exposing save and restore. The framework needs a fresh history snapshot and an import that validates app-supplied data and returns the restored list without waiting on UI callbacks. [Pinned Gecko session state](../patches/geckoview/159.0.20261022150525/org/mozilla/geckoview/GeckoSession.java#L2892)

- Complete load headers/POST bodies, redirect and error reporting, URL/history getters, arbitrary history offsets, back-forward lists, save/restore, history clearing, popups/new windows and close requests.
- Preserve request/body/gesture/frame information where the framework exposes it. Cover app-initiated loads, reloads, same-document navigation, replace-state and page crashes.

**Exit:** paired event traces and state fixtures pass, including recreation and multi-window cases.

## P11 — View/compositor/scroll contracts

**November 20 scroll metrics.** Framework ranges now use Gecko's root scroll bounds, and offsets use the compositor's CSS-to-screen transform. The fixed 3000 × 4500 CSS-pixel fixture measured matching extents and real movement in both providers. At 1500 CSS pixels, the vertical offset was 3375 screen pixels on stock and 3333 on Gecko. Both providers passed the per-engine geometry checks. The fixture measured device pixel ratios of 2.25 and 2.2222 respectively, so the paired comparison still fails. Resolve the density discrepancy in the engine's coordinate mapping before pursuing exact zoom or input parity. Dynamic layout, horizontal movement, and detached rendering still need fixtures. [Paired metrics trial](../artifacts/native10-checkpoint-20261120/scroll-metrics/provider-trial-result.json)

The pinned Gecko source explains the observed ratio. At a screen scale of 2.25, Gecko rounds `60 / 2.25` to 27 app units per device pixel. Layout and the DOM then use `60 / 27`, or 2.2222. Feeding 2.25 through the runtime density override still reaches that calculation. Defer exact parity until Gecko can carry adequate precision through layout and the compositor together. A wrapper multiplier would leave scroll coordinates out of step with the rendered page. [Device-context conversion](../.tools/gecko-native/source/gfx/src/nsDeviceContext.cpp#L52) · [DOM device pixel ratio](../.tools/gecko-native/source/dom/base/nsGlobalWindowInner.cpp#L3811)

**November 20 content height.** `getContentHeight()` reads Gecko's root CSS height from engine geometry events. Both providers reported 4500 CSS pixels for the fixed document and 6000 after a live increase. The initial viewport-sized document measured 607 on stock and 614 on Gecko. The paired trial retains that difference and the physical scroll mismatch as failures. Broader layout mutations, zoom and navigation timing remain open. [Expanded metrics trial](../artifacts/easy-deferred-final-20261120/scroll-metrics-confirmed/provider-trial-result.json)

- Obtain real content range/extent/offset and scale metrics; replace viewport-derived ranges. Complete scroll/fling/zoom, hit testing, focus, coordinate transforms and visual-state callbacks.
- Test clipping/transparency, resize/rotation, nested containers, offscreen/detached views, software draw/capture and WebView subclasses. Preserve superclass callbacks without the recursion already encountered during bring-up.

**Exit:** known document geometry and scroll/zoom assertions pass alongside screenshot/render-completion checks; visual-state completion means the specified state can actually be drawn.

## P12 — Android UI integration

Gecko's Java prompt delegate supplies alert, confirm and prompt responses, but its prompt objects omit the originating document URL. Defer the framework bridge until the prompt transport carries that URL for subframes and supports cancellation on document replacement. The bridge also needs the device-pinned result constructors and stock coverage for app-handled and default dialogs. [Gecko prompt controller](../.tools/gecko-native/source/mobile/android/geckoview/src/main/java/org/mozilla/geckoview/PromptController.java#L183)

The file prompt carries mode, MIME types and capture state. Its result currently turns `content://` selections into filesystem paths using `_data`. For modern document and cloud providers, preserve URI stream access through form submission and verify cancellation, grants and cleanup before wiring the framework callback. [Pinned file prompt](../patches/geckoview/159.0.20261022150525/org/mozilla/geckoview/GeckoSession.java#L6253)

- Route JS dialogs, permission prompts, geolocation, file chooser, fullscreen requests and cancellation through actual framework clients.
- Complete IME/editing/selection/action mode, key/pointer input, accessibility, autofill and required content capture/translation. Handle Activity destruction, URI grants and revoked permissions during prompts.

**Exit:** user flows pass with framework-only apps and Android UI tooling; TalkBack/IME checks include physical-device follow-up. Defaults when clients are absent follow Android behavior rather than blanket success.

## P13 — Media and document output

Gecko's external response provides the final URI and response headers, rewrites `Content-Disposition` and omits the request User-Agent. Preserve the original header and channel User-Agent for `DownloadListener`. Verify that callback delivery closes Gecko's suspended response stream even if the app replaces the listener or destroys the view. [Gecko external app service](../.tools/gecko-native/source/mobile/android/components/geckoview/GeckoViewExternalAppService.cpp)

- Implement download notifications, fullscreen video, audio focus/lifecycle and supported capture/WebRTC permission flows.
- Implement printing, archive saving, find-in-page and required capture methods. Validate actual formats: a plain HTML file or PDF is not an MHTML web archive.

**Exit:** fixtures cover background/foreground, permission cancellation, output reopening, range/download headers and destroyed Activities. Track DRM/device-service restrictions separately from missing provider APIs.

## P14 — Remaining globals and renderer APIs

- Finish factory statics, geolocation permissions, auth/certificate clearing, service-worker controller/settings/client, renderer management, tracing and remaining API33 managers.
- Confirm obsolete/null behavior (including legacy token-binding/icon/database APIs) against the pinned platform contract. Resolve inheritance/default methods deliberately, not by leaving proxy fallthroughs.

**Exit:** managers work before and after view creation, callbacks complete with correct threading, and the API ledger has no unowned factory/global entries.

## P15 — AndroidX and unchanged consumers

- Inventory consumer AndroidX WebKit versions and boundary interfaces in P00. Implement reflection glue, feature negotiation and selected web messaging/document-start/proxy/process/profile features using the completed underlying APIs.
- Advertise only validated optional features. Core framework omissions cannot be hidden by AndroidX feature flags.
- Run representative browser, hybrid, authentication, SDK-hosting and media apps unchanged. Classify failures as provider contract, web-engine/site compatibility, private Chromium assumption or device service; fix mandatory behavior and publish unresolved limits.

**Exit:** applicable AndroidX tests and agreed app flows pass. Release notes specify feature support without claiming arbitrary private Chromium binary compatibility.

## P16 — Hardening and release gate

- Complete the child-process strategy for GPU/socket/media/utility cases; investigate current GPU bind failures and startup latency. Keep content isolation, host identity and permissions. Verify caller/FD ownership, resource limits and crash recovery under hostile/malformed use.
- Run applicable target-release CTS WebKit/startup suites, genuine-provider tests, multi-user/work-profile/multi-process checks and repeated update/rollback/uninstall tests. An exception needs a specific justification and public effect; do not skip whole suites to claim parity.
- Measure startup, memory, scrolling, battery and process churn; agree numerical budgets against the same-device stock baseline before release. Establish pinned engine updates, patch maintenance, symbols/notices, artifact signing and prompt security-update ownership.

**Exit:** PLAN.md's release acceptance criteria are met, no required API remains unimplemented/approximate without resolving its contract, and the tested artifact is exactly the shipped artifact. Passing these Waydroid checks is not whole-device certification.

## P17 — ABIs and OnePlus/Magisk port

- Validate every enabled host ABI on Waydroid, including x86 and translated apps where relevant; do not infer support from the current x86_64 APK.
- Capture the phone's exact LineageOS 24 framework, properties, signing/provider policy and ARM64 process behavior. Generate a separate ABI adapter and signed Magisk integration with exact-build guards and recovery. Keep API33 guards intact until the new target has its own implementation/tests.
- Test enforcing SELinux, Qualcomm graphics, hardware codecs, camera/audio/sensors, suspend and OTA mismatch on the phone. Root remains in installation/maintenance paths.

**Exit:** phone acceptance/recovery scenarios and required APIs pass on the declared ROM; a successful Waydroid render is not sufficient evidence for the phone release.

## Immediate next batch

1. Complete live per-view third-party cookie enforcement for embedded sign-in and app sessions. Use the cross-site, scheme-change and port-change stock results to preserve the ordinary and partitioned cookie rules. Verify parent and renderer attribution, then extend persistence, deletion, startup, threading and fault cases.
2. Extend the guarded TLS and cleartext checks to app pin failures, public and user roots, certificate hostname and expiry failures, and connection reuse. Complete SSL callbacks and failed-navigation completion with redirect and cancellation cases. Preserve the app policy decision on a TLS retry.
3. Continue the image and settings contract at Gecko's style-image load and resume path. The seven-patch candidate passes dynamic preload and the paired settings fixture. Cover CSS, initial document and context replacement, pending document load, and conflicting sibling/OOP-frame settings. Preserve the DOM-storage tests for held references and immediate evaluation.
4. Broaden production P04/P06 lifetime, GC, reentrancy, malformed input, cancellation/resource bounds and scheme coverage. Preserve the passing service-worker precedence and app-response scenarios while adding redirects, cache, frames, POST and HTTPS/security cases. Extend P03 renderer/document-race coverage and implement separate `javascript:` and messaging contracts.
5. Continue P07 local content, remaining P09 settings and P10 navigation/window/history state. Extend the redirect and POST matrix to HTTPS, origin transitions, reload, cancellation and app callbacks. Extend redirect history coverage, carry real favicon data in history and implement save/restore and popups. Keep P00/P01/P02 ownership, lifecycle and resource gaps visible in the ledger.
6. Complete the remaining P11–P17 implementation and release gates in the ordered backlog, with unchanged framework consumers, exact artifact hashes, stock comparisons and recoverable trials. Continue offline API37/ARM preparation while preserving the phone's existing provider. Phone runtime and rollback still need device validation.

No stage requires changing the current default provider permanently. Broader trial windows and any additional system integration must remain bounded, recorded and recoverable.

November 9 final validation: [the checkpoint](../artifacts/bridge-stream-checkpoint-20261109-191553/validation-summary.json) passes 132 host tests, thirteen guarded provider scenarios and four standalone engine probes on APK `2edf9976fe7ef3c5c87b8a548ce66a069229bfdb560fc6ee00c4de0c794264a3`. All thirteen packaged Gecko native libraries match upstream. Document-start synchronous scalar calls, binary streaming/cancellation, local pipe pressure and two-session routing are demonstrated; production Java object registration/dispatch and framework interception remain open. Google WebView is selected/preferred with settled RELRO state, and the original backup is preserved.

November 19 preload regression: the [guarded paired trial](../artifacts/provider-trial-20261119-192930-622989/provider-trial-result.json) passes stock and fails native6 only for a dynamic image preload request before the disabled-state completion marker. The [seven-patch rerun](../artifacts/native7-checkpoint-20261120/image-lifecycle/provider-trial-result.json) passes both providers.
