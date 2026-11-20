# Provider APK trial controller

`tools/provider_trial.py` verifies the candidate APK against the captured framework inventory, checks the Waydroid backup manifest/archive size, guards the target device, and records the selected provider identity. It defaults to `verify-only`: local APK verification plus read-only device inspection, with no installs or provider selection.

Use the explicit install/link mode to install only the candidate, loader host, and framework test APK, then run the provider-context class-load/link probe. It does not select the candidate:

```sh
python3 tools/provider_trial.py \
  --install-and-link \
  --candidate-apk path/to/provider.apk \
  --loader-apk path/to/provider-loader-host.apk \
  --framework-apk path/to/framework-host.apk \
  --serial 192.168.240.112:5555
```

`--navigation-trial` is the only mode that selects `com.android.webview`. It runs the selected framework-only scenario with `expectedProvider=com.android.webview` and restores the package selected before the trial in `finally`. The controller parses the current and preferred provider, dirty state, and RELRO started and finished counts. Preflight aborts if provider state is unsettled; restoration always sets the original provider and requires the state to settle before it is considered restored. A separate process watchdog starts in a new session with a 120-second deadline; the controller waits for its readiness marker before changing provider selection, and cancels it only after verifying restoration. If the controller exits unexpectedly, the watchdog restores the original provider. The report remains failed if the scenario fails, even when rollback succeeds.

### Profile suffix scenario

Use `--scenario profiles` with `--navigation-trial` to exercise framework WebViews in `SuffixDefaultActivity`, `SuffixAActivity`, and `SuffixBActivity`. The latter two run in the application's `:suffix_a` and `:suffix_b` processes and set their respective data directory suffix before creating a WebView. Five sequential launches revisit the default and A profiles while their processes remain alive. Each launch uses `NEW_TASK | MULTIPLE_TASK` to create a fresh Activity in its existing process. A concurrent verification snapshots the three existing process IDs; it does not launch additional activities. The report checks that the processes have the same application UID and different process identities, and records whether setting a suffix after WebView initialization was rejected (`lateSuffixRejected`).

The local HTTP fixture uses page JavaScript to write and read cookies and POST its observations to the fixture server. Those reports test cookie isolation between the default and suffixed profiles and retention when a profile is revisited in the same process; they do not establish persistence across process death. Local storage is excluded because DOM storage settings are not yet supported (P09); this scenario does not establish local storage isolation. The scenario has an 85-second deadline and runs against the original provider first. A failed baseline prevents candidate selection; after a passing baseline the separate 120-second rollback watchdog protects provider restoration.

The Activity also records a best-effort in-process file descriptor inventory as `nativeFdPaths`, restricted to its private data directory. The external `run-as` descriptor audit was unavailable on the trial target; the in-process inventory requires no additional privileges. See [profile ownership](profile-ownership.md) for the ownership evidence and its limits.

```sh
python3 tools/provider_trial.py --navigation-trial --scenario profiles \
  --candidate-apk provider-app/build/outputs/apk/debug/provider-app-debug.apk \
  --loader-apk provider-loader-host/build/outputs/apk/debug/provider-loader-host-debug.apk \
  --framework-apk framework-host/build/outputs/apk/debug/framework-host-debug.apk \
  --serial 192.168.240.112:5555
```

The command describes the procedure; consult the generated trial report for its result.

### Profile lock scenario

Use `--scenario profile-locks` to exercise contention for both the default profile and `suffix_a`. For each, an owner and a competitor run in separate processes under the same application UID. The scenario requires a Java failure before the competitor creates a WebView, confirms both processes are live, and checks that the competitor did not POST a fixture report. The candidate must reject the conflict with an `IllegalStateException` identifying the profile as already in use, then load a fresh-cookie page in the same competitor PID after the owner exits.

The stock reference reports a `RuntimeException` about the same data directory during default user-agent initialization. Its attempted in-place recovery failed in the trial; the raw failure is retained with phase status `observed`. The reference must instead recover and load a fresh-cookie page after the competitor exits and restarts. This establishes the common rejection and eventual recovery contract without claiming identical recovery behavior. Each cookie check concerns a new nonce and does not claim persistence across process death.

