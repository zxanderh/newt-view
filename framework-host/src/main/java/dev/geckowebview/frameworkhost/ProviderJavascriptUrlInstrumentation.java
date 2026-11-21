package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.webkit.WebChromeClient;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;

/** Framework-only observations of loadUrl("javascript:...") behavior. */
public final class ProviderJavascriptUrlInstrumentation extends Instrumentation {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONArray callbacks = new JSONArray();
    private final AtomicReference<Throwable> callbackFailure = new AtomicReference<>();
    private final AtomicInteger pageStarts = new AtomicInteger(), pageFinishes = new AtomicInteger(), titleCallbacks = new AtomicInteger();
    private final AtomicInteger directLoadOverrides = new AtomicInteger();
    private String provider, base, token, phase = "startup", initialUrl;
    private long deadline;
    private HostActivity activity;
    private WebView view;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        provider = args.getString("expectedProvider");
        base = args.getString("baseUrl");
        start();
    }

    private long remaining(long cap) { return Math.max(0, Math.min(cap, deadline - SystemClock.elapsedRealtime())); }
    private static void require(boolean condition, String message) { if (!condition) throw new AssertionError(message); }

    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<Throwable> failure = new AtomicReference<>();
        main.post(() -> { try { action.run(); } catch (Throwable error) { failure.set(error); } finally { done.countDown(); } });
        require(done.await(remaining(8000), TimeUnit.MILLISECONDS), "UI timeout: " + phase);
        if (failure.get() != null) throw new RuntimeException(failure.get());
        if (callbackFailure.get() != null) throw new RuntimeException(callbackFailure.get());
    }

    private void record(String kind, String url) {
        try {
            synchronized (callbacks) { callbacks.put(new JSONObject().put("phase", phase).put("kind", kind)
                .put("url", url == null ? JSONObject.NULL : url).put("onUi", Looper.myLooper() == Looper.getMainLooper())); }
            if (Looper.myLooper() != Looper.getMainLooper()) callbackFailure.compareAndSet(null, new AssertionError("Callback off UI"));
        } catch (Throwable error) { callbackFailure.compareAndSet(null, error); }
    }

    private JSONObject evaluateState(String expression) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<String> value = new AtomicReference<>();
        ui(() -> view.evaluateJavascript(expression, raw -> {
            if (Looper.myLooper() != Looper.getMainLooper()) callbackFailure.compareAndSet(null, new AssertionError("Evaluation callback off UI"));
            value.set(raw); done.countDown();
        }));
        require(done.await(remaining(8000), TimeUnit.MILLISECONDS), "State evaluation timed out: " + phase);
        if (callbackFailure.get() != null) throw new RuntimeException(callbackFailure.get());
        Object parsed = new JSONTokener(value.get()).nextValue();
        require(parsed instanceof JSONObject, "Invalid state result: " + parsed);
        return (JSONObject) parsed;
    }

    private JSONObject viewState(String name, JSONObject document) throws Exception {
        AtomicReference<String> url = new AtomicReference<>(), original = new AtomicReference<>(), title = new AtomicReference<>();
        AtomicReference<Integer> starts = new AtomicReference<>(), finishes = new AtomicReference<>(), titleCount = new AtomicReference<>();
        ui(() -> { url.set(view.getUrl()); original.set(view.getOriginalUrl()); title.set(view.getTitle());
            starts.set(pageStarts.get()); finishes.set(pageFinishes.get()); titleCount.set(titleCallbacks.get()); });
        return new JSONObject().put("name", name).put("url", url.get()).put("originalUrl", original.get())
            .put("title", title.get()).put("pageStarts", starts.get()).put("pageFinishes", finishes.get())
            .put("titleCallbacks", titleCount.get()).put("document", document);
    }

    @Override public void onStart() {
        deadline = SystemClock.elapsedRealtime() + 50000;
        Bundle output = new Bundle();
        JSONObject result = new JSONObject();
        boolean passed = false;
        try {
            require(provider != null && WebView.getCurrentWebViewPackage() != null
                && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}"), "Invalid fixture base");
            token = "jsurl" + Long.toString(SystemClock.elapsedRealtime(), 36);
            base = base.replaceAll("/+$", "");
            initialUrl = base + "/javascript-page";
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            view = activity.webView;
            CountDownLatch loaded = new CountDownLatch(1);
            ui(() -> {
                view.setWebViewClient(new WebViewClient() {
                    @Override public boolean shouldOverrideUrlLoading(WebView actual, String url) {
                        if (initialUrl.equals(url) || (url != null && url.startsWith("javascript:"))) {
                            directLoadOverrides.incrementAndGet();
                        }
                        return false;
                    }
                    @Override public void onPageStarted(WebView actual, String url, android.graphics.Bitmap icon) {
                        pageStarts.incrementAndGet(); record("pageStarted", url);
                        if (actual != view) callbackFailure.compareAndSet(null, new AssertionError("Wrong page-start WebView"));
                    }
                    @Override public void onPageFinished(WebView actual, String url) {
                        pageFinishes.incrementAndGet(); record("pageFinished", url);
                        if (actual != view) callbackFailure.compareAndSet(null, new AssertionError("Wrong page-finish WebView"));
                        if (initialUrl.equals(url)) loaded.countDown();
                    }
                });
                view.setWebChromeClient(new WebChromeClient() {
                    @Override public void onReceivedTitle(WebView actual, String title) {
                        titleCallbacks.incrementAndGet(); record("title", title);
                        if (actual != view) callbackFailure.compareAndSet(null, new AssertionError("Wrong title WebView"));
                    }
                });
                view.getSettings().setJavaScriptEnabled(true);
                view.loadUrl(initialUrl);
            });
            require(loaded.await(remaining(15000), TimeUnit.MILLISECONDS), "Initial local page timed out");
            require(callbackFailure.get() == null, "Initial callbacks failed: " + callbackFailure.get());
            phase = "initial";
            JSONObject initialDoc = evaluateState("({href:location.href,origin:location.origin,marker:document.getElementById('marker').textContent})");
            result.put("initial", viewState("initial", initialDoc));
            int startsBefore = pageStarts.get(), finishesBefore = pageFinishes.get(), titlesBefore = titleCallbacks.get();

            phase = "enabledJavascriptUrl";
            String javascript = "javascript:window.jsUrlSideEffect='ran';document.getElementById('marker').textContent='javascript url mutation';document.title='JS URL title';void 0";
            ui(() -> view.loadUrl(javascript));
            Thread.sleep(500);
            JSONObject enabledDoc = evaluateState("({href:location.href,origin:location.origin,sideEffect:window.jsUrlSideEffect||null,marker:document.getElementById('marker').textContent})");
            JSONObject enabled = viewState("enabled", enabledDoc);
            enabled.put("callbackDelta", new JSONObject().put("pageStarts", pageStarts.get() - startsBefore)
                .put("pageFinishes", pageFinishes.get() - finishesBefore).put("titleCallbacks", titleCallbacks.get() - titlesBefore));
            result.put("enabled", enabled);
            require("ran".equals(enabledDoc.optString("sideEffect")), "javascript: URL did not mutate page");
            require(initialUrl.equals(enabled.optString("url")) && initialUrl.equals(enabledDoc.optString("href")),
                "javascript: URL changed document URL");

            int disabledStarts = pageStarts.get(), disabledFinishes = pageFinishes.get(), disabledTitles = titleCallbacks.get();
            phase = "disabledJavascriptUrl";
            ui(() -> { view.getSettings().setJavaScriptEnabled(false); view.loadUrl("javascript:window.jsUrlDisabledSideEffect='ran'"); });
            Thread.sleep(400);
            ui(() -> view.getSettings().setJavaScriptEnabled(true));
            JSONObject disabledDoc = evaluateState("({href:location.href,sideEffect:window.jsUrlDisabledSideEffect||null,marker:document.getElementById('marker').textContent})");
            JSONObject disabled = viewState("disabled", disabledDoc);
            disabled.put("callbackDelta", new JSONObject().put("pageStarts", pageStarts.get() - disabledStarts)
                .put("pageFinishes", pageFinishes.get() - disabledFinishes).put("titleCallbacks", titleCallbacks.get() - disabledTitles));
            result.put("disabled", disabled);
            require(disabledDoc.isNull("sideEffect"), "javascript: URL executed while JavaScript was disabled");
            require(initialUrl.equals(disabled.optString("url")) && initialUrl.equals(disabledDoc.optString("href")),
                "Disabled javascript: URL changed document URL");
            passed = true;
            result.put("status", "passed");
        } catch (Throwable error) {
            try { result.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        } finally {
            if (activity != null) try { ui(activity::finish); } catch (Throwable ignored) { }
            try {
                synchronized (callbacks) { result.put("callbacks", callbacks); }
                result.put("token", token).put("directLoadOverrides", directLoadOverrides.get())
                    .put("limitations", "One HTTP document with enabled and disabled JavaScript URL calls.");
            } catch (Exception ignored) { }
            output.putString("result", result.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
