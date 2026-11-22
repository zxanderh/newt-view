# CookieManager implementation status

Framework CookieManager core operations and global acceptance pass paired API33 scenarios. The 15-patch APK also matches stock for per-view cookie policy in two loaded views across cross-site, scheme-change and port-change fixtures. [Validation](../artifacts/cookie-per-view-checkpoint-20261122/validation-summary.json)

## November 22 stock per-view contract

With two loaded views, a policy change takes effect for subsequent HTTP requests. Each existing document keeps the ordinary cookie access it had when it loaded. A document created while allowed can still read and write ordinary cookies during a later network block. Its writes appear in requests after re-enabling. A document created while blocked still has an empty ordinary cookie getter after enabling, even though its requests immediately see the shared ordinary jar. Both views keep explicit partitioned-cookie access. These results held on cross-site and same-host scheme changes. HTTPS port changes stayed same-site throughout. [Cross-site](../artifacts/cookie-per-view-checkpoint-20261122/stock-creation-cross-site/cookie-policy-result.json) · [Scheme change](../artifacts/cookie-per-view-checkpoint-20261122/stock-creation-scheme-change/cookie-policy-result.json) · [Port change](../artifacts/cookie-per-view-checkpoint-20261122/stock-creation-port-change/cookie-policy-result.json)

Gecko applies the live setting on the top browsing context. Parent HTTP uses it to select the ordinary jar and filter ordinary cookies while preserving explicit partitions. Documents keep a creation-time policy, and parent cookie writes check the originating window's snapshot. The three paired runs returned identical observations and verified restoration. The fixture covers changes followed by app-dispatched work. Page-initiated races, nested frames, worker attribution and process replacement still need dedicated tests. [Cross-site pair](../artifacts/cookie-per-view-checkpoint-20261122/cookie-policy-cross-site/provider-trial-result.json) · [Scheme-change pair](../artifacts/cookie-per-view-checkpoint-20261122/cookie-policy-scheme-change/provider-trial-result.json) · [Port-change pair](../artifacts/cookie-per-view-checkpoint-20261122/cookie-policy-port-change/provider-trial-result.json)

## November 21 Gecko result

The manager sets a process-local preference synchronously, including before the first WebView. Gecko enforces it when sending HTTP requests, accepting response cookies and initializing document cookie access. The guarded scenario matches stock for setter readback, navigation headers, `document.cookie`, network fetches, response `Set-Cookie` and direct manager writes during disabled and re-enabled phases. The full scenario reaches its per-view getter and reports the unsupported operation. The first two policy attempts timed out at eight seconds during cold Gecko startup. The rerun changed the framework fixture's startup budget to twenty seconds and reused the same provider APK. [Global trial](../artifacts/cookie-global-checkpoint-20261121/cookie-global-policy-retry/provider-trial-result.json) · [Full trial](../artifacts/cookie-global-checkpoint-20261121/cookie-policy-retry/provider-trial-result.json)

## November 21 policy observations

Google WebView 157.0.8103.50 stops sending HTTP cookies and stops storing response `Set-Cookie` as soon as global acceptance is disabled. Existing documents keep their `document.cookie` reads and writes. Documents opened while disabled keep an empty getter and a no-op setter after re-enabling. Their network requests resume sending cookies, including cookies written through the manager while disabled. The previous Gecko APK fails at the first `acceptCookie()` call. [Paired control](../artifacts/cookie-policy-control-20261121/cookie-global-policy/provider-trial-result.json)

Both untouched views in the target-33 stock fixture start with third-party cookies disabled. The blocked view still reads and sends scoped `Partitioned; Secure; SameSite=None` cookies set by both the server and script. Its requests exclude the ordinary seed cookie. The fixture uses an HTTP `127.0.0.1` top document and an HTTPS `localhost` iframe with a CA scoped to the test app. [Stock HTTPS fixture](../artifacts/cookie-third-party-stock-20261121/target-33-confirmed/cookie-policy-result.json)

With the switch off, an HTTP `localhost` top document and an HTTPS `localhost` iframe are third-party for ordinary cookies. Two HTTPS `localhost` endpoints on different ports are first-party for the same setting. Both controls preserve the partitioned cookies. [Scheme-change result](../artifacts/cookie-third-party-stock-20261121/topology-scheme-change/cookie-policy-result.json) · [Port-change result](../artifacts/cookie-third-party-stock-20261121/topology-port-change/cookie-policy-result.json)

## November 19 framework-core result

The guarded [cookie-core trial](../artifacts/provider-trial-20261119-191407-413576/provider-trial-result.json) passes on candidate APK `1fa0c0f7e63e9734004f7397d3d3f881f02a55658b779817c3c891b8a8f04568`, with the original provider restored afterward. It acquires the manager before constructing a WebView, checks the existing HTTP cookies and synchronous flush, and compares native, document and network observations. Set callbacks run once on the creator Looper: valid and idempotent sets succeed, invalid-domain sets fail, deleting an absent cookie succeeds, and deleting existing/session/all cookies reports the observed results. Candidate and stock cookie observations have no differences in this scenario. This is core-method evidence for the exercised cases, not global policy or third-party policy parity.