Self-exit removes app tasks belonging to the exiting process before killing that process, and the controller checks stable absence of its UID and process name, including replacement PIDs. The scenario force-stops the project app in `finally`. The existing watchdog restores the original provider selection. The runtime guard uses a Java `FileChannel` lock and retains Gecko's native profile lock; see [profile ownership](profile-ownership.md). The trial requires no additional privileged Waydroid changes.

```sh
python3 tools/provider_trial.py --navigation-trial --scenario profile-locks \
  --candidate-apk provider-app/build/outputs/apk/debug/provider-app-debug.apk \
  --loader-apk provider-loader-host/build/outputs/apk/debug/provider-loader-host-debug.apk \
  --framework-apk framework-host/build/outputs/apk/debug/framework-host-debug.apk \
  --serial 192.168.240.112:5555
```

The final trial passed against both the stock reference and the candidate; the host unit suite passes 76 tests. Consult the generated trial report for a particular run's evidence.

### Pre-start recovery scenario

Use `--scenario prestart` to exercise a failure before Gecko native runtime creation. The candidate activity creates a new file at the hashed suffix profile-directory path, verifies that constructing the first WebView throws the expected profile-directory `IllegalStateException`, removes only the file it created, and retries in the same process. The retry loads a fresh-cookie HTTP fixture page and reports its callbacks and browser POST. The cookie is unique to the run and does not establish durability across process death. See [profile ownership](profile-ownership.md) for the profile path and ownership context.

The stock baseline is a suffix and page-load control with no Gecko-specific fault injection. Its result records `injectionApplicable: false`; it does not establish the same failure and recovery behavior as the candidate. Both runs check the selected provider, callback thread and host WebView identity. The controller requires the baseline to pass before selecting the candidate.

```sh
python3 tools/provider_trial.py --navigation-trial --scenario prestart \
  --candidate-apk provider-app/build/outputs/apk/debug/provider-app-debug.apk \
  --loader-apk provider-loader-host/build/outputs/apk/debug/provider-loader-host-debug.apk \
  --framework-apk framework-host/build/outputs/apk/debug/framework-host-debug.apk \
  --serial 192.168.240.112:5555
```

### Creator-thread scenario

Use `--scenario threads` to create a framework WebView on a requested looper and check that its callbacks run on that looper and identify the same WebView. `--thread-mode background` is the default and uses a dedicated `webview-creator` thread; `--thread-mode main` uses the main thread. The same mode runs against the stock baseline and candidate. See [threading](threading.md) for the behavior and implementation details.

Add `--mixed-thread-probe` to request a second WebView on the other looper. Its outcome is a separate diagnostic (`passed`, `rejected`, or `failed`) and does not change the primary first-WebView status. A stock background run passed the first-WebView check while rejecting the second main-thread WebView; inspect the recorded exception and callbacks for the specific run.

```sh
python3 tools/provider_trial.py --navigation-trial --scenario threads \
  --thread-mode background --mixed-thread-probe \
  --candidate-apk provider-app/build/outputs/apk/debug/provider-app-debug.apk \
  --loader-apk provider-loader-host/build/outputs/apk/debug/provider-loader-host-debug.apk \
  --framework-apk framework-host/build/outputs/apk/debug/framework-host-debug.apk \
  --serial 192.168.240.112:5555
```

The pre-start and thread runners force-stop the project host before their run and in final cleanup. Their activity evidence and app-UID-scoped logs are retained in `baseline-prestart` and `provider-prestart`, or `baseline-threads` and `provider-threads`, respectively. The controller's rollback watchdog restores the original provider after candidate selection. Consult each generated trial report for the result.

### Process lifecycle scenario

Use `--scenario lifecycle` to exercise process foreground and background transitions with a framework WebView. Run `--thread-mode main` or `--thread-mode background` to select the WebView creator looper; the default is `background`. The activity records the selected provider, WebView load and title, and callbacks on the requested creator looper and original WebView. The controller checks an internal activity handoff, sends the app HOME, and brings it back, requiring an actual stopped activity and a resumed foreground in the same PID. The strengthened fixture requires the expected URL and title both initially and after return from HOME. The internal handoff must not produce a background transition.

