package dev.geckowebview.provider;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.Rect;
import android.graphics.drawable.Drawable;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;
import android.util.Base64;
import android.view.DragEvent;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.widget.AbsoluteLayout;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityNodeProvider;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;
import android.webkit.HttpAuthHandler;
import android.webkit.SslErrorHandler;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.WebViewDelegate;
import android.webkit.WebViewProvider;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.ValueCallback;
import android.content.Intent;
import android.content.res.Configuration;
import java.lang.ref.WeakReference;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.TreeMap;
import java.util.Collections;
import java.util.concurrent.atomic.AtomicBoolean;
import org.mozilla.gecko.util.ThreadUtils;
import org.mozilla.gecko.util.BundleEventListener;
import org.mozilla.gecko.util.GeckoBundle;
import org.mozilla.geckoview.AllowOrDeny;
import org.mozilla.geckoview.GeckoResult;
import org.mozilla.geckoview.GeckoRuntime;
import org.mozilla.geckoview.GeckoSession;
import org.mozilla.geckoview.GeckoSession.PromptDelegate.AuthPrompt;
import org.mozilla.geckoview.GeckoSession.PromptDelegate.BasePrompt;
import org.mozilla.geckoview.GeckoSession.PromptDelegate.PromptInstanceDelegate;
import org.mozilla.geckoview.GeckoSession.PromptDelegate.PromptResponse;
import org.mozilla.geckoview.GeckoSessionSettings;
import org.mozilla.geckoview.GeckoView;
import org.mozilla.geckoview.WebRequestError;
import org.mozilla.geckoview.WebViewEmbeddingCapabilities;

/** WebViewProvider facade around a GeckoView child of the real framework WebView. */
public final class GeckoViewBackend implements InvocationHandler {
    private static final String SAVED_HISTORY = "dev.geckowebview.SAVED_HISTORY";
    private static final String JAVASCRIPT_URL_PREFIX = "javascript:";
    private static final String SCROLL_METRICS_EVENT = "GeckoView:WebViewScrollMetrics";
    // MOZILLA_PKIX_ERROR_ADDITIONAL_POLICY_CONSTRAINT_FAILED in the pinned Gecko.
    private static final int CERTIFICATE_POLICY_REJECTED = -0x4000 + 13;
    // MOZILLA_PKIX_ERROR_WEBVIEW_VERIFIED_HOSTNAME_MISMATCH, emitted after both policy checks.
    private static final int VERIFIED_HOSTNAME_MISMATCH = -0x4000 + 18;
    // Framework APIs pass View identities to resolve to their live backend.
    private static final List<WeakReference<GeckoViewBackend>> activeViews = new ArrayList<>();
    private final WebView host;
    private final WebView.PrivateAccess privateAccess;
    private final WebViewDelegate webViewDelegate;
    private final Handler callbackHandler;
    private final GeckoWebSettings settings = new GeckoWebSettings();
    private final Object cookiePolicyLock = new Object();
    // CookieManager may be called from a thread other than the view creator.
    private boolean acceptsThirdPartyCookies;
    private boolean cookiePolicyInitialized;
    private GeckoResult<Void> pendingCookiePolicy;
    private Throwable cookiePolicyFailure;

    private GeckoRuntime runtime;
    private boolean privateBrowsing;
    private boolean popupOpening;
    private boolean popupChild;
    private PendingPopup pendingPopup;
    private GeckoSession session;
    private GeckoView geckoView;
    private JavaScriptInterfaceRegistry javaInterfaces;
    private WebResourceInterceptor resourceInterceptor;
    private boolean interceptionEnabled;
    private WebViewClient webViewClient;
    private WebChromeClient webChromeClient;
    private String currentUrl;
    private String originalUrl;
    private String inlineDocumentUrl;
    private String title;
    private int progress;
    private int scrollX;
    private int scrollY;
    private double documentWidthCss;
    private double documentHeightCss;
    private double documentScale = 1;
    private double compositorScale;
    private final BundleEventListener scrollMetricsListener = (event, data, callback) -> updateScrollMetrics(data);
    private boolean canGoBack;
    private boolean canGoForward;
    private int historyIndex = -1;
    private int historySize;
    private HistorySnapshot historySnapshot = HistorySnapshot.empty();
    private Bitmap lastFavicon;
    private GeckoResult<Void> historyRestore;
    private int historyClearGeneration;
    private boolean paused;
    private boolean destroyed;
    // A newly opened Gecko session reports its implicit initial document.
    // Framework clients should only see subsequent navigations.
    private boolean firstPageStart = true;
    private boolean suppressBootstrapDocument;
    private boolean javascriptDocumentReplacement;
    // Session history events arrive on the WebView creator Looper.
    private final BundleEventListener historyStateListener = (event, data, callback) -> {
        if (destroyed || historyRestore != null || data.getInt("clearGeneration") != historyClearGeneration) return;
        int index = data.getInt("index");
        int count = data.getInt("count");
        historySize = Math.max(0, count);
        historyIndex = index >= 0 && index < historySize ? index : -1;
        GeckoBundle[] entries = data.getBundleArray("entries");
        if (entries != null && entries.length == historySize) {
            HistorySnapshot.Item[] items = new HistorySnapshot.Item[entries.length];
            for (int i = 0; i < entries.length; i++) {
                GeckoBundle entry = entries[i];
                String entryId = entry.getString("entryId");
                String url = entry.getString("url");
                Bitmap icon = historySnapshot.findFavicon(entryId, url);
                items[i] = new HistorySnapshot.Item(entryId, url,
                    entry.getString("originalUrl"), entry.getString("title"), icon);
            }
            historySnapshot = new HistorySnapshot(historyIndex, items);
        }
        canGoBack = historyIndex > 0;
        canGoForward = historyIndex >= 0 && historyIndex + 1 < historySize;
    };
    private final BundleEventListener historyIconListener = (event, data, callback) -> acceptHistoryIcon(data);

    private void acceptHistoryIcon(GeckoBundle data) {
        if (destroyed) return;
        String entryId = data.getString("entryId");
        String url = data.getString("url");
        String encoded = data.getString("png");
        HistorySnapshot.Item current = (HistorySnapshot.Item) historySnapshot.getCurrentItem();
        if (current == null || entryId == null || entryId.isEmpty() || url == null
                || !entryId.equals(current.entryId()) || !url.equals(current.getUrl())
                || !url.equals(currentUrl) || encoded == null || encoded.isEmpty()
                || encoded.length() > 4 * ((64 * 1024 + 2) / 3)) return;
        try {
            byte[] bytes = Base64.decode(encoded, Base64.DEFAULT);
            if (bytes.length == 0 || bytes.length > 64 * 1024) return;
            BitmapFactory.Options bounds = new BitmapFactory.Options();
            bounds.inJustDecodeBounds = true;
            BitmapFactory.decodeByteArray(bytes, 0, bytes.length, bounds);
            if (!"image/png".equals(bounds.outMimeType) || bounds.outWidth < 1 || bounds.outHeight < 1
                    || bounds.outWidth > 256 || bounds.outHeight > 256) return;
            Bitmap icon = BitmapFactory.decodeByteArray(bytes, 0, bytes.length);
            if (icon == null || icon.isMutable()) return;
            HistorySnapshot.Item[] items = new HistorySnapshot.Item[historySnapshot.getSize()];
            for (int i = 0; i < items.length; i++) items[i] = (HistorySnapshot.Item) historySnapshot.getItemAtIndex(i);
            items[historySnapshot.getCurrentIndex()] = current.withFavicon(icon);
            historySnapshot = new HistorySnapshot(historySnapshot.getCurrentIndex(), items);
            lastFavicon = icon;
            WebChromeClient chrome = webChromeClient;
            if (chrome != null) postCallback(() -> chrome.onReceivedIcon(host, icon));
        } catch (IllegalArgumentException ignored) {
            // Invalid base64 or image data is ignored.
        }
    }
    private long navigationGeneration;
    // Accessed on the WebView creator Looper. Engine requests are submitted
    // immediately; only callback delivery waits for earlier evaluations.
    private long nextEvaluationSequence;
    private long nextEvaluationCallback;
    private final TreeMap<Long, Runnable> completedEvaluations = new TreeMap<>();
    private GeckoSession.NavigationDelegate.LoadRequest lastLoadRequest;
    private HttpNavigation httpNavigation;
    private final List<HttpAuthDecision> httpAuthDecisions = new ArrayList<>();
    private Integer configuredOverScrollMode;
    private Integer configuredScrollBarStyle;
    private Integer configuredLayerType;
    private android.graphics.Paint configuredLayerPaint;
    private Integer configuredBackgroundColor;

