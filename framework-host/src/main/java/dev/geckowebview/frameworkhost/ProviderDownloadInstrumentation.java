package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.Looper;
import android.os.SystemClock;
import android.webkit.WebView;
import org.json.JSONArray;
import org.json.JSONObject;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/** Captures the framework DownloadListener contract for one attachment response. */
public final class ProviderDownloadInstrumentation extends Instrumentation {
    private final JSONArray callbacks = new JSONArray();
    private String base, provider, token;
    private HostActivity host;
    private WebView view;
    @Override public void onCreate(Bundle args) {
        super.onCreate(args); base = args.getString("baseUrl"); provider = args.getString("expectedProvider"); start();
    }
    private static void require(boolean ok, String message) { if (!ok) throw new AssertionError(message); }
    @Override public void onStart() {
        long deadline = SystemClock.elapsedRealtime() + 25000;
        Bundle bundle = new Bundle(); JSONObject result = new JSONObject(); boolean passed = false;
        CountDownLatch arrived = new CountDownLatch(1);
        try {
            require(provider != null && WebView.getCurrentWebViewPackage() != null
                && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}"), "Invalid fixture origin");
            token = UUID.randomUUID().toString();
            host = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            view = host.webView;
            AtomicReference<RuntimeException> setupFailure = new AtomicReference<>();
            runOnMainSync(() -> {
                try {
                    view.setDownloadListener((url, userAgent, contentDisposition, mimeType, contentLength) -> {
                        try {
                            callbacks.put(new JSONObject().put("url", url).put("userAgent", userAgent)
                                .put("contentDisposition", contentDisposition).put("mimeType", mimeType)
                                .put("contentLength", contentLength).put("owner", host.webView == view)
                                .put("onUi", Looper.myLooper() == Looper.getMainLooper()));
                        } catch (Exception error) { throw new RuntimeException(error); }
                        arrived.countDown();
                    });
                    view.loadUrl(base + "/download-probe?token=" + token);
                } catch (RuntimeException error) {
                    setupFailure.set(error);
                }
            });
            if (setupFailure.get() != null) throw setupFailure.get();
            require(arrived.await(Math.max(0, deadline - SystemClock.elapsedRealtime()), TimeUnit.MILLISECONDS),
                "DownloadListener timed out");
            // Allow an accidental duplicate callback to arrive before enforcing exactly one.
            SystemClock.sleep(250);
            require(callbacks.length() == 1, "Expected exactly one DownloadListener callback");
            passed = true; result.put("status", "passed");
        } catch (Throwable error) {
            try { result.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); }
            catch (Exception ignored) { }
        } finally {
            try { result.put("token", token).put("baseUrl", base).put("callbacks", callbacks)
                .put("callbackCount", callbacks.length()); } catch (Exception ignored) { }
            if (host != null) try { runOnMainSync(host::finish); } catch (Throwable ignored) { }
            bundle.putString("result", result.toString()); finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, bundle);
        }
    }
}
