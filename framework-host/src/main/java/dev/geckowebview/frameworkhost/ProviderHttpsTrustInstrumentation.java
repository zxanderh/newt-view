package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.graphics.Bitmap;
import android.net.http.SslError;
import android.os.Bundle;
import android.webkit.SslErrorHandler;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import org.json.JSONObject;

/** Tests the host APK's localhost trust anchor with an IP outside that domain configuration. */
public final class ProviderHttpsTrustInstrumentation extends Instrumentation {
    private String expectedProvider, base;
    private HostActivity activity;
    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        expectedProvider = args.getString("expectedProvider");
        base = args.getString("httpsBaseUrl");
        start();
    }
    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }
    private JSONObject load(String url) throws Exception {
        CountDownLatch finished = new CountDownLatch(1);
        AtomicInteger starts = new AtomicInteger(), finishes = new AtomicInteger(), ssl = new AtomicInteger(), errors = new AtomicInteger();
        AtomicInteger sslPrimary = new AtomicInteger(-1), mainErrorCode = new AtomicInteger(0);
        runOnMainSync(() -> {
            WebView view = activity.webView;
            view.setWebViewClient(new WebViewClient() {
                @Override public void onPageStarted(WebView v, String u, Bitmap icon) {
                    if (url.equals(u)) starts.incrementAndGet();
                }
                @Override public void onPageFinished(WebView v, String u) {
                    if (url.equals(u)) { finishes.incrementAndGet(); finished.countDown(); }
                }
                @Override public void onReceivedSslError(WebView v, SslErrorHandler handler, SslError error) {
                    if (url.equals(error.getUrl())) {
                        ssl.incrementAndGet(); sslPrimary.set(error.getPrimaryError());
                    }
                    handler.cancel();
                }
                @Override public void onReceivedError(WebView v, WebResourceRequest request, WebResourceError error) {
                    if (request.isForMainFrame() && url.equals(request.getUrl().toString())) {
                        errors.incrementAndGet(); mainErrorCode.set(error.getErrorCode());
                    }
                }
            });
            view.loadUrl(url);
        });
        boolean completed = finished.await(15, TimeUnit.SECONDS);
        return new JSONObject().put("starts", starts.get()).put("finishes", finishes.get())
            .put("sslErrors", ssl.get()).put("sslPrimary", sslPrimary.get()).put("mainErrors", errors.get())
            .put("mainErrorCode", mainErrorCode.get()).put("completed", completed);
    }
    @Override public void onStart() {
        Bundle output = new Bundle(); JSONObject result = new JSONObject(); boolean passed = false;
        String token = UUID.randomUUID().toString().replace("-", "");
        try {
            require(expectedProvider != null && WebView.getCurrentWebViewPackage() != null
                && expectedProvider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(base != null && base.matches("https://localhost:[0-9]{1,5}"), "Invalid TLS fixture");
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            JSONObject trusted = load(base + "/cookie-probe?token=" + token + "trusted");
            result.put("trusted", trusted);
            JSONObject rejected = load(base.replace("localhost", "127.0.0.1") + "/cookie-probe?token=" + token + "rejected");
            result.put("rejected", rejected);
            require(trusted.getInt("starts") == 1 && trusted.getInt("finishes") == 1 && trusted.getInt("sslErrors") == 0 && trusted.getInt("mainErrors") == 0, "Trusted localhost failed");
            require(rejected.getInt("starts") == 0 && rejected.getInt("finishes") == 1
                && rejected.getInt("sslErrors") == 1 && rejected.getInt("sslPrimary") == SslError.SSL_UNTRUSTED
                && rejected.getInt("mainErrors") == 0, "IP TLS control did not report an untrusted certificate");
            passed = true;
        } catch (Throwable error) {
            try { result.put("error", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        } finally {
            if (activity != null) try { runOnMainSync(activity::finish); } catch (Throwable ignored) { }
            try { result.put("token", token).put("status", passed ? "passed" : "failed"); } catch (Exception ignored) { }
            output.putString("result", result.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
