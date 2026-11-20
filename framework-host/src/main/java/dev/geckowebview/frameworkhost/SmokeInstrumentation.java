package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

/** Runs off the UI thread; no AndroidX or engine dependency in this APK. */
public final class SmokeInstrumentation extends Instrumentation {
    private static final long TIMEOUT_SECONDS = 25;
    private String expectedProvider;
    private String baseUrl;
    private HostActivity activity;
    private final JSONArray checks = new JSONArray();

    @Override public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        expectedProvider = arguments.getString("expectedProvider");
        baseUrl = arguments.getString("baseUrl");
        start();
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    private static void await(CountDownLatch latch, String description) throws Exception {
        require(latch.await(TIMEOUT_SECONDS, TimeUnit.SECONDS), "Timed out: " + description);
    }

    private void record(String name, CheckedRunnable action) throws Exception {
        long started = System.nanoTime();
        JSONObject check = new JSONObject().put("name", name);
        try {
            action.run();
            check.put("status", "passed");
        } catch (Throwable error) {
            check.put("status", "failed").put("error", error.toString());
            throw error;
        } finally {
            check.put("durationMs", (System.nanoTime() - started) / 1_000_000);
            checks.put(check);
        }
    }

    private interface CheckedRunnable { void run() throws Exception; }

    private String evaluate(String script) throws Exception {
        AtomicReference<String> value = new AtomicReference<>();
        CountDownLatch done = new CountDownLatch(1);
        runOnMainSync(() -> activity.webView.evaluateJavascript(script, result -> {
            value.set(result);
            done.countDown();
        }));
        await(done, "evaluateJavascript");
        return value.get();
    }

    private void load(String url, WebViewClient client, CountDownLatch loaded) throws Exception {
        runOnMainSync(() -> {
            activity.webView.setWebViewClient(client);
            activity.webView.loadUrl(url);
        });
        await(loaded, "page load " + url);
    }

    public static final class Bridge {
        final AtomicBoolean offMainThread = new AtomicBoolean();
        @JavascriptInterface public int add(int a, int b) {
            offMainThread.set(android.os.Looper.myLooper() != android.os.Looper.getMainLooper());
            return a + b;
        }
        public String hidden() { return "must not be exposed"; }
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        Throwable failure = null;
        try {
            require(baseUrl != null && baseUrl.startsWith("http://127.0.0.1:"), "Missing local fixture URL");
            record("provider_identity", () -> {
                require(WebView.getCurrentWebViewPackage() != null, "No selected provider");
                require(expectedProvider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            });
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            runOnMainSync(() -> activity.webView.getSettings().setJavaScriptEnabled(true));

            record("navigation_and_page_javascript", () -> {
                CountDownLatch loaded = new CountDownLatch(1);
                load(baseUrl + "/page", new WebViewClient() {
                    @Override public void onPageFinished(WebView view, String url) {
                        if (url.equals(baseUrl + "/page")) loaded.countDown();
                    }
                }, loaded);
                require("\"fixture:42\"".equals(evaluate("window.fixture + ':' + (6 * 7)")), "Wrong JS result");
            });

            record("synchronous_java_bridge_and_annotation_boundary", () -> {
                Bridge bridge = new Bridge();
                runOnMainSync(() -> activity.webView.addJavascriptInterface(bridge, "nativeBridge"));
                CountDownLatch loaded = new CountDownLatch(1);
                load(baseUrl + "/page?bridge", new WebViewClient() {
                    @Override public void onPageFinished(WebView view, String url) {
                        if (url.equals(baseUrl + "/page?bridge")) loaded.countDown();
                    }
                }, loaded);
                require("42".equals(evaluate("nativeBridge.add(19, 23)")), "Bridge did not return synchronously");
                require(bridge.offMainThread.get(), "Java bridge executed on UI thread");
                require("\"undefined,undefined\"".equals(evaluate("typeof nativeBridge.hidden + ',' + typeof nativeBridge.getClass")), "Unannotated method exposed");
            });

            record("synthetic_subresource_interception", () -> {
                AtomicBoolean background = new AtomicBoolean();
                CountDownLatch loaded = new CountDownLatch(1);
                load(baseUrl + "/interception", new WebViewClient() {
                    @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                        if (request.getUrl().getPath().equals("/synthetic.js")) {
                            background.set(android.os.Looper.myLooper() != android.os.Looper.getMainLooper());
                            return new WebResourceResponse("application/javascript", "UTF-8",
                                new ByteArrayInputStream("window.intercepted = 73".getBytes(StandardCharsets.UTF_8)));
                        }
                        return null;
                    }
                    @Override public void onPageFinished(WebView view, String url) {
                        if (url.equals(baseUrl + "/interception")) loaded.countDown();
                    }
                }, loaded);
                require("73".equals(evaluate("window.intercepted")), "Synthetic response not executed");
                require(background.get(), "Interception callback executed on UI thread");
            });

            record("native_cookie_http_only_roundtrip", () -> {
                CountDownLatch written = new CountDownLatch(1);
                AtomicBoolean accepted = new AtomicBoolean();
                runOnMainSync(() -> CookieManager.getInstance().setCookie(baseUrl,
                    "provider_contract=roundtrip; Path=/; HttpOnly", value -> {
                        accepted.set(value);
                        written.countDown();
                    }));
                await(written, "cookie write");
                require(accepted.get(), "Cookie write rejected");
                String cookies = CookieManager.getInstance().getCookie(baseUrl);
                require(cookies != null && cookies.contains("provider_contract=roundtrip"), "Native cookie read failed");
                require(!evaluate("document.cookie").contains("provider_contract"), "HttpOnly cookie exposed to JS");
                runOnMainSync(() -> CookieManager.getInstance().setCookie(baseUrl,
                    "provider_contract=; Path=/; Max-Age=0; HttpOnly"));
            });
            result.putString("status", "passed");
        } catch (Throwable error) {
            failure = error;
            result.putString("status", "failed");
            result.putString("error", android.util.Log.getStackTraceString(error));
        } finally {
            if (activity != null) {
                try { runOnMainSync(() -> activity.finish()); } catch (Throwable ignored) { }
            }
            result.putString("checks", checks.toString());
            finish(failure == null ? Activity.RESULT_OK : Activity.RESULT_CANCELED, result);
        }
    }
}

