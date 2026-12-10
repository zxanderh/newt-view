package dev.geckowebview.provider;

import android.webkit.WebSettings;
import org.mozilla.gecko.util.GeckoBundle;
import org.mozilla.geckoview.GeckoSession;
import org.mozilla.geckoview.GeckoResult;
import org.mozilla.geckoview.WebViewEmbeddingCapabilities;

/** Per-session settings with explicit failures for unsupported knobs. */
public final class GeckoWebSettings extends WebSettings {
    private GeckoSession session;
    private boolean javaScriptEnabled;
    private String userAgentOverride;
    private int textZoom = 100;
    private boolean loadsImages = true;
    private boolean domStorageEnabled;
    private boolean supportMultipleWindows;
    private boolean allowContentAccess = true;
    private boolean allowFileAccess;
    private volatile PluginState pluginState = PluginState.OFF;
    private volatile GeckoResult<Void> pendingApply;

    public GeckoWebSettings() { }

    void attachSession(GeckoSession value) {
        session = value;
        if (session != null) {
            session.getSettings().setAllowJavascript(javaScriptEnabled);
            session.getSettings().setUserAgentOverride(userAgentOverride);
            updateContentSettings();
        }
    }

    void initializeAllowFileAccess(boolean value) { allowFileAccess = value; }

    private UnsupportedOperationException unsupported(String name) {
        return new UnsupportedOperationException("Gecko WebView setting is not implemented: " + name);
    }

    @Override public void setJavaScriptEnabled(boolean enabled) {
        javaScriptEnabled = enabled;
        if (session != null) session.getSettings().setAllowJavascript(enabled);
    }

    @Override public boolean getJavaScriptEnabled() { return javaScriptEnabled; }

    // These obsolete options retain fixed framework-visible values on Android 13.
    @Override public String getDatabasePath() { return ""; }
    @Override public void setDatabasePath(String value) { }
    @Override public ZoomDensity getDefaultZoom() { return ZoomDensity.MEDIUM; }
    @Override public void setDefaultZoom(ZoomDensity value) { }
    @Override public boolean getLightTouchEnabled() { return false; }
    @Override public void setLightTouchEnabled(boolean value) { }
    @Override public boolean getSaveFormData() { return false; }
    @Override public void setSaveFormData(boolean value) { }
    @Override public boolean getSavePassword() { return false; }
    @Override public void setSavePassword(boolean value) { }

    // The plugin option remains readable even though legacy plugins are unsupported.
    @Override public PluginState getPluginState() { return pluginState; }
    @Override public void setPluginState(PluginState value) { pluginState = value; }

    /** Parent-side acknowledgement of the latest full settings snapshot, or null before attach. */
    GeckoResult<Void> pendingApply() { return pendingApply; }

    GeckoBundle contentSettings() {
        GeckoBundle data = new GeckoBundle();
        data.putInt("textZoom", textZoom);
        data.putBoolean("loadsImages", loadsImages);
        data.putBoolean("nativeImagePolicy", WebViewEmbeddingCapabilities.hasNativeImageDeferral());
        if (WebViewEmbeddingCapabilities.hasNativeDomStorage()) {
            data.putBoolean("domStorageEnabled", domStorageEnabled);
        }
        if (WebViewEmbeddingCapabilities.hasNativeSingleWindowReuse()) {
            data.putBoolean("reuseTopLevelWindow", !supportMultipleWindows);
        }
        if (WebViewEmbeddingCapabilities.hasNativeContentAccessPolicy()) {
            data.putBoolean("allowContentAccess", allowContentAccess);
        }
        if (WebViewEmbeddingCapabilities.hasNativeFileAccessPolicy()) {
            data.putBoolean("allowFileAccess", allowFileAccess);
        }
        return data;
    }

    private void updateContentSettings() {
        if (session == null || !session.isOpen()) return;
        final GeckoResult<Void> update = session.getWebViewEventDispatcher()
            .queryVoid("GeckoView:WebSettings:Update", contentSettings());
        pendingApply = update;
        update.then(value -> {
            if (pendingApply == update) pendingApply = null;
            return null;
        }, error -> {
            // Preserve the failed result so subsequent navigation fails closed.
            return null;
        });
    }