The native input is the coherent six-patch AAR at [geckoview-six-patch…x86_64.aar](../.tools/gecko-native/artifacts/geckoview-six-patch-20261022150525-x86_64.aar), SHA-256 `66c69a1fd738e3e582bc167807055a1547c0bee00976634341dd56f5ca1f3f5d`. Its [manifest](../.tools/gecko-native/artifacts/geckoview-six-patch-20261022150525-x86_64.manifest.json) pins the source revision/build, exact patch hashes and AAR digest. This supersedes the older three-patch and four-patch checkpoint descriptions below for the November 19 framework trial; those historical artifacts remain unchanged.

The retained [November 19 r2 checkpoint](../artifacts/native6-checkpoint-20261119/manifest.json) has adapter APK SHA-256 `083f8f3cf8a7e9301c89804c3ae56943e34c947a69b9c5ad17a3486ec0c3a404` and includes the bootstrap-callback correction. The cookie-core pass above used the earlier r1 candidate APK (`1fa0c0f7e63e9734004f7397d3d3f881f02a55658b779817c3c891b8a8f04568`); the [r2 core regression](../artifacts/provider-trial-20261119-192247-473767/provider-trial-result.json) also passes.

## Engine evidence

The [November 12 isolated cookie probe](../artifacts/engine-proofs-20261112-080421-220236/proof-results.json) passes with a coherent locally rebuilt Gecko AAR. An unopened first-party HTTP channel with a content principal and explicitly initialized CookieJarSettings can set/read cookies in the real profile. The actual page and HTTP echo agree, while document.cookie excludes the HttpOnly cookie. The fixture records no request for the synthetic channel URL.

The native `nsICookieManager.asyncWebViewFlush()` patch drains the cookie database write queue and waits for a full SQLite WAL checkpoint, rejecting recorded write/checkpoint failures. The [November 13 durability probe](../artifacts/engine-proofs-20261113-223557-129736/proof-results.json) passes with the coherent three-patch AAR: seed, native flush, process force-stop, reopen the same profile without writes, then actual HTTP echo. The persistent HttpOnly cookie survives in native/network reads and stays hidden from JavaScript. The session cookie does not survive in this run; session-cookie persistence is not required by this test. Native acceptance results also pass valid/idempotent, invalid-domain and existing/missing deletion cases.

The [WAL contention probe](../artifacts/engine-proofs-20261113-224111-876071/proof-results.json) passes in a separately named fresh test profile. A second unshared SQLite connection holds an older read snapshot while a new cookie is written. The real native barrier rejects the incomplete checkpoint; after releasing the reader, flushing succeeds and both cookie rows are present. This is checkpoint-failure propagation and recovery evidence, not an OS-crash or earlier-write-failure test.

The [stock policy baseline](../artifacts/cookie-policy-stock-20261113-224222-381179/cookie-policy-result.json) passes. Global acceptance disabled on an existing document blocks network cookie transmission while document.cookie and native CookieManager reads remain usable; re-enabling sends those cookies again. Two views with conflicting third-party policies are exercised with an HTTP `127.0.0.1` top page and HTTPS `localhost` iframe. The allowed view reads/writes/sends cookies; the blocked view reads/sends none and its document write does not appear. The dedicated framework test APK trusts a local test CA only for localhost; no system trust store is changed. These are stock observations to implement, not candidate policy evidence.

## Native fork

The source is pinned to revision `5add844c26613d7e4d84c799d6e23cf987b1240d` and source build ID `20261022150525`. Workspace-local patches are under `.tools/gecko-native/patches`:

1. Cookie write/checkpoint persistence barrier, including native test source.
2. The Gecko system-header wrapper entry for `sys/random.h`, needed to link Android's `getrandom` correctly.
3. A cookie-set operation returning the authoritative parser/storage acceptance result, including idempotent sets and deletions. This replaces an unreliable cookie-change observer heuristic.
4. Service-worker network-fallback integration.
5. Native DOM-storage getter and control hook.
6. Native image deferral/resume hook.

The two-patch and three-patch checkpoints remain historical. The coherent six-patch AAR and its exact hashes are linked above; native test source in a patch is not itself a test execution result.

`tools/prepare-gecko-network-patch.py` accepts `GECKOVIEW_NATIVE_MANIFEST` only after validating the pinned source, coherent AAR hash and exact active patch inventory. It publishes a separate `geckoview-native-patched` coordinate, selected by Gradle's `-PgeckoNativePatch=true`. The default wrapper build retains upstream native libraries. A two-patch manifest is deliberately rejected once the active inventory contains three patches.

## Remaining gates

Carry the live third-party policy on the top browsing context. Apply it to cookie candidates on HTTP and document reads, and to writes carrying the same context across IPC. Gecko currently partitions third-party cookies automatically. An allowed view needs the ordinary jar and an updated renderer cookie cache before its next synchronous `document.cookie` read. Preserve explicitly partitioned cookies, Gecko's other cookie checks and the partitioning of other storage. Keep worker attribution, nested frames and redirect hops in scope when validating the site decision. Extend core acceptance, rejection and deletion coverage to more domain, path, secure, SameSite and error cases, including other Loopers, startup/failure ordering, restart and shutdown. Rerun the paired policy and core fixtures on the exact packaged build after changes.
