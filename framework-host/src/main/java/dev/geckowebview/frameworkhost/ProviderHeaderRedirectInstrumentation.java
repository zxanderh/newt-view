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

/** Records supplied request headers across same/cross-origin redirects for paired comparison. */
public final class ProviderHeaderRedirectInstrumentation extends Instrumentation {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONArray events = new JSONArray(), observations = new JSONArray();
    private final AtomicReference<Throwable> callbackError = new AtomicReference<>();
    private String base, provider, token;
    private volatile String phase = "startup";
    private long deadline;
    private HostActivity host;
    private WebView view;
    @Override public void onCreate(Bundle args) { super.onCreate(args); base = args.getString("baseUrl"); provider = args.getString("expectedProvider"); start(); }
    private long remaining(long max) { return Math.max(0, Math.min(max, deadline - SystemClock.elapsedRealtime())); }
    private static void require(boolean value, String message) { if (!value) throw new AssertionError(message); }
    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<Throwable> error = new AtomicReference<>();
        main.post(() -> { try { action.run(); } catch (Throwable failure) { error.set(failure); } finally { done.countDown(); } });
        require(done.await(remaining(8000), TimeUnit.MILLISECONDS), "UI timeout at " + phase);
        if (error.get() != null) throw new RuntimeException(error.get());
        if (callbackError.get() != null) throw new RuntimeException(callbackError.get());
    }
    private String url(String hostBase, String test, String route, String hop) {
        return hostBase + "/header-redirect-study?token=" + token + "&case=" + test + "&route=" + route + "&hop=" + hop;
    }
    private Map<String, String> headers(String name) {
        Map<String, String> all = new LinkedHashMap<>();
        all.put("X-Probe-Header", "custom-" + token);
        all.put("Authorization", "Bearer probe-" + token);
        all.put("Cookie", "probe_redirect=" + token);
        all.put("Referer", "http://referrer.invalid/probe-" + token);
        all.put("User-Agent", "ProbeAgent/" + token);
        if ("combined".equals(name)) return all;
        if ("referersame".equals(name)) { Map<String, String> value = new LinkedHashMap<>(); value.put("Referer", base + "/referrer-path?probe=" + token); return value; }
        if ("accept".equals(name)) { Map<String, String> value = new LinkedHashMap<>(); value.put("Accept", "application/x-probe-" + token); return value; }
        if ("acceptlanguage".equals(name)) { Map<String, String> value = new LinkedHashMap<>(); value.put("Accept-Language", "en-XP, fr;q=0.4"); return value; }
        if ("xsecond".equals(name)) { Map<String, String> value = new LinkedHashMap<>(); value.put("X-Second-Probe", "second-" + token); return value; }
        if ("xempty".equals(name)) { Map<String, String> value = new LinkedHashMap<>(); value.put("X-Empty-Probe", ""); return value; }
        String key;
        switch (name) {
            case "xprobe": key = "X-Probe-Header"; break;
            case "authorization": key = "Authorization"; break;
            case "cookie": key = "Cookie"; break;
            case "referer": key = "Referer"; break;
            case "useragent": key = "User-Agent"; break;
            default: throw new IllegalArgumentException("Unknown case");
        }
        Map<String, String> result = new LinkedHashMap<>(); result.put(key, all.get(key)); return result;
    }
    private void navigate(String test, String route) throws Exception {
        phase = route + ":" + test;
        String cross = base.replace("http://127.0.0.1:", "http://localhost:");
        String start = url(base, test, route, "start");
        String target = url("cross".equals(route) ? cross : base, test, route, "final");
        Map<String, String> requested = headers(test);
        CountDownLatch finished = new CountDownLatch(1);
        ui(() -> {
            view.setWebViewClient(new WebViewClient() {
                @Override public void onPageFinished(WebView source, String address) {
                    try {
                        boolean owner = source == view, onUi = Looper.myLooper() == Looper.getMainLooper();
                        synchronized (events) { events.put(new JSONObject().put("phase", phase).put("kind", "pageFinished")
                            .put("url", address == null ? JSONObject.NULL : address).put("owner", owner).put("onUi", onUi)); }
                        if (!owner || !onUi) callbackError.compareAndSet(null, new AssertionError("Wrong page callback view/thread"));
                        if (owner && target.equals(address)) finished.countDown();
                    } catch (Throwable error) { callbackError.compareAndSet(null, error); }
                }
            });
            view.loadUrl(start, requested);
        });
        long navigationTimeout = observations.length() == 0 ? 25000 : 10000;
        require(finished.await(remaining(navigationTimeout), TimeUnit.MILLISECONDS), "Redirect timed out at " + phase);
        if (callbackError.get() != null) throw new RuntimeException(callbackError.get());
        AtomicReference<String> actual = new AtomicReference<>(), original = new AtomicReference<>();
        ui(() -> { actual.set(view.getUrl()); original.set(view.getOriginalUrl()); });
        require(target.equals(actual.get()), "Unexpected final document at " + phase);
        observations.put(new JSONObject().put("case", test).put("route", route).put("startUrl", start)
            .put("finalUrl", actual.get()).put("originalUrl", original.get() == null ? JSONObject.NULL : original.get())
            .put("suppliedHeaders", new JSONObject(requested)));
    }
    @Override public void onStart() {
        deadline = SystemClock.elapsedRealtime() + 100000;
        Bundle output = new Bundle(); JSONObject result = new JSONObject(); boolean passed = false;
        try {
            require(provider != null && WebView.getCurrentWebViewPackage() != null && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}/?"), "Invalid loopback fixture origin");
            if (base.endsWith("/")) base = base.substring(0, base.length() - 1);
            token = UUID.randomUUID().toString();
            host = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            view = host.webView;
            for (String route : new String[] {"same", "cross"}) {
                for (String test : new String[] {"xprobe", "authorization", "cookie", "referer", "referersame", "useragent", "combined", "accept", "acceptlanguage", "xsecond", "xempty"}) navigate(test, route);
            }
            navigate("combined", "chain");
            navigate("referersame", "chain");
            passed = true; result.put("status", "passed");
        } catch (Throwable error) { try { result.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { } }
        finally {
            try { result.put("studyVersion", 4).put("token", token).put("baseUrl", base).put("observations", observations);
                synchronized (events) { result.put("events", events); }
                result.put("limitations", "Two loopback origins, HTTP GET 302 and specified headers only; no HTTPS or general redirect parity claim."); } catch (Exception ignored) { }
            if (host != null) try { ui(host::finish); } catch (Throwable ignored) { }
            output.putString("result", result.toString()); finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