    @Override public boolean enableSmoothTransition() { throw unsupported("enableSmoothTransition"); }
    @Override public boolean getAllowContentAccess() {
        if (!WebViewEmbeddingCapabilities.hasNativeContentAccessPolicy()) throw unsupported("getAllowContentAccess");
        return allowContentAccess;
    }
    @Override public boolean getAllowFileAccess() {
        if (!WebViewEmbeddingCapabilities.hasNativeFileAccessPolicy()) throw unsupported("getAllowFileAccess");
        return allowFileAccess;
    }
    @Override public boolean getAllowFileAccessFromFileURLs() { throw unsupported("getAllowFileAccessFromFileURLs"); }
    @Override public boolean getAllowUniversalAccessFromFileURLs() { throw unsupported("getAllowUniversalAccessFromFileURLs"); }
    @Override public boolean getBlockNetworkImage() { throw unsupported("getBlockNetworkImage"); }
    @Override public boolean getBlockNetworkLoads() { throw unsupported("getBlockNetworkLoads"); }
    @Override public boolean getBuiltInZoomControls() { throw unsupported("getBuiltInZoomControls"); }
    @Override public int getCacheMode() { throw unsupported("getCacheMode"); }
    @Override public String getCursiveFontFamily() { throw unsupported("getCursiveFontFamily"); }
    @Override public boolean getDatabaseEnabled() { throw unsupported("getDatabaseEnabled"); }
    @Override public int getDefaultFixedFontSize() { throw unsupported("getDefaultFixedFontSize"); }
    @Override public int getDefaultFontSize() { throw unsupported("getDefaultFontSize"); }
    @Override public String getDefaultTextEncodingName() { throw unsupported("getDefaultTextEncodingName"); }
    @Override public int getDisabledActionModeMenuItems() { throw unsupported("getDisabledActionModeMenuItems"); }
    @Override public boolean getDisplayZoomControls() { throw unsupported("getDisplayZoomControls"); }
    @Override public boolean getDomStorageEnabled() {
        if (!WebViewEmbeddingCapabilities.hasNativeDomStorage()) throw unsupported("getDomStorageEnabled");
        return domStorageEnabled;
    }
    @Override public String getFantasyFontFamily() { throw unsupported("getFantasyFontFamily"); }
    @Override public String getFixedFontFamily() { throw unsupported("getFixedFontFamily"); }
    @Override public boolean getJavaScriptCanOpenWindowsAutomatically() { return false; }
    @Override public LayoutAlgorithm getLayoutAlgorithm() { throw unsupported("getLayoutAlgorithm"); }
    @Override public boolean getLoadWithOverviewMode() { throw unsupported("getLoadWithOverviewMode"); }
    @Override public boolean getLoadsImagesAutomatically() { return loadsImages; }
    @Override public boolean getMediaPlaybackRequiresUserGesture() { throw unsupported("getMediaPlaybackRequiresUserGesture"); }
    @Override public int getMinimumFontSize() { throw unsupported("getMinimumFontSize"); }
    @Override public int getMinimumLogicalFontSize() { throw unsupported("getMinimumLogicalFontSize"); }
    @Override public int getMixedContentMode() { throw unsupported("getMixedContentMode"); }
    @Override public boolean getOffscreenPreRaster() { throw unsupported("getOffscreenPreRaster"); }
    @Override public boolean getSafeBrowsingEnabled() { throw unsupported("getSafeBrowsingEnabled"); }
    @Override public String getSansSerifFontFamily() { throw unsupported("getSansSerifFontFamily"); }
    @Override public String getSerifFontFamily() { throw unsupported("getSerifFontFamily"); }
    @Override public String getStandardFontFamily() { throw unsupported("getStandardFontFamily"); }
    @Override public int getTextZoom() { return textZoom; }
    @Override public boolean getUseWideViewPort() { throw unsupported("getUseWideViewPort"); }
    @Override public String getUserAgentString() {
        return userAgentOverride == null ? GeckoSession.getDefaultUserAgent() : userAgentOverride;
    }
    @Override public void setAllowContentAccess(boolean value) {
        if (!WebViewEmbeddingCapabilities.hasNativeContentAccessPolicy()) throw unsupported("setAllowContentAccess");
        allowContentAccess = value;
        updateContentSettings();
    }
    @Override public void setAllowFileAccess(boolean value) {
        if (!WebViewEmbeddingCapabilities.hasNativeFileAccessPolicy()) throw unsupported("setAllowFileAccess");
        allowFileAccess = value;
        updateContentSettings();
    }
    @Override public void setAllowFileAccessFromFileURLs(boolean value) { throw unsupported("setAllowFileAccessFromFileURLs"); }
    @Override public void setAllowUniversalAccessFromFileURLs(boolean value) { throw unsupported("setAllowUniversalAccessFromFileURLs"); }
    @Override public void setBlockNetworkImage(boolean value) { throw unsupported("setBlockNetworkImage"); }
    @Override public void setBlockNetworkLoads(boolean value) { throw unsupported("setBlockNetworkLoads"); }
    @Override public void setBuiltInZoomControls(boolean value) { throw unsupported("setBuiltInZoomControls"); }
    @Override public void setCacheMode(int value) { throw unsupported("setCacheMode"); }
    @Override public void setCursiveFontFamily(String value) { throw unsupported("setCursiveFontFamily"); }
    @Override public void setDatabaseEnabled(boolean value) { throw unsupported("setDatabaseEnabled"); }
    @Override public void setDefaultFixedFontSize(int value) { throw unsupported("setDefaultFixedFontSize"); }
    @Override public void setDefaultFontSize(int value) { throw unsupported("setDefaultFontSize"); }
    @Override public void setDefaultTextEncodingName(String value) { throw unsupported("setDefaultTextEncodingName"); }
    @Override public void setDisabledActionModeMenuItems(int value) { throw unsupported("setDisabledActionModeMenuItems"); }
    @Override public void setDisplayZoomControls(boolean value) { throw unsupported("setDisplayZoomControls"); }
    @Override public void setDomStorageEnabled(boolean value) {
        if (!WebViewEmbeddingCapabilities.hasNativeDomStorage()) throw unsupported("setDomStorageEnabled");
        domStorageEnabled = value;
        updateContentSettings();
    }
    @Override public void setEnableSmoothTransition(boolean value) { throw unsupported("setEnableSmoothTransition"); }
    @Override public void setFantasyFontFamily(String value) { throw unsupported("setFantasyFontFamily"); }
    @Override public void setFixedFontFamily(String value) { throw unsupported("setFixedFontFamily"); }
    @Override public void setGeolocationDatabasePath(String value) { throw unsupported("setGeolocationDatabasePath"); }
    @Override public void setGeolocationEnabled(boolean value) { throw unsupported("setGeolocationEnabled"); }
    @Override public void setJavaScriptCanOpenWindowsAutomatically(boolean value) {
        if (value) throw unsupported("setJavaScriptCanOpenWindowsAutomatically");
    }
    @Override public void setLayoutAlgorithm(LayoutAlgorithm value) { throw unsupported("setLayoutAlgorithm"); }
    @Override public void setLoadWithOverviewMode(boolean value) { throw unsupported("setLoadWithOverviewMode"); }
    @Override public void setLoadsImagesAutomatically(boolean value) { loadsImages = value; updateContentSettings(); }
    @Override public void setMediaPlaybackRequiresUserGesture(boolean value) { throw unsupported("setMediaPlaybackRequiresUserGesture"); }
    @Override public void setMinimumFontSize(int value) { throw unsupported("setMinimumFontSize"); }
    @Override public void setMinimumLogicalFontSize(int value) { throw unsupported("setMinimumLogicalFontSize"); }
    @Override public void setMixedContentMode(int value) { throw unsupported("setMixedContentMode"); }
    @Override public void setNeedInitialFocus(boolean value) { throw unsupported("setNeedInitialFocus"); }
    @Override public void setOffscreenPreRaster(boolean value) { throw unsupported("setOffscreenPreRaster"); }
    @Override public void setRenderPriority(RenderPriority value) { throw unsupported("setRenderPriority"); }
    @Override public void setSafeBrowsingEnabled(boolean value) { throw unsupported("setSafeBrowsingEnabled"); }
    @Override public void setSansSerifFontFamily(String value) { throw unsupported("setSansSerifFontFamily"); }
    @Override public void setSerifFontFamily(String value) { throw unsupported("setSerifFontFamily"); }
    @Override public void setStandardFontFamily(String value) { throw unsupported("setStandardFontFamily"); }
    @Override public void setSupportMultipleWindows(boolean value) {
        if (supportMultipleWindows == value) return;
        supportMultipleWindows = value;
        if (WebViewEmbeddingCapabilities.hasNativeSingleWindowReuse()) updateContentSettings();
    }
    @Override public void setSupportZoom(boolean value) { throw unsupported("setSupportZoom"); }
    @Override public void setTextZoom(int value) { textZoom = value; updateContentSettings(); }
    @Override public void setUseWideViewPort(boolean value) { throw unsupported("setUseWideViewPort"); }
    @Override public void setUserAgentString(String value) {
        userAgentOverride = value == null || value.isEmpty() ? null : value;
        if (session != null) session.getSettings().setUserAgentOverride(userAgentOverride);
    }
    @Override public boolean supportMultipleWindows() { return supportMultipleWindows; }
    @Override public boolean supportZoom() { throw unsupported("supportZoom"); }
}
