package dev.geckowebview.providerloader;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import org.json.JSONObject;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;

/** Returns only this test package's result; no shell access or root is needed. */
public final class ProviderLoaderInstrumentation extends Instrumentation {
    private Bundle arguments;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        arguments = args;
        start();
    }

    @Override public void onStart() {
        Activity activity = null;
        Bundle output = new Bundle();
        JSONObject result = new JSONObject();
        boolean passed = false;
        try {
            File resultPath = new File(getTargetContext().getFilesDir(), "provider-loader-result.json");
            Files.deleteIfExists(resultPath.toPath());
            String packageName = getTargetContext().getPackageName();
            Intent intent = new Intent().setClassName(packageName,
                "dev.geckowebview.providerloader.ProviderLoaderActivity")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            String providerPackage = arguments.getString("providerPackage");
            String factoryClass = arguments.getString("factoryClass");
            if (providerPackage != null) intent.putExtra("providerPackage", providerPackage);
            if (factoryClass != null) intent.putExtra("factoryClass", factoryClass);
            activity = startActivitySync(intent);
            for (int attempt = 0; attempt < 20; attempt++) {
                if (resultPath.exists()) {
                    try {
                        result = new JSONObject(new String(Files.readAllBytes(resultPath.toPath()),
                            StandardCharsets.UTF_8));
                        break;
                    } catch (org.json.JSONException ignored) { }
                }
                Thread.sleep(250);
            }
            if (!result.has("status")) {
                result.put("status", "failed").put("detail", "Provider loader activity returned no result");
            }
            passed = "passed".equals(result.optString("status"));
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
