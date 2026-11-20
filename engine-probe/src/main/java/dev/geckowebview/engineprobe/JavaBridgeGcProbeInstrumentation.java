package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.json.JSONObject;

public final class JavaBridgeGcProbeInstrumentation extends Instrumentation {
    static final CountDownLatch DONE = new CountDownLatch(1);
    static volatile JSONObject result;
    static String profile;
    @Override public void onCreate(Bundle args) { super.onCreate(args); start(); }
    @Override public void onStart() {
        Activity activity = null; JSONObject output; boolean passed = false;
        try {
            File dir = new File(getTargetContext().getFilesDir(), "bridge-gc-" + UUID.randomUUID());
            if (!dir.mkdirs()) throw new IllegalStateException("Cannot create fresh profile");
            Files.write(new File(dir, "user.js").toPath(),
                "user_pref(\"geckoview.bridge_gc_probe.enabled\", true);\n".getBytes(StandardCharsets.UTF_8));
            profile = dir.getAbsolutePath();
            activity = startActivitySync(new Intent(getTargetContext(), JavaBridgeGcProbeActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            if (!DONE.await(60, TimeUnit.SECONDS)) throw new IllegalStateException("GC probe timed out");
            output = result;
            if (output == null) throw new IllegalStateException("Missing result");
            passed = "passed".equals(output.optString("status"));
        } catch (Throwable error) { output = new JSONObject(); try { output.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { } }
        try { output.put("profile", profile).put("limitations", "Opt-in diagnostic of weak cross-compartment references; no production retention or full JavaScriptInterface GC contract established."); } catch (Exception ignored) { }
        if (activity != null) { Activity closing = activity; try { runOnMainSync(closing::finish); } catch (Throwable ignored) { } }
        Bundle bundle = new Bundle(); bundle.putString("result", output.toString());
        finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, bundle);
    }
    static synchronized void complete(JSONObject value) { if (result == null) { result = value; DONE.countDown(); } }
}
