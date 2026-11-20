package dev.geckowebview.provider;

import android.app.Activity;
import android.app.ActivityManager;
import android.app.Application;
import android.content.ComponentCallbacks2;
import android.content.res.Configuration;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import java.lang.ref.WeakReference;
import java.util.ArrayList;
import org.mozilla.geckoview.GeckoRuntime;

/** Translates host process activity callbacks into Gecko's process lifecycle. */
final class ProcessLifecycleBridge implements Application.ActivityLifecycleCallbacks, ComponentCallbacks2 {
    private static final String TAG = "GeckoProcessLifecycle";
    // Match the process lifecycle owner's grace period for activity handoffs.
    private static final long PAUSE_DELAY_MS = 700;

    private enum State { UNKNOWN, FOREGROUND, BACKGROUND }

    private final GeckoRuntime runtime;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ArrayList<WeakReference<Activity>> started = new ArrayList<>();
    private final ArrayList<WeakReference<Activity>> resumed = new ArrayList<>();
    private State state = State.UNKNOWN;
    private final Runnable delayedPause = () -> {
        if (isEmpty(resumed)) {
            observeImportance("activity recheck");
        }
    };

    private ProcessLifecycleBridge(GeckoRuntime runtime) {
        this.runtime = runtime;
    }

    static void attach(Application application, GeckoRuntime runtime) {
        ProcessLifecycleBridge bridge = new ProcessLifecycleBridge(runtime);
        Runnable register = () -> {
            application.registerActivityLifecycleCallbacks(bridge);
            application.registerComponentCallbacks(bridge);
            bridge.observeImportance("initial observation");
        };
        if (Looper.myLooper() == Looper.getMainLooper()) {
            register.run();
        } else {
            bridge.main.post(register);
        }
    }

    private void observeImportance(String source) {
        ActivityManager.RunningAppProcessInfo info = new ActivityManager.RunningAppProcessInfo();
        ActivityManager.getMyMemoryState(info);
        int importance = info.importance;
        if (importance >= ActivityManager.RunningAppProcessInfo.IMPORTANCE_SERVICE) {
            transition(State.BACKGROUND, source + ", process importance=" + importance);
        } else if (importance == ActivityManager.RunningAppProcessInfo.IMPORTANCE_FOREGROUND) {
            transition(State.FOREGROUND, source + ", process importance=" + importance);
        } else {
            Log.i(TAG, source + ": inconclusive process importance=" + importance
                + "; retaining " + state);
        }
    }

    private void scheduleRecheck() {
        if (isEmpty(resumed)) {
            main.removeCallbacks(delayedPause);
            main.postDelayed(delayedPause, PAUSE_DELAY_MS);
        }
    }

    private void transition(State next, String source) {
        if (state == next) return;
        state = next;
        Log.i(TAG, "Process " + next + " from " + source);
        runtime.setEmbeddingForeground(next == State.FOREGROUND);
    }

    private static void add(ArrayList<WeakReference<Activity>> activities, Activity activity) {
        remove(activities, activity);
        activities.add(new WeakReference<>(activity));
    }

    private static void remove(ArrayList<WeakReference<Activity>> activities, Activity activity) {
        for (int i = activities.size() - 1; i >= 0; i--) {
            Activity current = activities.get(i).get();
            if (current == null || current == activity) activities.remove(i);
        }
    }

    private static boolean isEmpty(ArrayList<WeakReference<Activity>> activities) {
        for (int i = activities.size() - 1; i >= 0; i--) {
            if (activities.get(i).get() == null) activities.remove(i);
        }
        return activities.isEmpty();
    }

    @Override public void onActivityCreated(Activity activity, Bundle state) { }
    @Override public void onActivityStarted(Activity activity) { add(started, activity); }
    @Override public void onActivityResumed(Activity activity) {
        add(resumed, activity);
        main.removeCallbacks(delayedPause);
        transition(State.FOREGROUND, "activity resumed");
    }
    @Override public void onActivityPaused(Activity activity) {
        remove(resumed, activity);
        scheduleRecheck();
    }
    @Override public void onActivityStopped(Activity activity) {
        remove(started, activity);
        scheduleRecheck();
    }
    @Override public void onActivitySaveInstanceState(Activity activity, Bundle state) { }
    @Override public void onActivityDestroyed(Activity activity) {
        remove(started, activity);
        remove(resumed, activity);
    }
    @Override public void onTrimMemory(int level) {
        if (level == ComponentCallbacks2.TRIM_MEMORY_UI_HIDDEN && isEmpty(resumed)) {
            main.removeCallbacks(delayedPause);
            transition(State.BACKGROUND, "TRIM_MEMORY_UI_HIDDEN");
        }
    }
    @Override public void onConfigurationChanged(Configuration configuration) { }
    @Override public void onLowMemory() { }
}
