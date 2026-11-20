# GeckoView optional network-state permission patch

GeckoView 159.0.20261022150525's `GeckoNetworkManager` queried `ConnectivityManager` and registered network observers unconditionally. On Android 13, an embedding application with only `INTERNET` can receive a `SecurityException` during startup because it does not hold `ACCESS_NETWORK_STATE`.

The checked-in replacement source at `patches/geckoview/159.0.20261022150525/org/mozilla/gecko/GeckoNetworkManager.java` leaves network type at `NONE`, status at `UNKNOWN`, and subtype at `UNKNOWN` when the host lacks that permission. It skips proxy lookups, broadcast receiver registration, and default-network callbacks in that case. Ordinary socket/network access remains governed by the host's existing `INTERNET` permission. No host manifest permissions are changed.

There is a separate permission-sensitive JNI query in `GeckoAppShell.getNetworkLinkType()`. Gecko calls it while collecting page-load network telemetry. The upstream implementation queried `ConnectivityManager.getActiveNetworkInfo()` without catching `SecurityException`; with `ACCESS_NETWORK_STATE` denied, the pending Java exception crossed the JNI call and Gecko hit `MOZ_CRASH` (JNI exception). The observed native stack was in `libxul.so` BuildId `8a52f645c234b3ea02ce275683f8468bfab23042`, PC `0x490ab32`. This is independent of `GeckoNetworkManager` startup and was not covered by that patch. The `GeckoAppShell` override now returns `LINK_TYPE_UNKNOWN` and logs a warning if the connectivity service is null or the query throws `SecurityException`.

The fallback has now been exercised in a genuine framework WebView trial. In `artifacts/provider-trial-20261101-132236-772780/provider-navigation-logcat.txt`, page-load telemetry logs `java.lang.SecurityException` for denied `ACCESS_NETWORK_STATE` at `getNetworkLinkType()`, logs the warning, and continues. The HTTP/lifecycle instrumentation completed successfully, and `provider-trial-result.json` records restoration of `com.google.android.webview` 156.0.8078.47. This confirms the guarded path and this bounded trial; it does not establish coverage beyond the recorded scenario.

The permission changes are Java-only. The shared build helper compiles every checked-in Java override against the original `classes.jar`, removes the originals and their stale nested classes, then inserts the rebuilt classes into a copy of the original AAR. The embedding bridges replace five script entries inside `assets/omni.ja`: `modules/GeckoViewStartup.sys.mjs`, `modules/GeckoViewStorageController.sys.mjs`, `modules/GeckoViewContent.sys.mjs`, `actors/GeckoViewContentChild.sys.mjs` and `chrome/geckoview/content/geckoview.js`. Five allowlisted additions supply the interception/routing probes and the Java bridge module/parent/child actors. Only `classes.jar` and `assets/omni.ja` change as AAR entries. The preparer rejects unexpected script sets and duplicate ZIP entries; the [November 9 provenance](../artifacts/bridge-stream-checkpoint-20261109-191553/provenance.json) records exact entry names and hashes. Native libraries, resources, manifest, and other entry contents are retained. It publishes the copy under a distinct local Maven artifact id while copying the upstream POM dependency metadata, so GeckoView's transitive dependencies remain resolved normally and stock and patched artifacts do not collide.

## Prepare and select

`tools/build.sh` runs preparation before Gradle resolves module dependencies. To run preparation separately:

```bash
./tools/prepare-gecko-network-patch.py
```

The local Maven repository is configured in `settings.gradle`:

```groovy
maven { url = uri("$rootDir/.tools/gecko-patched-maven") }
```

`engine-probe/build.gradle` applies the substitution script after declaring the Gecko dependency:

```groovy
apply from: rootProject.file('gradle/gecko-patches.gradle')
```

The existing `org.mozilla.geckoview:geckoview:${geckoviewVersion}` declaration is substituted with the locally published `geckoview-network-patched` artifact. Omit the generated `.tools` directory from version control; the source, patch script, and exact upstream fingerprints are checked in. To build the stock control, run Gradle with `-PgeckoNetworkPatch=stock`; this leaves the original dependency selected.

