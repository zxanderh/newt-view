package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.io.ByteArrayOutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;

/** Framework-only observation of app-supplied loadUrl headers. */
public final class ProviderLoadHeadersInstrumentation extends Instrumentation {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONObject observations = new JSONObject();
    private final JSONArray statusObservations = new JSONArray();
    private final JSONObject imageObservation = new JSONObject();
    private final JSONObject workerObservation = new JSONObject();
    private final JSONObject cancellationObservation = new JSONObject();
    private final JSONObject serviceWorkerObservation = new JSONObject();
    private final JSONArray events = new JSONArray();
    private final AtomicReference<Throwable> callbackFailure = new AtomicReference<>();
    private String base, provider, token, phase;
    private boolean statusProbe, imageProbe, workerProbe, cancellationProbe, serviceWorkerProbe;
    private long deadline;
    private HostActivity host;
    private WebView first, sibling;
    @Override public void onCreate(Bundle args) { super.onCreate(args); base = args.getString("baseUrl"); provider = args.getString("expectedProvider"); statusProbe = Boolean.parseBoolean(args.getString("redirectStatusProbe")); imageProbe = Boolean.parseBoolean(args.getString("headerImageProbe")); workerProbe = Boolean.parseBoolean(args.getString("headerWorkerProbe")); cancellationProbe = Boolean.parseBoolean(args.getString("headerRedirectCancellationProbe")); serviceWorkerProbe = Boolean.parseBoolean(args.getString("headerServiceWorkerRedirectProbe")); start(); }
    private long remaining(long max) { return Math.max(0, Math.min(max, deadline - SystemClock.elapsedRealtime())); }
    private static void require(boolean test, String message) { if (!test) throw new AssertionError(message); }
    private String url(String name) { return base + "/load-headers?token=" + token + "&case=" + name; }
    private String statusUrl(String name, int status, String hop) {
        return base + "/load-header-status?token=" + token + "&case=" + name + "&status=" + status + "&hop=" + hop;
    }
    private String imageUrl(String hop) { return base + "/load-header-image?token=" + token + "&hop=" + hop; }
    private String workerUrl(String hop) { return base + "/load-header-worker?token=" + token + "&hop=" + hop; }
    private String cancellationUrl(String path) { return base + path + "?token=" + token; }
    private String serviceWorkerUrl(String leaf) { return base + "/load-header-sw/" + token + "/" + leaf; }
    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<Throwable> failure = new AtomicReference<>();
        main.post(() -> { try { action.run(); } catch (Throwable error) { failure.set(error); } finally { done.countDown(); } });
        require(done.await(remaining(8000), TimeUnit.MILLISECONDS), "UI timeout at " + phase);
        if (failure.get() != null) throw new RuntimeException(failure.get());
        if (callbackFailure.get() != null) throw new RuntimeException(callbackFailure.get());
    }
    private void navigate(WebView view, String expected, Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        ui(() -> {
            view.setWebViewClient(new WebViewClient() {
                @Override public void onPageFinished(WebView actual, String url) {
                    try {
                        boolean owner = actual == view, onUi = Looper.myLooper() == Looper.getMainLooper();
                        synchronized (events) { events.put(new JSONObject().put("phase", phase).put("url", url == null ? JSONObject.NULL : url)
                            .put("owner", owner).put("onUi", onUi)); }
                        if (!owner || !onUi) callbackFailure.compareAndSet(null, new AssertionError("Wrong page callback owner/thread"));
                        if (owner && expected.equals(url)) done.countDown();
                    } catch (Throwable error) { callbackFailure.compareAndSet(null, error); }
                }
            });
            action.run();
        });
        require(done.await(remaining(12000), TimeUnit.MILLISECONDS), "Navigation timed out at " + phase);
        if (callbackFailure.get() != null) throw new RuntimeException(callbackFailure.get());
    }
    private JSONObject sample(WebView view, String expected) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<String> raw = new AtomicReference<>();
        AtomicReference<String> current = new AtomicReference<>();
        ui(() -> { current.set(view.getUrl()); view.evaluateJavascript("document.getElementById('headers').textContent", value -> {
            if (Looper.myLooper() != Looper.getMainLooper()) callbackFailure.compareAndSet(null, new AssertionError("Wrong evaluation callback thread"));
            raw.set(value); done.countDown();
        }); });
        require(done.await(remaining(8000), TimeUnit.MILLISECONDS), "Echo timed out at " + phase);
        if (callbackFailure.get() != null) throw new RuntimeException(callbackFailure.get());
        require(expected.equals(current.get()), "Unexpected document URL at " + phase);
        Object text = new JSONTokener(raw.get()).nextValue();
        return new JSONObject().put("url", current.get()).put("echo", new JSONObject(String.valueOf(text)));
    }
    private JSONObject sampleRedirectedImage(String expected) throws Exception {
        final long end = Math.min(deadline, SystemClock.elapsedRealtime() + 12000);
        while (SystemClock.elapsedRealtime() < end) {
            CountDownLatch done = new CountDownLatch(1); AtomicReference<String> raw = new AtomicReference<>();
            AtomicReference<String> current = new AtomicReference<>();
            ui(() -> { current.set(first.getUrl()); first.evaluateJavascript(
                "(()=>{let i=document.getElementById('redirected');return JSON.stringify({echo:JSON.parse(document.getElementById('headers').textContent),imageComplete:i.complete,imageWidth:i.naturalWidth})})()",
                value -> { if (Looper.myLooper() != Looper.getMainLooper()) callbackFailure.compareAndSet(null, new AssertionError("Wrong evaluation callback thread")); raw.set(value); done.countDown(); }); });
            require(done.await(remaining(5000), TimeUnit.MILLISECONDS), "Image observation timed out");
            if (callbackFailure.get() != null) throw new RuntimeException(callbackFailure.get());
            Object parsed = new JSONTokener(raw.get()).nextValue();
            JSONObject state = new JSONObject(String.valueOf(parsed));
            if (state.optBoolean("imageComplete")) {
                require(expected.equals(current.get()), "Unexpected image document URL");
                return new JSONObject().put("url", current.get()).put("echo", state.getJSONObject("echo"))
                    .put("imageComplete", state.getBoolean("imageComplete")).put("imageWidth", state.getInt("imageWidth"));
            }
            Thread.sleep(100);
        }
        throw new AssertionError("Redirected image did not complete");
    }
    private JSONObject sampleWorker(String expected) throws Exception {
        final long end = Math.min(deadline, SystemClock.elapsedRealtime() + 12000);
        while (SystemClock.elapsedRealtime() < end) {
            CountDownLatch done = new CountDownLatch(1); AtomicReference<String> raw = new AtomicReference<>();
            AtomicReference<String> current = new AtomicReference<>();
            ui(() -> { current.set(first.getUrl()); first.evaluateJavascript(
                "(()=>JSON.stringify({echo:JSON.parse(document.getElementById('headers').textContent),worker:window.workerResult}))()",
                value -> { if (Looper.myLooper() != Looper.getMainLooper()) callbackFailure.compareAndSet(null, new AssertionError("Wrong evaluation callback thread")); raw.set(value); done.countDown(); }); });
            require(done.await(remaining(5000), TimeUnit.MILLISECONDS), "Worker observation timed out");
            if (callbackFailure.get() != null) throw new RuntimeException(callbackFailure.get());
            JSONObject state = new JSONObject(String.valueOf(new JSONTokener(raw.get()).nextValue()));
            JSONObject worker = state.optJSONObject("worker");
            if (worker != null && worker.optBoolean("done")) {
                require(expected.equals(current.get()), "Unexpected worker document URL");
                require("worker redirect 世界".equals(worker.optString("body")), "Worker fetch returned the wrong body");
                return new JSONObject().put("url", current.get()).put("echo", state.getJSONObject("echo"))
                    .put("workerDone", true).put("workerBody", worker.getString("body"));
            }
            Thread.sleep(100);
        }
        throw new AssertionError("Dedicated worker redirect fetch did not complete");
    }
    private String evaluate(String expression) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<String> raw = new AtomicReference<>();
        ui(() -> first.evaluateJavascript(expression, value -> { raw.set(value); done.countDown(); }));
        require(done.await(remaining(5000), TimeUnit.MILLISECONDS), "Service worker evaluation timed out");
        return raw.get();
    }
    private void runServiceWorkerRedirectProbe() throws Exception {
        String setup = serviceWorkerUrl("setup?token=" + token);
        String start = serviceWorkerUrl("main?token=" + token);
        String target = serviceWorkerUrl("final?token=" + token);
        phase = "service-worker-setup";
        navigate(first, setup, () -> first.loadUrl(setup));
        boolean controlled = false;
        final long readyEnd = Math.min(deadline, SystemClock.elapsedRealtime() + 12000);
        while (SystemClock.elapsedRealtime() < readyEnd) {
            Object value = new JSONTokener(evaluate("JSON.stringify({ready:window.swReady===true,controlled:!!navigator.serviceWorker.controller})")).nextValue();
            JSONObject state = new JSONObject(String.valueOf(value));
            if (state.optBoolean("ready") && state.optBoolean("controlled")) { controlled = true; break; }
            Thread.sleep(100);
        }
        require(controlled, "Service worker did not control its setup client");
        phase = "service-worker-redirect";
        Map<String, String> headers = new LinkedHashMap<>(); headers.put("X-Probe-Header", "service-worker-token");
        navigate(first, target, () -> first.loadUrl(start, headers));
        String raw = evaluate("JSON.stringify({marker:document.getElementById('sw-final')?.textContent||'',url:location.href})");
        JSONObject finalPage = new JSONObject(String.valueOf(new JSONTokener(raw).nextValue()));
        require(target.equals(finalPage.optString("url"))
            && "service-worker-redirect-final".equals(finalPage.optString("marker")),
            "Service worker redirect did not reach the final fixture page");
        serviceWorkerObservation.put("setupUrl", setup).put("startUrl", start).put("finalUrl", finalPage.getString("url"))
            .put("marker", finalPage.getString("marker")).put("fetchEventSeen", true);
    }
    private String fixtureGet(String path) throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(base + path).openConnection();
        connection.setConnectTimeout(1000); connection.setReadTimeout(1000);
        try {
            require(connection.getResponseCode() == 200, "Fixture control request failed: " + path);
            ByteArrayOutputStream body = new ByteArrayOutputStream();
            byte[] buffer = new byte[128]; int count;
            while ((count = connection.getInputStream().read(buffer)) != -1) body.write(buffer, 0, count);
            return body.toString("UTF-8").trim();
        } finally { connection.disconnect(); }
    }
    private void releaseCancellationGate() throws Exception {
        final long end = Math.min(deadline, SystemClock.elapsedRealtime() + 4000);
        while (SystemClock.elapsedRealtime() < end) {
            String status = fixtureGet("/navigation/gate-status?token=" + token);
            String response = fixtureGet("/navigation/gate-release?token=" + token);
            if (!"unknown".equals(response)) return;
            if (!"pending".equals(status)) return;
            Thread.sleep(50);
        }
        throw new AssertionError("Unable to release held redirect source");
    }
    private String waitForGateResponse() throws Exception {
        final long end = Math.min(deadline, SystemClock.elapsedRealtime() + 5000);
        while (SystemClock.elapsedRealtime() < end) {
            String status = fixtureGet("/navigation/gate-status?token=" + token);
            if ("responded".equals(status) || "disconnected".equals(status)) return status;
            Thread.sleep(50);
        }
        throw new AssertionError("Held redirect source did not complete its response attempt");
    }
    private void runHeaderRedirectCancellationProbe() throws Exception {
        String source = cancellationUrl("/load-header-gated-redirect");
        String replacement = cancellationUrl("/load-header-replacement");
        try {
            phase = "cancellation-source";
            Map<String, String> headers = new LinkedHashMap<>(); headers.put("X-Probe-Header", "pending-redirect");
            ui(() -> first.loadUrl(source, headers));
            final long end = Math.min(deadline, SystemClock.elapsedRealtime() + 4500);
            boolean arrived = false;
            while (SystemClock.elapsedRealtime() < end) {
                if ("arrived".equals(fixtureGet("/navigation/gate-status?token=" + token))) {
                    arrived = true; break;
                }
                Thread.sleep(50);
            }
            require(arrived, "Header redirect source did not reach the holding fixture");
            phase = "cancellation-replacement";
            navigate(first, replacement, () -> { first.stopLoading(); first.loadUrl(replacement); });
        } finally {
            // Always let the held response finish, even when the probe fails.
            releaseCancellationGate();
        }
        String gateResponse = waitForGateResponse();
        Thread.sleep(500);
        AtomicReference<String> current = new AtomicReference<>(), title = new AtomicReference<>();
        ui(() -> { current.set(first.getUrl()); title.set(first.getTitle()); });
        require(replacement.equals(current.get()) && "Header replacement".equals(title.get()),
            "Released stale redirect replaced the app's replacement page");
        cancellationObservation.put("sourceUrl", source).put("replacementUrl", replacement)
            .put("finalUrl", current.get()).put("finalTitle", title.get()).put("gateResponse", gateResponse);
    }
    private void runRedirectStatusProbe() throws Exception {
        for (int status : new int[] {301, 303, 307, 308}) {
            for (String name : new String[] {"xprobe", "xempty"}) {
                phase = "status-" + status + "-" + name;
                String start = statusUrl(name, status, "start");
                String target = statusUrl(name, status, "final");
                Map<String, String> headers = new LinkedHashMap<>();
                headers.put("X-Probe-Header", "status-" + status);
                if ("xempty".equals(name)) {
                    headers.clear();
                    headers.put("X-Empty-Probe", "");
                }
                navigate(first, target, () -> first.loadUrl(start, headers));
                statusObservations.put(new JSONObject().put("case", name).put("status", status)
                    .put("observation", sample(first, target)));
            }
        }
    }
    @Override public void onStart() {
        deadline = SystemClock.elapsedRealtime() + 65000;
        Bundle bundle = new Bundle(); JSONObject output = new JSONObject(); boolean passed = false;
        try {
            require(provider != null && WebView.getCurrentWebViewPackage() != null && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}/?"), "Invalid fixture origin");
            if (base.endsWith("/")) base = base.substring(0, base.length() - 1);
            token = UUID.randomUUID().toString();
            host = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            first = host.webView;
            ui(() -> { first.getSettings().setJavaScriptEnabled(true); if (!statusProbe && !serviceWorkerProbe) sibling = new WebView(host); if (sibling != null) sibling.getSettings().setJavaScriptEnabled(true); });
            if (imageProbe) {
                phase = "image-main";
                Map<String, String> headers = new LinkedHashMap<>(); headers.put("X-Probe-Header", "image-main");
                navigate(first, imageUrl("main"), () -> first.loadUrl(imageUrl("main"), headers));
                imageObservation.put("document", sampleRedirectedImage(imageUrl("main")));
            } else if (cancellationProbe) {
                runHeaderRedirectCancellationProbe();
            } else if (serviceWorkerProbe) {
                runServiceWorkerRedirectProbe();
            } else if (workerProbe) {
                phase = "worker-main";
                Map<String, String> headers = new LinkedHashMap<>(); headers.put("X-Probe-Header", "worker-main");
                navigate(first, workerUrl("main"), () -> first.loadUrl(workerUrl("main"), headers));
                workerObservation.put("document", sampleWorker(workerUrl("main")));
            } else if (statusProbe) {
                runRedirectStatusProbe();
            } else {
                phase = "custom";
                Map<String, String> headers = new LinkedHashMap<>(); headers.put("X-Probe-Header", "original");
                navigate(first, url("custom"), () -> { first.loadUrl(url("custom"), headers); headers.put("X-Probe-Header", "mutated"); headers.put("X-Late-Header", "late"); });
                observations.put("custom", sample(first, url("custom")));
                phase = "sibling"; navigate(sibling, url("sibling"), () -> sibling.loadUrl(url("sibling")));
                observations.put("sibling", sample(sibling, url("sibling")));
                phase = "next"; navigate(first, url("next"), () -> first.loadUrl(url("next")));
                observations.put("next", sample(first, url("next")));
                phase = "redirect";
                Map<String, String> redirectHeaders = new LinkedHashMap<>(); redirectHeaders.put("X-Probe-Header", "redirect-value");
                navigate(first, url("redirect-final"), () -> first.loadUrl(url("redirect"), redirectHeaders));
                observations.put("redirect", sample(first, url("redirect-final")));
                phase = "reload"; navigate(first, url("redirect-final"), first::reload);
                observations.put("reload", sample(first, url("redirect-final")));
            }
            passed = true; output.put("status", "passed");
        } catch (Throwable error) { try { output.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { } }
        finally {
            try { output.put("token", token).put("observations", observations); synchronized (events) { output.put("events", events); }
                if (statusProbe) output.put("statusObservations", statusObservations);
                if (imageProbe) output.put("imageObservation", imageObservation);
                if (workerProbe) output.put("workerObservation", workerObservation);
                if (cancellationProbe) output.put("cancellationObservation", cancellationObservation);
                if (serviceWorkerProbe) output.put("serviceWorkerObservation", serviceWorkerObservation);
                output.put("limitations", cancellationProbe
                    ? "Stop and replacement while an app-header redirect response is held before its 302 only."
                    : serviceWorkerProbe
                    ? "App-directed GET custom-header observation when a controlling service worker synthesizes a same-origin 302 navigation only."
                    : workerProbe
                    ? "App-directed GET header isolation from a same-origin dedicated worker script and redirected fetch only."
                    : imageProbe
                    ? "App-directed GET header isolation on the main document and both same-origin image redirect hops only."
                    : statusProbe
                    ? "Same-origin GET redirects with X-Probe-Header and an empty custom header at 301/303/307/308 only."
                    : "Ordinary custom header GETs only; invalid headers, security restrictions and POST are untested."); } catch (Exception ignored) { }
            if (host != null) try { ui(() -> { if (sibling != null) sibling.destroy(); host.finish(); }); } catch (Exception ignored) { }
            bundle.putString("result", output.toString()); finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, bundle);
        }
    }
}
