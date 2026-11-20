package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import org.json.JSONObject;
import java.io.File;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** Standalone GeckoView diagnostic; never selects a system WebView provider. */
public final class InterceptionFeasibilityInstrumentation extends Instrumentation {
    static final CountDownLatch DONE = new CountDownLatch(1);
    static volatile JSONObject result;
    static String nonce, profile, baseUrl;
    private Bundle arguments;
    @Override public void onCreate(Bundle args) { super.onCreate(args); arguments = args; start(); }
    @Override public void onStart() {
        Activity activity = null;
        JSONObject output;
        boolean passed = false;
        try {
            nonce = UUID.randomUUID().toString();
            baseUrl = arguments.getString("baseUrl");
            if (baseUrl == null || !baseUrl.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}/?"))
                throw new IllegalArgumentException("baseUrl must be the local HTTP fixture origin");
            if (baseUrl.endsWith("/")) baseUrl = baseUrl.substring(0, baseUrl.length() - 1);
            File dir = new File(getTargetContext().getFilesDir(), "interception-probe-" + nonce);
            if (!dir.mkdirs()) throw new IllegalStateException("Cannot create fresh profile");
            profile = dir.getAbsolutePath();
            activity = startActivitySync(new Intent(getTargetContext(), InterceptionFeasibilityActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            if (!DONE.await(60, TimeUnit.SECONDS)) throw new IllegalStateException("Probe timed out after 60 seconds");
            output = result;
            if (output == null) throw new IllegalStateException("Probe completed without result");
            passed = "passed".equals(output.optString("status"));
        } catch (Throwable error) {
            output = new JSONObject();
            try { output.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        }
        try {
            output.put("profile", profile).put("token", nonce)
                .put("limitations", "Diagnostic only: ASCII responses buffered; binary uses a finite async pipe and demand-driven chunks. Does not establish framework interception or general cancellation semantics; verify server counters separately.");
        } catch (Exception ignored) { }
        if (activity != null) { Activity closing = activity; try { runOnMainSync(closing::finish); } catch (Throwable ignored) { } }
        Bundle bundle = new Bundle(); bundle.putString("result", output.toString());
        finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, bundle);
    }
    static synchronized void complete(JSONObject value) {
        if (result == null) { result = value; DONE.countDown(); }
    }
}
