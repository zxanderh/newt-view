package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Application;
import android.app.ActivityManager;
import android.content.ComponentName;
import android.content.pm.PackageInfo;
import android.os.Bundle;
import android.os.Process;
import android.os.Looper;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.WebSettings;
import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;
import org.json.JSONArray;

/** A framework-only WebView in a dedicated application process. */
public abstract class SuffixActivity extends Activity {
    private static boolean profileConfigured;
    private static String configuredSuffix;
    private static boolean staticBeforeView;
    private WebView webView;
    private String runId;
    private String phase;
    private String suffix;
    private String provider;
    private boolean lateSuffixRejected;
    private boolean completed;
    private int removedTaskCount;

    protected abstract String profileSuffix();

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        runId = getIntent().getStringExtra("runId");
        phase = getIntent().getStringExtra("phase");
        suffix = profileSuffix();
        try {
            require(safe(runId) && safe(phase), "runId and phase must contain only letters, digits, underscore or hyphen");
            String expected = getIntent().getStringExtra("expectedProvider");
            String url = getIntent().getStringExtra("probeUrl");
            require(expected != null && !expected.isEmpty(), "expectedProvider required");
            if (getIntent().getBooleanExtra("exitProcess", false)) {
                PackageInfo selected = WebView.getCurrentWebViewPackage();
                provider = selected == null ? null : selected.packageName;
                require(expected.equals(provider), "Unexpected selected provider: " + provider);
                ActivityManager manager = (ActivityManager) getSystemService(ACTIVITY_SERVICE);
                if (manager == null) throw new IllegalStateException("ActivityManager unavailable");
                for (ActivityManager.AppTask task : manager.getAppTasks()) {
                    ActivityManager.RecentTaskInfo info = task.getTaskInfo();
                    if (info == null || info.baseIntent == null || info.baseIntent.getComponent() == null)
                        throw new IllegalStateException("Cannot identify app task component");
                    ComponentName component = info.baseIntent.getComponent();
                    if (!getPackageName().equals(component.getPackageName()))
                        throw new IllegalStateException("Unexpected app task package: " + component);
                    String taskProcess = getPackageManager().getActivityInfo(component, 0).processName;
                    if (Application.getProcessName().equals(taskProcess)) {
                        task.finishAndRemoveTask();
                        removedTaskCount++;
                    }
                }
                writeResult("exiting", null);
                Process.killProcess(Process.myPid());
                return;
            }
            require(url != null && (url.startsWith("http://") || url.startsWith("https://")), "HTTP(S) probeUrl required");
            // This must precede provider initialization and construction of any WebView in this process.
            if (!profileConfigured) {
                if (suffix != null) WebView.setDataDirectorySuffix(suffix);
                configuredSuffix = suffix;
                profileConfigured = true;
            } else {
                require(java.util.Objects.equals(suffix, configuredSuffix), "Process already configured with a different suffix");
            }
            PackageInfo selected = WebView.getCurrentWebViewPackage();
            provider = selected == null ? null : selected.packageName;
            require(expected.equals(provider), "Unexpected selected provider: " + provider);
            if (!staticBeforeView) {
                String userAgent = WebSettings.getDefaultUserAgent(this);
                require(userAgent != null && !userAgent.isEmpty(), "Default user agent is empty");
                staticBeforeView = true;
            }
            webView = new WebView(this);
            try {
                WebView.setDataDirectorySuffix("too_late");
            } catch (IllegalStateException expectedFailure) {
                lateSuffixRejected = true;
            }
            require(lateSuffixRejected, "Setting a suffix after WebView initialization was accepted");
            webView.getSettings().setJavaScriptEnabled(true);
            webView.setWebViewClient(new WebViewClient() {
                @Override public void onPageFinished(WebView view, String loadedUrl) {
                    if (!validCallback(view)) return;
                    if (url.equals(loadedUrl)) writeResult("loaded", null);
                }
                @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                    if (!validCallback(view)) return;
                    if (request.isForMainFrame()) writeResult("failed", String.valueOf(error.getDescription()));
                }
            });
            setContentView(webView);
            webView.loadUrl(url);
        } catch (Throwable error) {
            writeResult("failed", android.util.Log.getStackTraceString(error), error);
        }
    }

    private static boolean safe(String value) {
        return value != null && value.matches("[A-Za-z0-9_-]{1,100}");
    }

    private boolean validCallback(WebView view) {
        if (view != webView || Looper.myLooper() != Looper.getMainLooper()) {
            writeResult("failed", "WebView callback identity or thread mismatch");
            return false;
        }
        return true;
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new IllegalArgumentException(message);
    }

    private void writeResult(String status, String error) {
        writeResult(status, error, null);
    }

    private void writeResult(String status, String error, Throwable throwable) {
        if (completed) return;
        completed = true;
        try {
            JSONObject result = new JSONObject().put("status", status).put("runId", runId)
                .put("phase", phase).put("suffix", suffix == null ? JSONObject.NULL : suffix)
                .put("provider", provider == null ? JSONObject.NULL : provider)
                .put("lateSuffixRejected", lateSuffixRejected)
                .put("profileConfigured", profileConfigured)
                .put("staticBeforeView", staticBeforeView)
                .put("webViewCreated", webView != null)
                .put("removedTaskCount", removedTaskCount)
                .put("pid", Process.myPid()).put("uid", Process.myUid())
                .put("process", Application.getProcessName());
            if (error != null) result.put("error", error);
            if (throwable != null) {
                result.put("errorClass", throwable.getClass().getName());
                JSONArray causes = new JSONArray();
                java.util.Set<Throwable> seen = java.util.Collections.newSetFromMap(
                    new java.util.IdentityHashMap<Throwable, Boolean>());
                seen.add(throwable);
                for (Throwable cause = throwable.getCause(); cause != null && seen.add(cause); cause = cause.getCause()) {
                    causes.put(new JSONObject().put("class", cause.getClass().getName())
                        .put("message", cause.getMessage() == null ? JSONObject.NULL : cause.getMessage()));
                }
                result.put("errorCause", causes);
            }
            if ("loaded".equals(status)) addFdAudit(result);
            android.util.Log.i("SuffixActivity", result.toString());
            if (!safe(runId) || !safe(phase)) return;
            File directory = getExternalFilesDir(null);
            if (directory == null) throw new IllegalStateException("External files directory unavailable");
            File target = new File(directory, "suffix-" + runId + "-" + phase + ".json");
            File temporary = new File(directory, target.getName() + ".tmp");
            try (FileOutputStream stream = new FileOutputStream(temporary)) {
                stream.write(result.toString().getBytes(StandardCharsets.UTF_8));
                stream.getFD().sync();
            }
            if (!temporary.renameTo(target)) throw new IllegalStateException("Cannot publish result " + target);
        } catch (Throwable failure) {
            android.util.Log.e("SuffixActivity", "Cannot publish result", failure);
        }
    }

    private void addFdAudit(JSONObject result) {
        try {
            File dataDir = getDataDir().getCanonicalFile();
            result.put("appDataDir", dataDir.getPath());
            File[] descriptors = new File("/proc/self/fd").listFiles();
            if (descriptors == null) throw new IllegalStateException("Cannot list /proc/self/fd");
            JSONArray paths = new JSONArray();
            for (File descriptor : descriptors) {
                try {
                    String target = android.system.Os.readlink(descriptor.getPath());
                    String canonical = new File(target).getCanonicalPath();
                    if (canonical.startsWith(dataDir.getPath() + File.separator)) paths.put(canonical);
                } catch (Exception ignored) {
                    // Descriptors can close between listing and readlink.
                }
            }
            result.put("nativeFdPaths", paths).put("fdAuditStatus", "captured");
        } catch (Exception failure) {
            try {
                result.put("fdAuditStatus", "unavailable").put("fdAuditError", failure.toString());
            } catch (Exception ignored) { }
        }
    }

    @Override protected void onDestroy() {
        if (webView != null) {
            if (webView.getParent() instanceof android.view.ViewGroup)
                ((android.view.ViewGroup) webView.getParent()).removeView(webView);
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }
}
