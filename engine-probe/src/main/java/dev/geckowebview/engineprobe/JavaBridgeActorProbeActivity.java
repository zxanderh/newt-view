package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.webkit.JavascriptInterface;
import android.widget.LinearLayout;
import java.lang.reflect.Method;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;
import org.json.JSONArray;
import org.json.JSONObject;
import org.mozilla.gecko.EventDispatcher;
import org.mozilla.gecko.util.BundleEventListener;
import org.mozilla.gecko.util.EventCallback;
import org.mozilla.gecko.util.GeckoBundle;
import org.mozilla.geckoview.GeckoResult;
import org.mozilla.geckoview.GeckoRuntime;
import org.mozilla.geckoview.GeckoRuntimeSettings;
import org.mozilla.geckoview.GeckoSession;
import org.mozilla.geckoview.GeckoView;

/** Document-start actor experiment; this is not a general JavaScript interface. */
public final class JavaBridgeActorProbeActivity extends Activity {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor(r -> new Thread(r, "JavaBridgeActorProof"));
    private final AtomicInteger calls = new AtomicInteger();
    private final JSONArray identities = new JSONArray();
    private volatile boolean workerOffUi;
    private volatile boolean listenerOnUi = true;
    private volatile boolean uiRanWhileWaiting;
    private GeckoSession enabled, disabled;
    private GeckoView enabledView, disabledView;
    private EventDispatcher dispatcher;
    private String target;
    private int polls;
    private boolean csp;
    private boolean targetLoading;
    private JSONObject normal;

    public static final class Target {
        @JavascriptInterface public int add(int a, int b) throws InterruptedException {
            Thread.sleep(100);
            return a + b;
        }
    }