The helper uses the Gradle cache when available and downloads missing inputs from the Mozilla Maven repository or Google Maven into ignored `.tools/gecko-patch-inputs/`; it verifies every downloaded or cached input by SHA-256 before building. In addition to the annotation JAR, compilation uses pinned compile-only inputs `androidx.collection:collection-jvm:1.6.0`, `androidx.core:core:1.19.1`, and `org.jetbrains:annotations:23.0.0`; they are not added to the resulting AAR. A compile stub for `org.mozilla.geckoview.R.drawable.ic_generic_file` declares a non-final `int`, preserving the `GETSTATIC` access expected for the upstream resource field. The stub is used only on the compiler classpath and is never packaged. Exact input hashes are pinned in `tools/prepare-gecko-network-patch.py`. An Android SDK with API 37.2, Java 21, and Python 3 are required. The helper selects `javac` from `JAVA_HOME`, matching the JDK used by the repository build script. Downloads use a 30 second socket timeout, land in a temporary file, and are promoted only after their pinned checksum passes. Newly compiled class entries use a fixed ZIP timestamp. Current pins:

- GeckoView version: `159.0.20261022150525`
- source revision: `5add844c26613d7e4d84c799d6e23cf987b1240d`
- upstream AAR SHA-256: `11f0dd1b030370e29e47030d1269943361f751c5220aff24dca3232e36646c90`
- matching source JAR SHA-256: `6e41ab3bdadd75f0ba0daaca1b62fd39239c85be254056754e7fb9a02dba52c1`
- upstream POM SHA-256: `760b60b556283f897c7258b04bf314f9c02cc5de26845d569c6d7a42d99d8c76` (dependency metadata copied into the patched coordinate)
- compiler annotation JAR SHA-256: `a83b827cc17fd6b41c7bf5e7a2a2b40a0895b00b3e30fdfdb820b49dc7b667f3`

The helper writes `patch-inputs.sha256` beside the generated artifact, recording the upstream AAR, source JAR, POM, compiler annotation JAR, generated AAR, and every replacement Java and JavaScript source hash for that run. It removes all old class files belonging to each overridden top-level class before inserting the freshly compiled class and its inner classes, so stale nested classes cannot survive a source change.

There are now eight Java overrides in the shared artifact: `GeckoNetworkManager`, `GeckoAppShell`, `ServiceUtils`, `ServiceAllocator`, `ThreadUtils`, `GeckoRuntime`, `StorageController`, and `GeckoSession`. `GeckoSession` exposes the [page-world evaluation bridge](javascript-evaluation.md); `StorageController` exposes the origin storage bridge described in [storage-manager.md](storage-manager.md). `ThreadUtils` and `GeckoRuntime` implement the creator-Looper binding and Android-main registration described in [threading.md](threading.md). Compiling them additionally uses hash-pinned lifecycle-common-jvm/lifecycle-process 2.11.0, annotation-experimental 1.6.0, and kotlin-stdlib 2.2.10; the helper records all compiler input hashes. They do not change the upstream runtime dependency metadata or native libraries. The `stock` property remains useful for embedding controls; the provider adapter now requires the patched UI-binding method.

The runtime override also exposes provider-specific creation and foreground-state methods. Provider creation skips the ordinary AndroidX process observer, while preserving main-thread clipboard initialization; the adapter supplies lifecycle state from its Application callback bridge. State changes are deduplicated on the bound Gecko UI thread and reuse Gecko's existing pause/resume implementation. Ordinary GeckoRuntime creation retains the upstream AndroidX observer path. The provider therefore requires both the UI-binding and managed-lifecycle methods from this patched artifact.

The original-embedding results are recorded in [process-hosting.md](process-hosting.md). Bounded genuine framework WebView provider evidence is described in [provider-prototype.md](provider-prototype.md); it covers the specific trials recorded there and does not establish broad GeckoView compatibility, HTTPS/TLS behavior, proxy behavior, or other Android versions.
