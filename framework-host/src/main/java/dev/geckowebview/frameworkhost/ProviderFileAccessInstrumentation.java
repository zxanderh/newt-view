package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;

/** Stock-first probe of app-directed file access and relative file resources. */
public final class ProviderFileAccessInstrumentation extends Instrumentation {
    private static final byte[] PNG = hex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
        + "0000000b49444154789c636000020000050001a5f645400000000049454e44ae426082");
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONArray callbacks = new JSONArray();
    private HostActivity activity;
    private WebView view;
    private String provider;
    private volatile String phase = "startup";
    private boolean ordinaryFileActive;
    private long deadline;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        provider = args.getString("expectedProvider");
        ordinaryFileActive = "true".equals(args.getString("ordinaryFileActive"));
        start();
    }

    private static byte[] hex(String value) {
        byte[] data = new byte[value.length() / 2];
        for (int i = 0; i < data.length; i++) data[i] = (byte) Integer.parseInt(value.substring(i * 2, i * 2 + 2), 16);
        return data;
    }

    private long remaining(long cap) { return Math.max(0, Math.min(cap, deadline - SystemClock.elapsedRealtime())); }
    private static void require(boolean ok, String message) { if (!ok) throw new AssertionError(message); }

    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<Throwable> failure = new AtomicReference<>();
        main.post(() -> { try { action.run(); } catch (Throwable error) { failure.set(error); } finally { done.countDown(); } });
        require(done.await(remaining(8000), TimeUnit.MILLISECONDS), "UI timeout: " + phase);
        if (failure.get() != null) throw new RuntimeException(failure.get());
    }

    private void startFreshView() throws Exception {
        if (activity != null) {
            ui(activity::finish);
            activity = null;
        }
        activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        view = activity.webView;
        ui(() -> view.getSettings().setJavaScriptEnabled(true));
    }

    private void record(String kind, WebView actual, String url) {
        try {
            synchronized (callbacks) {
                callbacks.put(new JSONObject().put("phase", phase).put("kind", kind)
                    .put("url", url == null ? JSONObject.NULL : url).put("owner", actual == view)
                    .put("onUi", Looper.myLooper() == Looper.getMainLooper()));
            }
        } catch (Throwable ignored) { }
    }

    private JSONObject accessSetting(boolean enabled) throws Exception {
        JSONObject observation = new JSONObject();
        ui(() -> {
            try {
                WebSettings settings = view.getSettings();
                try { observation.put("before", settings.getAllowFileAccess()); }
                catch (Throwable error) { observation.put("getterError", error.toString()); }
                try { settings.setAllowFileAccess(enabled); observation.put("setter", "returned"); }
                catch (Throwable error) { observation.put("setterError", error.toString()); }
                try { observation.put("after", settings.getAllowFileAccess()); }
                catch (Throwable error) { observation.put("afterGetterError", error.toString()); }
            } catch (Exception error) { throw new RuntimeException(error); }
        });
        return observation;
    }

    private JSONObject loadFile(String label, String uri) throws Exception {
        phase = label;
        CountDownLatch finished = new CountDownLatch(1);
        AtomicReference<String> callbackUrl = new AtomicReference<>();
        ui(() -> {
            view.setWebViewClient(new WebViewClient() {
                @Override public void onPageStarted(WebView actual, String url, android.graphics.Bitmap icon) {
                    record("pageStarted", actual, url);
                }
                @Override public void onPageFinished(WebView actual, String url) {
                    record("pageFinished", actual, url); callbackUrl.set(url); finished.countDown();
                }
                @Override public void onReceivedError(WebView actual, android.webkit.WebResourceRequest request,
                        android.webkit.WebResourceError error) {
                    if (request.isForMainFrame()) {
                        record("pageError:" + error.getErrorCode(), actual, request.getUrl().toString());
                    }
                }
            });
            view.loadUrl(uri);
        });
        boolean completed = finished.await(remaining(9000), TimeUnit.MILLISECONDS);
        JSONObject result = new JSONObject().put("inputUrl", uri).put("navigationCompleted", completed)
            .put("callbackUrl", callbackUrl.get() == null ? JSONObject.NULL : callbackUrl.get());
        CountDownLatch evaluated = new CountDownLatch(1);
        AtomicReference<String> raw = new AtomicReference<>(), current = new AtomicReference<>(), original = new AtomicReference<>();
        ui(() -> {
            current.set(view.getUrl()); original.set(view.getOriginalUrl());
            view.evaluateJavascript("JSON.stringify({href:location.href,origin:location.origin,url:document.URL,"
                + "text:document.body?.textContent||'',imageComplete:!!document.getElementById('relative')?.complete,"
                + "imageNaturalWidth:document.getElementById('relative')?.naturalWidth||0,"
                + "scriptMarker:window.fileActiveMarker||null,"
                + "computedColor:document.getElementById('styleProbe')?getComputedStyle(document.getElementById('styleProbe')).color:null})", value -> {
                    raw.set(value); evaluated.countDown();
                });
        });
        if (evaluated.await(remaining(5000), TimeUnit.MILLISECONDS) && raw.get() != null) {
            Object decoded = new JSONTokener(raw.get()).nextValue();
            result.put("document", decoded instanceof String ? new JSONObject((String) decoded) : decoded);
        } else result.put("document", JSONObject.NULL).put("evaluationCompleted", false);
        return result.put("url", current.get() == null ? JSONObject.NULL : current.get())
            .put("originalUrl", original.get() == null ? JSONObject.NULL : original.get());
    }

    private static void write(File file, byte[] contents) throws Exception {
        try (FileOutputStream output = new FileOutputStream(file)) { output.write(contents); }
    }

    @Override public void onStart() {
        deadline = SystemClock.elapsedRealtime() + 50000;
        Bundle output = new Bundle();
        JSONObject result = new JSONObject();
        boolean passed = false;
        File fixture = null;
        try {
            require(provider != null && WebView.getCurrentWebViewPackage() != null
                && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            result.put("targetSdk", getTargetContext().getApplicationInfo().targetSdkVersion);
            fixture = new File(getTargetContext().getCacheDir(), "file-access-probe-" + UUID.randomUUID());
            require(fixture.mkdirs(), "Unable to create fixture directory");
            byte[] page = ("<!doctype html><meta charset='utf-8'>"
                + "<p id='unicode'>app file access 世界</p><img id='relative' src='relative.png'>")
                .getBytes(StandardCharsets.UTF_8);
            write(new File(fixture, "index.html"), page);
            File after = new File(fixture, "after.html");
            write(after, "<!doctype html><meta charset='utf-8'><p>new file sentinel 世界</p>"
                .getBytes(StandardCharsets.UTF_8));
            write(new File(fixture, "relative.png"), PNG);
            String activePage = "<!doctype html><meta charset='utf-8'><link rel='stylesheet' href='active.css'>"
                + "<p id='styleProbe'>ordinary file active resources 世界</p><script src='active.js'></script>";
            write(new File(fixture, "active.html"), activePage.getBytes(StandardCharsets.UTF_8));
            write(new File(fixture, "active.js"), "window.fileActiveMarker='ordinary file classic script';"
                .getBytes(StandardCharsets.UTF_8));
            write(new File(fixture, "active.css"), "#styleProbe{color:rgb(17,34,51)}"
                .getBytes(StandardCharsets.UTF_8));
            String uri = Uri.fromFile(new File(fixture, "index.html")).toString();

            startFreshView();
            phase = "fileDefault";
            result.put("fileDefault", accessSetting(false));
            result.put("fileDisabled", loadFile("fileDisabled", uri));

            startFreshView();
            phase = "fileEnabled";
            result.put("fileEnabledSetting", accessSetting(true));
            result.put("fileEnabled", loadFile("fileEnabled", uri));

            phase = "fileDisabledAgain";
            result.put("fileDisabledAgainSetting", accessSetting(false));
            result.put("fileDisabledAgain", loadFile("fileDisabledAgain", Uri.fromFile(after).toString()));
            if (ordinaryFileActive) {
                startFreshView();
                result.put("fileActiveSetting", accessSetting(true));
                result.put("fileActive", loadFile("fileActive", Uri.fromFile(new File(fixture, "active.html")).toString()));
                startFreshView();
                result.put("fileActiveDisabledSetting", accessSetting(false));
                result.put("fileActiveDisabled", loadFile("fileActiveDisabled", Uri.fromFile(new File(fixture, "active.html")).toString()));
            }
            result.put("fixtureUri", uri).put("status", "passed");
            passed = true;
        } catch (Throwable error) {
            try { result.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); }
            catch (Exception ignored) { }
        } finally {
            if (activity != null) try { ui(activity::finish); } catch (Throwable ignored) { }
            if (fixture != null) {
                new File(fixture, "index.html").delete();
                new File(fixture, "after.html").delete();
                new File(fixture, "relative.png").delete();
                new File(fixture, "active.html").delete();
                new File(fixture, "active.js").delete();
                new File(fixture, "active.css").delete();
                boolean removed = fixture.delete();
                passed &= removed;
                try {
                    result.put("fixtureRemoved", removed);
                    if (!removed) result.put("status", "failed").put("detail", "Unable to remove file fixture");
                } catch (Exception ignored) { }
            }
            try { synchronized (callbacks) { result.put("callbacks", callbacks); } }
            catch (Exception ignored) { }
            output.putString("result", result.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }

}
