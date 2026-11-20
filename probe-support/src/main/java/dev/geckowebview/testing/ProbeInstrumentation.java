package dev.geckowebview.testing;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import org.json.JSONObject;
import java.io.File;
import java.nio.file.Files;
import java.nio.charset.StandardCharsets;

/** Reads only its own app's result, so the runner never requires root or run-as. */
public final class ProbeInstrumentation extends Instrumentation {
    private String activityName;
    private String probeUrl;
    private long holdMs;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        activityName = args.getString("activity");
        probeUrl = args.getString("probeUrl");
        try {
            holdMs = Math.max(0, Math.min(600_000, Long.parseLong(args.getString("holdMs", "0"))));
        } catch (NumberFormatException ignored) {
            holdMs = 0;
        }
        start();
    }

    @Override public void onStart() {
        Activity activity = null;
        Bundle output = new Bundle();
        JSONObject result = new JSONObject();
        boolean passed = false;
        try {
            File path = new File(getTargetContext().getFilesDir(), "probe-result.json");
            Files.deleteIfExists(path.toPath());
            String packageName = getTargetContext().getPackageName();
            String className = activityName.indexOf('.') >= 0 ? activityName : packageName + "." + activityName;
            Intent launch = new Intent().setClassName(packageName, className)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            if (probeUrl != null) launch.putExtra("probeUrl", probeUrl);
            activity = startActivitySync(launch);
            for (int attempt = 0; attempt < 50; attempt++) {
                if (path.exists()) {
                    try {
                        JSONObject current = new JSONObject(new String(Files.readAllBytes(path.toPath()), StandardCharsets.UTF_8));
                        if (!"starting".equals(current.optString("status"))) {
                            result = current;
                            break;
                        }
                    } catch (org.json.JSONException ignored) { }
                }
                Thread.sleep(1000);
            }
            if (!result.has("status")) {
                result.put("status", "failed").put("detail", "No completed engine result within 50 seconds");
            }
            passed = "passed".equals(result.optString("status"));
            if (passed && holdMs > 0) Thread.sleep(holdMs);
        } catch (Throwable error) {
            try {
                result.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error));
            } catch (org.json.JSONException ignored) { }
        } finally {
            if (activity != null) {
                Activity closing = activity;
                try { runOnMainSync(closing::finish); } catch (Throwable ignored) { }
            }
            output.putString("result", result.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
