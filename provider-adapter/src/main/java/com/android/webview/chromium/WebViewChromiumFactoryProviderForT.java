package com.android.webview.chromium;

import android.webkit.WebViewDelegate;
import android.webkit.WebViewFactoryProvider;
import dev.geckowebview.provider.GeckoFactory;

/** API 33 framework reflection entry point for the Gecko-backed WebView provider. */
public final class WebViewChromiumFactoryProviderForT {
    private WebViewChromiumFactoryProviderForT() {}

    /** Called by WebViewFactory with the platform delegate instance. */
    public static WebViewFactoryProvider create(final WebViewDelegate delegate) {
        return GeckoFactory.create(delegate);
    }
}
