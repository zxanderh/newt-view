package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.ViewGroup;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;

/** Lifecycle observations through framework WebViews, with no provider dependency. */
public final class ProviderJavascriptLifecycleInstrumentation extends Instrumentation {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONArray events = new JSONArray();
    private final JSONObject checks = new JSONObject();
    private String expectedProvider;
    private String baseUrl;
    private long deadline;
    private HostActivity activity;
    private WebView first;
    private WebView second;
    private volatile String phase = "startup";

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        expectedProvider = args.getString("expectedProvider");
        baseUrl = args.getString("baseUrl");
        start();
    }

    private static void require(boolean value, String message) {
        if (!value) throw new AssertionError(message);
    }

    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<Throwable> failure = new AtomicReference<>();
        main.post(() -> {
            try { action.run(); } catch (Throwable error) { failure.set(error); }
            finally { done.countDown(); }
        });
        require(done.await(Math.max(0, Math.min(8000, deadline - SystemClock.elapsedRealtime())), TimeUnit.MILLISECONDS), "UI timeout: " + phase);
        if (failure.get() != null) throw new RuntimeException("UI failure: " + phase, failure.get());
    }

    private boolean await(CountDownLatch latch, long timeoutMs) throws InterruptedException {
        return latch.await(Math.max(0, Math.min(timeoutMs, deadline - SystemClock.elapsedRealtime())), TimeUnit.MILLISECONDS);
    }

    private void event(String name, WebView view, String value) {
        try {
            JSONObject item = new JSONObject().put("name", name)
                .put("view", view == first ? "first" : view == second ? "second" : "unknown")
                .put("value", value == null ? JSONObject.NULL : value)
                .put("javaNull", value == null)
                .put("thread", Thread.currentThread().getName())
                .put("creatorLooper", Looper.myLooper() == Looper.getMainLooper())
                .put("elapsedMs", SystemClock.elapsedRealtime());
            synchronized (events) { events.put(item); }
        } catch (Exception error) { throw new RuntimeException(error); }
    }

    private void loadBoth(String url) throws Exception {
        CountDownLatch loaded = new CountDownLatch(2);
        ui(() -> {
            WebViewClient client = new WebViewClient() {
                @Override public void onPageFinished(WebView view, String finishedUrl) {
                    if (url.equals(finishedUrl)) {
                        event("pageFinished", view, finishedUrl);
                        loaded.countDown();
                    }
                }
            };
            first.setWebViewClient(client);
            second.setWebViewClient(client);
            first.loadUrl(url);
            second.loadUrl(url);
        });
        require(await(loaded, 15000), "Both fixture pages did not finish loading");
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        boolean passed = false;
        deadline = SystemClock.elapsedRealtime() + 70000;
        try {
            require(expectedProvider != null && baseUrl != null, "expectedProvider and baseUrl required");
            require(WebView.getCurrentWebViewPackage() != null && expectedProvider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected selected provider");
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            first = activity.webView;
            ui(() -> {
                second = new WebView(activity);
                activity.addContentView(second, new ViewGroup.LayoutParams(1, 1));
                first.getSettings().setJavaScriptEnabled(true);
                second.getSettings().setJavaScriptEnabled(true);
            });
            String page = baseUrl.replaceAll("/+$", "") + "/javascript-page";
            phase = "load";
            loadBoth(page);

            phase = "settingsOrdering";
            CountDownLatch ordering = new CountDownLatch(3);
            ui(() -> {
                first.evaluateJavascript("window.lifecycleOrder=(window.lifecycleOrder||'')+'A'; window.lifecycleOrder", value -> { event("enabledBefore", first, value); ordering.countDown(); });
                first.getSettings().setJavaScriptEnabled(false);
                first.evaluateJavascript("window.lifecycleOrder=(window.lifecycleOrder||'')+'B'; window.lifecycleOrder", value -> { event("disabled", first, value); ordering.countDown(); });
                first.getSettings().setJavaScriptEnabled(true);
                first.evaluateJavascript("window.lifecycleOrder=(window.lifecycleOrder||'')+'C'; window.lifecycleOrder", value -> { event("enabledAfter", first, value); ordering.countDown(); });
            });
            checks.put("settingsCallbacksComplete", await(ordering, 5000));
            CountDownLatch orderRead = new CountDownLatch(1);
            ui(() -> first.evaluateJavascript("window.lifecycleOrder", value -> { event("settingsState", first, value); orderRead.countDown(); }));
            checks.put("settingsStateCallback", await(orderRead, 3000));

            phase = "viewIsolation";
            CountDownLatch isolation = new CountDownLatch(4);
            ui(() -> {
                first.evaluateJavascript("window.lifecycleIsolation='first'; window.lifecycleIsolation", value -> { event("isolationWriteFirst", first, value); isolation.countDown(); });
                second.evaluateJavascript("window.lifecycleIsolation='second'; window.lifecycleIsolation", value -> { event("isolationWriteSecond", second, value); isolation.countDown(); });
                first.evaluateJavascript("window.lifecycleIsolation", value -> { event("isolationReadFirst", first, value); isolation.countDown(); });
                second.evaluateJavascript("window.lifecycleIsolation", value -> { event("isolationReadSecond", second, value); isolation.countDown(); });
            });
            checks.put("isolationCallbacksComplete", await(isolation, 5000));

            phase = "surrogateSource";
            CountDownLatch surrogate = new CountDownLatch(1);
            ui(() -> first.evaluateJavascript("'" + (char) 0xd800 + "'", value -> {
                event("surrogateSourceCallback", first, value);
                surrogate.countDown();
            }));
            checks.put("surrogateSourceCallback", await(surrogate, 3000));

            phase = "nullSource";
            CountDownLatch nullCallback = new CountDownLatch(1);
            ui(() -> {
                try {
                    first.evaluateJavascript(null, value -> { event("nullSourceCallback", first, value); nullCallback.countDown(); });
                    try { checks.put("nullSourceException", JSONObject.NULL); } catch (Exception error) { throw new RuntimeException(error); }
                } catch (Throwable error) {
                    try { checks.put("nullSourceException", error.getClass().getName()).put("nullSourceMessage", error.getMessage() == null ? JSONObject.NULL : error.getMessage()); }
                    catch (Exception jsonError) { throw new RuntimeException(jsonError); }
                }
            });
            checks.put("nullSourceCallbackWithinTimeout", await(nullCallback, 1000));

            phase = "navigation";
            CountDownLatch navigation = new CountDownLatch(2);
            ui(() -> {
                first.setWebViewClient(new WebViewClient() {
                    @Override public void onPageFinished(WebView view, String url) {
                        if ((page + "?csp=1").equals(url)) { event("navigationFinished", view, url); navigation.countDown(); }
                    }
                });
                first.evaluateJavascript("window.lifecycleNavigation='old'; window.lifecycleNavigation", value -> { event("pendingNavigation", first, value); navigation.countDown(); });
                first.loadUrl(page + "?csp=1");
            });
            checks.put("navigationBothCallbacks", await(navigation, 5000));
            CountDownLatch navigationRead = new CountDownLatch(1);
            ui(() -> first.evaluateJavascript("window.lifecycleNavigation", value -> { event("navigationState", first, value); navigationRead.countDown(); }));
            checks.put("navigationStateCallback", await(navigationRead, 3000));

            phase = "destroy";
            CountDownLatch destroyed = new CountDownLatch(1);
            ui(() -> {
                second.evaluateJavascript("window.lifecycleDestroyed=1; window.lifecycleDestroyed", value -> { event("pendingDestroy", second, value); destroyed.countDown(); });
                if (second.getParent() instanceof ViewGroup) ((ViewGroup) second.getParent()).removeView(second);
                second.destroy();
            });
            checks.put("destroyCallbackWithinTimeout", await(destroyed, 3000));
            passed = true;
        } catch (Throwable error) {
            output.putString("error", android.util.Log.getStackTraceString(error));
        } finally {
            if (activity != null) try { ui(activity::finish); } catch (Throwable ignored) { }
            try {
                JSONObject result = new JSONObject().put("status", passed ? "passed" : "failed")
                    .put("phase", phase).put("observations", checks);
                synchronized (events) { result.put("events", events); }
                if (output.containsKey("error")) result.put("error", output.getString("error"));
                output.putString("result", result.toString());
            } catch (Exception error) {
                output.putString("error", android.util.Log.getStackTraceString(error));
                passed = false;
            }
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
