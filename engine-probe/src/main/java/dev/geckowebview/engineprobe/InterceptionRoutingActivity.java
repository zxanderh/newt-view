package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.widget.LinearLayout;
import org.json.JSONArray;
import org.json.JSONObject;
import org.mozilla.gecko.EventDispatcher;
import org.mozilla.gecko.util.BundleEventListener;
import org.mozilla.gecko.util.GeckoBundle;
import org.mozilla.geckoview.GeckoRuntime;
import org.mozilla.geckoview.GeckoRuntimeSettings;
import org.mozilla.geckoview.GeckoSession;
import org.mozilla.geckoview.GeckoView;
import java.lang.reflect.Method;
import java.util.HashSet;
import java.util.Set;

/** Two simultaneous session listeners receive read-only channel ownership traces. */
public final class InterceptionRoutingActivity extends Activity {
    private static final String PREFIX = "GeckoView:InterceptionRoutingProbe:";
    private static final String[] PATHS = {"main", "frame", "fetch", "redirect", "final"};
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final JSONArray traceA = new JSONArray(), traceB = new JSONArray();
    private final Set<String> seenA = new HashSet<>(), seenB = new HashSet<>();
    private final Set<String> openingA = new HashSet<>(), openingB = new HashSet<>();
    private final Set<String> modifyA = new HashSet<>(), modifyB = new HashSet<>();
    private GeckoSession a, b;
    private GeckoView viewA, viewB;
    private EventDispatcher dispatcherA, dispatcherB;
    private boolean doneA, doneB, finishing;
    private long deadline;
    private final BundleEventListener listenerA = (event, data, callback) -> receive("A", data, traceA, seenA);
    private final BundleEventListener listenerB = (event, data, callback) -> receive("B", data, traceB, seenB);

