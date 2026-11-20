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

/** Bounded diagnostic for a privileged document-start bridge actor. */
public final class JavaBridgeActorProbeInstrumentation extends Instrumentation {
    private static final CountDownLatch DONE = new CountDownLatch(1);
    private static volatile JSONObject result;
    static String profile, baseUrl, token;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        baseUrl = args.getString("baseUrl");
        start();
    }

    @Override public void onStart() {
        Activity activity = null;
        JSONObject output;
        boolean passed = false;
        try {
            if (baseUrl == null || !baseUrl.startsWith("http://")) throw new IllegalArgumentException("HTTP baseUrl required");
            baseUrl = baseUrl.replaceAll("/+$", "");
            token = UUID.randomUUID().toString().replace("-", "");
            File dir = new File(getTargetContext().getFilesDir(), "java-bridge-actor-" + token);
            if (!dir.mkdirs()) throw new IllegalStateException("Cannot create profile");
            profile = dir.getAbsolutePath();
            activity = startActivitySync(new Intent(getTargetContext(), JavaBridgeActorProbeActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            if (!DONE.await(60, TimeUnit.SECONDS)) throw new IllegalStateException("Actor probe timed out");
            output = result;
            if (output == null) throw new IllegalStateException("No actor probe result");
            passed = "passed".equals(output.optString("status"));
        } catch (Throwable error) {
            output = new JSONObject();
            try { output.put("status", "failed").put("error", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        }
        try { output.put("profile", profile).put("limitations", "Diagnostic fixed add only; no production bridge or lifecycle guarantees."); } catch (Exception ignored) { }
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
