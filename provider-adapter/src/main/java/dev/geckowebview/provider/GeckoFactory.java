package dev.geckowebview.provider;

import android.app.Activity;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.webkit.CookieManager;
import android.webkit.GeolocationPermissions;
import android.webkit.PacProcessor;
import android.webkit.ServiceWorkerController;
import android.webkit.TokenBindingService;
import android.webkit.TracingController;
import android.webkit.ValueCallback;
import android.webkit.WebIconDatabase;
import android.webkit.WebStorage;
import android.webkit.WebView;
import android.webkit.WebViewDatabase;
import android.webkit.WebViewDelegate;
import android.webkit.WebViewFactoryProvider;
import android.webkit.WebViewProvider;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import org.mozilla.geckoview.BuildConfig;
import org.mozilla.geckoview.WebViewEmbeddingCapabilities;

/** API 33 WebView factory backed by the Gecko per-view adapter. */
public final class GeckoFactory implements WebViewFactoryProvider {
    private static final Statics STATICS = new Statics();

    private final WebViewDelegate webViewDelegate;

    private GeckoFactory(final WebViewDelegate delegate) {
        this.webViewDelegate = Objects.requireNonNull(delegate, "delegate");
        GeckoRuntimeHost.configureDataDirectorySuffix(delegate.getDataDirectorySuffix());
    }

    public static WebViewFactoryProvider create(final WebViewDelegate delegate) {
        return new GeckoFactory(delegate);
    }

    @Override
    public WebViewProvider createWebView(
            final WebView host,
            final WebView.PrivateAccess privateAccess) {
        Objects.requireNonNull(host, "host");
        Objects.requireNonNull(privateAccess, "privateAccess");
        return GeckoViewBackend.create(host, privateAccess, webViewDelegate);
    }

    @Override
    public CookieManager getCookieManager() {
        if (!WebViewEmbeddingCapabilities.hasNativeCookieManager()) throw unsupported("CookieManager");
        return GeckoCookieManager.getInstance(webViewDelegate.getApplication());
    }

    @Override
    public GeolocationPermissions getGeolocationPermissions() {
        throw unsupported("GeolocationPermissions");
    }

    @Override
    public ServiceWorkerController getServiceWorkerController() {
        throw unsupported("ServiceWorkerController");
    }

    @Override
    public WebViewFactoryProvider.Statics getStatics() {
        return STATICS;
    }

    @Override
    public TokenBindingService getTokenBindingService() {
        throw unsupported("TokenBindingService");
    }

    @Override
    public TracingController getTracingController() {
        throw unsupported("TracingController");
    }

    @Override
    public WebIconDatabase getWebIconDatabase() {
        throw unsupported("WebIconDatabase");
    }

    @Override
    public WebStorage getWebStorage() {
        return GeckoWebStorage.getInstance(webViewDelegate.getApplication());
    }

    @Override
    public ClassLoader getWebViewClassLoader() {
        return GeckoFactory.class.getClassLoader();
    }

    @Override
    public WebViewDatabase getWebViewDatabase(final Context context) {
        throw unsupported("WebViewDatabase");
    }

    @Override
    public PacProcessor createPacProcessor() {
        throw unsupported("PacProcessor");
    }

    private static UnsupportedOperationException unsupported(final String feature) {
        return new UnsupportedOperationException(feature + " is not implemented by the Gecko provider yet");
    }

    private static final class Statics implements WebViewFactoryProvider.Statics {
        @Override
        public void clearClientCertPreferences(final Runnable onCleared) {
            throw unsupported("Client certificate preference clearing");
        }

        @Override
        public void enableSlowWholeDocumentDraw() {
            throw unsupported("Slow whole-document drawing");
        }

        @Override
        public String findAddress(final String address) {
            throw unsupported("Address extraction");
        }

        @Override
        public void freeMemoryForTests() {
            throw unsupported("WebView test memory release");
        }

        @Override
        public String getDefaultUserAgent(final Context context) {
            return BuildConfig.USER_AGENT_GECKOVIEW_MOBILE;
        }

        @Override
        public Uri getSafeBrowsingPrivacyPolicyUrl() {
            throw unsupported("Safe Browsing privacy policy");
        }

        @Override
        public void initSafeBrowsing(final Context context, final ValueCallback callback) {
            throw unsupported("Safe Browsing initialization");
        }

        @Override
        public Uri[] parseFileChooserResult(final int resultCode, final Intent data) {
            if (resultCode != Activity.RESULT_OK || data == null) {
                return null;
            }

            final ClipData clipData = data.getClipData();
            if (clipData != null) {
                final List<Uri> uris = new ArrayList<>(clipData.getItemCount());
                for (int index = 0; index < clipData.getItemCount(); index++) {
                    final Uri uri = clipData.getItemAt(index).getUri();
                    if (uri != null) {
                        uris.add(uri);
                    }
                }
                if (!uris.isEmpty()) {
                    return uris.toArray(new Uri[0]);
                }
            }

            final Uri uri = data.getData();
            return uri == null ? null : new Uri[] {uri};
        }

        @Override
        public void setSafeBrowsingWhitelist(
                final List hosts, final ValueCallback callback) {
            throw unsupported("Safe Browsing allowlist");
        }

        @Override
        public void setWebContentsDebuggingEnabled(final boolean enabled) {
            GeckoRuntimeHost.setRemoteDebuggingEnabled(enabled);
        }
    }
}