For the candidate, the app-UID-scoped log must contain `GeckoRuntime` messages `Embedding lifecycle: foreground`, `Embedding lifecycle: background`, and `Embedding lifecycle: foreground` in order from that PID. The internal activity handoff must not add a transition. The stock baseline checks activity and WebView callback behavior without requiring Gecko messages. The activity results and log snapshots are retained in `baseline-lifecycle` and `provider-lifecycle`.

```sh
python3 tools/provider_trial.py --navigation-trial --scenario lifecycle \
  --thread-mode main \
  --candidate-apk provider-app/build/outputs/apk/debug/provider-app-debug.apk \
  --loader-apk provider-loader-host/build/outputs/apk/debug/provider-loader-host-debug.apk \
  --framework-apk framework-host/build/outputs/apk/debug/framework-host-debug.apk \
  --serial 192.168.240.112:5555
```

A passing original-provider baseline is required before candidate selection. The runner force-stops the project host before and after each run, and the existing rollback watchdog restores the original provider after candidate selection. The strengthened [main](../artifacts/provider-trial-20261102-073355-697343/provider-trial-result.json) and [background](../artifacts/provider-trial-20261102-073428-905498/provider-trial-result.json) creator-thread trials both pass, including a fresh document load after returning from HOME. Consult the generated trial report for the result.

### HTTP and lifecycle scenario

Add `--scenario http-lifecycle` to `--navigation-trial` to run the framework WebView against the local fixture server. The fixture serves same-origin pages `/navigation/a`, `/navigation/b`, and `/navigation/c` with distinct titles and body markers, plus `/navigation/redirect` to page B. The instrumentation exercises page loads, back, forward, reload, redirect, and two-WebView lifecycle behavior. This uses plain HTTP over the local ADB reverse connection; it provides no HTTPS, TLS, or certificate-validation evidence.

The expanded lifecycle cases also hold `/navigation/gated?token=...` before sending HTTP headers. The server records the unique token's arrival, waits for `/navigation/gate-release?token=...` (with a five-second upper bound), then records whether the response write completed or the client disconnected. `/navigation/gate-status?token=...` exposes `pending`, `arrived`, and terminal `responded` or `disconnected` states. This server-side evidence establishes that a navigation request reached the fixture even when WebView callbacks do not arrive. Active-load cases stop, replace, or destroy a WebView while its request is held, then release the request and inspect callback/error state. The Activity recreation case explicitly disposes the old WebView before recreation; it tests disposal and recreation, not retention or save/restore behavior.

The modern and legacy load-error cases request `/navigation/disconnect?token=...`. That route records each request attempt, including retries, and closes the TCP connection without sending an HTTP response. The instrumentation checks the load-error callback and then navigates to a normal fixture page to check recovery. These cases use server arrival counts and close events alongside WebView callbacks; they do not depend on an external network.

Process snapshots are taken when the first newly created gate is active, scoped to the host UID and its WebView `ServiceRecord`s, and after force-stop to check that the host and its owned service records disappear. Per-label process data is included in the report as process JSON, with `baselineGates`, `fixtureGates`, and `fixtureDisconnects` preserving the fixture evidence. These snapshots do not prove per-WebView child-process-pool behavior or an RSS leak. Baseline Chromium children are not classified as belonging to the host, so their presence is not evidence of a host-owned child.

Before selecting the candidate, the controller runs the same HTTP/lifecycle instrumentation against the currently selected original provider. If that baseline has no checks or fails, the trial aborts before candidate provider selection. Only after a passing baseline does it start the 120-second rollback watchdog and select the candidate. The instrumentation event traces are included in the `baselineTest` and `navigationTest` entries of `provider-trial-result.json`; their individual instrumentation text and result files are also kept in the output directory. The process watchdog bounds the time allowed for rollback if the controller exits unexpectedly.

Run from the repository root after building the APKs:

