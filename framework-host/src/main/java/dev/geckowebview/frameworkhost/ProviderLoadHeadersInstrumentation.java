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
    private final JSONArray events = new JSONArray();
    private final AtomicReference<Throwable> callbackFailure = new AtomicReference<>();
    private String base, provider, token, phase;
    private boolean statusProbe;
    private long deadline;
    private HostActivity host;
    private WebView first, sibling;
    @Override public void onCreate(Bundle args) { super.onCreate(args); base = args.getString("baseUrl"); provider = args.getString("expectedProvider"); statusProbe = Boolean.parseBoolean(args.getString("redirectStatusProbe")); start(); }
    private long remaining(long max) { return Math.max(0, Math.min(max, deadline - SystemClock.elapsedRealtime())); }
    private static void require(boolean test, String message) { if (!test) throw new AssertionError(message); }
    private String url(String name) { return base + "/load-headers?token=" + token + "&case=" + name; }
    private String statusUrl(String name, int status, String hop) {
        return base + "/load-header-status?token=" + token + "&case=" + name + "&status=" + status + "&hop=" + hop;
    }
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
            ui(() -> { first.getSettings().setJavaScriptEnabled(true); if (!statusProbe) sibling = new WebView(host); if (sibling != null) sibling.getSettings().setJavaScriptEnabled(true); });
            if (statusProbe) {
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
                output.put("limitations", statusProbe
                    ? "Same-origin GET redirects with X-Probe-Header and an empty custom header at 301/303/307/308 only."
                    : "Ordinary custom header GETs only; invalid headers, security restrictions and POST are untested."); } catch (Exception ignored) { }
            if (host != null) try { ui(() -> { if (sibling != null) sibling.destroy(); host.finish(); }); } catch (Exception ignored) { }
            bundle.putString("result", output.toString()); finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, bundle);
        }
    }
}
