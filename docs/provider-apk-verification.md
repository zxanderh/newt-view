# Provider APK verification and loader-only probe

`tools/verify_provider_apk.py` is a local, read-only structural check for a candidate provider APK. It checks the package name, the factory class and public static `create(WebViewDelegate)` descriptor, the `com.android.webview.WebViewLibrary` manifest value against packaged native-library filenames, and that no `android.webkit` classes were packaged into DEX. Its JSON report includes APK SHA-256 and the framework fingerprint/hash from the supplied platform inventory.

Run it after the provider APK has been built:

```sh
python3 tools/verify_provider_apk.py path/to/provider.apk \
  --framework-inventory artifacts/platform-inventory-20261031-111308-644139/inventory.json \
  --report artifacts/provider-apk-verification.json
```

The default factory class is `com.android.webview.chromium.WebViewChromiumFactoryProviderForT`, observed in the captured Android 13 framework DEX string table. Override it with `--factory-class` when verifying a different target build. The expected method descriptor is `create(Landroid/webkit/WebViewDelegate;)Landroid/webkit/WebViewFactoryProvider;`.

The `provider-loader-host` source provides an instrumentation Activity for an independent, no-Gecko APK. It creates a package context for `com.android.webview`, loads the factory class and reflects the factory method signature. It intentionally does not invoke `create`, instantiate a provider, query the selected provider, or create a WebView. This tests provider code loading and linking only. It does not prove that Android framework selection will invoke the class or that a selected provider can construct a working WebView. That requires a later controlled provider-selection run with rollback.

The loader host manifest, Gradle wiring, and APK packaging are owned by the root integration. Its manifest must declare package visibility for `com.android.webview` and the instrumentation Activity/runner. The verifier and loader probe do not install packages, change provider selection, or contact a device.
