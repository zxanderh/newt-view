package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.webkit.JavascriptInterface;
import org.json.JSONObject;
import org.mozilla.geckoview.GeckoResult;
import org.mozilla.geckoview.GeckoRuntime;
import org.mozilla.geckoview.GeckoRuntimeSettings;
import org.mozilla.geckoview.GeckoSession;
import org.mozilla.geckoview.GeckoView;
import java.lang.reflect.Method;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

/** Runs in a fresh instrumentation process, with its own runtime and profile. */
public final class JavaBridgeFeasibilityActivity extends Activity {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService bridge = Executors.newSingleThreadExecutor(r -> new Thread(r, "JavaBridgeProof"));
    private final AtomicInteger realPrompts = new AtomicInteger();
    private volatile boolean bridgeOffUi;
    private volatile String bridgeThread = "";
    private boolean evaluated;
    private boolean targetStarted;
    private boolean targetLoaded;
    private String currentUri = "";
    private String title = "";
    private GeckoSession session;
    private GeckoView view;

    public static final class Target {
        @JavascriptInterface public int add(int a, int b) throws InterruptedException {
            Thread.sleep(150);
            return a + b;
        }
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            GeckoRuntimeSettings settings = new GeckoRuntimeSettings.Builder().arguments(new String[] {
                "-profile", JavaBridgeFeasibilityInstrumentation.profile, "-purgecaches"
            }).build();
            GeckoRuntime runtime = GeckoRuntime.create(getApplicationContext(), settings);
            session = new GeckoSession();
            session.setPromptDelegate(new GeckoSession.PromptDelegate() {
                @Override public GeckoResult<PromptResponse> onTextPrompt(GeckoSession s, TextPrompt prompt) {
                    String prefix = "bridge-proof:" + JavaBridgeFeasibilityInstrumentation.nonce + ":";
                    if (prompt.message == null || !prompt.message.startsWith(prefix)) {
                        realPrompts.incrementAndGet();
                        return GeckoResult.fromValue(prompt.dismiss());
                    }
                    GeckoResult<PromptResponse> pending = new GeckoResult<>();
                    String payload = prompt.message.substring(prefix.length());
                    bridge.execute(() -> {
                        try {
                            bridgeOffUi = Looper.myLooper() != Looper.getMainLooper();
                            bridgeThread = Thread.currentThread().getName();
                            String[] parts = payload.split(",", -1);
                            Method method = Target.class.getMethod("add", int.class, int.class);
                            if (!method.isAnnotationPresent(JavascriptInterface.class)) throw new IllegalStateException("Missing annotation");
                            Object value = method.invoke(new Target(), Integer.parseInt(parts[0]), Integer.parseInt(parts[1]));
                            ui.post(() -> {
                                try { pending.complete(prompt.confirm(value.toString())); }
                                catch (Throwable error) { pending.completeExceptionally(error); fail(error); }
                            });
                        } catch (Throwable error) {
                            ui.post(() -> { pending.completeExceptionally(error); fail(error); });
                        }
                    });
                    return pending;
                }
            });
            session.setNavigationDelegate(new GeckoSession.NavigationDelegate() {
                @Override public void onLocationChange(GeckoSession s, String uri,
                        List<GeckoSession.PermissionDelegate.ContentPermission> permissions,
                        Boolean hasUserGesture) {
                    currentUri = uri == null ? "" : uri;
                    maybeEvaluate(s);
                }
            });
            session.setProgressDelegate(new GeckoSession.ProgressDelegate() {
                @Override public void onPageStart(GeckoSession s, String uri) {
                    targetStarted = uri != null && uri.startsWith("data:text/html,");
                    targetLoaded = false;
                    title = "";
                }
                @Override public void onPageStop(GeckoSession s, boolean success) {
                    if (!targetStarted || evaluated) return;
                    if (!success) { fail(new IllegalStateException("Page failed to load")); return; }
                    targetLoaded = true;
                    maybeEvaluate(s);
                }
            });
            session.setContentDelegate(new GeckoSession.ContentDelegate() {
                @Override public void onCrash(GeckoSession s) { fail(new IllegalStateException("Content crashed")); }
                @Override public void onTitleChange(GeckoSession s, String value) {
                    title = value == null ? "" : value;
                    maybeEvaluate(s);
                }
            });
            session.open(runtime);
            view = new GeckoView(this);
            view.setSession(session);
            setContentView(view);
            session.loadUri("data:text/html,<title>Bridge proof</title>");
        } catch (Throwable error) { fail(error); }
    }

    private void maybeEvaluate(GeckoSession s) {
        if (!evaluated && targetStarted && targetLoaded && currentUri.startsWith("data:text/html,")
                && "Bridge proof".equals(title)) {
            evaluated = true;
            evaluate(s);
        }
    }

    @SuppressWarnings("unchecked")
    private void evaluate(GeckoSession s) {
        try {
            String prefix = JSONObject.quote("bridge-proof:" + JavaBridgeFeasibilityInstrumentation.nonce + ":");
            String script = "(()=>{let real=prompt('ordinary prompt','default');" +
                "let timer=false;setTimeout(()=>{timer=true},0);" +
                "window.nativeProof={add:(a,b)=>Number(prompt(" + prefix + "+a+','+b))};" +
                "let x=window.nativeProof.add(20,22);return {value:x,isNumber:typeof x==='number'," +
                "isPromise:!!x&&typeof x.then==='function',timerBeforeReturn:timer,realPromptDismissed:real===null};})()";
            // Reflection keeps the probe buildable against stock artifacts, which report a missing patch.
            Method evaluate = GeckoSession.class.getMethod("evaluateWebViewJavascript", String.class);
            GeckoResult<String> result = (GeckoResult<String>) evaluate.invoke(s, script);
            result.then(value -> {
                try {
                    JSONObject js = new JSONObject(value);
                    boolean passed = js.optInt("value", -1) == 42 && js.optBoolean("isNumber") &&
                        !js.optBoolean("isPromise", true) && bridgeOffUi && realPrompts.get() == 1 &&
                        js.optBoolean("realPromptDismissed");
                    JSONObject output = new JSONObject().put("status", passed ? "passed" : "failed")
                        .put("javascript", js).put("bridgeOffUi", bridgeOffUi)
                        .put("bridgeThread", bridgeThread).put("ordinaryPromptCount", realPrompts.get());
                    JavaBridgeFeasibilityInstrumentation.complete(output);
                } catch (Throwable error) { fail(error); }
                return null;
            }, error -> { fail(error); return null; });
        } catch (Throwable error) { fail(error); }
    }

    private static void fail(Throwable error) {
        try {
            JavaBridgeFeasibilityInstrumentation.complete(new JSONObject().put("status", "failed")
                .put("detail", android.util.Log.getStackTraceString(error)));
        } catch (Exception ignored) { }
    }

    @Override protected void onDestroy() {
        bridge.shutdownNow();
        if (view != null) view.releaseSession();
        if (session != null && session.isOpen()) session.close();
        if (view != null && view.getParent() instanceof android.view.ViewGroup) {
            ((android.view.ViewGroup) view.getParent()).removeView(view);
        }
        super.onDestroy();
    }
}
