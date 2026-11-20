package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import java.lang.ref.WeakReference;
import java.lang.reflect.Method;
import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;
import org.mozilla.gecko.EventDispatcher;
import org.mozilla.gecko.util.BundleEventListener;
import org.mozilla.geckoview.GeckoResult;
import org.mozilla.geckoview.GeckoRuntime;
import org.mozilla.geckoview.GeckoRuntimeSettings;
import org.mozilla.geckoview.GeckoSession;
import org.mozilla.geckoview.GeckoView;

/** Isolated weak wrapper experiment; no production bridge retention changes. */
public final class JavaBridgeGcProbeActivity extends Activity {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final JSONArray samples = new JSONArray();
    private Object javaStrong;
    private WeakReference<Object> javaWeak;
    private EventDispatcher dispatcher;
    private GeckoSession session;
    private GeckoView view;
    private boolean started, released, targetStarted;
    private int polls;
    private final BundleEventListener listener = (event, message, callback) -> {
        released = true;
        javaStrong = null;
    };
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            javaStrong = new Object(); javaWeak = new WeakReference<>(javaStrong);
            GeckoRuntime runtime = GeckoRuntime.create(getApplicationContext(), new GeckoRuntimeSettings.Builder()
                .arguments(new String[] {"-profile", JavaBridgeGcProbeInstrumentation.profile, "-purgecaches"}).build());
            session = new GeckoSession();
            Method getDispatcher = GeckoSession.class.getDeclaredMethod("getEventDispatcher");
            getDispatcher.setAccessible(true);
            dispatcher = (EventDispatcher) getDispatcher.invoke(session);
            dispatcher.registerUiThreadListener(listener, "GeckoView:BridgeGcProbe:Release");
            session.setProgressDelegate(new GeckoSession.ProgressDelegate() {
                @Override public void onPageStart(GeckoSession s, String uri) {
                    targetStarted = uri != null && uri.startsWith("data:text/html,");
                }
                @Override public void onPageStop(GeckoSession s, boolean success) {
                    if (started || !targetStarted) return;
                    if (!success) { fail(new IllegalStateException("Document failed")); return; }
                    started = true;
                    evaluate("(()=>{window.gcHeld=bridgeGc.make();return gcHeld.ping()})()", value -> {
                        try {
                            if (!"73".equals(value)) throw new IllegalStateException("Page wrapper unavailable: " + value);
                            ui.post(() -> heldTest());
                        } catch (Throwable error) { fail(error); }
                    });
                }
            });
            session.open(runtime);
            view = new GeckoView(this); view.setSession(session); setContentView(view);
            session.loadUri("data:text/html,<title>Bridge GC probe</title>");
        } catch (Throwable error) { fail(error); }
    }
    private interface Done { void accept(String value); }
    @SuppressWarnings("unchecked") private void evaluate(String source, Done done) {
        try {
            Method method = GeckoSession.class.getMethod("evaluateWebViewJavascript", String.class);
            GeckoResult<String> result = (GeckoResult<String>) method.invoke(session, source);
            result.then(value -> { try { done.accept(value); } catch (Throwable error) { fail(error); } return null; }, error -> { fail(error); return null; });
        } catch (Throwable error) { fail(error); }
    }
    private void heldTest() {
        evaluate("({sample:JSON.parse(bridgeGc.collect()),ping:gcHeld.ping()})", raw -> {
            try {
                JSONObject held = new JSONObject(raw);
                JSONObject sample = held.getJSONObject("sample");
                System.gc();
                boolean safe = sample.optBoolean("jsAlive") && sample.optBoolean("cuAlive") &&
                    !sample.optBoolean("releaseSent") && held.optInt("ping") == 73 && javaWeak.get() != null && !released;
                samples.put(new JSONObject().put("phase", "held").put("sample", held).put("javaAlive", javaWeak.get() != null));
                if (!safe) { complete(false, "Weak reference cleared while page holds wrapper"); return; }
                evaluate("(window.gcHeld=null,true)", ignored -> ui.postDelayed(this::poll, 100));
            } catch (Throwable error) { fail(error); }
        });
    }
    private void poll() {
        evaluate("bridgeGc.collect()", raw -> {
            try {
                Object value = new JSONTokener(raw).nextValue();
                JSONObject sample = new JSONObject(String.valueOf(value));
                System.gc();
                samples.put(new JSONObject().put("phase", "released").put("sample", sample)
                    .put("javaReleaseReceived", released).put("javaAlive", javaWeak.get() != null));
                if (released && javaStrong == null && !sample.optBoolean("jsAlive", true)
                        && !sample.optBoolean("cuAlive", true) && sample.optBoolean("releaseSent")) {
                    complete(true, "Page wrapper released and Java strong reference dropped"); return;
                }
                if (++polls >= 40) { complete(false, "Collection or release was not observed within bounded polls"); return; }
                ui.postDelayed(this::poll, 200);
            } catch (Throwable error) { fail(error); }
        });
    }
    private void complete(boolean ok, String detail) {
        try { JavaBridgeGcProbeInstrumentation.complete(new JSONObject().put("status", ok ? "passed" : "failed")
            .put("detail", detail).put("samples", samples).put("javaStrongDropped", javaStrong == null)
            .put("javaWeakAlive", javaWeak != null && javaWeak.get() != null)
            .put("registeredObjectLifecycle", "not tested by standalone wrapper diagnostic")); }
        catch (Exception error) { fail(error); }
    }
    private static void fail(Throwable error) {
        try { JavaBridgeGcProbeInstrumentation.complete(new JSONObject().put("status", "failed")
            .put("detail", android.util.Log.getStackTraceString(error))); } catch (Exception ignored) { }
    }
    @Override protected void onDestroy() {
        if (dispatcher != null) dispatcher.unregisterUiThreadListener(listener, "GeckoView:BridgeGcProbe:Release");
        javaStrong = null;
        if (view != null) view.releaseSession();
        if (session != null && session.isOpen()) session.close();
        super.onDestroy();
    }
}
