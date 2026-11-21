package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.graphics.Bitmap;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;

/** Capture the public loadData and data-base URL contracts without provider APIs. */
public final class ProviderLoadDataInstrumentation extends Instrumentation {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONArray callbacks = new JSONArray();
    private final AtomicReference<Throwable> callbackError = new AtomicReference<>();
    private volatile String phase = "startup";
    private volatile CountDownLatch finished;
    private HostActivity activity;
    private WebView view;
    private String provider;
    @Override public void onCreate(Bundle args) { super.onCreate(args); provider = args.getString("expectedProvider"); start(); }
    private static void require(boolean condition, String message) { if (!condition) throw new AssertionError(message); }
    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<Throwable> error = new AtomicReference<>();
        main.post(() -> { try { action.run(); } catch (Throwable t) { error.set(t); } finally { done.countDown(); } });
        require(done.await(8, TimeUnit.SECONDS), "UI timeout");
        if (error.get() != null) throw new RuntimeException(error.get());
        if (callbackError.get() != null) throw new RuntimeException(callbackError.get());
    }
    private void record(String kind, String url) {
        if ("startup".equals(phase)) return;
        try { synchronized (callbacks) { callbacks.put(new JSONObject().put("phase", phase).put("kind", kind)
            .put("url", url == null ? JSONObject.NULL : url).put("onUi", Looper.myLooper() == Looper.getMainLooper())); } }
        catch (Throwable error) { callbackError.set(error); }
    }
    private JSONObject runCase(String name, Runnable load) throws Exception {
        phase = name; CountDownLatch page = new CountDownLatch(1); finished = page;
        ui(load);
        require(page.await(12, TimeUnit.SECONDS), "Page timeout: " + name);
        AtomicReference<String> raw = new AtomicReference<>(), url = new AtomicReference<>(), original = new AtomicReference<>();
        CountDownLatch evaluated = new CountDownLatch(1);
        ui(() -> { url.set(view.getUrl()); original.set(view.getOriginalUrl());
            view.evaluateJavascript("JSON.stringify({text:document.body.textContent,origin:location.origin,hash:location.hash,characterSet:document.characterSet,href:location.href})", value -> { raw.set(value); evaluated.countDown(); }); });
        require(evaluated.await(8, TimeUnit.SECONDS), "Evaluation timeout: " + name);
        Object decoded = new JSONTokener(raw.get()).nextValue();
        require(decoded instanceof String, "Unexpected JS result: " + raw.get());
        return new JSONObject().put("url", url.get() == null ? JSONObject.NULL : url.get())
            .put("originalUrl", original.get() == null ? JSONObject.NULL : original.get()).put("document", new JSONObject((String) decoded));
    }
    @Override public void onStart() {
        Bundle output = new Bundle(); JSONObject result = new JSONObject(), cases = new JSONObject(); boolean passed = false;
        try {
            require(provider != null && WebView.getCurrentWebViewPackage() != null && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            view = activity.webView;
            ui(() -> { view.getSettings().setJavaScriptEnabled(true); view.setWebViewClient(new WebViewClient() {
                @Override public void onPageStarted(WebView v, String url, Bitmap icon) { record("start", url); }
                @Override public void onPageFinished(WebView v, String url) {
                    record("finish", url);
                    CountDownLatch latch = finished;
                    if (latch != null && url != null && url.startsWith("data:")) latch.countDown();
                }
            }); });
            String encoded = "%3Chtml%3E%3Cbody%3Epercent%3A%25%20hash%3A%23%20plus%3A+%3C%2Fbody%3E%3C%2Fhtml%3E";
            cases.put("percent", runCase("percent", () -> view.loadData(encoded, "text/html", null)));
            cases.put("fragment", runCase("fragment", () -> view.loadData(
                "%3Cbody%3Ebefore-fragment%3C%2Fbody%3E#literal-fragment", "text/html", null)));
            cases.put("multipleHashes", runCase("multipleHashes", () -> view.loadData(
                "%3Cbody%3Ebefore-hashes%3C%2Fbody%3E#first#second", "text/html", null)));
            cases.put("directEncoding", runCase("directEncoding", () -> view.loadData(
                "%3Cbody%3Ecaf%E9%3C%2Fbody%3E", "text/html", "UTF-8")));
            String binary = Base64.encodeToString("<html><body>café 東京</body></html>".getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
            cases.put("base64", runCase("base64", () -> view.loadData(binary, "text/html; charset=utf-8", "base64")));
            cases.put("dataBase", runCase("dataBase", () -> view.loadDataWithBaseURL("data:text/html,ignored", encoded, "text/html", null, "https://history.invalid/ignored")));
            cases.put("dataBaseCharset", runCase("dataBaseCharset", () -> view.loadDataWithBaseURL(
                "data:text/html,ignored", "%3Cbody%3Ecaf%E9%3C%2Fbody%3E", "text/html", "windows-1252", "https://history.invalid/ignored")));
            passed = true;
        } catch (Throwable error) {
            try { result.put("error", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        } finally {
            if (activity != null) try { ui(activity::finish); } catch (Throwable ignored) { }
            try {
                synchronized (callbacks) { result.put("callbacks", callbacks); }
                result.put("cases", cases)
                    .put("targetSdk", getTargetContext().getApplicationInfo().targetSdkVersion)
                    .put("status", passed ? "passed" : "failed");
            } catch (Exception ignored) { }
            output.putString("result", result.toString()); finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