    private static final class HttpNavigation {
        final long generation;
        final String openingUrl;
        boolean started;
        boolean settled;
        CertificateRejection certificateRejection;

        HttpNavigation(long generation, String openingUrl) {
            this.generation = generation;
            this.openingUrl = openingUrl;
        }
    }

    private static final class CertificateRejection extends SslErrorHandler {
        private final WeakReference<GeckoViewBackend> owner;
        private final HttpNavigation navigation;
        private final WeakReference<WebViewClient> client;
        private final String url;
        private final AtomicBoolean answered = new AtomicBoolean();
        // Only the WebView's creator Looper queues framework callbacks.
        private boolean finishQueued;

        CertificateRejection(GeckoViewBackend owner, HttpNavigation navigation, WebViewClient client, String url) {
            this.owner = new WeakReference<>(owner);
            this.navigation = navigation;
            this.client = new WeakReference<>(client);
            this.url = url;
        }

        void queueFinish() {
            if (finishQueued) return;
            finishQueued = true;
            GeckoViewBackend backend = owner.get();
            WebViewClient callback = client.get();
            if (backend != null && callback != null) {
                backend.postCallback(() -> callback.onPageFinished(backend.host, url));
            }
        }

        @Override public void cancel() {
            GeckoViewBackend backend = owner.get();
            if (backend != null && answered.compareAndSet(false, true)) {
                backend.postCallback(() -> {
                    if (backend.owns(navigation)) queueFinish();
                });
            }
        }

        @Override public void proceed() {
            // An app response cannot authorize retry of an unclassified policy failure.
            cancel();
        }
    }

    private static final class HttpAuthDecision extends HttpAuthHandler implements PromptInstanceDelegate {
        private final WeakReference<GeckoViewBackend> owner;
        private final boolean firstAttempt;
        private final AtomicBoolean answered = new AtomicBoolean();
        // Cleared on the creator Looper as soon as this challenge settles.
        private AuthPrompt prompt;
        private GeckoResult<PromptResponse> pending;

        HttpAuthDecision(GeckoViewBackend owner, AuthPrompt prompt, GeckoResult<PromptResponse> pending) {
            this.owner = new WeakReference<>(owner);
            this.prompt = prompt;
            this.pending = pending;
            firstAttempt = (prompt.authOptions.flags & AuthPrompt.AuthOptions.Flags.PREVIOUS_FAILED) == 0;
        }

        @Override public void proceed(String username, String password) {
            respond(username == null ? "" : username, password == null ? "" : password);
        }

        @Override public void cancel() { respond(null, null); }

        @Override public boolean useHttpAuthUsernamePassword() { return firstAttempt; }

        @Override public void onPromptDismiss(BasePrompt dismissed) {
            if (dismissed == prompt) finish(null, null);
        }

        private void respond(String username, String password) {
            GeckoViewBackend backend = owner.get();
            if (backend != null && answered.compareAndSet(false, true)) {
                backend.callbackHandler.post(() -> finish(username, password));
            }
        }

        void finish(String username, String password) {
            AuthPrompt challenge = prompt;
            if (challenge == null) return;
            GeckoResult<PromptResponse> result = pending;
            prompt = null;
            pending = null;
            answered.set(true);
            GeckoViewBackend backend = owner.get();
            if (backend != null) backend.httpAuthDecisions.remove(this);
            challenge.setDelegate(null);
            result.complete(username == null ? challenge.dismiss() : challenge.confirm(username, password));
        }
    }

    private final class PendingPopup {
        private final GeckoResult<GeckoSession> result = new GeckoResult<>();
        private final WebView.WebViewTransport transport = host.new WebViewTransport();

        Message message() {
            Handler target = new Handler(callbackHandler.getLooper(), this::receive);
            return target.obtainMessage(0, transport);
        }

        private boolean receive(Message message) {
            if (pendingPopup != this || message.obj != transport) return true;
            WebView childView = transport.getWebView();
            transport.setWebView(null);
            if (childView == null) {
                finish(null);
                return true;
            }
            GeckoViewBackend child = findBackend(childView);
            if (child == null || child == GeckoViewBackend.this || child.destroyed
                    || child.runtime != runtime || child.privateBrowsing != privateBrowsing
                    || child.session.isOpen() || child.popupOpening || child.popupChild) {
                finish(null);
                throw new IllegalArgumentException("Popup requires a fresh WebView in the same profile");
            }
            child.popupOpening = true;
            child.session.setWebViewPopupOpenGuard(() -> {
                child.popupOpening = false;
                if (destroyed || child.destroyed) return false;
                child.popupChild = true;
                child.prepareSessionOpen();
                return true;
            });
            finish(child.session);
            return true;
        }

        void finish(GeckoSession child) {
            if (pendingPopup != this) return;
            pendingPopup = null;
            result.complete(child);
        }
    }

    private GeckoViewBackend(
            WebView host, WebView.PrivateAccess privateAccess, WebViewDelegate webViewDelegate) {
        this.host = host;
        this.privateAccess = privateAccess;
        this.webViewDelegate = webViewDelegate;
        // WebView can create its provider from View's super-constructor, before
        // WebView's own creator-Looper field has been assigned.
        Looper constructorLooper = Looper.myLooper();
        this.callbackHandler = constructorLooper == null ? null : new Handler(constructorLooper);
    }

    public static WebViewProvider create(
            WebView host, WebView.PrivateAccess privateAccess, WebViewDelegate delegate) {
        GeckoViewBackend backend = new GeckoViewBackend(host, privateAccess, delegate);
        return (WebViewProvider) Proxy.newProxyInstance(
            WebViewProvider.class.getClassLoader(),
            new Class<?>[] {WebViewProvider.class},
            backend);
    }