```sh
python3 tools/provider_trial.py --navigation-trial --scenario http-lifecycle \
  --candidate-apk provider-app/build/outputs/apk/debug/provider-app-debug.apk \
  --loader-apk provider-loader-host/build/outputs/apk/debug/provider-loader-host-debug.apk \
  --framework-apk framework-host/build/outputs/apk/debug/framework-host-debug.apk \
  --serial 192.168.240.112:5555
```

This command describes how to run the scenario; it does not assert an on-device HTTP/lifecycle pass. The [HTTP trial](../artifacts/provider-trial-20261102-073035-272236/provider-trial-result.json) failed and exposed a rollback verification false positive: the current provider was Google while the preferred provider remained the candidate and RELRO counts were unsettled (2 started, 1 finished). Google was explicitly selected and the Waydroid container and session were restarted to clear the state. The controller now requires the settled state described above; the failed trial remains evidence of the failure, not a pass.

The controller refuses non-Waydroid, non-API-33, non-x86_64, unbooted, or root ADB targets. It also refuses an existing `com.android.webview` unless its version is `159.0-provider-prototype` and its APK signer matches the candidate. A navigation trial is refused if `com.android.webview` was already selected because there would be no captured fallback provider.

The loader test checks only package-context class loading and reflection linkage for `WebViewChromiumFactoryProviderForT.create(WebViewDelegate)`. It does not invoke that factory. The navigation trial is the separate short test that exercises a selected provider through the Android framework. Both modes leave the original provider selection in place when they finish.

### JavaScript evaluation scenario

Use `--scenario javascript` to run the same framework `evaluateJavascript` instrumentation against the original provider and the candidate. The baseline must pass before selection; the candidate must match its raw observations for the complete case inventory, and both runs must pass callback thread/count, 100-result ordering, restrictive CSP and disabled-JavaScript checks. The trial restores the original provider under the normal rollback watchdog. Results and limitations from the recorded run are described in [JavaScript evaluation](javascript-evaluation.md).

```sh
python3 tools/provider_trial.py --navigation-trial --scenario javascript \
  --candidate-apk provider-app/build/outputs/apk/debug/provider-app-debug.apk \
  --loader-apk provider-loader-host/build/outputs/apk/debug/provider-loader-host-debug.apk \
  --framework-apk framework-host/build/outputs/apk/debug/framework-host-debug.apk \
  --serial 192.168.240.112:5555
```

### WebStorage scenario

Use `--scenario storage` to exercise the provider's `WebStorage` singleton and profile-wide DOM storage deletion. The runner performs three sequential launches in fresh framework-host `:storage_probe` processes. All phases use one unique suffixed profile; each phase runs on the activity's main looper and must have a distinct PID. In `seed`, the fixture writes an IndexedDB token. In `verify`, a fresh process must read that token. In `clear`, the Activity obtains `WebStorage.getInstance()`, confirms singleton identity, and calls `deleteAllData()` before creating its first WebView. The clear page must then observe the IDB database empty, writes the token again, and creates a cookie. After the page passes, the Activity calls `deleteAllData()` a second time and navigates to `usable`; that page must see IDB empty again while the cookie remains present in the same process.

The page submits its observed IDB and cookie values, phase, run ID, origin, and `matches` result to the local fixture server. The Activity also requires the exact `STORAGE:<phase>:PASS` title and an `onPageFinished` callback for the expected URL before advancing; every recorded WebView callback must run on the main looper and identify the Activity's WebView. Activity evidence checks the selected provider, expected provider, phase, suffix, process name, completed page, and three distinct PIDs. The scenario has an 85-second deadline. The surrounding provider trial retains its 120-second rollback watchdog and runs the original-provider baseline first; a failed baseline prevents candidate selection. Candidate selection is temporary and the trial restores the provider that was selected before it began.

DOM storage enablement is not available as a per-WebView setting, so this scenario makes no `localStorage` contract claim. Cookie preservation is checked only across the second clear within the clear process; it does not establish cookie persistence across process death. The [final-build storage trial](../artifacts/provider-trial-20261102-172416-350340/provider-trial-result.json) and the complete [ten-case regression batch](../artifacts/provider-trial-20261102-172204-665416/final-regression-batch.json) pass. See the [validation summary](../artifacts/provider-trial-20261102-172204-665416/validation-summary.json) for hashes, evidence and limits.

