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

/** Standalone probe; does not change the selected WebView provider. */
public final class CookieProbeInstrumentation extends Instrumentation {
    static final CountDownLatch DONE = new CountDownLatch(1);
    static volatile JSONObject result;
    static String profile, baseUrl, token, phase;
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
            phase = arguments.getString("phase", "seed");
            if (!phase.equals("seed") && !phase.equals("verify")) throw new IllegalArgumentException("Invalid cookie phase");
            token = arguments.getString("token", UUID.randomUUID().toString());
            if (!token.matches("[A-Za-z0-9_-]{1,96}")) throw new IllegalArgumentException("Invalid profile token");
            File dir = new File(getTargetContext().getFilesDir(), "cookie-probe-" + token);
            if (phase.equals("seed") ? !dir.mkdirs() : !dir.isDirectory()) throw new IllegalStateException("Invalid cookie profile for " + phase);
            profile = dir.getAbsolutePath();
            activity = startActivitySync(new Intent(getTargetContext(), CookieProbeActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            if (!DONE.await(60, TimeUnit.SECONDS)) throw new IllegalStateException("Cookie probe timed out");
            output = result;
            if (output == null) throw new IllegalStateException("No cookie result");
            passed = "passed".equals(output.optString("status"));
        } catch (Throwable error) {
            output = new JSONObject();
            try { output.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        }
        try { output.put("token", token).put("profile", profile).put("phase", phase)
            .put("limitations", "First-party diagnostic; only verify phase tests persisted HttpOnly state after process restart. No CHIPS, third-party, flush-failure or Android CookieManager parity claim."); } catch (Exception ignored) { }
        if (activity != null) { Activity closing = activity; try { runOnMainSync(closing::finish); } catch (Throwable ignored) { } }
        Bundle bundle = new Bundle(); bundle.putString("result", output.toString());
        finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, bundle);
    }
    static synchronized void complete(JSONObject value) { if (result == null) { result = value; DONE.countDown(); } }
}
