package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Application;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.Process;
import android.os.SystemClock;
import android.util.Base64;
import android.util.Log;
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

/** Framework-only, dedicated-process fixture for observing real activity transitions. */
public final class ProcessLifecycleActivity extends Activity {
    private static final String TAG = "ProcessLifecycleProbe";
    private static final Object LOCK = new Object();
    private static final JSONArray EVENTS = new JSONArray();
    private static final JSONArray CALLBACKS = new JSONArray();
    private static ProcessLifecycleActivity owner;
    private static int startedCount;
    private final Handler main = new Handler(Looper.getMainLooper());
    private Handler creator;
    private HandlerThread creatorThread;
    private Looper creatorLooper;
    private WebView view;
    private String runId, creatorMode, provider, expectedProvider, error;
    private String status = "running";
    private boolean loaded, titleReceived, resumedLoaded, resumedTitleReceived, foregroundSettled;
    private boolean stopped, resumedAfterStop, createdOnRequestedLooper;
    private String initialUrl, resumedUrl;

    private final Application.ActivityLifecycleCallbacks lifecycle = new Application.ActivityLifecycleCallbacks() {
        @Override public void onActivityCreated(Activity a, Bundle b) { event("created", a); }
        @Override public void onActivityStarted(Activity a) { synchronized (LOCK) { startedCount++; event("started", a); } }
        @Override public void onActivityResumed(Activity a) {
            synchronized (LOCK) {
                event("resumed", a);
                if (a == ProcessLifecycleActivity.this && stopped) {
                    resumedAfterStop = true;
                    if (creator != null) creator.post(() -> {
                        try { view.loadUrl(resumedUrl); } catch (Throwable failure) { fail(failure); }
                    });
                    main.postDelayed(() -> { synchronized (LOCK) {
                        event("foregroundSettled", ProcessLifecycleActivity.this);
                        foregroundSettled = true;
                        maybePass();
                    } }, 2000);
                }
            }
        }
        @Override public void onActivityPaused(Activity a) { event("paused", a); }
        @Override public void onActivityStopped(Activity a) {
            synchronized (LOCK) {
                startedCount--;
                event("stopped", a);
                if (startedCount == 0) {
                    stopped = true;
                    main.postDelayed(() -> { synchronized (LOCK) {
                        if (startedCount == 0) event("backgroundSettled", ProcessLifecycleActivity.this);
                    } }, 2000);
                }
            }
        }
        @Override public void onActivitySaveInstanceState(Activity a, Bundle b) { }
        @Override public void onActivityDestroyed(Activity a) { event("destroyed", a); }
    };

    @Override public void onCreate(Bundle state) {
        runId = getIntent().getStringExtra("runId");
        creatorMode = getIntent().getStringExtra("creatorMode");
        if (creatorMode == null) creatorMode = "main";
        expectedProvider = getIntent().getStringExtra("expectedProvider");
        owner = this;
        getApplication().registerActivityLifecycleCallbacks(lifecycle);
        super.onCreate(state);
        try {
            if (runId == null || !runId.matches("[A-Za-z0-9_-]{1,100}")) throw new IllegalArgumentException("Invalid runId");
            if (expectedProvider == null || expectedProvider.isEmpty()) throw new IllegalArgumentException("expectedProvider required");
            WebView.setDataDirectorySuffix("lifecycle_probe");
            PackageInfo selected = WebView.getCurrentWebViewPackage();
            provider = selected == null ? null : selected.packageName;
            if (!expectedProvider.equals(provider)) throw new IllegalStateException("Unexpected selected provider: " + provider);
            if ("main".equals(creatorMode)) {
                creatorLooper = Looper.getMainLooper();
                creator = main;
            } else if ("background".equals(creatorMode)) {
                creatorThread = new HandlerThread("lifecycle-webview-creator");
                creatorThread.start();
                creatorLooper = creatorThread.getLooper();
                creator = new Handler(creatorLooper);
            } else throw new IllegalArgumentException("Invalid creatorMode");
            event("probeInitialized", this);
            main.postDelayed(() -> { synchronized (LOCK) {
                if (!"passed".equals(status) && error == null) fail(new IllegalStateException("Lifecycle probe timed out"));
            } }, 60000);
            creator.post(this::createView);
        } catch (Throwable failure) { fail(failure); }
    }

