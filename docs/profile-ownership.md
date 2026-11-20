# Gecko profile ownership and suffixes

`GeckoFactory` captures `WebViewDelegate.getDataDirectorySuffix()` when the framework creates the provider. `GeckoRuntimeHost` synchronizes that configuration with runtime creation, permits the same value after startup, and rejects a change once the runtime exists. The framework remains responsible for validating calls to `WebView.setDataDirectorySuffix`. The host owns one runtime per process; it uses the consumer application context for runtime ownership and private storage, with provider code and resources supplied by the provider context. An Activity is not retained as the runtime context.

A null suffix leaves Gecko's default runtime arguments and profile selection unchanged, preserving existing default-profile data. For a non-null suffix, the host hashes its UTF-8 bytes with SHA-256, creates the corresponding directory under the consumer's private `app_geckoview_profiles` directory, and passes its absolute path through the public `GeckoRuntimeSettings.Builder.arguments` hook as `-profile <path>` before runtime startup. The pinned GeckoView sources pass those arguments through `GeckoThread` to `GeckoLoader.nativeRun`; they contain no Java `GeckoProfile` class. Gecko's own profile locking is retained. The runtime log reports the selected default or generated path, not the suffix.

## Process coordination

Before `GeckoRuntime.create`, the host takes a nonblocking Java `FileChannel` lock in the consumer's private `app_geckoview_profile_locks` directory. The default profile uses `default.lock`; a non-null suffix uses `suffix-<SHA-256>.lock`, with the same UTF-8 hash as its profile directory. Null and the empty suffix are distinct. The coordination files are never deleted, so processes continue to lock the same inode. Gecko's native profile locks remain in place.

The process retains the lock and channel for its lifetime; the OS releases the lock on process death. A failure before runtime creation releases the acquired lock and permits a retry. Once `GeckoRuntime.create` has been entered, a failure retains the lock and blocks another creation attempt in that process, since Gecko may have started partially.

## Competing-process trial

The [215739 trial](../artifacts/provider-trial-20261101-215739-152703/provider-profiles/profile-lock-scenario-result.json) passed the stock baseline and candidate scenarios. For both the default profile and `suffix_a`, a second process received a Java `IllegalStateException` while the owner was alive. After the owner exited and its PID disappeared, the same competitor PID loaded successfully. The [PID-scoped startup order](../artifacts/provider-trial-20261101-215739-152703/provider-profiles/startup-order.json) records no competitor `GeckoThread` LAUNCHED event before either conflict in captured logcat; LAUNCHED and `runGecko` appear after the conflict and owner exit marker, during recovery. The result records owner PID absence before recovery. This is evidence for these captured runs, not a claim about all startup paths.

The stock baseline caught a `java.lang.RuntimeException` during `getDefaultUserAgent` for the data-directory conflict; its in-place recovery failed, while a fresh competitor process succeeded. Thus the candidate's successful same-process recovery is an observed difference, not parity with the baseline. The earlier 215348 trial exposed a harness restart loop from unfinished activity tasks after self-exit. The corrected harness removes tasks belonging to the exiting process, waits for UID/name absence for 0.5 seconds, and its finalizer stops the test app. All 76 host-side Python tests pass; that is the repository unit-test count, not the number of device scenarios.

Post-creation failure injection, broader looper and manager entry points, and storage flushing remain open P02 work.

## Observed trial

The [profile trial report](../artifacts/provider-trial-20261101-142449-852783/provider-profiles/suffix-scenario-result.json) passed against `com.android.webview`, after the stock provider baseline passed. Its five live phases were default, A, B, A again, and default again. All used the same application UID, 10011. The default process was PID 19944 in both default phases, A was PID 20286 in both A phases, and B was PID 20674. The report observed all three processes live concurrently. The same-origin JavaScript cookie was absent on first use of each profile and retained its corresponding value when A and default were revisited while their processes remained alive. Each phase also recorded `staticBeforeView` and `lateSuffixRejected` as true; the former covers the tested static call, not all manager entry points.

The report's in-app `/proc/self/fd` audit independently observed open profile files, including `.parentlock`, `storage.sqlite`, and `cookies.sqlite`, at these paths:

- Default: `/data/user/0/dev.geckowebview.frameworkhost/files/mozilla/jdin7t2y.default/`.
- `suffix_a`: `/data/user/0/dev.geckowebview.frameworkhost/app_geckoview_profiles/98212e514addf4ded4d47a36a6c3308447b15fbeda48eb943458d7e1f4af8c80/`.
- `suffix_b`: `/data/user/0/dev.geckowebview.frameworkhost/app_geckoview_profiles/08f6ce32df95c44fb618d3dcc322156eeb7e28939251b689b6df036b363d5114/`.

The A and B `actualProfileFileOpenEvidence` values were true. These are paths observed in this trial, not fixed default-profile names. External `run-as` directory/procfs inspection was unavailable (`setegid(AID_PACKAGE_INFO)` was denied); the evidence above comes from the host's own file descriptors. No host security policy was changed. The [trial result](../artifacts/provider-trial-20261101-142449-852783/provider-trial-result.json) records restoration of the original Google provider.

This is live-process cookie evidence, not proof of persistence after process death, flushing, localStorage isolation, or full cookie API parity. Manager-before-view startup and broader threading support remain P02 work.

The preserved [141549 trial](../artifacts/provider-trial-20261101-141549-190951/provider-trial-result.json) failed its stock-provider baseline because the original scenario force-stopped processes before testing cookie persistence; it did not reach provider selection. The preserved [141951 trial](../artifacts/provider-trial-20261101-141951-825654/provider-trial-result.json) exposed a test activity task-routing issue subsequently corrected in the harness. Neither result establishes a Gecko engine defect.

## Pre-start failure recovery

The November 2 [062410 candidate trial](../artifacts/provider-trial-20261102-062410-633956/provider-prestart/prestart-scenario-result.json) and the final JDK 21 batch's [064939 candidate trial](../artifacts/provider-trial-20261102-064939-309436/provider-prestart/prestart-scenario-result.json) passed a failure-and-retry scenario. The activity creates a new file at the SHA-256 profile path for a fresh nonce suffix, requiring creation to succeed without replacing an existing entry. This obstructs profile directory creation after the Java profile lock has been acquired and before `GeckoRuntime.create`. The first WebView construction must throw `IllegalStateException` with `Cannot create Gecko profile directory`. The activity checks the file's device and inode with `lstat` before deleting only the file it created, then retries in the same process. In the final trial, both attempts used PID 54903 and the retry loaded the cookie fixture successfully.

The [Google baseline](../artifacts/provider-trial-20261102-064939-309436/baseline-prestart/prestart-scenario-result.json) is a control load with `injectionApplicable: false`; it does not exercise an equivalent injected failure. This acquired-lock cleanup test complements the competing-process conflict, which occurs before lock acquisition. Failure injection after entering native runtime creation remains open P02 work.