    private final BundleEventListener listener = (event, message, callback) -> {
        listenerOnUi &= Looper.myLooper() == Looper.getMainLooper();
        if (callback == null) return;
        try {
            JSONObject identity = new JSONObject().put("browsingContextId", message.getString("browsingContextId"))
                .put("innerWindowId", message.getString("innerWindowId"))
                .put("topLevel", message.getBoolean("topLevel"));
            synchronized (identities) { identities.put(identity); }
            int a = (int) message.getDouble("left");
            int b = (int) message.getDouble("right");
            calls.incrementAndGet();
            ui.post(() -> uiRanWhileWaiting = true);
            worker.execute(() -> {
                try {
                    workerOffUi = Looper.myLooper() != Looper.getMainLooper();
                    Method method = Target.class.getMethod("add", int.class, int.class);
                    if (!method.isAnnotationPresent(JavascriptInterface.class)) throw new IllegalStateException("Missing annotation");
                    callback.sendSuccess(method.invoke(new Target(), a, b));
                } catch (Throwable error) { callback.sendError(error.toString()); }
            });
        } catch (Throwable error) { callback.sendError(error.toString()); }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            GeckoRuntime runtime = GeckoRuntime.create(getApplicationContext(), new GeckoRuntimeSettings.Builder()
                .arguments(new String[] {"-profile", JavaBridgeActorProbeInstrumentation.profile, "-purgecaches"}).build());
            enabled = new GeckoSession();
            disabled = new GeckoSession();
            Method getDispatcher = GeckoSession.class.getDeclaredMethod("getEventDispatcher");
            getDispatcher.setAccessible(true);
            dispatcher = (EventDispatcher) getDispatcher.invoke(enabled);
            dispatcher.registerUiThreadListener(listener, "GeckoView:JavaBridgeProbeCall");
            enabled.setProgressDelegate(new GeckoSession.ProgressDelegate() {
                @Override public void onPageStart(GeckoSession session, String uri) {
                    targetLoading = uri != null && uri.startsWith(JavaBridgeActorProbeInstrumentation.baseUrl + "/java-interface-main");
                }
                @Override public void onPageStop(GeckoSession session, boolean success) {
                    if (!targetLoading) return;
                    targetLoading = false;
                    if (!success) { fail(new IllegalStateException("Fixture load failed")); return; }
                    makeDynamicFrame();
                }
            });
            enabled.setContentDelegate(new GeckoSession.ContentDelegate() {
                @Override public void onCrash(GeckoSession session) { fail(new IllegalStateException("Content crashed")); }
            });
            enabled.open(runtime);
            disabled.open(runtime);
            enabledView = new GeckoView(this);
            disabledView = new GeckoView(this);
            enabledView.setSession(enabled);
            disabledView.setSession(disabled);
            LinearLayout container = new LinearLayout(this);
            container.setOrientation(LinearLayout.VERTICAL);
            container.addView(enabledView, new LinearLayout.LayoutParams(-1, 0, 1));
            container.addView(disabledView, new LinearLayout.LayoutParams(-1, 0, 1));
            setContentView(container);
            GeckoBundle message = new GeckoBundle(1);
            message.putBoolean("enabled", true);
            dispatcher.queryVoid("GeckoView:JavaBridgeProbeEnable", message).then(value -> {
                load(false);
                return null;
            }, error -> { fail(error); return null; });
        } catch (Throwable error) { fail(error); }
    }

    private void load(boolean restrictive) {
        csp = restrictive;
        polls = 0;
        target = JavaBridgeActorProbeInstrumentation.baseUrl + "/java-interface-main?token="
            + JavaBridgeActorProbeInstrumentation.token + (restrictive ? "&csp=1" : "");
        enabled.loadUri(target);
        if (!restrictive) disabled.loadUri(target);
    }

    @SuppressWarnings("unchecked")
    private void eval(GeckoSession session, String source, java.util.function.Consumer<String> done) {
        try {
            Method method = GeckoSession.class.getMethod("evaluateWebViewJavascript", String.class);
            ((GeckoResult<String>) method.invoke(session, source)).then(value -> { done.accept(value); return null; },
                error -> { fail(error); return null; });
        } catch (Throwable error) { fail(error); }
    }

    private void makeDynamicFrame() {
        String source = "(()=>{let f=document.createElement('iframe');f.src=" + JSONObject.quote(
            JavaBridgeActorProbeInstrumentation.baseUrl + "/java-interface-frame?token="
            + JavaBridgeActorProbeInstrumentation.token + "&label=dynamic" + (csp ? "&csp=1" : ""))
            + ";document.body.appendChild(f);return true;})()";
        eval(enabled, source, ignored -> ui.postDelayed(this::poll, 100));
    }

    private void poll() {
        eval(enabled, "({first:window.firstBridge,frames:window.frameResults,cspEvalBlocked:window.cspEvalBlocked})", value -> {
            try {
                JSONObject snapshot = new JSONObject(value);
                JSONArray frames = snapshot.optJSONArray("frames");
                if ((frames == null || frames.length() < 3) && ++polls < 50) {
                    ui.postDelayed(this::poll, 100);
                    return;
                }
                if (!csp) { normal = snapshot; load(true); return; }
                eval(disabled, "({first:window.firstBridge,frames:window.frameResults})", isolation -> finishProof(snapshot, isolation));
            } catch (Throwable error) { fail(error); }
        });
    }

    private static boolean valid(JSONObject snapshot) {
        if (snapshot == null) return false;
        JSONObject first = snapshot.optJSONObject("first");
        JSONArray frames = snapshot.optJSONArray("frames");
        if (first == null || !"object".equals(first.optString("type")) || first.optInt("value", -1) != 42 || frames == null) return false;
        boolean same = false, cross = false, dynamic = false;
        for (int i = 0; i < frames.length(); i++) {
            JSONObject frame = frames.optJSONObject(i);
            if (frame == null || !"object".equals(frame.optString("type")) || frame.optInt("value", -1) != 42) continue;
            switch (frame.optString("label")) {
                case "same": same = true; break;
                case "cross": cross = true; break;
                case "dynamic": dynamic = true; break;
            }
        }
        return same && cross && dynamic;
    }

    private void finishProof(JSONObject restricted, String isolationValue) {
        try {
            JSONObject isolation = new JSONObject(isolationValue);
            JSONObject first = isolation.optJSONObject("first");
            boolean isolated = first != null && "undefined".equals(first.optString("type"));
            boolean passed = valid(normal) && valid(restricted) && restricted.optBoolean("cspEvalBlocked")
                && isolated && calls.get() >= 8 && workerOffUi && listenerOnUi && uiRanWhileWaiting;
            JSONObject result = new JSONObject().put("status", passed ? "passed" : "failed")
                .put("normal", normal).put("csp", restricted).put("unoptedSession", isolation)
                .put("calls", calls.get()).put("workerOffUi", workerOffUi).put("listenerOnUi", listenerOnUi)
                .put("uiRanWhileWaiting", uiRanWhileWaiting);
            synchronized (identities) { result.put("actorIdentities", identities); }
            JavaBridgeActorProbeInstrumentation.complete(result);
        } catch (Throwable error) { fail(error); }
    }

    private static void fail(Throwable error) {
        try { JavaBridgeActorProbeInstrumentation.complete(new JSONObject().put("status", "failed")
            .put("error", android.util.Log.getStackTraceString(error))); } catch (Exception ignored) { }
    }

    @Override protected void onDestroy() {
        if (dispatcher != null) dispatcher.unregisterUiThreadListener(listener, "GeckoView:JavaBridgeProbeCall");
        if (enabledView != null) enabledView.releaseSession();
        if (disabledView != null) disabledView.releaseSession();
        if (enabled != null) enabled.close();
        if (disabled != null) disabled.close();
        worker.shutdownNow();
        super.onDestroy();
    }
}