    private void createView() {
        try {
            view = new WebView("main".equals(creatorMode) ? this : getApplicationContext());
            createdOnRequestedLooper = Looper.myLooper() == creatorLooper && view.getWebViewLooper() == creatorLooper;
            if (!createdOnRequestedLooper) throw new AssertionError("Unexpected WebView looper");
            if ("main".equals(creatorMode)) setContentView(view);
            view.setWebViewClient(new WebViewClient() {
                @Override public void onPageStarted(WebView v, String url, android.graphics.Bitmap icon) { callback("started", v, url); }
                @Override public void onPageFinished(WebView v, String url) {
                    if (callback("finished", v, url)) synchronized (LOCK) {
                        if (url.equals(initialUrl)) loaded = true;
                        if (url.equals(resumedUrl)) resumedLoaded = true;
                        maybePass();
                    }
                }
                @Override public void onReceivedError(WebView v, WebResourceRequest request, WebResourceError e) {
                    if (callback("error", v, String.valueOf(e.getDescription())) && request.isForMainFrame())
                        fail(new IllegalStateException("Main frame: " + e.getDescription()));
                }
            });
            view.setWebChromeClient(new WebChromeClient() {
                @Override public void onReceivedTitle(WebView v, String title) {
                    if (callback("title", v, title)) synchronized (LOCK) {
                        if ("Lifecycle probe".equals(title)) titleReceived = true;
                        if ("Lifecycle resumed".equals(title)) resumedTitleReceived = true;
                        maybePass();
                    }
                }
            });
            String html = "<!doctype html><title>Lifecycle probe</title><body>Lifecycle probe</body>";
            initialUrl = "data:text/html;base64," + Base64.encodeToString(html.getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
            String resumedHtml = "<!doctype html><title>Lifecycle resumed</title><body>Lifecycle resumed</body>";
            resumedUrl = "data:text/html;base64," + Base64.encodeToString(resumedHtml.getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
            view.loadUrl(initialUrl);
            synchronized (LOCK) { publish(); }
        } catch (Throwable failure) { fail(failure); }
    }

    private boolean callback(String kind, WebView v, String value) {
        synchronized (LOCK) {
            try {
                boolean correct = Looper.myLooper() == creatorLooper && v == view;
                CALLBACKS.put(new JSONObject().put("event", kind).put("value", value)
                        .put("elapsedRealtimeMs", SystemClock.elapsedRealtime()).put("onCreatorLooper", correct)
                        .put("thread", Thread.currentThread().getName()));
                if (!correct) { fail(new AssertionError("Callback on wrong looper or view: " + kind)); return false; }
                publish();
                return true;
            } catch (Throwable failure) { fail(failure); return false; }
        }
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        String action = intent.getAction();
        event("intent:" + action, this);
        if ("backgroundProbe".equals(action)) {
            Intent home = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(home);
        } else if ("companionProbe".equals(action)) {
            startActivity(new Intent(this, LifecycleCompanionActivity.class));
        }
    }

    static void companionEvent(String name, Activity activity) { if (owner != null) owner.event(name, activity); }

    private void event(String name, Activity activity) {
        synchronized (LOCK) {
            try {
                EVENTS.put(new JSONObject().put("event", name).put("activity", activity.getClass().getSimpleName())
                        .put("startedCount", startedCount).put("elapsedRealtimeMs", SystemClock.elapsedRealtime()));
                publish();
            } catch (Throwable failure) { Log.e(TAG, "Cannot record event", failure); }
        }
    }

    private void maybePass() {
        if (loaded && titleReceived && resumedLoaded && resumedTitleReceived && foregroundSettled && error == null)
            status = "passed";
        publish();
    }

    private void fail(Throwable failure) {
        synchronized (LOCK) { error = Log.getStackTraceString(failure); status = "failed"; publish(); }
    }

    private void publish() {
        synchronized (LOCK) {
            if (runId == null || !runId.matches("[A-Za-z0-9_-]{1,100}")) return;
            try {
                JSONObject result = new JSONObject().put("runId", runId).put("status", status)
                        .put("pid", Process.myPid()).put("process", Application.getProcessName())
                        .put("creatorMode", creatorMode).put("provider", provider).put("expectedProvider", expectedProvider)
                        .put("createdOnRequestedLooper", createdOnRequestedLooper).put("loaded", loaded)
                        .put("titleReceived", titleReceived).put("initialLoaded", loaded)
                        .put("initialTitleReceived", titleReceived).put("resumedLoaded", resumedLoaded)
                        .put("resumedTitleReceived", resumedTitleReceived).put("foregroundSettled", foregroundSettled)
                        .put("stopped", stopped).put("resumedAfterStop", resumedAfterStop)
                        .put("startedCount", startedCount).put("events", EVENTS).put("callbacks", CALLBACKS)
                        .put("exception", error == null ? JSONObject.NULL : error);
                File dir = getExternalFilesDir(null);
                if (dir == null) throw new IllegalStateException("External files directory unavailable");
                File target = new File(dir, "lifecycle-" + runId + ".json");
                File temp = new File(dir, target.getName() + ".tmp");
                try (FileOutputStream out = new FileOutputStream(temp)) {
                    out.write(result.toString().getBytes(StandardCharsets.UTF_8));
                    out.getFD().sync();
                }
                if (!temp.renameTo(target)) throw new IllegalStateException("Cannot publish " + target);
                Log.i(TAG, result.toString());
            } catch (Throwable failure) { Log.e(TAG, "Cannot publish result", failure); }
        }
    }
}
