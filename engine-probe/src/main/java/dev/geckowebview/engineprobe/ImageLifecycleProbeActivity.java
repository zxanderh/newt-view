package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import org.json.JSONArray;
import org.json.JSONObject;
import org.mozilla.gecko.EventDispatcher;
import org.mozilla.gecko.util.GeckoBundle;
import org.mozilla.geckoview.GeckoRuntime;
import org.mozilla.geckoview.GeckoRuntimeSettings;
import org.mozilla.geckoview.GeckoSession;
import org.mozilla.geckoview.GeckoView;
import org.mozilla.geckoview.WebViewEmbeddingCapabilities;

public final class ImageLifecycleProbeActivity extends Activity {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final JSONObject observations = new JSONObject();
    private final JSONArray events = new JSONArray();
    private GeckoSession session;
    private GeckoView view;
    private EventDispatcher dispatcher;
    private boolean started, finished;
    private String expected;
    private int polls;
    private interface Done { void run() throws Exception; }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            GeckoRuntime runtime = GeckoRuntime.create(getApplicationContext(), new GeckoRuntimeSettings.Builder()
                .arguments(new String[] {"-profile", ImageLifecycleProbeInstrumentation.profile, "-purgecaches"}).build());
            session = new GeckoSession(); dispatcher = session.getWebViewEventDispatcher();
            session.setProgressDelegate(new GeckoSession.ProgressDelegate() {
                @Override public void onPageStart(GeckoSession s, String url) { started = expected != null && expected.equals(url); }
                @Override public void onPageStop(GeckoSession s, boolean success) {
                    if (!started || finished) return;
                    started = false;
                    if (!success) { fail(new IllegalStateException("Lifecycle fixture load failed")); return; }
                    startObserver();
                }
            });
            session.setContentDelegate(new GeckoSession.ContentDelegate() {
                @Override public void onCrash(GeckoSession s) { fail(new IllegalStateException("Content crashed")); }
            });
            session.open(runtime); view = new GeckoView(this); view.setSession(session); setContentView(view);
            update(false, () -> { expected = base() + "/image-lifecycle?token=" + token(); session.loadUri(expected); });
        } catch (Throwable error) { fail(error); }
    }
    private String base() { return ImageLifecycleProbeInstrumentation.baseUrl; }
    private String token() { return ImageLifecycleProbeInstrumentation.token; }
    private void event(String name) throws Exception { events.put(new JSONObject().put("name", name).put("elapsedMs", SystemClock.elapsedRealtime())); }
    private void update(boolean value, Done done) {
        GeckoBundle data = new GeckoBundle(); data.putInt("textZoom", 100); data.putBoolean("loadsImages", value);
        data.putBoolean("nativeImagePolicy", WebViewEmbeddingCapabilities.hasNativeImageDeferral());
        dispatcher.queryVoid("GeckoView:WebSettings:Update", data).then(v -> {
            try { event(value ? "enabled" : "disabled"); done.run(); } catch (Throwable error) { fail(error); }
            return null;
        }, error -> { fail(error); return null; });
    }
    private void eval(String expression, java.util.function.Consumer<String> done) {
        session.evaluateWebViewJavascript(expression).then(value -> {
            try { done.accept(value); } catch (Throwable error) { fail(error); }
            return null;
        }, error -> { fail(error); return null; });
    }
    private String mark(String phase) {
        return "(()=>{let x=new XMLHttpRequest();x.open('GET'," + JSONObject.quote(base()+"/image-lifecycle-phase?token="+token()+"&case="+phase) + ",false);x.send();return x.status;})()";
    }
    private void startObserver() {
        String url = base() + "/image-lifecycle-image?token=" + token() + "&case=";
        String js = "(()=>{const u=" + JSONObject.quote(url) + ";imageGate.start({top:u+'top',detached:u+'detached',shadow:u+'shadow',frame:u+'frame'});return true})()";
        eval(js, ignored -> waitReady());
    }
    private void waitReady() {
        eval("imageGate.ready", value -> {
            if (!"true".equals(value)) {
                if (++polls > 50) { fail(new IllegalStateException("Frame did not become ready")); return; }
                ui.postDelayed(this::waitReady, 100); return;
            }
            eval("imageGate.exerciseExtras(" + JSONObject.quote(base()) + "," + JSONObject.quote(token()) + ");true", ignored ->
                ui.postDelayed(() -> snapshot("disabled", () -> marker("disabled-complete", () ->
                    update(true, () -> marker("reenabled", () ->
                        ui.postDelayed(() -> snapshot("reenabled", this::complete), 1200))))), 500));
        });
    }
    private void marker(String phase, Done done) {
        eval(mark(phase), result -> {
            if (!"200".equals(result)) { fail(new IllegalStateException("Fixture marker failed: " + phase + " " + result)); return; }
            try { done.run(); } catch (Throwable error) { fail(error); }
        });
    }
    private void snapshot(String name, Done done) {
        eval("imageGate.snapshotAll()", value -> {
            try { observations.put(name, new JSONObject(value)); event(name); done.run(); } catch (Throwable error) { fail(error); }
        });
    }
    private void complete() throws Exception {
        finished = true;
        ImageLifecycleProbeInstrumentation.complete(new JSONObject().put("status", "recorded").put("observations", observations)
            .put("events", events).put("limitations", "Diagnostic observations only; preload-only retry, CSS, true queued-image-task timing, cross-top adoption, GC and cross-origin frame behavior remain unverified."));
    }
    private void fail(Throwable error) {
        if (finished) return; finished = true;
        try { ImageLifecycleProbeInstrumentation.complete(new JSONObject().put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)).put("observations", observations).put("events", events)); } catch (Exception ignored) { }
    }
    @Override protected void onDestroy() {
        finished = true;
        if (view != null) view.releaseSession();
        if (session != null && session.isOpen()) session.close();
        super.onDestroy();
    }
}
