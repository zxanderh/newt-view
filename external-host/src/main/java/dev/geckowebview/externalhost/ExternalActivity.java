package dev.geckowebview.externalhost;

import android.app.Activity;
import android.content.Context;
import android.os.Bundle;
import org.json.JSONObject;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;

/** No Gecko classes or services in this app. This approximates provider APK code loading. */
public final class ExternalActivity extends Activity {
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            Context engine = createPackageContext("dev.geckowebview.engineprobe",
                Context.CONTEXT_INCLUDE_CODE | Context.CONTEXT_IGNORE_SECURITY);
            Class<?> entry = engine.getClassLoader().loadClass("dev.geckowebview.engineprobe.EngineEntry");
            entry.getMethod("start", Activity.class, boolean.class).invoke(null, this, true);
        } catch (Throwable error) {
            try {
                JSONObject result = new JSONObject().put("status", "failed")
                    .put("externalHost", true).put("detail", android.util.Log.getStackTraceString(error));
                Files.write(new File(getFilesDir(), "probe-result.json").toPath(),
                    result.toString(2).getBytes(StandardCharsets.UTF_8));
            } catch (Throwable writeError) {
                android.util.Log.e("GeckoProviderProbe", "Cannot persist failure", writeError);
            }
        }
    }
}
