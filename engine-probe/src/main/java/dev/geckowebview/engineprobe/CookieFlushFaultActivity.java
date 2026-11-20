package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import java.util.concurrent.atomic.AtomicInteger;
import org.json.JSONObject;
import org.mozilla.gecko.EventDispatcher;
import org.mozilla.gecko.util.BundleEventListener;
import org.mozilla.gecko.util.GeckoBundle;
import org.mozilla.geckoview.GeckoRuntime;
import org.mozilla.geckoview.GeckoRuntimeSettings;
import org.mozilla.geckoview.GeckoSession;
import org.mozilla.geckoview.GeckoView;

/** Bounded, fresh-profile checkpoint-busy fault experiment. */
public final class CookieFlushFaultActivity extends Activity {
    private static final String PHASE = "GeckoView:CookieFlushFaultProbe:Phase";
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final AtomicInteger heartbeats = new AtomicInteger();
    private boolean checkpointPending;
    private boolean heartbeatScheduled;
    private boolean startSeen;
    private boolean endSeen;
    private boolean finished;
    private long startedAt;
    private GeckoSession session;
    private GeckoView view;
    private EventDispatcher dispatcher;

    private final Runnable heartbeat = new Runnable() {
        @Override public void run() {
            heartbeatScheduled = false;
            if (finished || !checkpointPending) return;
            heartbeats.incrementAndGet();
            heartbeatScheduled = true;
            ui.postDelayed(this, 50);
        }
    };
    private final BundleEventListener listener = (event, message, callback) -> {
        String phase = message.getString("phase");
        if ("checkpoint-start".equals(phase)) {
            startSeen = true;
            checkpointPending = true;
            if (!heartbeatScheduled) { heartbeatScheduled = true; ui.post(heartbeat); }
        } else if ("checkpoint-end".equals(phase)) {
            endSeen = true;
            checkpointPending = false;
        }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            GeckoRuntime runtime = GeckoRuntime.create(getApplicationContext(), new GeckoRuntimeSettings.Builder()
                .arguments(new String[] {"-profile", CookieFlushFaultInstrumentation.profile, "-purgecaches"}).build());
            session = new GeckoSession();
            session.setContentDelegate(new GeckoSession.ContentDelegate() {
                @Override public void onCrash(GeckoSession s) { fail(new IllegalStateException("Content crashed")); }
            });
            session.open(runtime);
            view = new GeckoView(this);
            view.setSession(session);
            setContentView(view);
            dispatcher = EventDispatcher.getInstance();
            dispatcher.registerUiThreadListener(listener, PHASE);
            GeckoBundle data = new GeckoBundle(2);
            data.putString("baseUrl", CookieFlushFaultInstrumentation.baseUrl);
            data.putString("token", CookieFlushFaultInstrumentation.token);
            startedAt = SystemClock.elapsedRealtime();
            dispatcher.queryString("GeckoView:CookieFlushFaultProbe:Run", data).then(value -> {
                try {
                    JSONObject proof = new JSONObject(value);
                    int ticks = heartbeats.get();
                    boolean passed = "passed".equals(proof.optString("status")) && startSeen && endSeen && ticks > 0;
                    finished = true;
                    checkpointPending = false;
                    CookieFlushFaultInstrumentation.complete(new JSONObject().put("status", passed ? "passed" : "failed")
                        .put("proof", proof).put("phaseStartSeen", startSeen).put("phaseEndSeen", endSeen)
                        .put("uiHeartbeatsDuringCheckpoint", ticks).put("elapsedMs", SystemClock.elapsedRealtime() - startedAt));
                } catch (Throwable error) { fail(error); }
                return null;
            }, error -> { fail(error); return null; });
        } catch (Throwable error) { fail(error); }
    }

    private void fail(Throwable error) {
        finished = true;
        checkpointPending = false;
        try { CookieFlushFaultInstrumentation.complete(new JSONObject().put("status", "failed")
            .put("detail", android.util.Log.getStackTraceString(error))
            .put("phaseStartSeen", startSeen).put("phaseEndSeen", endSeen)
            .put("uiHeartbeatsDuringCheckpoint", heartbeats.get())); } catch (Exception ignored) { }
    }

    @Override protected void onDestroy() {
        finished = true;
        checkpointPending = false;
        ui.removeCallbacks(heartbeat);
        if (dispatcher != null) dispatcher.unregisterUiThreadListener(listener, PHASE);
        if (view != null) view.releaseSession();
        if (session != null && session.isOpen()) session.close();
        super.onDestroy();
    }
}
