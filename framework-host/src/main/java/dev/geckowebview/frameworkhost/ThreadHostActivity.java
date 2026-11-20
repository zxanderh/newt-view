package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Application;
import android.content.pm.PackageInfo;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.Process;
import android.util.Log;
import android.util.Base64;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import org.json.JSONArray;
import org.json.JSONObject;

/** Cold, unattached WebView probe. Register in a dedicated :thread_probe process. */
public final class ThreadHostActivity extends Activity {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Object lock = new Object();
    private final JSONArray callbacks = new JSONArray();
    private HandlerThread thread;
    private Handler creator;
    private Looper chosenLooper;
    private WebView mixedView;
    private final JSONArray mixedCallbacks = new JSONArray();
    private String creatorMode, mixedStatus = "not_requested", mixedException, mixedWebViewLooper;
    private String expectedDataUri, expectedMixedDataUri;
    private boolean mixedRequested, mixedStarted, mixedFinished, mixedTitle;
    private WebView view;
    private String runId, expectedProvider, provider, constructorThread, webViewLooper;
    private boolean createdOnRequestedLooper, finished, title, completed;
    private static final String EXPECTED_TITLE = "Thread contract probe";

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        runId = getIntent().getStringExtra("runId");
        expectedProvider = getIntent().getStringExtra("expectedProvider");
        creatorMode = getIntent().getStringExtra("creatorMode");
        if (creatorMode == null) creatorMode = "background";
        mixedRequested = getIntent().getBooleanExtra("mixedProbe", false);
        try {
            if (runId == null || !runId.matches("[A-Za-z0-9_-]{1,100}")) throw new IllegalArgumentException("Invalid runId");
            if (expectedProvider == null || expectedProvider.isEmpty()) throw new IllegalArgumentException("expectedProvider required");
            // The dedicated process needs its own data directory before provider initialization.
            WebView.setDataDirectorySuffix("thread_probe");
            PackageInfo selected = WebView.getCurrentWebViewPackage();
            provider = selected == null ? null : selected.packageName;
            if (!expectedProvider.equals(provider)) throw new IllegalStateException("Unexpected selected provider: " + provider);
            if ("main".equals(creatorMode)) {
                chosenLooper = Looper.getMainLooper();
                creator = main;
            } else if ("background".equals(creatorMode)) {
                thread = new HandlerThread("webview-creator");
                thread.start();
                chosenLooper = thread.getLooper();
                creator = new Handler(chosenLooper);
            } else throw new IllegalArgumentException("Invalid creatorMode");
            main.postDelayed(() -> complete(new IllegalStateException("Timed out waiting for WebView callbacks")), 30000);
            creator.post(this::runProbe);
        } catch (Throwable error) { complete(error); }
    }

    private void runProbe() {
        try {
            constructorThread = Thread.currentThread().getName();
            view = new WebView(getApplicationContext());
            webViewLooper = describe(view.getWebViewLooper());
            createdOnRequestedLooper = view.getWebViewLooper() == chosenLooper
                    && Looper.myLooper() == chosenLooper;
            if (!createdOnRequestedLooper) throw new AssertionError("WebView Looper differs from creator Looper");
            view.setWebViewClient(new WebViewClient() {
                @Override public void onPageStarted(WebView v, String url, android.graphics.Bitmap icon) { record("started", v, url); }
                @Override public void onPageFinished(WebView v, String url) {
                    if (!record("finished", v, url)) return;
                    if (url.equals(expectedDataUri)) finished = true;
                    maybeComplete();
                }
                @Override public void onReceivedError(WebView v, WebResourceRequest request, WebResourceError error) {
                    if (!record("error", v, String.valueOf(error.getDescription()))) return;
                    if (request.isForMainFrame()) complete(new IllegalStateException("Main frame load error: " + error.getDescription()));
                }
            });
            view.setWebChromeClient(new WebChromeClient() {
                @Override public void onReceivedTitle(WebView v, String value) {
                    if (!record("title", v, value)) return;
                    if (EXPECTED_TITLE.equals(value)) title = true;
                    maybeComplete();
                }
            });
            String html = "<!doctype html><html><head><title>" + EXPECTED_TITLE
                    + "</title></head><body>thread probe</body></html>";
            expectedDataUri = "data:text/html;base64," + Base64.encodeToString(
                    html.getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
            view.loadUrl(expectedDataUri);
        } catch (Throwable error) { complete(error); }
    }

    private boolean record(String kind, WebView callbackView, String value) {
        synchronized (lock) {
            if (completed) return false;
            try {
                boolean same = Looper.myLooper() == chosenLooper;
                callbacks.put(new JSONObject().put("event", kind).put("value", value == null ? JSONObject.NULL : value)
                        .put("thread", Thread.currentThread().getName()).put("looper", describe(Looper.myLooper()))
                        .put("onCreatorLooper", same).put("sameView", callbackView == view));
                if (!same || callbackView != view) {
                    complete(new AssertionError("Callback view or Looper mismatch: " + kind));
                    return false;
                }
                return true;
            } catch (Throwable error) { complete(error); return false; }
        }
    }

    private void maybeComplete() {
        synchronized (lock) {
            if (!finished || !title || completed || mixedStarted) return;
            if (!mixedRequested) { complete(null); return; }
            if (chosenLooper == Looper.getMainLooper()) {
                mixedStatus = "not_applicable";
                complete(null);
                return;
            }
            mixedStarted = true;
            mixedStatus = "running";
            main.post(this::runMixedProbe);
            main.postDelayed(() -> finishMixed("failed", new IllegalStateException("Mixed probe timed out")), 10000);
        }
    }

    private void runMixedProbe() {
        synchronized (lock) { if (completed) return; }
        try {
            mixedView = new WebView(getApplicationContext());
        } catch (Throwable error) { finishMixed("rejected", error); return; }
        try {
            mixedWebViewLooper = describe(mixedView.getWebViewLooper());
            mixedView.setWebViewClient(new WebViewClient() {
                @Override public void onPageStarted(WebView v, String url, android.graphics.Bitmap icon) { recordMixed("started", v, url); }
                @Override public void onPageFinished(WebView v, String url) {
                    if (recordMixed("finished", v, url)) {
                        if (url.equals(expectedMixedDataUri)) mixedFinished = true;
                        maybeFinishMixed();
                    }
                }
                @Override public void onReceivedError(WebView v, WebResourceRequest request, WebResourceError error) {
                    if (recordMixed("error", v, String.valueOf(error.getDescription())) && request.isForMainFrame())
                        finishMixed("failed", new IllegalStateException(String.valueOf(error.getDescription())));
                }
            });
            mixedView.setWebChromeClient(new WebChromeClient() {
                @Override public void onReceivedTitle(WebView v, String value) {
                    if (recordMixed("title", v, value)) {
                        if ("Mixed second view".equals(value)) mixedTitle = true;
                        maybeFinishMixed();
                    }
                }
            });
            String html = "<!doctype html><html><head><title>Mixed second view</title></head><body>mixed</body></html>";
            expectedMixedDataUri = "data:text/html;base64," + Base64.encodeToString(html.getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
            mixedView.loadUrl(expectedMixedDataUri);
        } catch (Throwable error) { finishMixed("failed", error); }
    }

    private boolean recordMixed(String kind, WebView callbackView, String value) {
        synchronized (lock) {
            if (completed || !"running".equals(mixedStatus)) return false;
            try {
                boolean same = Looper.myLooper() == Looper.getMainLooper();
                mixedCallbacks.put(new JSONObject().put("event", kind).put("value", value == null ? JSONObject.NULL : value)
                    .put("thread", Thread.currentThread().getName()).put("looper", describe(Looper.myLooper()))
                    .put("onCreatorLooper", same).put("sameView", callbackView == mixedView));
                if (!same || callbackView != mixedView) {
                    finishMixed("failed", new AssertionError("Mixed callback view or Looper mismatch: " + kind));
                    return false;
                }
                return true;
            } catch (Throwable error) { finishMixed("failed", error); return false; }
        }
    }

    private void maybeFinishMixed() { if (mixedFinished && mixedTitle) finishMixed("passed", null); }

    private void finishMixed(String status, Throwable error) {
        synchronized (lock) {
            if (completed || !"running".equals(mixedStatus)) return;
            mixedStatus = status;
            mixedException = error == null ? null : Log.getStackTraceString(error);
            complete(null);
        }
    }

    private static String describe(Looper looper) {
        return looper == null ? null : looper.toString() + "@" + Integer.toHexString(System.identityHashCode(looper));
    }

    private void complete(Throwable error) {
        synchronized (lock) {
            if (completed) return;
            completed = true;
            try {
                JSONObject result = new JSONObject().put("status", error == null ? "passed" : "failed")
                        .put("runId", runId).put("expectedProvider", expectedProvider)
                        .put("provider", provider == null ? JSONObject.NULL : provider)
                        .put("pid", Process.myPid()).put("process", Application.getProcessName())
                        .put("creatorMode", creatorMode).put("mixedRequested", mixedRequested)
                        .put("mixedStatus", mixedStatus).put("mixedException", mixedException == null ? JSONObject.NULL : mixedException)
                        .put("mixedWebViewLooper", mixedWebViewLooper == null ? JSONObject.NULL : mixedWebViewLooper)
                        .put("mixedCallbacks", mixedCallbacks).put("mixedFinished", mixedFinished).put("mixedTitleReceived", mixedTitle)
                        .put("constructorThread", constructorThread == null ? JSONObject.NULL : constructorThread)
                        .put("creatorLooper", chosenLooper == null ? JSONObject.NULL : describe(chosenLooper))
                        .put("webViewLooper", webViewLooper == null ? JSONObject.NULL : webViewLooper)
                        .put("createdOnRequestedLooper", createdOnRequestedLooper)
                        .put("finished", finished).put("titleReceived", title).put("callbacks", callbacks)
                        .put("exception", error == null ? JSONObject.NULL : Log.getStackTraceString(error));
                if (runId != null && runId.matches("[A-Za-z0-9_-]{1,100}")) {
                    File directory = getExternalFilesDir(null);
                    if (directory == null) throw new IllegalStateException("External files directory unavailable");
                    File target = new File(directory, "thread-" + runId + ".json");
                    File temporary = new File(directory, target.getName() + ".tmp");
                    try (FileOutputStream out = new FileOutputStream(temporary)) {
                        out.write(result.toString().getBytes(StandardCharsets.UTF_8));
                        out.getFD().sync();
                    }
                    if (!temporary.renameTo(target)) throw new IllegalStateException("Cannot publish " + target);
                }
                Log.i("ThreadHostActivity", result.toString());
            } catch (Throwable failure) { Log.e("ThreadHostActivity", "Cannot publish result", failure); }
            if (creator != null) creator.post(() -> {
                try { if (view != null) view.destroy(); }
                catch (Throwable failure) { Log.e("ThreadHostActivity", "Destroy failed", failure); }
                finally { if (thread != null) thread.quitSafely(); }
            });
            main.post(() -> {
                try { if (mixedView != null) mixedView.destroy(); }
                catch (Throwable failure) { Log.e("ThreadHostActivity", "Mixed destroy failed", failure); }
                finish();
            });
        }
    }
}
