package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import java.io.File;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.json.JSONObject;

/** Runs a WAL checkpoint fault in a newly created app-private profile. */
public final class CookieFlushFaultInstrumentation extends Instrumentation {
    private static final CountDownLatch DONE = new CountDownLatch(1);
    private static volatile JSONObject result;
    static String profile, baseUrl, token;
    private Bundle arguments;

    @Override public void onCreate(Bundle args) { super.onCreate(args); arguments = args; start(); }
    @Override public void onStart() {
        Activity activity = null;
        JSONObject output;
        boolean passed = false;
        try {
            baseUrl = arguments.getString("baseUrl");
            if (baseUrl == null || !baseUrl.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}/?"))
                throw new IllegalArgumentException("Expected loopback fixture origin");
            if (baseUrl.endsWith("/")) baseUrl = baseUrl.substring(0, baseUrl.length() - 1);
            token = UUID.randomUUID().toString();
            File dir = new File(getTargetContext().getFilesDir(), "cookie-flush-fault-" + token);
            if (!dir.mkdirs()) throw new IllegalStateException("Cannot create fresh probe profile");
            profile = dir.getAbsolutePath();
            activity = startActivitySync(new Intent(getTargetContext(), CookieFlushFaultActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            if (!DONE.await(65, TimeUnit.SECONDS)) throw new IllegalStateException("Fault probe timed out");
            output = result;
            if (output == null) throw new IllegalStateException("Fault probe returned no result");
            passed = "passed".equals(output.optString("status"));
        } catch (Throwable error) {
            output = new JSONObject();
            try { output.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        }
        try { output.put("profile", profile).put("token", token)
            .put("limitations", "Fresh-profile WAL checkpoint conflict only; no simulated OS crash or earlier persistent write failure."); }
        catch (Exception ignored) { }
        if (activity != null) {
            Activity closing = activity;
            try { runOnMainSync(closing::finish); } catch (Throwable ignored) { }
        }
        Bundle bundle = new Bundle();
        bundle.putString("result", output.toString());
        finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, bundle);
    }

    static synchronized void complete(JSONObject value) {
        if (result == null) { result = value; DONE.countDown(); }
    }
}
