package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Base64;
import java.nio.charset.StandardCharsets;
import org.json.JSONArray;
import org.json.JSONObject;
import org.mozilla.gecko.EventDispatcher;
import org.mozilla.gecko.util.GeckoBundle;
import org.mozilla.geckoview.GeckoRuntime;
import org.mozilla.geckoview.GeckoRuntimeSettings;
import org.mozilla.geckoview.GeckoSession;
import org.mozilla.geckoview.GeckoView;
import org.mozilla.geckoview.WebViewEmbeddingCapabilities;

/** Uses acknowledged per-session settings updates and a fresh document per image. */
public final class SettingsImagesProbeActivity extends Activity {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final JSONObject observations = new JSONObject();
    private final JSONArray events = new JSONArray();
    private GeckoSession session;
    private GeckoView view;
    private EventDispatcher dispatcher;
    private int phase;
    private String expected;
    private boolean started, finished;
    private long heartbeat;
    private final Runnable tick = new Runnable() {
        @Override public void run() { if (!finished) { heartbeat++; ui.postDelayed(this, 50); } }
    };
    private interface Done { void run() throws Exception; }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            ui.post(tick);
            GeckoRuntime runtime = GeckoRuntime.create(getApplicationContext(), new GeckoRuntimeSettings.Builder()
                .arguments(new String[] {"-profile", SettingsImagesProbeInstrumentation.profile, "-purgecaches"}).build());
            session = new GeckoSession();
            dispatcher = session.getWebViewEventDispatcher();
            session.setProgressDelegate(new GeckoSession.ProgressDelegate() {
                @Override public void onPageStart(GeckoSession s, String url) { started = expected != null && expected.equals(url); }
                @Override public void onPageStop(GeckoSession s, boolean success) {
                    if (!started || finished) return;
                    started = false;
                    if (!success) { fail(new IllegalStateException("Data document load failed")); return; }
                    afterLoad();
                }
            });
            session.setContentDelegate(new GeckoSession.ContentDelegate() {
                @Override public void onCrash(GeckoSession s) { fail(new IllegalStateException("Content crashed")); }
            });
            session.open(runtime);
            view = new GeckoView(this); view.setSession(session); setContentView(view);
            update(true, () -> navigate("a"));
        } catch (Throwable error) { fail(error); }
    }
    private void update(boolean enabled, Done done) {
        GeckoBundle data = new GeckoBundle(); data.putInt("textZoom", 100); data.putBoolean("loadsImages", enabled);
        data.putBoolean("nativeImagePolicy", WebViewEmbeddingCapabilities.hasNativeImageDeferral());
        dispatcher.queryVoid("GeckoView:WebSettings:Update", data).then(value -> {
            event("updateAcknowledged", enabled);
            try { done.run(); } catch (Throwable error) { fail(error); }
            return null;
        }, error -> { fail(error); return null; });
    }
    private void inspect(String label, Done done) {
        dispatcher.queryString("GeckoView:WebSettings:Inspect").then(value -> {
            try {
                JSONObject state = new JSONObject(value);
                if (state.optBoolean("timedOut", true) || state.optJSONArray("frames") == null || state.getJSONArray("frames").length() == 0)
                    throw new IllegalStateException("Incomplete inspection: " + state);
                JSONObject published = state.optJSONObject("published");
                JSONObject frame = state.getJSONArray("frames").optJSONObject(0);
                JSONObject child = frame == null ? null : frame.optJSONObject("child");
                if (state.optString("topId").isEmpty() || published == null || !(published.opt("loadsImages") instanceof Boolean)
                        || child == null || !(child.opt("allowImages") instanceof Boolean)
                        || !(child.opt("currentGlobal") instanceof Boolean) || !(child.opt("hasDocShell") instanceof Boolean))
                    throw new IllegalStateException("Missing actor metadata: " + state);
                observations.put(label, state);
                event("inspect", label);
                done.run();
            } catch (Throwable error) { fail(error); }
            return null;
        }, error -> { fail(error); return null; });
    }
    private void navigate(String image) {
        String imageUrl = SettingsImagesProbeInstrumentation.baseUrl + "/settings-image-" + image + "?token=" + SettingsImagesProbeInstrumentation.token;
        String html = "<!doctype html><title>Settings image " + image + "</title><img id='image' src='" + imageUrl + "'>";
        expected = "data:text/html;base64," + Base64.encodeToString(html.getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
        event("navigate", image);
        session.loadUri(expected);
    }
    private void evaluate(String label, Done done) {
        session.evaluateWebViewJavascript("({href:location.href,complete:document.getElementById('image').complete,width:document.getElementById('image').naturalWidth})")
            .then(value -> {
                try { JSONObject state = new JSONObject(value); observations.put(label, state); event("sample", label); done.run(); }
                catch (Throwable error) { fail(error); }
                return null;
            }, error -> { fail(error); return null; });
    }
    private void afterLoad() {
        if (phase == 0) {
            phase = 1;
            evaluate("enabledA", () -> update(false, () -> inspect("beforeB", () -> navigate("b"))));
        } else if (phase == 1) {
            phase = 2;
            inspect("afterB", () -> evaluate("disabledB", () -> update(true, () -> inspect("afterReenable", () ->
                ui.postDelayed(() -> evaluate("pendingBAfterReenable", () -> navigate("c")), 500)))));
        } else if (phase == 2) {
            phase = 3;
            evaluate("enabledC", this::complete);
        }
    }
    private void event(String name, Object value) {
        try { events.put(new JSONObject().put("name", name).put("value", value).put("elapsedMs", SystemClock.elapsedRealtime()).put("heartbeat", heartbeat)); }
        catch (Exception error) { fail(error); }
    }
    private void complete() throws Exception {
        JSONObject a = observations.getJSONObject("enabledA"), b = observations.getJSONObject("disabledB"), c = observations.getJSONObject("enabledC");
        boolean blocked = b.optInt("width", -1) == 0 && !b.optBoolean("complete", true);
        boolean valid = a.has("width") && b.has("width") && c.has("width") && heartbeat > 0;
        finished = true;
        SettingsImagesProbeInstrumentation.complete(new JSONObject().put("status", valid ? "recorded" : "failed")
            .put("imagesBlocked", blocked).put("heartbeatCount", heartbeat).put("observations", observations).put("events", events));
    }
    private static void fail(Throwable error) {
        try { SettingsImagesProbeInstrumentation.complete(new JSONObject().put("status", "failed")
            .put("detail", android.util.Log.getStackTraceString(error))); } catch (Exception ignored) { }
    }
    @Override protected void onDestroy() {
        finished = true; ui.removeCallbacks(tick);
        if (view != null) view.releaseSession();
        if (session != null && session.isOpen()) session.close();
        super.onDestroy();
    }
}
