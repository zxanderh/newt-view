package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.ViewGroup;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;

/** Compares framework interception lifecycle behavior with the selected provider. */
public final class ProviderInterceptionLifecycleInstrumentation extends Instrumentation {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONObject checks = new JSONObject(), observations = new JSONObject();
    private final JSONArray requests = new JSONArray();
    private final CountDownLatch firstPending = new CountDownLatch(1), firstRelease = new CountDownLatch(1);
    private final CountDownLatch secondPending = new CountDownLatch(1), secondRelease = new CountDownLatch(1);
    private final AtomicInteger firstLateCloses = new AtomicInteger(), secondLateCloses = new AtomicInteger();
    private final AtomicInteger overrideCloses = new AtomicInteger(), overrideCallbacks = new AtomicInteger();
    private final AtomicInteger failureReads = new AtomicInteger(), failureCloses = new AtomicInteger();
    private volatile CountDownLatch firstLoad, secondLoad;
    private volatile String expectedFirst, expectedSecond;
    private WebView first, second;
    private HostActivity activity;
    private String base, expectedProvider, token, phase = "startup";
    private long deadline;
    private volatile boolean wrongThread, wrongHost;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        base = args.getString("baseUrl"); expectedProvider = args.getString("expectedProvider"); start();
    }
    private long remaining(long maximum) { return Math.max(0, Math.min(maximum, deadline - SystemClock.elapsedRealtime())); }
    private void require(boolean value, String message) { if (!value) throw new AssertionError(message); }
    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<Throwable> error = new AtomicReference<>();
        main.post(() -> { try { action.run(); } catch (Throwable t) { error.set(t); } finally { done.countDown(); } });
        require(done.await(remaining(8000), TimeUnit.MILLISECONDS), "UI timeout at " + phase);
        if (error.get() != null) throw new RuntimeException(error.get());
    }
    private String url(String path) { return base + path + "?token=" + token; }
    private InputStream text(String text, AtomicInteger closes) {
        return new ByteArrayInputStream(text.getBytes(StandardCharsets.UTF_8)) {
            @Override public void close() throws IOException { closes.incrementAndGet(); super.close(); }
        };
    }
    private WebViewClient client(final WebView owner, final String label) {
        return new WebViewClient() {
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                String target = request.getUrl().toString();
                boolean offUi = Looper.myLooper() != Looper.getMainLooper();
                if (!offUi) wrongThread = true;
                if (view != owner) wrongHost = true;
                try {
                    synchronized (requests) { requests.put(new JSONObject().put("url", target).put("client", label)
                        .put("ownerMatches", view == owner).put("offUi", offUi).put("mainFrame", request.isForMainFrame())
                        .put("method", request.getMethod())); }
                    if (target.equals(url("/sw-app-override"))) {
                        overrideCallbacks.incrementAndGet();
                        return new WebResourceResponse("text/plain", "UTF-8", 203, "App Override",
                            java.util.Collections.singletonMap("X-Probe-Source", "app"),
                            text("app-fallback-marker", overrideCloses));
                    }
                    if (target.equals(url("/interception-shared"))) {
                        return new WebResourceResponse("text/plain", "UTF-8", text(label, new AtomicInteger()));
                    }
                    if (target.equals(url("/interception-fail"))) {
                        InputStream failing = new InputStream() {
                            @Override public int read() throws IOException { failureReads.incrementAndGet(); throw new IOException("intentional stream failure"); }
                            @Override public int read(byte[] data, int offset, int length) throws IOException { failureReads.incrementAndGet(); throw new IOException("intentional stream failure"); }
                            @Override public void close() { failureCloses.incrementAndGet(); }
                        };
                        return new WebResourceResponse("application/octet-stream", null, failing);
                    }
                    if (target.equals(url("/interception-pending"))) {
                        CountDownLatch entered = view == first ? firstPending : secondPending;
                        CountDownLatch release = view == first ? firstRelease : secondRelease;
                        AtomicInteger closes = view == first ? firstLateCloses : secondLateCloses;
                        entered.countDown();
                        if (!release.await(remaining(10000), TimeUnit.MILLISECONDS)) throw new IOException("pending callback gate timed out");
                        return new WebResourceResponse("text/html", "UTF-8", text("<!doctype html><title>late</title>", closes));
                    }
                    return null;
                } catch (Exception error) { throw new RuntimeException(error); }
            }
            @Override public void onPageFinished(WebView view, String url) {
                if (view == first && url.equals(expectedFirst) && firstLoad != null) firstLoad.countDown();
                if (view == second && url.equals(expectedSecond) && secondLoad != null) secondLoad.countDown();
            }
        };
    }
    private void load(WebView target, String url) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        if (target == first) { expectedFirst = url; firstLoad = done; }
        else { expectedSecond = url; secondLoad = done; }
        ui(() -> target.loadUrl(url));
        require(done.await(remaining(12000), TimeUnit.MILLISECONDS), "Page load timed out: " + url);
    }
    private String evaluate(WebView target, String source) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<String> result = new AtomicReference<>();
        ui(() -> target.evaluateJavascript(source, value -> { result.set(value); done.countDown(); }));
        require(done.await(remaining(5000), TimeUnit.MILLISECONDS), "Evaluation timed out at " + phase);
        return result.get();
    }
    private JSONObject poll(WebView target, String object, int timeoutMs) throws Exception {
        long until = SystemClock.elapsedRealtime() + timeoutMs;
        while (SystemClock.elapsedRealtime() < until && remaining(1) > 0) {
            String value = evaluate(target, "JSON.stringify(" + object + ")");
            JSONObject result = new JSONObject(new JSONArray("[" + value + "]").getString(0));
            if (result.optBoolean("done")) return result;
            Thread.sleep(50);
        }
        throw new AssertionError("Timed out waiting for " + object);
    }
    private void waitForClose(AtomicInteger counter, String name) throws Exception {
        long until = SystemClock.elapsedRealtime() + 5000;
        while (counter.get() == 0 && SystemClock.elapsedRealtime() < until && remaining(1) > 0) Thread.sleep(50);
        require(counter.get() == 1, name + " close count=" + counter.get());
    }
    private boolean saw(String path, String client, boolean mainFrame) {
        synchronized (requests) {
            for (int i = 0; i < requests.length(); i++) {
                JSONObject event = requests.optJSONObject(i);
                if (event != null && url(path).equals(event.optString("url")) && client.equals(event.optString("client"))
                        && event.optBoolean("mainFrame") == mainFrame && "GET".equals(event.optString("method"))) return true;
            }
        }
        return false;
    }
    @Override public void onStart() {
        Bundle output = new Bundle(); JSONObject result = new JSONObject(); boolean passed = false;
        deadline = SystemClock.elapsedRealtime() + 70000;
        try {
            require(base != null && expectedProvider != null, "baseUrl and expectedProvider required");
            require(WebView.getCurrentWebViewPackage() != null && expectedProvider.equals(WebView.getCurrentWebViewPackage().packageName), "Wrong provider");
            base = base.replaceAll("/+$", ""); token = UUID.randomUUID().toString();
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            first = activity.webView;
            ui(() -> {
                second = new WebView(activity); activity.addContentView(second, new ViewGroup.LayoutParams(1, 1));
                first.getSettings().setJavaScriptEnabled(true); second.getSettings().setJavaScriptEnabled(true);
                first.setWebViewClient(client(first, "first")); second.setWebViewClient(client(second, "second"));
            });
            phase = "load";
            load(first, url("/interception-lifecycle")); load(second, url("/interception-lifecycle"));
            phase = "shared-url";
            for (WebView view : new WebView[] { first, second }) {
                evaluate(view, "window.sharedProbe={done:false};fetch(" + JSONObject.quote(url("/interception-shared")) + ").then(r=>r.text()).then(v=>window.sharedProbe={done:true,value:v}).catch(e=>window.sharedProbe={done:true,error:String(e)});true");
            }
            JSONObject a = poll(first, "window.sharedProbe", 8000), b = poll(second, "window.sharedProbe", 8000);
            require("first".equals(a.optString("value")) && "second".equals(b.optString("value")) && saw("/interception-shared", "first", false) && saw("/interception-shared", "second", false), "Identical URL routed to wrong view");
            observations.put("sharedFirst", a).put("sharedSecond", b); checks.put("twoViewRouting", "passed");
            phase = "read-failure";
            evaluate(first, "window.failureProbe={done:false};fetch(" + JSONObject.quote(url("/interception-fail")) + ").then(r=>r.arrayBuffer()).then(b=>window.failureProbe={done:true,rejected:false,bytes:b.byteLength}).catch(e=>window.failureProbe={done:true,rejected:true,error:String(e)});true");
            JSONObject failure = poll(first, "window.failureProbe", 8000);
            waitForClose(failureCloses, "failure stream");
            require(failure.optBoolean("rejected") && failureReads.get() > 0 && saw("/interception-fail", "first", false), "Stream exception did not fail fetch: " + failure);
            observations.put("streamFailure", failure); checks.put("streamReadFailure", "passed");
            phase = "service-worker-register";
            evaluate(first, "window.swSetup={done:false};navigator.serviceWorker.register(" + JSONObject.quote(url("/interception-sw.js")) + ",{scope:'/'}).then(()=>navigator.serviceWorker.ready).then(()=>window.swSetup={done:true,ready:true}).catch(e=>window.swSetup={done:true,error:String(e)});true");
            JSONObject setup = poll(first, "window.swSetup", 10000);
            require(setup.optBoolean("ready"), "Service worker registration failed: " + setup);
            load(first, url("/interception-lifecycle"));
            phase = "service-worker-null";
            evaluate(first, "window.swProbe={done:false,controlled:!!navigator.serviceWorker.controller};fetch(" + JSONObject.quote(url("/sw-synthetic")) + ").then(r=>r.text()).then(v=>window.swProbe={done:true,controlled:!!navigator.serviceWorker.controller,value:v}).catch(e=>window.swProbe={done:true,error:String(e)});true");
            JSONObject sw = poll(first, "window.swProbe", 8000);
            require(sw.optBoolean("controlled") && "service-worker-marker".equals(sw.optString("value")), "Service worker null fallthrough failed: " + sw);
            boolean swCallback = saw("/sw-synthetic", "first", false);
            observations.put("serviceWorker", sw).put("serviceWorkerCallbackObserved", swCallback);
            evaluate(first, "window.swFallback={done:false};fetch(" + JSONObject.quote(url("/sw-network-fallback")) + ").then(r=>r.text()).then(v=>window.swFallback={done:true,value:v}).catch(e=>window.swFallback={done:true,error:String(e)});true");
            JSONObject fallback = poll(first, "window.swFallback", 8000);
            boolean fallbackCallback = saw("/sw-network-fallback", "first", false);
            observations.put("serviceWorkerFallback", fallback).put("serviceWorkerFallbackCallbackObserved", fallbackCallback);
            require("network-fallback-marker".equals(fallback.optString("value")), "Service worker network fallback failed: " + fallback);
            checks.put("serviceWorkerNull", "passed");
            phase = "service-worker-app-override";
            evaluate(first, "window.swOverride={done:false};fetch(" + JSONObject.quote(url("/sw-app-override")) + ").then(async r=>window.swOverride={done:true,value:await r.text(),status:r.status,header:r.headers.get('X-Probe-Source'),url:r.url,origin:location.origin,controlled:!!navigator.serviceWorker.controller}).catch(e=>window.swOverride={done:true,error:String(e)});true");
            JSONObject override = poll(first, "window.swOverride", 8000);
            waitForClose(overrideCloses, "service worker app response");
            require(override.optBoolean("controlled") && "app-fallback-marker".equals(override.optString("value"))
                && override.optInt("status") == 203 && "app".equals(override.optString("header"))
                && url("/sw-app-override").equals(override.optString("url")) && base.equals(override.optString("origin"))
                && overrideCallbacks.get() == 1 && saw("/sw-app-override", "first", false),
                "Service worker app response failed: " + override + " callbacks=" + overrideCallbacks.get());
            observations.put("serviceWorkerAppOverride", override).put("serviceWorkerAppOverrideCallbacks", overrideCallbacks.get())
                .put("serviceWorkerAppOverrideCloses", overrideCloses.get());
            checks.put("serviceWorkerAppOverride", "passed");
            evaluate(first, "window.swCleanup={done:false};navigator.serviceWorker.getRegistration('/').then(r=>r?r.unregister():true).then(v=>window.swCleanup={done:true,unregistered:v}).catch(e=>window.swCleanup={done:true,error:String(e)});true");
            JSONObject cleanup = poll(first, "window.swCleanup", 8000);
            observations.put("serviceWorkerCleanup", cleanup);
            require(cleanup.optBoolean("unregistered"), "Service worker cleanup failed: " + cleanup);
            phase = "pending-stop";
            ui(() -> first.loadUrl(url("/interception-pending")));
            require(firstPending.await(remaining(5000), TimeUnit.MILLISECONDS), "Pending callback not entered for stop");
            ui(first::stopLoading); firstRelease.countDown(); waitForClose(firstLateCloses, "stopped late response");
            checks.put("pendingStopClose", "passed");
            phase = "pending-destroy";
            ui(() -> second.loadUrl(url("/interception-pending")));
            require(secondPending.await(remaining(5000), TimeUnit.MILLISECONDS), "Pending callback not entered for destroy");
            ui(() -> { if (second.getParent() instanceof ViewGroup) ((ViewGroup) second.getParent()).removeView(second); second.destroy(); });
            secondRelease.countDown(); waitForClose(secondLateCloses, "destroyed late response");
            require(!wrongThread && !wrongHost, "Wrong callback thread or host WebView");
            checks.put("pendingDestroyClose", "passed");
            observations.put("failureReads", failureReads.get()).put("failureCloses", failureCloses.get())
                .put("stopLateCloses", firstLateCloses.get()).put("destroyLateCloses", secondLateCloses.get())
                .put("wrongThread", wrongThread).put("wrongHost", wrongHost);
            passed = true;
        } catch (Throwable error) {
            try { result.put("error", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        } finally {
            firstRelease.countDown(); secondRelease.countDown();
            try {
                observations.put("failureReads", failureReads.get()).put("failureCloses", failureCloses.get())
                    .put("stopLateCloses", firstLateCloses.get()).put("destroyLateCloses", secondLateCloses.get())
                    .put("wrongThread", wrongThread).put("wrongHost", wrongHost);
                synchronized (requests) { result.put("requests", requests); }
                result.put("status", passed ? "passed" : "failed").put("phase", phase).put("checks", checks)
                    .put("observations", observations).put("token", token);
            } catch (Exception ignored) { }
            if (activity != null) try { ui(activity::finish); } catch (Throwable ignored) { }
            output.putString("result", result.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