```sh
python3 tools/provider_trial.py --navigation-trial --scenario storage \
  --candidate-apk provider-app/build/outputs/apk/debug/provider-app-debug.apk \
  --loader-apk provider-loader-host/build/outputs/apk/debug/provider-loader-host-debug.apk \
  --framework-apk framework-host/build/outputs/apk/debug/framework-host-debug.apk \
  --serial 192.168.240.112:5555
```

The command describes the procedure. Consult the generated trial report for a particular run's evidence.

### WebStorage origin scenario

Use `--scenario storage-origins` to exercise `WebStorage.getOrigins()`, `getUsageForOrigin()`, `getQuotaForOrigin()`, and `deleteOrigin()` with two same-host origins on different ports. The scenario creates a second local fixture server automatically and assigns it another port; its ADB reverse mapping is added without rebinding the first fixture port. The default fixture pages use local HTTP. The paired trial does not test HTTPS, TLS validation, or cross-scheme behavior.

The original provider and candidate each run the full sequence in an isolated `:origin_storage` process and a unique suffixed profile. The page fixtures seed IndexedDB and cookies on both ports, then report the observed origin, IndexedDB values, cookie values, and match result for each step. The Activity records 15 WebStorage reads in three ordered stages: five reads after seeding, five after `setQuotaForOrigin()`, and five after deleting A. Each stage reads the origin map, then usage and quota for A and B. It checks that seeded usage is positive, map metadata agrees with the individual getters, and the quota values remain unchanged after the setter call. After deletion, A's usage must be zero and B must remain present with positive usage. A stock provider can retain A in `getOrigins()` with usage zero; that is accepted alongside omitting A from the map. The paired browser reports verify that A's IndexedDB is empty, B's IndexedDB and cookie remain, and A can be seeded again.

The runner checks the selected and expected provider, the `:origin_storage` process and PID, the expected callback count and order, invocation and callback delivery on the main looper, and the exact fixture URL and `ORIGIN_STORAGE:<step>:PASS` title before advancing. Usage and quota are provider engine metrics, not Chromium-compatible byte values. Observed stock Chrome quota was about 589.9 billion bytes, while Gecko reported 10 GiB; the requested 1 MiB quota change did not alter the reported Gecko quota. These measurements are recorded evidence, not fixed expected constants. The scenario deadline is 85 seconds and the surrounding provider rollback watchdog is 120 seconds.

Run from the repository root after building the APKs:

```sh
python3 tools/provider_trial.py --navigation-trial --scenario storage-origins \
  --candidate-apk provider-app/build/outputs/apk/debug/provider-app-debug.apk \
  --loader-apk provider-loader-host/build/outputs/apk/debug/provider-loader-host-debug.apk \
  --framework-apk framework-host/build/outputs/apk/debug/framework-host-debug.apk \
  --serial 192.168.240.112:5555
```

The [paired origin trial](../artifacts/provider-trial-20261106-194511-106137/provider-trial-result.json) passed its stock baseline and candidate run. Its [final regression batch](../artifacts/provider-trial-20261106-194511-106137/final-regression-batch.json) was still running when recorded, so this document makes no claim that the full batch passed. The exploratory [input matrix](../artifacts/storage-origin-inputs-gecko-20261106-195404/input-matrix-result.json) records results for a closed HTTP port, null, empty, malformed, and path-suffixed inputs; those cases are not part of the paired scenario's default acceptance criteria. The [warm profile sequence](../artifacts/storage-origin-warm-20261106-195118/warm-profile-result.json) passed old-cache seed, upgrade, warm restart, downgrade-cache seed, and re-upgrade phases. These warm-cache and input-matrix observations are separate from the default trial.

The `--scenario javascript-lifecycle` variant uses the same guarded baseline, selection and rollback workflow. It compares settings-transition callback order, two-view globals, null/Unicode source inputs, and submitted evaluations during navigation and destruction. Timings and unrelated cross-view callback interleavings are observations; raw values and the required per-view ordering must match. [JavaScript evaluation evidence](javascript-evaluation.md) records the bounded result.