    @Override public Object invoke(Object proxy, Method method, Object[] args) throws Throwable {
        String name = method.getName();
        if (method.getDeclaringClass() == Object.class) {
            if ("toString".equals(name)) return "GeckoViewBackend{" + host.getContext().getPackageName() + "}";
            if ("hashCode".equals(name)) return System.identityHashCode(proxy);
            if ("equals".equals(name)) return proxy == args[0];
        }
        if ("init".equals(name)) {
            initialize(args == null ? null : (Map<?, ?>) args[0], args != null && (Boolean) args[1]);
            return null;
        }
        if ("getSettings".equals(name)) return settings;
        if ("getViewDelegate".equals(name)) return createViewDelegate();
        if ("getScrollDelegate".equals(name)) return createScrollDelegate();
        if ("setWebViewClient".equals(name)) {
            webViewClient = (WebViewClient) args[0];
            enableInterceptionIfNeeded();
            return null;
        }
        if ("getWebViewClient".equals(name)) return webViewClient;
        if ("setWebChromeClient".equals(name)) { webChromeClient = (WebChromeClient) args[0]; return null; }
        if ("getWebChromeClient".equals(name)) return webChromeClient;
        if ("loadUrl".equals(name)) {
            requireSession();
            if (args.length == 2 && args[1] != null && !((Map<?, ?>) args[1]).isEmpty()) {
                String uri = (String) args[0];
                if (uri == null) throw new IllegalArgumentException("url must not be null");
                @SuppressWarnings("unchecked")
                Map<String, String> headers = new java.util.LinkedHashMap<>((Map<String, String>) args[1]);
                GeckoSession.Loader loader = new GeckoSession.Loader().uri(uri)
                    .headerFilter(GeckoSession.HEADER_FILTER_UNRESTRICTED_UNSAFE).additionalHeaders(headers);
                if (WebViewEmbeddingCapabilities.hasNativeRedirectHeaders()) {
                    loader.webViewRedirectHeaders(true);
                }
                load(uri, () -> session.load(loader));
                return null;
            }
            load((String) args[0]);
            return null;
        }
        if ("postUrl".equals(name)) {
            String uri = (String) args[0];
            byte[] body = (byte[]) args[1];
            if (uri == null || body == null) throw new IllegalArgumentException("URL and POST data are required");
            if (body.length == 0 && !WebViewEmbeddingCapabilities.hasNativeEmptyPost()) {
                throw unsupported("postUrl with an empty body");
            }
            GeckoSession.Loader loader = new GeckoSession.Loader().uri(uri).webViewPostData(body);
            load(uri, () -> session.load(loader));
            return null;
        }
        if ("canGoBack".equals(name)) return validHistoryOffset(-1);
        if ("canGoForward".equals(name)) return validHistoryOffset(1);
        if ("canGoBackOrForward".equals(name)) {
            int steps = (Integer) args[0];
            // The captured stock provider returns true for these queries even
            // with empty history. Actual navigation keeps its bounded check.
            return steps == 0 || steps == Integer.MIN_VALUE || validHistoryOffset(steps);
        }
        if ("goBack".equals(name)) { navigate(currentUrl, () -> session.goBack()); return null; }
        if ("goForward".equals(name)) { navigate(currentUrl, () -> session.goForward()); return null; }
        if ("goBackOrForward".equals(name)) {
            requireSession();
            int steps = (Integer) args[0];
            if (steps != 0 && validHistoryOffset(steps)) {
                // A one-step app traversal uses the same interaction policy as the buttons.
                if (steps == -1) navigate(currentUrl, session::goBack);
                else if (steps == 1) navigate(currentUrl, session::goForward);
                else {
                    int target = (int) ((long) historyIndex + steps);
                    navigate(currentUrl, () -> session.gotoHistoryIndex(target));
                }
            }
            return null;
        }
        if ("reload".equals(name)) { navigate(currentUrl, () -> session.reload()); return null; }
        if ("stopLoading".equals(name)) {
            requireSession(); navigationGeneration++;
            cancelPopup();
            cancelHttpAuthDecisions();
            if (resourceInterceptor != null) resourceInterceptor.cancelPending();
            if (session.isOpen() || popupOpening) session.stop();
            return null;
        }
        if ("copyBackForwardList".equals(name)) return historySnapshot.copy();
        if ("saveState".equals(name)) return saveHistory((Bundle) args[0]);
        if ("restoreState".equals(name)) return restoreHistory((Bundle) args[0]);
        if ("clearHistory".equals(name)) { clearHistory(); return null; }
        if ("getUrl".equals(name)) return currentUrl;
        if ("getOriginalUrl".equals(name)) return originalUrl;
        if ("getFavicon".equals(name)) return lastFavicon;
        if ("getTitle".equals(name)) return title;
        if ("getProgress".equals(name)) return progress;
        if ("getContentHeight".equals(name)) {
            return destroyed || firstPageStart || suppressBootstrapDocument ? 0 : Math.round((float) documentHeightCss);
        }
        if ("onPause".equals(name)) { setActive(false); return null; }
        if ("onResume".equals(name)) { setActive(true); return null; }
        if ("isPaused".equals(name)) return paused;
        if ("destroy".equals(name)) { destroy(); return null; }
        if ("evaluateJavaScript".equals(name)) {
            evaluateJavascript((String) args[0], (ValueCallback<String>) args[1]);
            return null;
        }
        if ("addJavascriptInterface".equals(name)) {
            requireSession(); javaInterfaces.add(args[0], (String) args[1]); return null;
        }
        if ("removeJavascriptInterface".equals(name)) {
            requireSession(); javaInterfaces.remove((String) args[0]); return null;
        }
        if ("loadData".equals(name)) {
            loadData((String) args[0], (String) args[1], (String) args[2], false);
            return null;
        }
        if ("loadDataWithBaseURL".equals(name)) {
            loadDataWithBaseUrl((String) args[0], (String) args[1], (String) args[2],
                (String) args[3], (String) args[4]);
            return null;
        }
        if ("getRendererPriorityWaivedWhenNotVisible".equals(name)
                || "getRendererRequestedPriority".equals(name)
                || "getWebViewRenderProcess".equals(name)
                || "getWebViewRenderProcessClient".equals(name)) {
            throw unsupported(name);
        }
        if ("setWebViewRenderProcessClient".equals(name)) throw unsupported(name);
        throw unsupported(name);
    }

