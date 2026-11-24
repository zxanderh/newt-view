# API 33 WebView provider compile stubs

`build/generated/webview-provider-api33.jar` is a generated compile-only ABI overlay from the captured Android 13 Waydroid framework inventory in `artifacts/platform-inventory-20261031-111308-644139/`. The generator verifies the pulled framework JAR against the inventory SHA-256, reads method descriptors from the capture's DEX, and builds Java signature stubs. It does not use or claim an exact AOSP source checkout.

The JAR includes the WebView provider/delegate interfaces, their required nested types, hidden nested types observed in the captured DEX (`WebView.PrivateAccess`, `WebViewDelegate.OnTraceEnabledChangeListener`, and `WebViewFactory.StartupTimestamps`), and hidden referenced SDK types missing from the public SDK JAR. It also contains the API 33 public SDK `WebView.class` with an `InnerClasses` entry for the hidden `PrivateAccess` member. The `WebView` class is present only so javac can resolve that nested binary type; this artifact must be used as `compileOnly` and must never be packaged into an APK.

The overlay also exposes the captured `SslErrorHandler` and `HttpAuthHandler` constructors for the provider's callback implementations.

The overlay also supplies `WebResourceError` from the same checksum-verified framework DEX. Its constructor is public in this framework and hidden by the public SDK stub. The generated class preserves the public constructor and abstract getters so the provider can implement real platform error objects. The provenance JSON records these additional declarations under `additional_error_abi`; the compile probe subclasses it, and the APK verifier rejects packaged `android.webkit` classes. This does not change the device framework.

The overlay supplies `SslErrorHandler` from that DEX as well. Its captured public constructor is marked `SystemApi`, it extends `android.os.Handler`, and it exposes public `cancel()` and `proceed()` methods. The compile probe subclasses it so the provider can implement `WebViewClient.onReceivedSslError`; the stub remains compile-only and must never be packaged.

The same issue applies to `WebStorage`: its constructor is public in the captured framework but inaccessible in the public SDK stub. The overlay supplies its captured methods and nested `Origin` type, preserving the latter's protected constructor. These declarations appear under `additional_storage_abi` in the provenance JSON. The provider's real WebStorage adapter compiles against this overlay; no framework replacement class is packaged or installed.

Regenerate with the API 33 public SDK platform installed. Generated JAR and provenance JSON stay under the ignored `platform-api/build/` directory:

```sh
python3 tools/generate_platform_stubs.py \
  --android-jar "$ANDROID_HOME/platforms/android-33/android.jar"
```

The generator writes `webview-provider-api33.jar.json` with the device fingerprint and framework, SDK JAR, and output hashes. It then compiles `compile-probe/ProviderAbiCompileProbe.java` against API 33 plus the generated JAR. That probe implements the captured `createWebView(WebView, WebView.PrivateAccess)` signature and calls a captured `PrivateAccess` method.

AGP compilation needs a bootclasspath overlay. A plain `compileOnly` dependency is insufficient because `javac` resolves `android.webkit.WebView` from the Android platform bootclasspath before ordinary dependencies. The isolated AGP probe under `compiler-probe/` demonstrates that the overlay must be first in the bootclasspath. With JDK 21, javac accepts an explicit bootclasspath only for source/target 8, so keep the ABI-facing factory adapter in a small Java 8 compile module; other app modules can use their normal Java level. The probe uses both `compileOnly` and a bootclasspath override, and the resulting AAR was checked to contain no `android.webkit` stubs.

For the provider implementation module, follow that pattern: add this artifact as `compileOnly`, then set the JavaCompile task bootclasspath to the generated stub JAR first, followed by the API 33 `android.jar` and `core-lambda-stubs.jar`. Keep the stub methods out of runtime APKs and never invoke their placeholder bodies.

A working AGP 9.5 integration pattern is shown in `compiler-probe/build.gradle`. The important details are: compile the ABI adapter module as Java 8, because JDK 21 does not allow an explicit `-bootclasspath` with target 17; and set the bootclasspath immediately before javac runs, because AGP rewrites it after normal task configuration:

```groovy
compileOptions {
    sourceCompatibility JavaVersion.VERSION_1_8
    targetCompatibility JavaVersion.VERSION_1_8
}

tasks.withType(JavaCompile).configureEach {
    doFirst {
        options.bootstrapClasspath = files(
            webViewApiStubs,
            file("${sdkRoot}/platforms/android-33/android.jar"),
            file("${sdkRoot}/build-tools/36.0.0/core-lambda-stubs.jar"))
    }
}
```

Keep the overlay JAR first. An AGP probe with it in `compileOnly` only failed to resolve `WebView.PrivateAccess`; the bootclasspath overlay fixed that. The compile-only dependency keeps the JAR out of the AAR. The checked build output contains the probe class and no `android.webkit` entries.
