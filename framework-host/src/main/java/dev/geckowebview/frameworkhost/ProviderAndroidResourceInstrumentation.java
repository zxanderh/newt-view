package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.WebBackForwardList;
import android.webkit.WebHistoryItem;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;
import java.util.UUID;

/** Stock-first observations for app-owned android_asset and android_res file URLs. */
public final class ProviderAndroidResourceInstrumentation extends Instrumentation {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONArray callbacks = new JSONArray();
    private final JSONArray requests = new JSONArray();
    private volatile String phase = "startup";
    private volatile Throwable callbackFailure;
    private HostActivity activity;
    private WebView view;
    private String expectedProvider;
    private String baseUrl;
    private boolean packagedActiveResources;
    private boolean packagedResourceFrames;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        expectedProvider = args == null ? null : args.getString("expectedProvider");
        baseUrl = args == null ? null : args.getString("baseUrl");
        packagedActiveResources = args != null
            && Boolean.parseBoolean(args.getString("packagedActiveResources"));
        packagedResourceFrames = args != null
            && Boolean.parseBoolean(args.getString("packagedResourceFrames"));
        start();
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<Throwable> error = new AtomicReference<>();
        main.post(() -> {
            try { action.run(); } catch (Throwable failure) { error.set(failure); }
            finally { done.countDown(); }
        });
        require(done.await(8, TimeUnit.SECONDS), "UI timeout: " + phase);
        if (error.get() != null) throw new RuntimeException(error.get());
        if (callbackFailure != null) throw new RuntimeException(callbackFailure);
    }

    private void recordCallback(String kind, WebView actual, String url) {
        try {
            synchronized (callbacks) {
                callbacks.put(new JSONObject().put("phase", phase).put("kind", kind)
                    .put("url", url == null ? JSONObject.NULL : url)
                    .put("owner", actual == view)
                    .put("onUi", Looper.myLooper() == Looper.getMainLooper()));
            }
        } catch (Throwable failure) { callbackFailure = failure; }
    }

    private void recordRequest(WebView actual, WebResourceRequest request) {
        try {
            synchronized (requests) {
                requests.put(new JSONObject().put("phase", phase)
                    .put("url", request.getUrl().toString())
                    .put("mainFrame", request.isForMainFrame()).put("owner", actual == view));
            }
        } catch (Throwable failure) { callbackFailure = failure; }
    }

    private JSONObject runCase(String name, String url, Boolean allowFileAccess) throws Exception {
        return runCase(name, url, allowFileAccess, false);
    }

    private JSONObject runActiveCase(String name, String url) throws Exception {
        return runCase(name, url, null, true);
    }

    private JSONObject runCase(String name, String url, Boolean allowFileAccess, boolean activeResources)
            throws Exception {
        phase = name;
        CountDownLatch terminal = new CountDownLatch(1);
        AtomicReference<String> terminalKind = new AtomicReference<>();
        AtomicReference<Boolean> reportedAllowFileAccess = new AtomicReference<>();
        AtomicReference<String> setterError = new AtomicReference<>();
        AtomicReference<String> getterError = new AtomicReference<>();
        activeTerminal = terminal;
        activeTerminalKind = terminalKind;
        ui(() -> {
            if (allowFileAccess != null) {
                try { view.getSettings().setAllowFileAccess(allowFileAccess); }
                catch (UnsupportedOperationException error) { setterError.set(error.toString()); }
            }
            try { reportedAllowFileAccess.set(view.getSettings().getAllowFileAccess()); }
            catch (UnsupportedOperationException error) { getterError.set(error.toString()); }
            view.loadUrl(url);
        });
        boolean completed = terminal.await(10, TimeUnit.SECONDS);
        activeTerminal = null;
        activeTerminalKind = null;
        if (callbackFailure != null) throw new RuntimeException(callbackFailure);

        AtomicReference<String> current = new AtomicReference<>(), original = new AtomicReference<>();
        AtomicReference<String> raw = new AtomicReference<>();
        AtomicReference<WebBackForwardList> historySnapshot = new AtomicReference<>();
        CountDownLatch evaluated = new CountDownLatch(1);
        ui(() -> {
            current.set(view.getUrl());
            original.set(view.getOriginalUrl());
            historySnapshot.set(view.copyBackForwardList());
            if (completed && "pageFinished".equals(terminalKind.get())) {
                String script = "JSON.stringify({href:location.href,origin:location.origin,"
                    + "selfOrigin:self.origin,baseURI:document.baseURI,documentUrl:document.URL,"
                    + "isSecureContext:window.isSecureContext,"
                    + "text:document.getElementById('unicode')?.textContent||'',"
                    + "imageComplete:!!document.getElementById('relative')?.complete,"
                    + "imageNaturalWidth:document.getElementById('relative')?.naturalWidth||0"
                    + (activeResources ? ",scriptMarker:window.packagedActiveMarker||null,"
                        + "computedColor:getComputedStyle(document.getElementById('styleProbe')).color" : "")
                    + "})";
                view.evaluateJavascript(script, value -> {
                        raw.set(value); evaluated.countDown();
                    });
            } else {
                evaluated.countDown();
            }
        });
        require(evaluated.await(8, TimeUnit.SECONDS), "Evaluation timeout: " + name);
        WebBackForwardList list = historySnapshot.get();
        JSONArray entries = new JSONArray();
        for (int i = 0; i < list.getSize(); i++) {
            WebHistoryItem item = list.getItemAtIndex(i);
            entries.put(new JSONObject().put("url", item.getUrl())
                .put("originalUrl", item.getOriginalUrl()));
        }
        WebHistoryItem historyItem = list.getCurrentItem();
        JSONObject history = new JSONObject().put("index", list.getCurrentIndex())
            .put("currentUrl", historyItem == null ? JSONObject.NULL : historyItem.getUrl())
            .put("currentOriginalUrl", historyItem == null ? JSONObject.NULL : historyItem.getOriginalUrl())
            .put("entries", entries);
        Object document = JSONObject.NULL;
        if (raw.get() != null) {
            Object decoded = new JSONTokener(raw.get()).nextValue();
            if (decoded instanceof String) document = new JSONObject((String) decoded);
        }
        JSONObject result = new JSONObject().put("inputUrl", url)
            .put("allowFileAccess", allowFileAccess == null ? JSONObject.NULL : allowFileAccess)
            .put("reportedAllowFileAccess", reportedAllowFileAccess.get() == null
                ? JSONObject.NULL : reportedAllowFileAccess.get())
            .put("setterError", setterError.get() == null ? JSONObject.NULL : setterError.get())
            .put("getterError", getterError.get() == null ? JSONObject.NULL : getterError.get())
            .put("url", current.get() == null ? JSONObject.NULL : current.get())
            .put("originalUrl", original.get() == null ? JSONObject.NULL : original.get())
            .put("terminalObserved", completed)
            .put("terminalKind", terminalKind.get() == null ? JSONObject.NULL : terminalKind.get())
            .put("document", document).put("history", history);
        JSONArray caseRequests = new JSONArray();
        synchronized (requests) {
            for (int i = 0; i < requests.length(); i++) {
                JSONObject request = requests.optJSONObject(i);
                if (request != null && name.equals(request.optString("phase"))) caseRequests.put(request);
            }
        }
        return result.put("requests", caseRequests);
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        JSONObject result = new JSONObject();
        boolean passed = false;
        try {
            String currentProvider = WebView.getCurrentWebViewPackage() == null ? null
                : WebView.getCurrentWebViewPackage().packageName;
            require(expectedProvider == null || expectedProvider.equals(currentProvider), "Unexpected provider");
            result.put("provider", currentProvider == null ? JSONObject.NULL : currentProvider)
                .put("targetSdk", getTargetContext().getApplicationInfo().targetSdkVersion);
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            view = activity.webView;
            ui(() -> {
                view.getSettings().setJavaScriptEnabled(true);
                installClient(view);
            });

            JSONObject cases = new JSONObject();
            if (packagedResourceFrames) {
                require(isGuardedLoopbackBase(baseUrl), "Packaged frame control requires a loopback fixture");
                String token = UUID.randomUUID().toString();
                JSONObject assetFrame = runFrameCase("assetFrame",
                    "file:///android_asset/p07/frames/index.html?token=" + token, token, true);
                cases.put("assetFrame", assetFrame);
                replaceWithFreshWebView();
                String resourceToken = UUID.randomUUID().toString();
                JSONObject resourceFrame = runFrameCase("resourceFrame",
                    "file:///android_res/raw/p07_resource_frames_page.html?token=" + resourceToken,
                    resourceToken, true);
                cases.put("resourceFrame", resourceFrame);
                replaceWithFreshWebView();
                String httpToken = UUID.randomUUID().toString();
                cases.put("httpFrameControl", runFrameCase("httpFrameControl",
                    baseUrl + "/android-packaged-frame-control?token=" + httpToken, httpToken, false));
            } else {
                cases.put("assetDefault", runCase("assetDefault",
                    "file:///android_asset/p07/page/index.html", null));
                cases.put("assetFileAccessDisabled", runCase("assetFileAccessDisabled",
                    "file:///android_asset/p07/page/index.html", false));

                // A fresh WebView restores the platform default before testing android_res.
                ui(() -> {
                    WebView previous = view;
                    WebView fresh = new WebView(activity);
                    activity.webView = fresh;
                    activity.setContentView(fresh);
                    view = fresh;
                    previous.stopLoading();
                    previous.destroy();
                    fresh.getSettings().setJavaScriptEnabled(true);
                    installClient(fresh);
                });
                cases.put("resourceDefault", runCase("resourceDefault",
                    "file:///android_res/raw/p07_resource_page.html", null));
                cases.put("resourceFileAccessDisabled", runCase("resourceFileAccessDisabled",
                    "file:///android_res/raw/p07_resource_page.html", false));
                if (packagedActiveResources) {
                    replaceWithFreshWebView();
                    JSONObject assetActive = runActiveCase("assetActiveResources",
                        "file:///android_asset/p07/active/index.html");
                    cases.put("assetActiveResources", assetActive.put("callbacks",
                        callbacksFor("assetActiveResources")));
                    replaceWithFreshWebView();
                    JSONObject resourceActive = runActiveCase("resourceActiveResources",
                        "file:///android_res/raw/p07_active_resource_page.html");
                    cases.put("resourceActiveResources", resourceActive.put("callbacks",
                        callbacksFor("resourceActiveResources")));
                    if (isGuardedLoopbackBase(baseUrl)) {
                        replaceWithFreshWebView();
                        JSONObject httpControl = runActiveCase("httpPackagedResourceControl",
                            baseUrl + "/android-packaged-active-control");
                        cases.put("httpPackagedResourceControl", httpControl.put("callbacks",
                            callbacksFor("httpPackagedResourceControl")));
                    }
                }
            }
            result.put("cases", cases);
            synchronized (callbacks) { result.put("callbacks", callbacks); }
            synchronized (requests) { result.put("requests", requests); }
            JSONObject assumptions = new JSONObject()
                .put("assetUri", "file:///android_asset/p07/page/index.html")
                .put("resourceUri", "file:///android_res/raw/p07_resource_page.html")
                .put("relativeImages", "Packaged 1x1 PNGs in each URI's containing directory")
                .put("allowFileAccess", "Each default case uses a fresh WebView; each false case records setter failure and still navigates");
            if (packagedActiveResources) assumptions.put("activeResources",
                "Opt-in pages load adjacent classic scripts and CSS; see active case requests and callbacks");
            if (packagedResourceFrames) assumptions.put("resourceFrames",
                "Opt-in packaged pages use same-namespace relative child frames, token-scoped postMessage, and a recorded top-frame SOP access attempt");
            if (packagedActiveResources && isGuardedLoopbackBase(baseUrl)) assumptions.put("httpPackagedResourceControl",
                "Loopback HTTP page references absolute Android asset script and CSS URLs; neither may activate");
            result.put("assumptions", assumptions);
            result.put("status", "passed");
            passed = true;
        } catch (Throwable error) {
            try { result.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); }
            catch (Exception ignored) { }
        } finally {
            if (activity != null) try { ui(activity::finish); } catch (Throwable ignored) { }
            output.putString("result", result.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }

    private JSONArray callbacksFor(String name) throws Exception {
        JSONArray result = new JSONArray();
        synchronized (callbacks) {
            for (int i = 0; i < callbacks.length(); i++) {
                JSONObject callback = callbacks.optJSONObject(i);
                if (callback != null && name.equals(callback.optString("phase"))) result.put(callback);
            }
        }
        return result;
    }

    private JSONObject runFrameCase(String name, String url, String token, boolean expectMessage) throws Exception {
        phase = name;
        CountDownLatch terminal = new CountDownLatch(1);
        AtomicReference<String> terminalKind = new AtomicReference<>();
        activeTerminal = terminal;
        activeTerminalKind = terminalKind;
        ui(() -> {
            view.getSettings().setAllowFileAccess(false);
            view.loadUrl(url);
        });
        boolean completed = terminal.await(10, TimeUnit.SECONDS);
        activeTerminal = null;
        activeTerminalKind = null;

        String script = "(()=>{const f=document.getElementById('frame');let access;try{const d=f.contentDocument;"
            + "access={allowed:!!d,href:f.contentWindow.location.href,text:d?.body?.innerText||null,"
            + "origin:f.contentWindow.origin,secureContext:f.contentWindow.isSecureContext};}"
            + "catch(e){access={allowed:false,error:e.name,message:String(e)};}"
            + "return JSON.stringify({top:{href:location.href,origin:location.origin,selfOrigin:self.origin,"
            + "secureContext:isSecureContext},childMessage:window.__frameReport||null,topAccess:access});})()";
        long until = SystemClock.elapsedRealtime() + (expectMessage ? 8000 : 1000);
        JSONObject state = null;
        boolean messageReceived = false;
        do {
            AtomicReference<String> raw = new AtomicReference<>();
            CountDownLatch evaluated = new CountDownLatch(1);
            ui(() -> view.evaluateJavascript(script, value -> { raw.set(value); evaluated.countDown(); }));
            if (evaluated.await(5, TimeUnit.SECONDS) && raw.get() != null) {
                Object decoded = new JSONTokener(raw.get()).nextValue();
                if (decoded instanceof String) state = new JSONObject((String) decoded);
                else if (decoded instanceof JSONObject) state = (JSONObject) decoded;
                JSONObject message = state == null ? null : state.optJSONObject("childMessage");
                messageReceived = message != null && token.equals(message.optString("token"))
                    && "p07-packaged-frame".equals(message.optString("marker"));
            }
            if (!completed || messageReceived) break;
            Thread.sleep(100);
        } while (SystemClock.elapsedRealtime() < until);

        JSONObject result = new JSONObject().put("inputUrl", url).put("token", token)
            .put("terminalObserved", completed)
            .put("terminalKind", terminalKind.get() == null ? JSONObject.NULL : terminalKind.get())
            .put("postMessageReceived", messageReceived)
            .put("state", state == null ? JSONObject.NULL : state)
            .put("callbacks", callbacksFor(name));
        JSONArray caseRequests = new JSONArray();
        synchronized (requests) {
            for (int i = 0; i < requests.length(); i++) {
                JSONObject request = requests.optJSONObject(i);
                if (request != null && name.equals(request.optString("phase"))) caseRequests.put(request);
            }
        }
        return result.put("requests", caseRequests);
    }

    private void replaceWithFreshWebView() throws Exception {
        ui(() -> {
            WebView previous = view;
            WebView fresh = new WebView(activity);
            activity.webView = fresh;
            activity.setContentView(fresh);
            view = fresh;
            previous.stopLoading();
            previous.destroy();
            fresh.getSettings().setJavaScriptEnabled(true);
            installClient(fresh);
        });
    }

    private static boolean isGuardedLoopbackBase(String value) {
        if (value == null) return false;
        Uri uri = Uri.parse(value);
        return "http".equals(uri.getScheme()) && "127.0.0.1".equals(uri.getHost())
            && uri.getPort() > 0 && uri.getPort() <= 65535
            && (uri.getEncodedPath() == null || uri.getEncodedPath().isEmpty())
            && uri.getQuery() == null && uri.getFragment() == null;
    }

    private void installClient(WebView target) {
        target.setWebViewClient(new WebViewClient() {
                    @Override public void onPageStarted(WebView actual, String url, Bitmap icon) {
                        recordCallback("pageStarted", actual, url);
                    }
                    @Override public void onPageFinished(WebView actual, String url) {
                        recordCallback("pageFinished", actual, url);
                        terminalForCurrentCase("pageFinished");
                    }
                    @Override public void onReceivedError(WebView actual, WebResourceRequest request,
                            WebResourceError error) {
                        if (request.isForMainFrame()) {
                            recordCallback("mainFrameError:" + error.getErrorCode(), actual,
                                request.getUrl().toString());
                            terminalForCurrentCase("mainFrameError:" + error.getErrorCode());
                        }
                    }
                    @Override public WebResourceResponse shouldInterceptRequest(
                            WebView actual, WebResourceRequest request) {
                        recordRequest(actual, request);
                        return null;
                    }
                });
    }

    private volatile CountDownLatch activeTerminal;
    private volatile AtomicReference<String> activeTerminalKind;

    private void terminalForCurrentCase(String kind) {
        CountDownLatch latch = activeTerminal;
        AtomicReference<String> terminal = activeTerminalKind;
        if (latch != null && terminal != null && terminal.compareAndSet(null, kind)) latch.countDown();
    }
}
