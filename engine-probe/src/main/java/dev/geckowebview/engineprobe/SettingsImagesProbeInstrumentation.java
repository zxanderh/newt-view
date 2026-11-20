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

/** Standalone read-only diagnostic of the image settings path. */
public final class SettingsImagesProbeInstrumentation extends Instrumentation {
    static final CountDownLatch DONE = new CountDownLatch(1);
    static volatile JSONObject result;
    static String profile, baseUrl, token;
    private Bundle args;
    @Override public void onCreate(Bundle value) { super.onCreate(value); args = value; start(); }
    @Override public void onStart() {
        Activity activity = null; JSONObject output; boolean recorded = false;
        try {
            baseUrl = args.getString("baseUrl");
            if (baseUrl == null || !baseUrl.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}/?")) throw new IllegalArgumentException("Expected loopback fixture origin");
            if (baseUrl.endsWith("/")) baseUrl = baseUrl.substring(0, baseUrl.length() - 1);
            token = UUID.randomUUID().toString();
            File dir = new File(getTargetContext().getFilesDir(), "settings-images-" + token);
            if (!dir.mkdirs()) throw new IllegalStateException("Cannot create profile");
            profile = dir.getAbsolutePath();
            activity = startActivitySync(new Intent(getTargetContext(), SettingsImagesProbeActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            if (!DONE.await(60, TimeUnit.SECONDS)) throw new IllegalStateException("Settings images probe timed out");
            output = result;
            if (output == null) throw new IllegalStateException("No result");
            recorded = "recorded".equals(output.optString("status"));
        } catch (Throwable error) {
            output = new JSONObject();
            try { output.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        }
        try { output.put("token", token).put("profile", profile)
            .put("limitations", "Focused standalone diagnostic; imagesBlocked is an observation, not Android parity. Verify fixture request counts separately."); } catch (Exception ignored) { }
        if (activity != null) { Activity closing = activity; try { runOnMainSync(closing::finish); } catch (Throwable ignored) { } }
        Bundle bundle = new Bundle(); bundle.putString("result", output.toString());
        finish(recorded ? Activity.RESULT_OK : Activity.RESULT_CANCELED, bundle);
    }
    static synchronized void complete(JSONObject value) { if (result == null) { result = value; DONE.countDown(); } }
}