    private void initialize(Map<?, ?> javaScriptInterfaces, boolean privateBrowsing) {
        if (session != null) throw new IllegalStateException("WebView backend initialized twice");
        Looper creatorLooper = host.getWebViewLooper();
        if (creatorLooper == null || creatorLooper != Looper.myLooper()
                || callbackHandler == null || callbackHandler.getLooper() != creatorLooper) {
            throw new IllegalStateException("WebView must initialize on its creator Looper");
        }
        ThreadUtils.bindUiLooper(creatorLooper);
        Context runtimeContext = GeckoRuntimeHost.getRuntimeContext(host.getContext());
        Context viewContext = GeckoRuntimeHost.getViewContext(host.getContext());
        runtime = GeckoRuntimeHost.getRuntime(host.getContext());
        this.privateBrowsing = privateBrowsing;
        settings.initializeAllowFileAccess(
            host.getContext().getApplicationInfo().targetSdkVersion < Build.VERSION_CODES.R);
        GeckoSessionSettings sessionSettings = new GeckoSessionSettings.Builder()
            .usePrivateMode(privateBrowsing)
            .allowJavascript(settings.getJavaScriptEnabled())
            .build();
        session = new GeckoSession(sessionSettings);
        settings.attachSession(session);
        geckoView = new GeckoView(viewContext);
        if (configuredOverScrollMode != null) geckoView.setOverScrollMode(configuredOverScrollMode);
        if (configuredScrollBarStyle != null) geckoView.setScrollBarStyle(configuredScrollBarStyle);
        if (configuredLayerType != null) geckoView.setLayerType(configuredLayerType, configuredLayerPaint);
        if (configuredBackgroundColor != null) geckoView.setBackgroundColor(configuredBackgroundColor);
        installDelegates();
        session.getWebViewEventDispatcher().registerUiThreadListener(
            historyStateListener, "GeckoView:WebViewHistory:State");
        session.getWebViewEventDispatcher().registerUiThreadListener(
            historyIconListener, "GeckoView:WebViewHistory:Icon");
        session.getWebViewEventDispatcher().registerUiThreadListener(scrollMetricsListener, SCROLL_METRICS_EVENT);
        session.getWebViewEventDispatcher().dispatch("GeckoView:WebViewHistory:Enable", null);
        javaInterfaces = new JavaScriptInterfaceRegistry(host.getContext(), session, callbackHandler);
        if (javaScriptInterfaces != null) {
            for (Map.Entry<?, ?> entry : javaScriptInterfaces.entrySet()) {
                javaInterfaces.add(entry.getValue(), (String) entry.getKey());
            }
        }
        resourceInterceptor = new WebResourceInterceptor(host, session, () -> webViewClient);
        enableInterceptionIfNeeded();
        geckoView.setSession(session);
        if (WebViewEmbeddingCapabilities.hasNativeThirdPartyCookiePolicy()) {
            setThirdPartyCookies(host.getContext().getApplicationInfo().targetSdkVersion
                < Build.VERSION_CODES.LOLLIPOP);
        }
        synchronized (activeViews) {
            activeViews.removeIf(reference -> reference.get() == null);
            activeViews.add(new WeakReference<>(this));
        }
        host.addView(geckoView, new AbsoluteLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT, 0, 0));
    }

    static GeckoViewBackend forCookiePolicy(WebView view) {
        Objects.requireNonNull(view);
        if (!WebViewEmbeddingCapabilities.hasNativeThirdPartyCookiePolicy()) {
            throw new UnsupportedOperationException("Gecko per-view cookie policy is unavailable");
        }
        GeckoViewBackend backend = findBackend(view);
        if (backend == null) throw new IllegalStateException("WebView has no active Gecko cookie policy");
        return backend;
    }

    private static GeckoViewBackend findBackend(WebView view) {
        synchronized (activeViews) {
            Iterator<WeakReference<GeckoViewBackend>> views = activeViews.iterator();
            while (views.hasNext()) {
                GeckoViewBackend backend = views.next().get();
                if (backend == null) views.remove();
                else if (backend.host == view) return backend;
            }
        }
        return null;
    }

    void setThirdPartyCookies(boolean accept) {
        synchronized (cookiePolicyLock) {
            requireSession();
            acceptsThirdPartyCookies = accept;
            if (!cookiePolicyInitialized) return;
            GeckoBundle data = new GeckoBundle();
            data.putBoolean("accept", accept);
            trackCookiePolicy(session.getWebViewEventDispatcher().queryVoid(
                "GeckoView:WebSettings:ThirdPartyCookies", data));
        }
    }

    // Call while holding cookiePolicyLock so a concurrent setter cannot lose its barrier.
    private void trackCookiePolicy(GeckoResult<Void> update) {
        pendingCookiePolicy = update;
        cookiePolicyFailure = null;
        update.withHandler(callbackHandler).then(value -> {
            synchronized (cookiePolicyLock) {
                if (pendingCookiePolicy == update) pendingCookiePolicy = null;
            }
            return null;
        }, error -> {
            synchronized (cookiePolicyLock) {
                if (pendingCookiePolicy == update) cookiePolicyFailure = error;
            }
            android.util.Log.w("GeckoProvider", "Per-view cookie policy update failed", error);
            return null;
        });
    }

    boolean getThirdPartyCookies() {
        synchronized (cookiePolicyLock) {
            requireSession();
            if (cookiePolicyFailure != null) {
                throw new IllegalStateException("Gecko per-view cookie policy update failed", cookiePolicyFailure);
            }
            return acceptsThirdPartyCookies;
        }
    }

    private GeckoResult<Void> pendingCookiePolicy() {
        synchronized (cookiePolicyLock) {
            return pendingCookiePolicy;
        }
    }

    private void enableInterceptionIfNeeded() {
        if (resourceInterceptor == null || interceptionEnabled || webViewClient == null) return;
        try {
            Class<?> type = webViewClient.getClass();
            boolean modern = type.getMethod("shouldInterceptRequest", WebView.class, WebResourceRequest.class)
                .getDeclaringClass() != WebViewClient.class;
            boolean legacy = type.getMethod("shouldInterceptRequest", WebView.class, String.class)
                .getDeclaringClass() != WebViewClient.class;
            if (modern || legacy) { resourceInterceptor.enable(); interceptionEnabled = true; }
        } catch (NoSuchMethodException error) {
            throw new IllegalStateException("Framework WebViewClient interception ABI mismatch", error);
        }
    }

    private boolean validHistoryOffset(int steps) {
        long target = (long) historyIndex + steps;
        return historyIndex >= 0 && historyIndex < historySize && target >= 0 && target < historySize;
    }

    private void clearHistory() {
        requireSession();
        // Framework callers can read the cleared list before Gecko delivers its snapshot.
        historySnapshot = historySnapshot.currentOnly();
        historyIndex = historySnapshot.getCurrentIndex();
        historySize = historySnapshot.getSize();
        GeckoBundle clear = new GeckoBundle();
        clear.putInt("clearGeneration", ++historyClearGeneration);
        session.getWebViewEventDispatcher().dispatch("GeckoView:WebViewHistory:Clear", clear);
    }

    private void installDelegates() {
        session.setWebViewHttpAuthPromptDelegate(new GeckoSession.PromptDelegate() {
            @Override public GeckoResult<PromptResponse> onAuthPrompt(GeckoSession ignored, AuthPrompt prompt) {
                WebViewClient client = webViewClient;
                String authHost = prompt.authOptions.webViewHttpAuthHost;
                String realm = prompt.authOptions.webViewHttpAuthRealm;
                if (destroyed || client == null || authHost == null || realm == null) {
                    return GeckoResult.fromValue(prompt.dismiss());
                }
                GeckoResult<PromptResponse> response = new GeckoResult<>();
                HttpAuthDecision decision = new HttpAuthDecision(GeckoViewBackend.this, prompt, response);
                httpAuthDecisions.add(decision);
                prompt.setDelegate(decision);
                postCallback(() -> {
                    if (!prompt.isComplete()) client.onReceivedHttpAuthRequest(host, decision, authHost, realm);
                });
                return response;
            }
        });
        session.setNavigationDelegate(new GeckoSession.NavigationDelegate() {
            @Override public GeckoResult<GeckoSession> onWebViewNewSession(
                    GeckoSession ignored, String uri, boolean hasUserGesture) {
                WebChromeClient client = webChromeClient;
                if (destroyed || client == null || pendingPopup != null || !settings.supportMultipleWindows()) {
                    return null;
                }
                PendingPopup popup = new PendingPopup();
                pendingPopup = popup;
                boolean accepted = false;
                try {
                    accepted = client.onCreateWindow(host, false, hasUserGesture, popup.message());
                    return accepted ? popup.result : null;
                } finally {
                    if (!accepted) popup.finish(null);
                }
            }

            @Override public void onWebViewLocationChange(
                    GeckoSession ignored, String uri,
                    List<GeckoSession.PermissionDelegate.ContentPermission> permissions,
                    Boolean hasUserGesture, String historyUrl) {
                if (firstPageStart || suppressBootstrapDocument) return;
                currentUrl = historyUrl == null ? uri : historyUrl;
                HttpNavigation navigation = httpNavigation;
                if (isHttpUrl(uri) && owns(navigation) && !navigation.settled) {
                    startHttpNavigation(navigation, webViewClient, uri);
                }
            }
            @Override public void onWebViewInlineFragmentFinished(GeckoSession ignored, String callbackUrl) {
                final WebViewClient client = webViewClient;
                if (client != null && !firstPageStart && !suppressBootstrapDocument) {
                    postCallback(() -> client.onPageFinished(host, callbackUrl));
                }
            }
            @Override public void onCanGoBack(GeckoSession ignored, boolean value) { canGoBack = value; }
            @Override public void onCanGoForward(GeckoSession ignored, boolean value) { canGoForward = value; }
            @Override public GeckoResult<AllowOrDeny> onLoadRequest(
                    GeckoSession ignored, GeckoSession.NavigationDelegate.LoadRequest request) {
                if (settings.supportMultipleWindows()
                        && request.target == GeckoSession.NavigationDelegate.TARGET_WINDOW_NEW) {
                    return GeckoResult.fromValue(AllowOrDeny.ALLOW);
                }
                lastLoadRequest = request;
                if (request.isDirectNavigation) return GeckoResult.fromValue(AllowOrDeny.ALLOW);
                WebViewClient client = webViewClient;
                boolean override = client != null && client.shouldOverrideUrlLoading(host, request.uri);
                return GeckoResult.fromValue(override ? AllowOrDeny.DENY : AllowOrDeny.ALLOW);
            }
            @Override public GeckoResult<String> onLoadError(
                    GeckoSession ignored, String uri, WebRequestError error) {
                return onWebViewLoadError(ignored, uri, error, new GeckoBundle());
            }
            @Override public GeckoResult<String> onWebViewLoadError(
                    GeckoSession ignored, String uri, WebRequestError error, GeckoBundle evidence) {
                boolean topLevel = evidence.getBoolean("topLevel", true);
                if (!evidence.getBoolean("currentDocument", true)) return null;
                final WebViewClient client = webViewClient;
                final HttpNavigation navigation = httpNavigation;
                final boolean requestMatches = topLevel && navigation != null && uri != null
                    && (uri.equals(navigation.openingUrl) || navigation.openingUrl.equals(evidence.getString("failedOriginalUrl")));
                if (requestMatches && (!owns(navigation) || navigation.settled)) return null;
                if (requestMatches) {
                    navigation.settled = true;
                    currentUrl = uri;
                    int certificateError = sslErrorCode(evidence.getInt("failedSecurityError"));
                    if (client != null && certificateError != -1 && error.certificate != null
                            && uri.equals(evidence.getString("failedRequestUrl"))) {
                        reportCertificateRejection(navigation, client,
                            new SslError(certificateError, error.certificate, uri));
                        return null;
                    }
                    startHttpNavigation(navigation, client, uri);
                }
                final boolean fileAccessDenied = topLevel && isOrdinaryFileUrl(uri)
                    && error.code == WebRequestError.ERROR_FILE_ACCESS_DENIED
                    && WebViewEmbeddingCapabilities.hasNativeFileAccessPolicy();
                if (fileAccessDenied) {
                    currentUrl = uri;
                    originalUrl = null;
                }
                if (client != null) {
                    final boolean contentAccessDenied = topLevel && uri != null && uri.startsWith("content:")
                        && error.code == WebRequestError.ERROR_FILE_ACCESS_DENIED
                        && WebViewEmbeddingCapabilities.hasNativeContentAccessPolicy();
                    final long failedGeneration = navigationGeneration;
                    final int code = contentAccessDenied || fileAccessDenied
                        ? WebViewClient.ERROR_UNKNOWN : webViewErrorCode(error.code);
                    final String description = error.getMessage();
                    final GeckoSession.NavigationDelegate.LoadRequest loadRequest = lastLoadRequest;
                    if (uri == null) {
                        postCallback(() -> client.onReceivedError(host, code, description, null));
                    } else {
                        final boolean matches = loadRequest != null && uri.equals(loadRequest.uri);
                        final boolean redirect = evidence.getBoolean("failedRedirect", matches && loadRequest.isRedirect);
                        final boolean gesture = evidence.getBoolean("failedGesture", matches && loadRequest.hasUserGesture);
                        final String method = evidence.getString("failedMethod", "GET");
                        WebResourceRequest request = new WebResourceRequest() {
                            @Override public Uri getUrl() { return Uri.parse(uri); }
                            @Override public boolean isForMainFrame() { return topLevel; }
                            @Override public boolean isRedirect() { return redirect; }
                            @Override public boolean hasGesture() { return gesture; }
                            @Override public String getMethod() { return method; }
                            @Override public Map<String, String> getRequestHeaders() { return Collections.emptyMap(); }
                        };
                        WebResourceError resourceError = new WebResourceError() {
                            @Override public int getErrorCode() { return code; }
                            @Override public CharSequence getDescription() { return description; }
                        };
                        postCallback(() -> {
                            if (requestMatches && !owns(navigation)) return;
                            if ((contentAccessDenied || fileAccessDenied)
                                    && failedGeneration != navigationGeneration) return;
                            client.onReceivedError(host, request, resourceError);
                            if ((requestMatches && owns(navigation))
                                    || ((contentAccessDenied || fileAccessDenied)
                                        && failedGeneration == navigationGeneration)) {
                                client.onPageFinished(host, uri);
                            }
                        });
                    }
                }
                return null;
            }
        });
        session.setProgressDelegate(new GeckoSession.ProgressDelegate() {
            @Override public void onWebViewPageStart(GeckoSession ignored, String uri, String channelOriginalUrl) {
                cancelPopup();
                boolean inline = channelOriginalUrl != null && channelOriginalUrl.startsWith("data:")
                    && ("about:blank".equals(uri) || isHttpUrl(uri));
                inlineDocumentUrl = inline ? uri : null;
                suppressBootstrapDocument = firstPageStart && "about:blank".equals(uri) && !inline;
                firstPageStart = false;
                javascriptDocumentReplacement = isJavascriptUrl(uri);
                httpNavigation = null;
                if (suppressBootstrapDocument) return;
                documentWidthCss = documentHeightCss = 0;
                documentScale = 1;
                compositorScale = 0;
                progress = 0;
                // A JavaScript string result replaces the document without a WebView navigation.
                if (javascriptDocumentReplacement) return;
                currentUrl = uri;
                originalUrl = inline ? channelOriginalUrl : uri;
                final WebViewClient client = webViewClient;
                if (isHttpUrl(uri) && !inline) {
                    httpNavigation = new HttpNavigation(navigationGeneration, uri);
                } else if (client != null) {
                    postCallback(() -> client.onPageStarted(host, uri, null));
                }
            }
            @Override public void onPageStop(GeckoSession ignored, boolean success) {
                if (firstPageStart || suppressBootstrapDocument) return;
                boolean reportCompleteProgress = success && progress < 100;
                progress = success ? 100 : progress;
                final WebViewClient client = webViewClient;
                final WebChromeClient chrome = webChromeClient;
                final String finishedUrl = inlineDocumentUrl == null ? currentUrl : inlineDocumentUrl;
                if (success && client != null && !javascriptDocumentReplacement) {
                    HttpNavigation navigation = httpNavigation;
                    if (navigation == null) {
                        postCallback(() -> client.onPageFinished(host, finishedUrl));
                    } else if (owns(navigation) && !navigation.settled) {
                        navigation.settled = true;
                        startHttpNavigation(navigation, client, finishedUrl);
                        postCallback(() -> {
                            if (owns(navigation)) client.onPageFinished(host, finishedUrl);
                        });
                    }
                }
                if (reportCompleteProgress && chrome != null) {
                    postCallback(() -> chrome.onProgressChanged(host, 100));
                }
            }
            @Override public void onProgressChange(GeckoSession ignored, int value) {
                if (firstPageStart || suppressBootstrapDocument) return;
                progress = value;
                final WebChromeClient client = webChromeClient;
                if (client != null) postCallback(() -> client.onProgressChanged(host, value));
            }
        });
        session.setContentDelegate(new GeckoSession.ContentDelegate() {
            @Override public void onCloseRequest(GeckoSession ignored) {
                WebChromeClient client = webChromeClient;
                if (popupChild && client != null) postCallback(() -> client.onCloseWindow(host));
            }
            @Override public void onFirstContentfulPaint(GeckoSession ignored) {
                android.util.Log.i("GeckoProvider", "First contentful paint; host=" + host.getWidth() + "x" + host.getHeight()
                    + "; child=" + geckoView.getWidth() + "x" + geckoView.getHeight());
            }
            @Override public void onFirstComposite(GeckoSession ignored) {
                android.util.Log.i("GeckoProvider", "First composite");
            }
            @Override public void onTitleChange(GeckoSession ignored, String value) {
                if (firstPageStart || suppressBootstrapDocument) return;
                title = value;
                final WebChromeClient client = webChromeClient;
                if (client != null) postCallback(() -> client.onReceivedTitle(host, value));
            }
        });
        session.setScrollDelegate(new GeckoSession.ScrollDelegate() {
            @Override public void onScrollChanged(GeckoSession ignored, int x, int y) {
                if (compositorScale == 0) setEngineScrollOffset(x, y, documentScale);
            }
        });
        session.setCompositorScrollDelegate(new GeckoSession.CompositorScrollDelegate() {
            @Override public void onScrollChanged(GeckoSession ignored, GeckoSession.ScrollPositionUpdate update) {
                if (destroyed || !Float.isFinite(update.zoom) || update.zoom <= 0) return;
                compositorScale = update.zoom;
                setEngineScrollOffset(update.scrollX, update.scrollY, compositorScale);
            }
        });
    }

    private void setEngineScrollOffset(double x, double y, double scale) {
        scrollX = Math.round((float) (x * scale));
        scrollY = Math.round((float) (y * scale));
        privateAccess.setScrollXRaw(scrollX);
        privateAccess.setScrollYRaw(scrollY);
        host.invalidate();
    }

    private void updateScrollMetrics(GeckoBundle data) {
        if (destroyed) return;
        double width = data.getDouble("width");
        double height = data.getDouble("height");
        double scale = data.getDouble("scale");
        if (Double.isFinite(width) && width > 0 && Double.isFinite(height) && height > 0
                && Double.isFinite(scale) && scale > 0) {
            documentWidthCss = width;
            documentHeightCss = height;
            documentScale = scale;
            host.invalidate();
        }
    }

    private static int webViewErrorCode(int code) {
        switch (code) {
            case WebRequestError.ERROR_UNKNOWN_HOST: return WebViewClient.ERROR_HOST_LOOKUP;
            case WebRequestError.ERROR_NET_TIMEOUT: return WebViewClient.ERROR_TIMEOUT;
            case WebRequestError.ERROR_CONNECTION_REFUSED: return WebViewClient.ERROR_CONNECT;
            case WebRequestError.ERROR_MALFORMED_URI: return WebViewClient.ERROR_BAD_URL;
            case WebRequestError.ERROR_UNKNOWN_PROTOCOL: return WebViewClient.ERROR_UNSUPPORTED_SCHEME;
            case WebRequestError.ERROR_REDIRECT_LOOP: return WebViewClient.ERROR_REDIRECT_LOOP;
            case WebRequestError.ERROR_FILE_NOT_FOUND: return WebViewClient.ERROR_FILE_NOT_FOUND;
            case WebRequestError.ERROR_FILE_ACCESS_DENIED: return WebViewClient.ERROR_FILE;
            case WebRequestError.ERROR_SECURITY_SSL: return WebViewClient.ERROR_FAILED_SSL_HANDSHAKE;
            default: return WebViewClient.ERROR_UNKNOWN;
        }
    }

    private void loadDataWithBaseUrl(String baseUrl, String data, String mime,
            String encoding, String historyUrl) {
        if (baseUrl != null && baseUrl.startsWith("data:")) {
            loadData(data, mime, encoding, true);
            return;
        }
        if (!WebViewEmbeddingCapabilities.hasNativeInlineDocuments()) throw unsupported("loadDataWithBaseURL");
        String uri = baseUrl == null || baseUrl.isEmpty() ? "about:blank" : baseUrl;
        if (!"about:blank".equals(uri) && (!isHttpUrl(uri) || Uri.parse(uri).getHost() == null)) {
            throw unsupported("loadDataWithBaseURL scheme");
        }
        GeckoBundle page = new GeckoBundle();
        page.putString("uri", uri);
        page.putString("html", data == null ? "" : data);
        page.putString("mime", mime == null || mime.isEmpty() ? "text/html" : mime);
        page.putString("historyUrl", historyUrl == null || historyUrl.isEmpty() ? "about:blank" : historyUrl);
        load(uri, () -> {
            long generation = navigationGeneration;
            session.getWebViewEventDispatcher().queryVoid("GeckoView:WebViewLoadInline", page)
                .withHandler(callbackHandler).then(value -> null, error -> {
                    if (!destroyed && generation == navigationGeneration) {
                        android.util.Log.w("GeckoProvider", "Inline WebView load failed", error);
                        reportPreparationFailure(uri, generation, "Inline WebView load failed");
                    }
                    return null;
                });
        });
    }

    private void loadData(String data, String mime, String encoding, boolean dataBase) {
        String mediaType = mime == null || mime.isEmpty() ? "text/html" : mime;
        String payload = data == null ? "" : data;
        if ("base64".equals(encoding)) {
            mediaType += ";base64";
        } else if (dataBase) {
            // WebView's data-base overload also accepts a charset in this argument.
            if (encoding != null && !encoding.isEmpty()) mediaType += ";charset=" + encoding;
        } else if (host.getContext().getApplicationInfo().targetSdkVersion < android.os.Build.VERSION_CODES.Q) {
            int hash = payload.indexOf('#');
            if (hash >= 0) {
                // Preserve the legacy visible hash and a single valid anchor selector.
                String anchor = payload.substring(hash + 1);
                payload = payload.replace("#", "%23");
                if (anchor.matches("[A-Za-z][A-Za-z0-9_.:-]*")) payload += "#" + anchor;
            }
        }
        load("data:" + mediaType + "," + payload);
    }

    private void load(String uri) {
        load(uri, () -> session.loadUri(uri));
    }

    private static boolean isJavascriptUrl(String uri) {
        return uri != null && uri.regionMatches(true, 0, JAVASCRIPT_URL_PREFIX, 0, JAVASCRIPT_URL_PREFIX.length());
    }

    private static boolean isHttpUrl(String uri) {
        return uri != null && (uri.regionMatches(true, 0, "http:", 0, 5)
            || uri.regionMatches(true, 0, "https:", 0, 6));
    }

    private static boolean isOrdinaryFileUrl(String uri) {
        if (uri == null || !uri.regionMatches(true, 0, "file:", 0, 5)) return false;
        String path = Uri.parse(uri).getPath();
        return path == null || (!path.startsWith("/android_asset/")
            && !path.startsWith("/android_res/"));
    }

    private static int sslErrorCode(int securityError) {
        switch (securityError) {
            case CERTIFICATE_POLICY_REJECTED: return SslError.SSL_UNTRUSTED;
            case VERIFIED_HOSTNAME_MISMATCH: return SslError.SSL_IDMISMATCH;
            default: return -1;
        }
    }

    private void cancelHttpAuthDecisions() {
        for (HttpAuthDecision decision : new ArrayList<>(httpAuthDecisions)) decision.finish(null, null);
    }

    private boolean owns(HttpNavigation navigation) {
        return navigation != null && navigation == httpNavigation && navigation.generation == navigationGeneration;
    }

    private void startHttpNavigation(HttpNavigation navigation, WebViewClient client, String uri) {
        if (navigation.started) return;
        navigation.started = true;
        if (client != null) postCallback(() -> {
            if (owns(navigation)) client.onPageStarted(host, uri, null);
        });
    }

    private void reportCertificateRejection(HttpNavigation navigation, WebViewClient client, SslError error) {
        postCallback(() -> {
            if (!owns(navigation)) return;
            CertificateRejection decision = new CertificateRejection(this, navigation, client, error.getUrl());
            navigation.certificateRejection = decision;
            client.onReceivedSslError(host, decision, error);
        });
    }

    private void load(String uri, Runnable operation) {
        requireSession();
        if (uri == null) throw new IllegalArgumentException("url must not be null");
        if (isJavascriptUrl(uri)) {
            // The script runs in the committed document and can replace its contents.
            if (settings.getJavaScriptEnabled()) navigate(uri, operation);
            return;
        }
        originalUrl = uri;
        currentUrl = uri;
        title = null;
        progress = 0;
        navigate(uri, operation);
    }

    private void navigate(String uri, Runnable operation) {
        requireSession();
        cancelPopup();
        ensureSessionOpen();
        cancelHttpAuthDecisions();
        HttpNavigation navigation = httpNavigation;
        if (owns(navigation) && navigation.certificateRejection != null) {
            // Replacing a rejected navigation settles its finish before the new load.
            navigation.certificateRejection.queueFinish();
        }
        final long generation = ++navigationGeneration;
        final GeckoResult<Void> storageBarrier = GeckoWebStorage.pendingClear();
        final GeckoResult<Void> cookieBarrier = pendingCookiePolicy();
        final GeckoResult<Void> restoreBarrier = historyRestore;
        awaitNavigationBarrier(settings.pendingApply(), uri, generation, "Settings update failed", () ->
            awaitNavigationBarrier(cookieBarrier, uri, generation, "Cookie policy update failed", () ->
                awaitNavigationBarrier(storageBarrier, uri, generation, "Storage deletion failed", () ->
                    awaitNavigationBarrier(restoreBarrier, uri, generation, "History restore failed", operation))));
    }

    private HistorySnapshot saveHistory(Bundle output) {
        requireSession();
        if (output == null || historySnapshot.getCurrentIndex() < 0) return null;
        try {
            output.putByteArray(SAVED_HISTORY, WebViewSavedHistory.encode(historySnapshot));
            return historySnapshot.copy();
        } catch (IllegalArgumentException error) {
            return null;
        }
    }

    private HistorySnapshot restoreHistory(Bundle input) {
        requireSession();
        if (input == null || historyRestore != null || historySnapshot.getSize() != 0) return null;
        final HistorySnapshot restored;
        try {
            restored = WebViewSavedHistory.decode(input.getByteArray(SAVED_HISTORY));
        } catch (RuntimeException invalidState) {
            return null;
        }
        if (restored == null || restored.getCurrentIndex() < 0) return null;

        ensureSessionOpen();
        final long generation = ++navigationGeneration;
        final android.webkit.WebHistoryItem current = restored.getCurrentItem();
        historySnapshot = restored;
        historyIndex = restored.getCurrentIndex();
        historySize = restored.getSize();
        canGoBack = historyIndex > 0;
        canGoForward = historyIndex + 1 < historySize;
        currentUrl = current.getUrl();
        originalUrl = current.getOriginalUrl();
        title = current.getTitle();

        final GeckoResult<Void> complete = new GeckoResult<>();
        historyRestore = complete;
        session.getWebViewEventDispatcher().queryVoid("GeckoView:RestoreWebViewHistory",
                WebViewSavedHistory.engineHistory(restored))
            .withHandler(callbackHandler).then(value -> {
                historyRestore = null;
                complete.complete(null);
                return null;
            }, error -> {
                historyRestore = null;
                if (!destroyed) {
                    historySnapshot = HistorySnapshot.empty();
                    historyIndex = -1;
                    historySize = 0;
                    canGoBack = canGoForward = false;
                    currentUrl = originalUrl = title = null;
                    if (generation == navigationGeneration) {
                        reportPreparationFailure(current.getUrl(), generation, "History restore failed");
                    }
                }
                complete.complete(null);
                return null;
            });
        return restored.copy();
    }

    private void awaitNavigationBarrier(GeckoResult<Void> barrier, String uri,
            long generation, String failure, Runnable operation) {
        if (destroyed || generation != navigationGeneration) return;
        if (barrier == null) {
            operation.run();
            return;
        }
        barrier.withHandler(callbackHandler).then(value -> {
            if (!destroyed && generation == navigationGeneration) operation.run();
            return null;
        }, error -> {
            if (!destroyed && generation == navigationGeneration) {
                android.util.Log.w("GeckoProvider", failure, error);
                reportPreparationFailure(uri, generation, failure);
            }
            return null;
        });
    }

    private void reportPreparationFailure(String uri, long generation, String failure) {
        final WebViewClient client = webViewClient;
        if (client == null) return;
        postCallback(() -> {
            if (generation != navigationGeneration) return;
            if (uri == null) {
                client.onReceivedError(host, WebViewClient.ERROR_UNKNOWN, failure, null);
                return;
            }
            client.onReceivedError(host, new WebResourceRequest() {
                @Override public Uri getUrl() { return Uri.parse(uri); }
                @Override public boolean isForMainFrame() { return true; }
                @Override public boolean isRedirect() { return false; }
                @Override public boolean hasGesture() { return false; }
                @Override public String getMethod() { return "GET"; }
                @Override public Map<String, String> getRequestHeaders() { return Collections.emptyMap(); }
            }, new WebResourceError() {
                @Override public int getErrorCode() { return WebViewClient.ERROR_UNKNOWN; }
                @Override public CharSequence getDescription() { return failure; }
            });
        });
    }

    private void postCallback(Runnable callback) {
        callbackHandler.post(() -> {
            if (!destroyed) callback.run();
        });
    }

    private void completeEvaluation(long sequence, ValueCallback<String> callback, String value) {
        completedEvaluations.put(sequence, () -> {
            if (callback != null) callback.onReceiveValue(value);
        });
        while (completedEvaluations.containsKey(nextEvaluationCallback)) {
            Runnable completed = completedEvaluations.remove(nextEvaluationCallback++);
            // Stock delivers results already requested before destroy(). These
            // callbacks carry only their captured value and do not access the view.
            callbackHandler.post(completed);
        }
    }

    private void evaluateJavascript(String script, ValueCallback<String> callback) {
        requireSession();
        // Stock WebView ignores a null source and does not invoke its callback.
        if (script == null) return;
        final long sequence = nextEvaluationSequence++;
        if (!settings.getJavaScriptEnabled()) {
            completeEvaluation(sequence, callback, "null");
            return;
        }
        ensureSessionOpen();
        session.evaluateWebViewJavascript(script).withHandler(callbackHandler).then(value -> {
            completeEvaluation(sequence, callback, value);
            return null;
        }, error -> {
            android.util.Log.w("GeckoProvider", "JavaScript evaluation target unavailable", error);
            completeEvaluation(sequence, callback, "null");
            return null;
        });
    }

    private void requireSession() {
        if (destroyed) throw new IllegalStateException("WebView has been destroyed");
        if (session == null) throw new IllegalStateException("WebView backend is not initialized");
    }

    private void cancelPopup() {
        if (pendingPopup != null) pendingPopup.finish(null);
    }

    private void prepareSessionOpen() {
        session.setWebViewInitialSettings(() -> {
            GeckoBundle data = settings.contentSettings();
            if (WebViewEmbeddingCapabilities.hasNativeThirdPartyCookiePolicy()) {
                synchronized (cookiePolicyLock) {
                    data.putBoolean("acceptThirdPartyCookies", acceptsThirdPartyCookies);
                    cookiePolicyInitialized = true;
                    // The session dispatcher sends this after the opening window registers its listeners.
                    trackCookiePolicy(session.getWebViewEventDispatcher().queryVoid(
                        "GeckoView:WebSettings:AwaitThirdPartyCookies"));
                }
            }
            return data;
        });
    }

    private void ensureSessionOpen() {
        if (!session.isOpen() && !popupOpening) {
            prepareSessionOpen();
            session.open(runtime);
        }
    }

    private void setActive(boolean active) {
        if (session == null || destroyed) return;
        paused = !active;
        session.setActive(active);
    }

    private void destroy() {
        if (destroyed) return;
        historyIndex = -1;
        historySize = 0;
        historySnapshot = HistorySnapshot.empty();
        lastFavicon = null;
        synchronized (cookiePolicyLock) {
            destroyed = true;
        }
        synchronized (activeViews) {
            activeViews.removeIf(reference -> {
                GeckoViewBackend backend = reference.get();
                return backend == null || backend == this;
            });
        }
        navigationGeneration++;
        cancelPopup();
        cancelHttpAuthDecisions();
        if (resourceInterceptor != null) resourceInterceptor.close();
        if (javaInterfaces != null) javaInterfaces.close();
        // Release the view's display and ownership while the session is still open.
        if (geckoView != null) geckoView.releaseSession();
        if (session != null) {
            session.getWebViewEventDispatcher().unregisterUiThreadListener(
                historyStateListener, "GeckoView:WebViewHistory:State");
            session.getWebViewEventDispatcher().unregisterUiThreadListener(
                historyIconListener, "GeckoView:WebViewHistory:Icon");
            session.getWebViewEventDispatcher().unregisterUiThreadListener(scrollMetricsListener, SCROLL_METRICS_EVENT);
            session.setCompositorScrollDelegate(null);
            if (session.isOpen()) session.close();
        }
        if (geckoView != null && geckoView.getParent() == host) host.removeView(geckoView);
    }

    private Object createViewDelegate() {
        return Proxy.newProxyInstance(
            WebViewProvider.ViewDelegate.class.getClassLoader(),
            new Class<?>[] {WebViewProvider.ViewDelegate.class},
            (proxy, method, args) -> invokeViewDelegate(proxy, method, args));
    }

    private Object invokeViewDelegate(Object proxy, Method method, Object[] args) throws Throwable {
        String name = method.getName();
        if (method.getDeclaringClass() == Object.class) return objectMethod(proxy, method, args);
        if ("onMeasure".equals(name)) {
            if (geckoView == null) return null;
            geckoView.measure((Integer) args[0], (Integer) args[1]);
            privateAccess.setMeasuredDimension(geckoView.getMeasuredWidth(), geckoView.getMeasuredHeight());
            return null;
        }
        if ("setFrame".equals(name)) {
            boolean changed = privateAccess.super_setFrame(
                (Integer) args[0], (Integer) args[1], (Integer) args[2], (Integer) args[3]);
            layoutChild();
            return changed;
        }
        if ("onSizeChanged".equals(name)) { layoutChild(); return null; }
        if ("setLayoutParams".equals(name)) {
            privateAccess.super_setLayoutParams((ViewGroup.LayoutParams) args[0]);
            layoutChild();
            return null;
        }
        if ("onTouchEvent".equals(name)) return geckoView != null && geckoView.dispatchTouchEvent((MotionEvent) args[0]);
        if ("onGenericMotionEvent".equals(name)) return geckoView != null && geckoView.dispatchGenericMotionEvent((MotionEvent) args[0]);
        if ("onHoverEvent".equals(name)) return geckoView != null && geckoView.onGenericMotionEvent((MotionEvent) args[0]);
        if ("dispatchKeyEvent".equals(name)) {
            return (geckoView != null && geckoView.dispatchKeyEvent((KeyEvent) args[0]))
                || privateAccess.super_dispatchKeyEvent((KeyEvent) args[0]);
        }
        if ("onKeyDown".equals(name)) return geckoView != null && geckoView.dispatchKeyEvent((KeyEvent) args[1]);
        if ("onKeyUp".equals(name)) return geckoView != null && geckoView.dispatchKeyEvent((KeyEvent) args[1]);
        if ("onKeyMultiple".equals(name)) return geckoView != null && geckoView.dispatchKeyEvent((KeyEvent) args[2]);
        if ("onApplyWindowInsets".equals(name)) return args[0];
        if ("onFocusChanged".equals(name)) {
            if (geckoView != null && (Boolean) args[0]) {
                geckoView.requestFocus((Integer) args[1], (Rect) args[2]);
            }
            return null;
        }
        if ("onScrollChanged".equals(name)) {
            scrollX = (Integer) args[0];
            scrollY = (Integer) args[1];
            privateAccess.setScrollXRaw(scrollX);
            privateAccess.setScrollYRaw(scrollY);
            host.invalidate();
            return null;
        }
        if ("onOverScrolled".equals(name)) {
            scrollX = (Integer) args[0];
            scrollY = (Integer) args[1];
            privateAccess.setScrollXRaw(scrollX);
            privateAccess.setScrollYRaw(scrollY);
            host.invalidate();
            return null;
        }
        if ("computeScroll".equals(name)) {
            if (geckoView != null) geckoView.computeScroll();
            privateAccess.super_computeScroll();
            return null;
        }
        if ("onDrawVerticalScrollBar".equals(name)) {
            privateAccess.super_onDrawVerticalScrollBar(
                (Canvas) args[0], (Drawable) args[1], (Integer) args[2], (Integer) args[3],
                (Integer) args[4], (Integer) args[5]);
            return null;
        }
        if ("getHandler".equals(name)) {
            if (geckoView == null) return args[0];
            Handler childHandler = geckoView.getHandler();
            return childHandler == null ? args[0] : childHandler;
        }
        if ("findFocus".equals(name)) return geckoView == null ? args[0] : geckoView.findFocus();
        if ("getAccessibilityNodeProvider".equals(name)) return geckoView == null ? null : geckoView.getAccessibilityNodeProvider();
        if ("onInitializeAccessibilityEvent".equals(name)) { if (geckoView != null) geckoView.onInitializeAccessibilityEvent((AccessibilityEvent) args[0]); return null; }
        if ("onInitializeAccessibilityNodeInfo".equals(name)) { if (geckoView != null) geckoView.onInitializeAccessibilityNodeInfo((AccessibilityNodeInfo) args[0]); return null; }
        if ("performAccessibilityAction".equals(name)) return geckoView != null && geckoView.performAccessibilityAction((Integer) args[0], (android.os.Bundle) args[1]);
        if ("onCreateInputConnection".equals(name)) return geckoView == null ? null : geckoView.onCreateInputConnection((EditorInfo) args[0]);
        if ("onCheckIsTextEditor".equals(name)) {
            return geckoView != null && geckoView.hasFocus()
                && geckoView.onCreateInputConnection(new EditorInfo()) != null;
        }
        if ("onProvideVirtualStructure".equals(name)) { if (geckoView != null) geckoView.onProvideVirtualStructure((android.view.ViewStructure) args[0]); return null; }
        if ("onProvideAutofillVirtualStructure".equals(name)) {
            if (geckoView != null) geckoView.onProvideAutofillVirtualStructure((android.view.ViewStructure) args[0], (Integer) args[1]);
            return null;
        }
        if ("onProvideContentCaptureStructure".equals(name)) {
            if (geckoView != null) geckoView.onProvideContentCaptureStructure((android.view.ViewStructure) args[0], (Integer) args[1]);
            return null;
        }
        if ("autofill".equals(name)) {
            if (geckoView != null) geckoView.autofill((android.util.SparseArray) args[0]);
            return null;
        }
        if ("isVisibleToUserForAutofill".equals(name)) {
            return geckoView != null && geckoView.isVisibleToUserForAutofill((Integer) args[0]);
        }
        if ("requestFocus".equals(name)) {
            boolean hostFocused = privateAccess.super_requestFocus((Integer) args[0], (Rect) args[1]);
            return (geckoView != null && geckoView.requestFocus((Integer) args[0], (Rect) args[1])) || hostFocused;
        }
        if ("performLongClick".equals(name)) return geckoView != null && geckoView.performLongClick();
        if ("shouldDelayChildPressedState".equals(name)) return geckoView != null && geckoView.shouldDelayChildPressedState();
        if ("requestChildRectangleOnScreen".equals(name)) {
            return geckoView != null && geckoView.requestRectangleOnScreen((Rect) args[1], (Boolean) args[2]);
        }
        if ("setBackgroundColor".equals(name)) {
            configuredBackgroundColor = (Integer) args[0];
            if (geckoView != null) geckoView.setBackgroundColor(configuredBackgroundColor);
            return null;
        }
        if ("setLayerType".equals(name)) {
            configuredLayerType = (Integer) args[0];
            configuredLayerPaint = (android.graphics.Paint) args[1];
            if (geckoView != null) geckoView.setLayerType(configuredLayerType, configuredLayerPaint);
            return null;
        }
        if ("setOverScrollMode".equals(name)) {
            configuredOverScrollMode = (Integer) args[0];
            if (geckoView != null) geckoView.setOverScrollMode(configuredOverScrollMode);
            return null;
        }
        if ("setScrollBarStyle".equals(name)) {
            configuredScrollBarStyle = (Integer) args[0];
            if (geckoView != null) geckoView.setScrollBarStyle(configuredScrollBarStyle);
            return null;
        }
        if ("onDragEvent".equals(name)) return geckoView != null && geckoView.dispatchDragEvent((DragEvent) args[0]);
        // The child is in the host's real ViewGroup tree. Android dispatches drawing,
        // attach/detach, configuration and temporary-detach lifecycle to it directly.
        if ("onDraw".equals(name) || "preDispatchDraw".equals(name)
                || "onAttachedToWindow".equals(name) || "onDetachedFromWindow".equals(name)
                || "onWindowFocusChanged".equals(name) || "onWindowVisibilityChanged".equals(name)
                || "onVisibilityChanged".equals(name) || "onConfigurationChanged".equals(name)
                || "onMovedToDisplay".equals(name) || "onStartTemporaryDetach".equals(name)
                || "onFinishTemporaryDetach".equals(name)) return null;
        throw unsupported("ViewDelegate." + name);
    }

    private Object createScrollDelegate() {
        return Proxy.newProxyInstance(
            WebViewProvider.ScrollDelegate.class.getClassLoader(),
            new Class<?>[] {WebViewProvider.ScrollDelegate.class},
            (proxy, method, args) -> {
                if (method.getDeclaringClass() == Object.class) return objectMethod(proxy, method, args);
                String name = method.getName();
                if ("computeHorizontalScrollOffset".equals(name)) return scrollX;
                if ("computeVerticalScrollOffset".equals(name)) return scrollY;
                if ("computeHorizontalScrollExtent".equals(name)) return viewportWidth();
                if ("computeVerticalScrollExtent".equals(name)) return viewportHeight();
                double scale = compositorScale > 0 ? compositorScale : documentScale;
                if ("computeHorizontalScrollRange".equals(name)) return Math.max(viewportWidth(), Math.round((float) (documentWidthCss * scale)));
                if ("computeVerticalScrollRange".equals(name)) return Math.max(viewportHeight(), Math.round((float) (documentHeightCss * scale)));
                if ("computeScroll".equals(name)) { if (geckoView != null) geckoView.computeScroll(); return null; }
                throw unsupported("ScrollDelegate." + name);
            });
    }

    private void layoutChild() {
        if (geckoView == null) return;
        int width = Math.max(0, host.getWidth() - host.getPaddingLeft() - host.getPaddingRight());
        int height = Math.max(0, host.getHeight() - host.getPaddingTop() - host.getPaddingBottom());
        geckoView.layout(host.getPaddingLeft(), host.getPaddingTop(),
            host.getPaddingLeft() + width, host.getPaddingTop() + height);
    }

    private int viewportWidth() {
        return geckoView == null ? Math.max(0, host.getWidth()) : Math.max(0, geckoView.getWidth());
    }

    private int viewportHeight() {
        return geckoView == null ? Math.max(0, host.getHeight()) : Math.max(0, geckoView.getHeight());
    }

    private Object objectMethod(Object proxy, Method method, Object[] args) {
        if ("toString".equals(method.getName())) return "GeckoViewBackendDelegate{" + host + "}";
        if ("hashCode".equals(method.getName())) return System.identityHashCode(proxy);
        if ("equals".equals(method.getName())) return proxy == args[0];
        throw unsupported(method.getName());
    }

    private UnsupportedOperationException unsupported(String operation) {
        return new UnsupportedOperationException("Gecko WebView operation is not implemented: " + operation);
    }
}
