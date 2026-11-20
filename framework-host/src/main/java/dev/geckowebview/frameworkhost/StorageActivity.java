package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Application;
import android.content.pm.PackageInfo;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Process;
import android.os.SystemClock;
import android.util.Log;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebStorage;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import org.json.JSONArray;
import org.json.JSONObject;

/** Runs one storage phase in a process that the controller restarts between phases. */
public final class StorageActivity extends Activity {
    private static final String TAG = "StorageProbe";
    private final JSONArray callbacks = new JSONArray();
    private WebView view;
    private String runId, phase, provider, expectedProvider, probeUrl, usableUrl, profileSuffix, error;
    private String status = "running";
    private boolean singleton, deletedBeforeView, deletedAfterView, phasePassed, usablePassed, probeFinished, usableFinished;
    private String pendingTitle;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        runId = getIntent().getStringExtra("runId");
        phase = getIntent().getStringExtra("phase");
        expectedProvider = getIntent().getStringExtra("expectedProvider");
        probeUrl = getIntent().getStringExtra("probeUrl");
        usableUrl = getIntent().getStringExtra("usableUrl");
        profileSuffix = getIntent().getStringExtra("profileSuffix");
        try {
            require(safe(runId), "Invalid runId");
            require(safe(profileSuffix), "Invalid profileSuffix");
            require("seed".equals(phase) || "verify".equals(phase) || "clear".equals(phase), "Invalid phase");
            require(expectedProvider != null && !expectedProvider.isEmpty(), "expectedProvider required");
            require(http(probeUrl), "HTTP(S) probeUrl required");
            require(!"clear".equals(phase) || http(usableUrl), "HTTP(S) usableUrl required for clear");
            WebView.setDataDirectorySuffix(profileSuffix);
            PackageInfo selected = WebView.getCurrentWebViewPackage();
            provider = selected == null ? null : selected.packageName;
            require(expectedProvider.equals(provider), "Unexpected selected provider: " + provider);
            if ("clear".equals(phase)) {
                WebStorage storage = WebStorage.getInstance();
                singleton = storage != null && storage == WebStorage.getInstance();
                require(singleton, "WebStorage singleton mismatch");
                storage.deleteAllData();
                deletedBeforeView = true;
            }
            view = new WebView(this);
            WebSettings settings = view.getSettings();
            settings.setJavaScriptEnabled(true);
            view.setWebViewClient(new WebViewClient() {
                @Override public void onPageFinished(WebView v, String url) {
                    if (!callback("finished", v, url)) return;
                    if (!phasePassed && probeUrl.equals(url)) probeFinished = true;
                    if (phasePassed && "clear".equals(phase) && usableUrl.equals(url)) usableFinished = true;
                    checkTitle();
                }
                @Override public void onReceivedError(WebView v, WebResourceRequest request, WebResourceError e) {
                    if (callback("error", v, String.valueOf(e.getDescription())) && request.isForMainFrame())
                        fail(new IllegalStateException("Main frame: " + e.getDescription()));
                }
            });
            view.setWebChromeClient(new WebChromeClient() {
                @Override public void onReceivedTitle(WebView v, String title) {
                    if (!callback("title", v, title)) return;
                    pendingTitle = title;
                    checkTitle();
                }
            });
            setContentView(view);
            publish();
            view.loadUrl(probeUrl);
            new Handler(Looper.getMainLooper()).postDelayed(() -> {
                if ("running".equals(status)) fail(new IllegalStateException("Storage probe timed out"));
            }, 60000);
        } catch (Throwable failure) { fail(failure); }
    }

    private void checkTitle() {
        if (!"running".equals(status)) return;
        boolean usable = phasePassed && "clear".equals(phase);
        if (usable ? !usableFinished : !probeFinished) return;
        if (!(usable ? usableUrl : probeUrl).equals(view.getUrl())) return;
        String expectedPhase = usable ? "usable" : phase;
        String prefix = "STORAGE:" + expectedPhase + ":";
        if ((prefix + "PASS").equals(pendingTitle)) {
            if (usable) usablePassed = true;
            else phasePassed = true;
            pendingTitle = null;
            if ("clear".equals(phase) && !usablePassed) {
                WebStorage.getInstance().deleteAllData();
                deletedAfterView = true;
                publish();
                view.loadUrl(usableUrl);
            } else { status = "passed"; publish(); }
        } else if (pendingTitle != null && pendingTitle.startsWith(prefix + "FAIL")) {
            fail(new AssertionError(pendingTitle));
        }
    }

    private boolean callback(String kind, WebView v, String value) {
        try {
            boolean correct = Looper.myLooper() == Looper.getMainLooper() && v == view;
            callbacks.put(new JSONObject().put("event", kind).put("value", value == null ? JSONObject.NULL : value)
                    .put("elapsedRealtimeMs", SystemClock.elapsedRealtime()).put("onMainLooper", correct)
                    .put("thread", Thread.currentThread().getName()));
            if (!correct) { fail(new AssertionError("Callback on wrong looper or view: " + kind)); return false; }
            publish();
            return true;
        } catch (Throwable failure) { fail(failure); return false; }
    }

    private static boolean safe(String s) { return s != null && s.matches("[A-Za-z0-9_-]{1,100}"); }
    private static boolean http(String s) { return s != null && (s.startsWith("http://") || s.startsWith("https://")); }
    private static void require(boolean condition, String message) {
        if (!condition) throw new IllegalArgumentException(message);
    }
    private void fail(Throwable failure) {
        if (!"running".equals(status)) return;
        error = Log.getStackTraceString(failure);
        status = "failed";
        publish();
    }
    private void publish() {
        if (!safe(runId) || !safe(phase)) return;
        try {
            JSONObject result = new JSONObject().put("runId", runId).put("phase", phase).put("status", status)
                    .put("pid", Process.myPid()).put("process", Application.getProcessName())
                    .put("provider", provider == null ? JSONObject.NULL : provider)
                    .put("expectedProvider", expectedProvider == null ? JSONObject.NULL : expectedProvider)
                    .put("profileSuffix", profileSuffix == null ? JSONObject.NULL : profileSuffix)
                    .put("probeFinished", probeFinished).put("usableFinished", usableFinished)
                    .put("singleton", singleton).put("deletedBeforeView", deletedBeforeView)
                    .put("deletedAfterView", deletedAfterView)
                    .put("webViewCreated", view != null).put("phasePassed", phasePassed)
                    .put("usablePassed", usablePassed).put("callbacks", callbacks)
                    .put("exception", error == null ? JSONObject.NULL : error);
            File dir = getExternalFilesDir(null);
            if (dir == null) throw new IllegalStateException("External files directory unavailable");
            File target = new File(dir, "storage-" + runId + "-" + phase + ".json");
            File temp = new File(dir, target.getName() + ".tmp");
            try (FileOutputStream out = new FileOutputStream(temp)) {
                out.write(result.toString().getBytes(StandardCharsets.UTF_8));
                out.getFD().sync();
            }
            if (!temp.renameTo(target)) throw new IllegalStateException("Cannot publish " + target);
            Log.i(TAG, result.toString());
        } catch (Throwable failure) { Log.e(TAG, "Cannot publish result", failure); }
    }
    @Override protected void onDestroy() {
        if (view != null) {
            if (view.getParent() instanceof android.view.ViewGroup)
                ((android.view.ViewGroup) view.getParent()).removeView(view);
            view.destroy();
            view = null;
        }
        super.onDestroy();
    }
}