    private static String url(String path, String token) {
        return InterceptionRoutingInstrumentation.baseUrl + "/routing-" + path + "?token=" + token;
    }
    private void receive(String name, GeckoBundle data, JSONArray traces, Set<String> seen) {
        try {
            JSONObject trace = new JSONObject(data.getString("trace"));
            traces.put(trace);
            String token = "A".equals(name) ? InterceptionRoutingInstrumentation.tokenA : InterceptionRoutingInstrumentation.tokenB;
            String found = trace.optString("url");
            String topic = trace.optString("topic");
            if (!"http-on-opening-request".equals(topic) && !"http-on-modify-request".equals(topic))
                throw new IllegalStateException("Unexpected observer topic: " + topic);
            boolean matched = false;
            for (String path : PATHS) if (url(path, token).equals(found)) {
                seen.add(path);
                Set<String> stages = "http-on-opening-request".equals(topic)
                    ? ("A".equals(name) ? openingA : openingB) : ("A".equals(name) ? modifyA : modifyB);
                stages.add(path);
                matched = true;
            }
            if (!matched) throw new IllegalStateException("Cross-session or unexpected trace " + name + ": " + found);
            maybeComplete();
        } catch (Throwable error) { fail(error); }
    }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            GeckoRuntimeSettings settings = new GeckoRuntimeSettings.Builder().arguments(new String[] {
                "-profile", InterceptionRoutingInstrumentation.profile, "-purgecaches"
            }).build();
            GeckoRuntime runtime = GeckoRuntime.create(getApplicationContext(), settings);
            a = new GeckoSession(); b = new GeckoSession();
            Method getDispatcher = GeckoSession.class.getDeclaredMethod("getEventDispatcher");
            getDispatcher.setAccessible(true);
            dispatcherA = (EventDispatcher) getDispatcher.invoke(a);
            dispatcherB = (EventDispatcher) getDispatcher.invoke(b);
            if (dispatcherA == dispatcherB) throw new IllegalStateException("Session dispatchers are identical");
            dispatcherA.registerUiThreadListener(listenerA, PREFIX + "Trace");
            dispatcherB.registerUiThreadListener(listenerB, PREFIX + "Trace");
            a.setContentDelegate(new GeckoSession.ContentDelegate() {
                @Override public void onTitleChange(GeckoSession s, String title) { if ("Routing done".equals(title)) { doneA = true; maybeComplete(); } }
                @Override public void onCrash(GeckoSession s) { fail(new IllegalStateException("Session A crashed")); }
            });
            b.setContentDelegate(new GeckoSession.ContentDelegate() {
                @Override public void onTitleChange(GeckoSession s, String title) { if ("Routing done".equals(title)) { doneB = true; maybeComplete(); } }
                @Override public void onCrash(GeckoSession s) { fail(new IllegalStateException("Session B crashed")); }
            });
            a.open(runtime); b.open(runtime);
            LinearLayout layout = new LinearLayout(this); layout.setOrientation(LinearLayout.VERTICAL);
            viewA = new GeckoView(this); viewB = new GeckoView(this);
            viewA.setSession(a); viewB.setSession(b);
            layout.addView(viewA, new LinearLayout.LayoutParams(-1, 0, 1));
            layout.addView(viewB, new LinearLayout.LayoutParams(-1, 0, 1));
            setContentView(layout);
            String[] urls = new String[PATHS.length * 2];
            for (int i = 0; i < PATHS.length; i++) {
                urls[i] = url(PATHS[i], InterceptionRoutingInstrumentation.tokenA);
                urls[i + PATHS.length] = url(PATHS[i], InterceptionRoutingInstrumentation.tokenB);
            }
            GeckoBundle config = new GeckoBundle(); config.putStringArray("urls", urls);
            deadline = SystemClock.elapsedRealtime() + 45000;
            EventDispatcher.getInstance().queryString(PREFIX + "Enable", config).then(value -> {
                a.loadUri(url("main", InterceptionRoutingInstrumentation.tokenA));
                b.loadUri(url("main", InterceptionRoutingInstrumentation.tokenB));
                ui.postDelayed(this::poll, 100);
                return null;
            }, error -> { fail(error); return null; });
        } catch (Throwable error) { fail(error); }
    }
    private void poll() {
        if (finishing) return;
        if (SystemClock.elapsedRealtime() >= deadline) { queryState(false); return; }
        maybeComplete();
        if (!finishing) ui.postDelayed(this::poll, 100);
    }
    private void maybeComplete() {
        if (!finishing && doneA && doneB && seenA.size() == PATHS.length && seenB.size() == PATHS.length
                && modifyA.contains("final") && modifyB.contains("final")) queryState(true);
    }
    private static JSONArray missingOpening(Set<String> opening) {
        JSONArray missing = new JSONArray();
        for (String path : PATHS) if (!opening.contains(path)) missing.put(path);
        return missing;
    }
    private void queryState(boolean ready) {
        if (finishing) return;
        finishing = true;
        EventDispatcher.getInstance().queryString(PREFIX + "State").then(value -> {
            try {
                JSONObject state = new JSONObject(value);
                boolean pass = ready && state.optInt("unrouted", -1) == 0 && state.optJSONArray("errors") != null
                    && state.getJSONArray("errors").length() == 0 && state.optInt("observed", -1) == state.optInt("routed", -2)
                    && seenA.size() == PATHS.length && seenB.size() == PATHS.length
                    && !openingA.isEmpty() && !openingB.isEmpty() && modifyA.contains("final") && modifyB.contains("final");
                InterceptionRoutingInstrumentation.complete(new JSONObject().put("status", pass ? "passed" : "failed")
                    .put("doneA", doneA).put("doneB", doneB).put("tracesA", traceA).put("tracesB", traceB)
                    .put("openingMissingA", missingOpening(openingA)).put("openingMissingB", missingOpening(openingB))
                    .put("openingCoverageNote", "A later modify notification does not establish interception coverage at opening; isTopLevelLoad is raw Gecko metadata, not Android isForMainFrame.")
                    .put("engine", state));
            } catch (Throwable error) { fail(error); }
            return null;
        }, error -> { fail(error); return null; });
    }
    private static void fail(Throwable error) {
        try { InterceptionRoutingInstrumentation.complete(new JSONObject().put("status", "failed")
            .put("detail", android.util.Log.getStackTraceString(error))); } catch (Exception ignored) { }
    }
    @Override protected void onDestroy() {
        try { EventDispatcher.getInstance().dispatch(PREFIX + "Disable", null); } catch (Throwable ignored) { }
        if (dispatcherA != null) dispatcherA.unregisterUiThreadListener(listenerA, PREFIX + "Trace");
        if (dispatcherB != null) dispatcherB.unregisterUiThreadListener(listenerB, PREFIX + "Trace");
        if (viewA != null) viewA.releaseSession(); if (viewB != null) viewB.releaseSession();
        if (a != null && a.isOpen()) a.close(); if (b != null && b.isOpen()) b.close();
        super.onDestroy();
    }
}
