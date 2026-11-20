package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.SystemClock;
import org.json.JSONObject;
import java.io.File;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** Isolated diagnostic for a prompt-based synchronous return, not a WebView bridge. */
public final class JavaBridgeFeasibilityInstrumentation extends Instrumentation {
    static final CountDownLatch DONE = new CountDownLatch(1);
    static volatile JSONObject result;
    static String nonce;
    static String profile;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        start();
    }

    @Override public void onStart() {
        Activity activity = null;
        JSONObject output;
        boolean passed = false;
        try {
            nonce = UUID.randomUUID().toString();
            File dir = new File(getTargetContext().getFilesDir(), "java-bridge-probe-" + nonce);
            if (!dir.mkdirs()) throw new IllegalStateException("Cannot create fresh profile");
            profile = dir.getAbsolutePath();
            Intent intent = new Intent(getTargetContext(), JavaBridgeFeasibilityActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            activity = startActivitySync(intent);
            if (!DONE.await(60, TimeUnit.SECONDS)) throw new IllegalStateException("Probe timed out after 60 seconds");
            output = result;
            if (output == null) throw new IllegalStateException("Probe completed without result");
            passed = "passed".equals(output.optString("status"));
        } catch (Throwable error) {
            output = new JSONObject();
            try {
                output.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error));
            } catch (Exception ignored) { }
        }
        try {
            output.put("limitations", "Diagnostic prompt/modal transport only; no Android addJavascriptInterface compatibility, secure injection, frame coverage, or lifecycle guarantee is established.");
            output.put("profile", profile);
            output.put("completedElapsedRealtimeMs", SystemClock.elapsedRealtime());
        } catch (Exception ignored) { }
        if (activity != null) {
            Activity closing = activity;
            try { runOnMainSync(closing::finish); } catch (Throwable ignored) { }
        }
        Bundle bundle = new Bundle();
        bundle.putString("result", output.toString());
        finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, bundle);
    }

    static synchronized void complete(JSONObject value) {
        if (result == null) {
            result = value;
            DONE.countDown();
        }
    }
}
