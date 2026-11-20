package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Application;
import android.content.Context;
import android.content.pm.PackageInfo;
import android.os.Bundle;
import android.os.Looper;
import android.os.Process;
import android.system.Os;
import android.system.StructStat;
import android.util.Log;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import org.json.JSONObject;

/** Exercises recovery from a profile directory failure before native runtime creation. */
public final class PrestartFailureActivity extends Activity {
    private static final String TAG = "PrestartFailure";
    private String runId, suffix, provider, url, failureClass, failureStack;
    private boolean injectionApplicable, failureCaught, repairedOnlyOwnFile, secondViewCreated;
    private boolean callbackOnUiThread, callbackHostIdentity, completed;
    private int firstAttemptPid, retryPid;
    private File obstruction;
    private StructStat obstructionStat;
    private WebView webView;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        runId = getIntent().getStringExtra("runId");
        String expected = getIntent().getStringExtra("expectedProvider");
        url = getIntent().getStringExtra("probeUrl");
        try {
            require(runId != null && runId.matches("[A-Za-z0-9_-]{1,80}"), "Invalid runId");
            require(expected != null && !expected.isEmpty(), "expectedProvider required");
            require(url != null && (url.startsWith("http://") || url.startsWith("https://")), "HTTP(S) probeUrl required");
            suffix = "prestart-" + runId;
            WebView.setDataDirectorySuffix(suffix);
            PackageInfo selected = WebView.getCurrentWebViewPackage();
            provider = selected == null ? null : selected.packageName;
            require(expected.equals(provider), "Unexpected selected provider: " + provider);
            injectionApplicable = "com.android.webview".equals(provider);
            Log.i(TAG, "Before construction: runId=" + runId + " suffix=" + suffix
                + " provider=" + provider + " pid=" + Process.myPid());
            if (injectionApplicable) {
                obstruction = new File(getDir("geckoview_profiles", Context.MODE_PRIVATE), hash(suffix));
                require(obstruction.createNewFile(), "Profile obstruction already exists: " + obstruction);
                obstructionStat = Os.lstat(obstruction.getPath());
                firstAttemptPid = Process.myPid();
                try {
                    WebView unexpected = new WebView(this);
                    unexpected.destroy();
                    throw new IllegalStateException("First WebView unexpectedly succeeded");
                } catch (IllegalStateException failure) {
                    failureClass = failure.getClass().getName();
                    failureStack = Log.getStackTraceString(failure);
                    failureCaught = failure.getMessage() != null
                        && failure.getMessage().contains("Cannot create Gecko profile directory");
                    if (!failureCaught) throw failure;
                }
                removeOwnObstruction();
                require(repairedOnlyOwnFile, "Cannot remove own obstruction");
            }
            retryPid = Process.myPid();
            webView = new WebView(this);
            secondViewCreated = injectionApplicable;
            webView.getSettings().setJavaScriptEnabled(true);
            webView.setWebViewClient(new WebViewClient() {
                @Override public void onPageFinished(WebView view, String loadedUrl) {
                    if (!verifyCallback(view)) return;
                    if (url.equals(loadedUrl)) writeResult("loaded", null);
                }
                @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                    if (!verifyCallback(view)) return;
                    if (request.isForMainFrame()) writeResult("failed", String.valueOf(error.getDescription()));
                }
            });
            setContentView(webView);
            webView.loadUrl(url);
        } catch (Throwable failure) {
            Log.e(TAG, "Probe failed", failure);
            writeResult("failed", Log.getStackTraceString(failure));
        } finally {
            try { removeOwnObstruction(); } catch (Throwable failure) { Log.e(TAG, "Cleanup failed", failure); }
        }
    }

    private boolean verifyCallback(WebView view) {
        callbackOnUiThread = Looper.myLooper() == Looper.getMainLooper();
        callbackHostIdentity = view == webView && view.getContext() == this;
        if (!callbackOnUiThread || !callbackHostIdentity) {
            writeResult("failed", "Callback thread or host identity mismatch");
            return false;
        }
        return true;
    }

    private void removeOwnObstruction() throws Exception {
        if (obstructionStat == null) return;
        StructStat current = Os.lstat(obstruction.getPath());
        require(current.st_dev == obstructionStat.st_dev && current.st_ino == obstructionStat.st_ino,
            "Obstruction identity changed; refusing removal");
        require(obstruction.delete(), "Cannot remove obstruction");
        obstructionStat = null;
        repairedOnlyOwnFile = true;
    }

    private static String hash(String value) throws Exception {
        byte[] digest = MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8));
        StringBuilder result = new StringBuilder();
        for (byte b : digest) {
            result.append(Character.forDigit((b >>> 4) & 15, 16));
            result.append(Character.forDigit(b & 15, 16));
        }
        return result.toString();
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new IllegalStateException(message);
    }

    private void writeResult(String status, String error) {
        if (completed) return;
        completed = true;
        try {
            JSONObject result = new JSONObject().put("status", status).put("runId", runId)
                .put("suffix", suffix).put("provider", provider).put("pid", Process.myPid())
                .put("uid", Process.myUid()).put("process", Application.getProcessName())
                .put("firstAttemptPid", firstAttemptPid).put("retryPid", retryPid)
                .put("injectionApplicable", injectionApplicable).put("failureCaught", failureCaught)
                .put("failureClass", failureClass == null ? JSONObject.NULL : failureClass)
                .put("failureStack", failureStack == null ? JSONObject.NULL : failureStack)
                .put("repairedOnlyOwnFile", repairedOnlyOwnFile).put("secondViewCreated", secondViewCreated)
                .put("webViewCreated", webView != null).put("callbackOnUiThread", callbackOnUiThread)
                .put("callbackHostIdentity", callbackHostIdentity);
            if (error != null) result.put("error", error);
            Log.i(TAG, result.toString());
            if (runId == null || !runId.matches("[A-Za-z0-9_-]{1,80}")) return;
            File directory = getExternalFilesDir(null);
            require(directory != null, "External files directory unavailable");
            File target = new File(directory, "prestart-" + runId + ".json");
            File temporary = new File(directory, target.getName() + ".tmp");
            try (FileOutputStream stream = new FileOutputStream(temporary)) {
                stream.write(result.toString().getBytes(StandardCharsets.UTF_8));
                stream.getFD().sync();
            }
            require(temporary.renameTo(target), "Cannot publish result");
        } catch (Throwable failure) { Log.e(TAG, "Cannot publish result", failure); }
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
