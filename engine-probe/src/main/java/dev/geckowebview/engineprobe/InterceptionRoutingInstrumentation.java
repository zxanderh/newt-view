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

/** Isolated routing trace; never changes the selected system WebView. */
public final class InterceptionRoutingInstrumentation extends Instrumentation {
    static final CountDownLatch DONE = new CountDownLatch(1);
    static volatile JSONObject result;
    static String profile, baseUrl, tokenA, tokenB;
    private Bundle arguments;
    @Override public void onCreate(Bundle args) { super.onCreate(args); arguments = args; start(); }
    @Override public void onStart() {
        Activity activity = null;
        JSONObject output;
        boolean passed = false;
        try {
            baseUrl = arguments.getString("baseUrl");
            if (baseUrl == null || !baseUrl.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}/?")) throw new IllegalArgumentException("Expected loopback fixture origin");
            if (baseUrl.endsWith("/")) baseUrl = baseUrl.substring(0, baseUrl.length() - 1);
            String nonce = UUID.randomUUID().toString();
            tokenA = nonce + "-A"; tokenB = nonce + "-B";
            File dir = new File(getTargetContext().getFilesDir(), "routing-probe-" + nonce);
            if (!dir.mkdirs()) throw new IllegalStateException("Cannot create profile");
            profile = dir.getAbsolutePath();
            activity = startActivitySync(new Intent(getTargetContext(), InterceptionRoutingActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            if (!DONE.await(60, TimeUnit.SECONDS)) throw new IllegalStateException("Routing probe timed out");
            output = result;
            if (output == null) throw new IllegalStateException("No result");
            passed = "passed".equals(output.optString("status"));
        } catch (Throwable error) {
            output = new JSONObject();
            try { output.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        }
        try { output.put("tokenA", tokenA).put("tokenB", tokenB).put("profile", profile)
            .put("limitations", "Read-only exact-URL routing diagnostic; metadata is recorded, not asserted equivalent to Android."); } catch (Exception ignored) { }
        if (activity != null) { Activity closing = activity; try { runOnMainSync(closing::finish); } catch (Throwable ignored) { } }
        Bundle bundle = new Bundle(); bundle.putString("result", output.toString());
        finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, bundle);
    }
    static synchronized void complete(JSONObject value) { if (result == null) { result = value; DONE.countDown(); } }
}
