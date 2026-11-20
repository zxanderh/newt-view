package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Application;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.LinearLayout;
import java.net.HttpURLConnection;
import java.net.URL;
import java.io.ByteArrayOutputStream;
import java.util.Collections;
import java.util.concurrent.ConcurrentHashMap;
import java.util.IdentityHashMap;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;

/** HTTP and lifecycle checks through genuine framework WebViews; no provider dependencies. */
public final class ProviderHttpInstrumentation extends Instrumentation {
    private String expectedProvider;
    private String baseUrl;
    private long deadline;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONArray events = new JSONArray();
    private int eventSequence;
    private final Set<WebView> destroyed = Collections.newSetFromMap(new IdentityHashMap<>());
    private final Set<String> cancelledUrls = Collections.newSetFromMap(new ConcurrentHashMap<String, Boolean>());
    private final JSONObject checks = new JSONObject();
    private final AtomicReference<Throwable> callbackFailure = new AtomicReference<>();
    private HttpHostActivity activity;
    private WebView first;
    private WebView sibling;
    private WebView fresh;
    private volatile String phase = "startup";
    private final String gatePrefix = Long.toHexString(SystemClock.elapsedRealtime()) + "-";

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        expectedProvider = args.getString("expectedProvider");
        baseUrl = args.getString("baseUrl");
        start();
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    private void event(String kind, WebView view, String value) {
        try {
            JSONObject item = new JSONObject().put("phase", phase).put("event", kind)
                .put("view", Integer.toHexString(System.identityHashCode(view)))
                .put("thread", Thread.currentThread().getName()).put("mainThread", Looper.myLooper() == Looper.getMainLooper())
                .put("value", value == null ? JSONObject.NULL : value).put("elapsedMs", SystemClock.elapsedRealtime());
            synchronized (events) {
                item.put("sequence", ++eventSequence);
                if (events.length() == 120) events.remove(0);
                events.put(item);
            }
            if (destroyed.contains(view)) callbackFailure.compareAndSet(null, new AssertionError("Callback after destroy: " + kind));
            if (Looper.myLooper() != Looper.getMainLooper()) {
                callbackFailure.compareAndSet(null, new AssertionError("Callback off main thread: " + kind));
            }
        } catch (Throwable error) { callbackFailure.compareAndSet(null, error); }
    }

    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<Throwable> failure = new AtomicReference<>();
        main.post(() -> { try { action.run(); } catch (Throwable error) { failure.set(error); } finally { done.countDown(); } });
        long remaining = Math.max(0, deadline - SystemClock.elapsedRealtime());
        require(done.await(Math.min(remaining, 8000), TimeUnit.MILLISECONDS), "UI action timed out in " + phase);
        if (failure.get() != null) throw new RuntimeException("UI action failed in " + phase, failure.get());
        if (callbackFailure.get() != null) throw new RuntimeException("Callback failed in " + phase, callbackFailure.get());
    }

    private WebView createView() {
        WebView view = new WebView(activity);
        installNormalClient(view);
        view.setWebChromeClient(new WebChromeClient() {
            private void check(WebView v) { if (v != view) callbackFailure.compareAndSet(null, new AssertionError("Callback received a substitute WebView")); }
            @Override public void onReceivedTitle(WebView v, String title) { check(v); event("title", v, title); }
            @Override public void onProgressChanged(WebView v, int progress) { check(v); event("progress", v, Integer.toString(progress)); }
        });
        activity.container.addView(view, new LinearLayout.LayoutParams(-1, 0, 1));
        return view;
    }

    private void installNormalClient(WebView view) {
        view.setWebViewClient(new WebViewClient() {
            private void check(WebView v) { if (v != view) callbackFailure.compareAndSet(null, new AssertionError("Callback received a substitute WebView")); }
            @Override public void onPageStarted(WebView v, String url, android.graphics.Bitmap favicon) { check(v); event("started", v, url); }
            @Override public void onPageFinished(WebView v, String url) { check(v); event("finished", v, url); }
            @Override public void onReceivedError(WebView v, int code, String description, String failingUrl) {
                check(v); event("legacyError", v, failingUrl + " " + code + " " + description);
                if (!cancelledUrls.contains(failingUrl)) callbackFailure.compareAndSet(null, new AssertionError("Load error: " + failingUrl + " " + description));
            }
            @Override public void onReceivedError(WebView v, WebResourceRequest request, WebResourceError error) {
                check(v); event("error", v, request.getUrl() + " " + error.getErrorCode() + " " + error.getDescription());
                if (request.isForMainFrame() && !cancelledUrls.contains(request.getUrl().toString())) callbackFailure.compareAndSet(null, new AssertionError("Main frame error: " + request.getUrl() + " " + error.getDescription()));
            }
        });
    }

    private void destroy(WebView view) {
        if (view != null && !destroyed.contains(view)) {
            if (view.getParent() instanceof android.view.ViewGroup) ((android.view.ViewGroup) view.getParent()).removeView(view);
            destroyed.add(view);
            view.destroy();
        }
    }

    private void reportProgress() {
        Bundle partial = new Bundle();
        partial.putString("phase", phase);
        partial.putString("partialChecks", checks.toString());
        synchronized (events) { partial.putString("partialEvents", events.toString()); }
        android.util.Log.i("ProviderHttpTest", "phase=" + phase + " checks=" + checks);
        sendStatus(0, partial);
    }

    private void enterPhase(String name) {
        phase = name;
        reportProgress();
    }

    private int eventCount() { synchronized (events) { return eventSequence; } }
    private boolean finishedSince(int start, WebView view, String url) {
        synchronized (events) {
            for (int i = 0; i < events.length(); i++) {
                JSONObject item = events.optJSONObject(i);
                if (item.optInt("sequence") > start && "finished".equals(item.optString("event")) && url.equals(item.optString("value"))
                    && Integer.toHexString(System.identityHashCode(view)).equals(item.optString("view"))) return true;
            }
        }
        return false;
    }

    private void navigate(String name, WebView view, String path, String title, Runnable operation) throws Exception {
        navigate(name, view, path, title, operation, null);
    }

    private void navigate(String name, WebView view, String path, String title, Runnable operation, String releaseToken) throws Exception {
        enterPhase(name);
        long started = SystemClock.elapsedRealtime();
        long allowance = "pageA".equals(name) ? 30000 : 8000;
        checks.put(name + "AllowanceMs", allowance);
        int start = eventCount();
        String url = baseUrl + path;
        ui(operation);
        if (releaseToken != null) releaseGate(releaseToken);
        long end = Math.min(deadline, started + allowance);
        while (SystemClock.elapsedRealtime() < end) {
            if (callbackFailure.get() != null) throw new RuntimeException("Callback failed in " + phase, callbackFailure.get());
            if (finishedSince(start, view, url)) {
                AtomicReference<String> actualTitle = new AtomicReference<>();
                AtomicReference<String> actualUrl = new AtomicReference<>();
                AtomicReference<String> originalUrl = new AtomicReference<>();
                int[] progress = new int[1];
                ui(() -> { actualTitle.set(view.getTitle()); actualUrl.set(view.getUrl()); originalUrl.set(view.getOriginalUrl()); progress[0] = view.getProgress(); });
                if (title.equals(actualTitle.get()) && url.equals(actualUrl.get())) {
                    checks.put(name, "passed").put(name + "ElapsedMs", SystemClock.elapsedRealtime() - started)
                        .put(name + "State", new JSONObject().put("title", actualTitle.get())
                            .put("url", actualUrl.get()).put("originalUrl", originalUrl.get())
                            .put("progress", progress[0]));
                    reportProgress();
                    return;
                }
            }
            Thread.sleep(50);
        }
        checks.put(name + "ElapsedMs", SystemClock.elapsedRealtime() - started);
        throw new AssertionError("Timed out waiting for " + name + ": " + url + " title=" + title);
    }

    private String fixtureGet(String path) throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(baseUrl + path).openConnection();
        connection.setConnectTimeout(1000);
        connection.setReadTimeout(1000);
        try {
            require(connection.getResponseCode() == 200, "Fixture request failed: " + path);
            ByteArrayOutputStream body = new ByteArrayOutputStream();
            byte[] buffer = new byte[256];
            int n;
            while ((n = connection.getInputStream().read(buffer)) != -1) body.write(buffer, 0, n);
            return body.toString("UTF-8").trim();
        } finally { connection.disconnect(); }
    }

    private String startGated(String token, WebView view) throws Exception {
        String url = baseUrl + "/navigation/gated?token=" + gatePrefix + token;
        ui(() -> view.loadUrl(url));
        long end = Math.min(deadline, SystemClock.elapsedRealtime() + 5000);
        while (SystemClock.elapsedRealtime() < end) {
            if ("arrived".equals(fixtureGet("/navigation/gate-status?token=" + gatePrefix + token))) {
                checks.put(token + "Arrived", true);
                reportProgress();
                return url;
            }
            Thread.sleep(50);
        }
        throw new AssertionError("Gated request did not reach fixture: " + token);
    }

    private void releaseGate(String token) throws Exception {
        fixtureGet("/navigation/gate-release?token=" + gatePrefix + token);
        checks.put(token + "Released", true);
        reportProgress();
    }

    private void awaitGateResponse(String token) throws Exception {
        long end = Math.min(deadline, SystemClock.elapsedRealtime() + 5000);
        while (SystemClock.elapsedRealtime() < end) {
            String status = fixtureGet("/navigation/gate-status?token=" + gatePrefix + token);
            if ("responded".equals(status) || "disconnected".equals(status)) {
                checks.put(token + "ResponseAttempted", status);
                reportProgress();
                return;
            }
            Thread.sleep(50);
        }
        throw new AssertionError("Gated response attempt did not complete: " + token);
    }

    private void activeLoads() throws Exception {
        enterPhase("activeStop");
        String stopped = startGated("stop", fresh);
        cancelledUrls.add(stopped);
        ui(fresh::stopLoading);
        releaseGate("stop");
        awaitGateResponse("stop");
        navigate("afterStop", fresh, "/navigation/b", "Navigation B", () -> fresh.loadUrl(baseUrl + "/navigation/b"));

        enterPhase("activeReplacement");
        String replaced = startGated("replacement", fresh);
        cancelledUrls.add(replaced);
        // Release only after the newer navigation has been issued.
        navigate("replacement", fresh, "/navigation/c", "Navigation C", () -> {
            fresh.loadUrl(baseUrl + "/navigation/c");
        }, "replacement");
        awaitGateResponse("replacement");
        waitForIdleSync();
        ui(() -> require((baseUrl + "/navigation/c").equals(fresh.getUrl()) && "Navigation C".equals(fresh.getTitle()), "Released older request replaced newer page"));
        checks.put("replacementFinalState", "passed");
        reportProgress();

        enterPhase("activeDestroy");
        String pending = startGated("destroy", fresh);
        cancelledUrls.add(pending);
        ui(() -> destroy(fresh));
        releaseGate("destroy");
        awaitGateResponse("destroy");
        ui(() -> fresh = createView());
        navigate("afterActiveDestroy", fresh, "/navigation/a", "Navigation A", () -> fresh.loadUrl(baseUrl + "/navigation/a"));
        waitForIdleSync();
        ui(() -> { }); // Surface callbacks queued after destruction.
        checks.put("activeDestroy", "passed");
        reportProgress();
    }

    private void failedLoad(String name, boolean modern) throws Exception {
        enterPhase(name);
        String url = baseUrl + "/navigation/disconnect?token=" + gatePrefix + name;
        CountDownLatch failure = new CountDownLatch(1);
        AtomicReference<String> details = new AtomicReference<>();
        WebView target = fresh;
        WebViewClient client;
        if (modern) {
            client = new WebViewClient() {
                @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                    String failing = request.getUrl().toString();
                    event("expectedModernError", view, failing + " " + error.getErrorCode() + " " + error.getDescription());
                    if (view != target || !request.isForMainFrame() || !url.equals(failing) || error.getErrorCode() >= 0)
                        callbackFailure.compareAndSet(null, new AssertionError("Unexpected modern error callback: " + failing));
                    else { details.set(failing + " " + error.getErrorCode()); failure.countDown(); }
                }
            };
        } else {
            client = new WebViewClient() {
                @Override public void onReceivedError(WebView view, int code, String description, String failingUrl) {
                    event("expectedLegacyError", view, failingUrl + " " + code + " " + description);
                    if (view != target || !url.equals(failingUrl) || code >= 0)
                        callbackFailure.compareAndSet(null, new AssertionError("Unexpected legacy error callback: " + failingUrl));
                    else { details.set(failingUrl + " " + code); failure.countDown(); }
                }
            };
        }
        ui(() -> { target.setWebViewClient(client); target.loadUrl(url); });
        require(failure.await(Math.min(6000, Math.max(0, deadline - SystemClock.elapsedRealtime())), TimeUnit.MILLISECONDS), name + " did not receive expected error");
        ui(() -> installNormalClient(target));
        checks.put(name, details.get());
        reportProgress();
        navigate(name + "Recovery", target, "/navigation/a", "Navigation A", () -> target.loadUrl(baseUrl + "/navigation/a"));
    }

    private void recreateActivity() throws Exception {
        enterPhase("activityRecreate");
        HttpHostActivity old = activity;
        CountDownLatch resumed = new CountDownLatch(1);
        AtomicReference<HttpHostActivity> replacement = new AtomicReference<>();
        Application application = old.getApplication();
        Application.ActivityLifecycleCallbacks callbacks = new Application.ActivityLifecycleCallbacks() {
            @Override public void onActivityCreated(Activity a, Bundle state) { }
            @Override public void onActivityStarted(Activity a) { }
            @Override public void onActivityResumed(Activity a) {
                if (a instanceof HttpHostActivity && a != old) { replacement.set((HttpHostActivity) a); resumed.countDown(); }
            }
            @Override public void onActivityPaused(Activity a) { }
            @Override public void onActivityStopped(Activity a) { }
            @Override public void onActivitySaveInstanceState(Activity a, Bundle state) { }
            @Override public void onActivityDestroyed(Activity a) { }
        };
        ui(() -> { application.registerActivityLifecycleCallbacks(callbacks); destroy(fresh); old.recreate(); });
        try {
            require(resumed.await(Math.min(8000, Math.max(0, deadline - SystemClock.elapsedRealtime())), TimeUnit.MILLISECONDS), "Recreated Activity did not resume");
            activity = replacement.get();
            ui(() -> fresh = createView());
            navigate("afterActivityRecreate", fresh, "/navigation/b", "Navigation B", () -> fresh.loadUrl(baseUrl + "/navigation/b"));
            checks.put("activityRecreate", "passed");
            reportProgress();
        } finally { application.unregisterActivityLifecycleCallbacks(callbacks); }
    }

    @Override public void onStart() {
        deadline = SystemClock.elapsedRealtime() + 60000;
        Bundle output = new Bundle();
        boolean passed = false;
        try {
            require(expectedProvider != null && !expectedProvider.isEmpty(), "expectedProvider argument required");
            require(baseUrl != null && baseUrl.matches("https?://.+"), "HTTP(S) baseUrl argument required");
            while (baseUrl.endsWith("/")) baseUrl = baseUrl.substring(0, baseUrl.length() - 1);
            require(WebView.getCurrentWebViewPackage() != null && expectedProvider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected selected provider");
            checks.put("provider", expectedProvider).put("frameworkWebView", true);
            reportProgress();
            activity = (HttpHostActivity) startActivitySync(new Intent(getTargetContext(), HttpHostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            ui(() -> first = createView());
            navigate("pageA", first, "/navigation/a", "Navigation A", () -> first.loadUrl(baseUrl + "/navigation/a"));
            navigate("pageB", first, "/navigation/b", "Navigation B", () -> first.loadUrl(baseUrl + "/navigation/b"));
            ui(() -> require(first.canGoBack(), "Cannot go back after A then B"));
            navigate("back", first, "/navigation/a", "Navigation A", first::goBack);
            ui(() -> require(first.canGoForward(), "Cannot go forward after back"));
            navigate("forward", first, "/navigation/b", "Navigation B", first::goForward);
            navigate("reload", first, "/navigation/b", "Navigation B", first::reload);
            navigate("redirect", first, "/navigation/b", "Navigation B", () -> first.loadUrl(baseUrl + "/navigation/redirect"));
            ui(() -> sibling = createView());
            navigate("siblingLoad", sibling, "/navigation/a", "Navigation A", () -> sibling.loadUrl(baseUrl + "/navigation/a"));
            enterPhase("destroyFirst");
            ui(() -> { destroy(first); });
            checks.put("destroyFirst", "passed");
            reportProgress();
            navigate("siblingSurvives", sibling, "/navigation/c", "Navigation C", () -> sibling.loadUrl(baseUrl + "/navigation/c"));
            enterPhase("pauseDetachReattach");
            ui(() -> { sibling.onPause(); activity.container.removeView(sibling); activity.container.addView(sibling, new LinearLayout.LayoutParams(-1, 0, 1)); sibling.onResume(); });
            checks.put("pauseDetachReattach", "passed");
            reportProgress();
            navigate("afterReattach", sibling, "/navigation/b", "Navigation B", () -> sibling.loadUrl(baseUrl + "/navigation/b"));
            enterPhase("freshAfterDestroy");
            ui(() -> { destroy(sibling); fresh = createView(); });
            navigate("freshAfterDestroy", fresh, "/navigation/a", "Navigation A", () -> fresh.loadUrl(baseUrl + "/navigation/a"));
            activeLoads();
            recreateActivity();
            failedLoad("failedModern", true);
            failedLoad("failedLegacy", false);
            checks.put("status", "passed");
            passed = true;
        } catch (Throwable error) {
            output.putString("error", android.util.Log.getStackTraceString(error));
            try { checks.put("status", "failed").put("failedPhase", phase); } catch (Exception ignored) { }
        } finally {
            try { if (activity != null) ui(() -> { destroy(first); destroy(sibling); destroy(fresh); activity.finish(); }); } catch (Throwable error) { output.putString("cleanupError", android.util.Log.getStackTraceString(error)); passed = false; try { checks.put("status", "failed"); } catch (Exception ignored) { } }
            synchronized (events) { output.putString("events", events.toString()); }
            output.putString("status", passed ? "passed" : "failed");
            output.putString("checks", checks.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
