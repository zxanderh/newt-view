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
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;

/** Framework-only postUrl observations; request bodies are recorded only as hashes by the fixture. */
public final class ProviderPostInstrumentation extends Instrumentation {
    private static final byte[] BODY = {0, 1, 0x7f, (byte) 0x80, (byte) 0xff, 0x26, 0x3d, 0x0a, 0x0d};
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONArray events = new JSONArray();
    private final JSONObject observations = new JSONObject();
    private final AtomicReference<Throwable> callbackFailure = new AtomicReference<>();
    private String base, provider, token, phase;
    private long deadline;
    private HostActivity host;
    private WebView view;
    @Override public void onCreate(Bundle args) {
        super.onCreate(args); base = args.getString("baseUrl"); provider = args.getString("expectedProvider"); start();
    }
    private static void require(boolean ok, String message) { if (!ok) throw new AssertionError(message); }
    private long remaining(long max) { return Math.max(0, Math.min(max, deadline - SystemClock.elapsedRealtime())); }
    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<Throwable> failure = new AtomicReference<>();
        main.post(() -> { try { action.run(); } catch (Throwable e) { failure.set(e); } finally { done.countDown(); } });
        require(done.await(remaining(8000), TimeUnit.MILLISECONDS), "UI timeout at " + phase);
        if (failure.get() != null) throw new RuntimeException(failure.get());
        if (callbackFailure.get() != null) throw new RuntimeException(callbackFailure.get());
    }
    private String url(String name, String hop) {
        return base + "/post-probe?token=" + token + "&case=" + name + "&hop=" + hop;
    }
    private void navigate(String name) throws Exception {
        phase = name;
        String start = "nonNetwork".equals(name) ? "about:blank" : url(name, "start");
        String target = name.startsWith("redirect") ? url(name, "final") : start;
        byte[] bytes = "empty".equals(name) ? new byte[0] : BODY.clone();
        CountDownLatch done = new CountDownLatch(1);
        ui(() -> {
            view.setWebViewClient(new WebViewClient() {
                @Override public void onPageFinished(WebView source, String address) {
                    try {
                        boolean owner = source == view, onUi = Looper.myLooper() == Looper.getMainLooper();
                        synchronized (events) { events.put(new JSONObject().put("phase", name)
                            .put("url", address == null ? JSONObject.NULL : address).put("owner", owner).put("onUi", onUi)); }
                        if (!owner || !onUi) callbackFailure.compareAndSet(null, new AssertionError("Wrong callback owner/thread"));
                        if (owner && target.equals(address)) done.countDown();
                    } catch (Throwable e) { callbackFailure.compareAndSet(null, e); }
                }
            });
            view.postUrl(start, bytes);
        });
        require(done.await(remaining(12000), TimeUnit.MILLISECONDS), "Navigation timed out at " + name);
        AtomicReference<String> current = new AtomicReference<>();
        ui(() -> current.set(view.getUrl()));
        require(target.equals(current.get()), "Wrong document URL at " + name);
        observations.put(name, current.get());
    }
    @Override public void onStart() {
        deadline = SystemClock.elapsedRealtime() + 80000;
        Bundle bundle = new Bundle(); JSONObject result = new JSONObject(); boolean passed = false;
        try {
            require(provider != null && WebView.getCurrentWebViewPackage() != null && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(base != null && base.matches("(?:http://127\\.0\\.0\\.1|https://localhost):[0-9]{1,5}"), "Invalid fixture origin");
            token = UUID.randomUUID().toString();
            host = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            view = host.webView;
            for (String name : new String[] {"direct", "empty", "redirect301", "redirect302",
                    "redirect303", "redirect307", "redirect308", "nonNetwork"}) navigate(name);
            passed = true; result.put("status", "passed");
        } catch (Throwable e) { try { result.put("status", "failed").put("detail", android.util.Log.getStackTraceString(e)); } catch (Exception ignored) { } }
        finally {
            try { result.put("token", token).put("baseUrl", base).put("observations", observations);
                synchronized (events) { result.put("events", events); }
                result.put("limitations", "Loopback HTTP or fixture-CA HTTPS POST and about:blank only; no history, cancellation or large-stream claim.");
            } catch (Exception ignored) { }
            if (host != null) try { ui(host::finish); } catch (Throwable ignored) { }
            bundle.putString("result", result.toString()); finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, bundle);
        }
    }
}
