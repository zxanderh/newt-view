package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.graphics.Bitmap;
import android.os.Bundle;
import android.os.Looper;
import android.os.Parcel;
import android.os.SystemClock;
import android.view.ViewGroup;
import android.webkit.WebBackForwardList;
import android.webkit.WebHistoryItem;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import java.lang.reflect.Array;
import java.util.ArrayList;
import java.util.Collections;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;

/** Stock framework saveState/restoreState observations; opaque state is never emitted. */
public final class ProviderSavedStateInstrumentation extends Instrumentation {
    private Activity activity;
    private FrameLayout root;
    private WebView source, restored, malformed;
    private String base, provider, token, phase = "startup";
    private boolean presentationMode;
    private final JSONArray restoreCallbacks = new JSONArray();
    private volatile CountDownLatch loaded;
    private volatile String expected;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        base = args.getString("baseUrl");
        provider = args.getString("expectedProvider");
        presentationMode = "true".equals(args.getString("savedStatePresentation"));
        start();
    }

    private static void require(boolean value, String message) {
        if (!value) throw new AssertionError(message);
    }

    private void ui(Runnable action) throws Exception {
        AtomicReference<Throwable> error = new AtomicReference<>();
        runOnMainSync(() -> { try { action.run(); } catch (Throwable t) { error.set(t); } });
        if (error.get() != null) throw new RuntimeException(error.get());
    }

    private static JSONObject history(WebBackForwardList list) throws Exception {
        if (list == null) return null;
        JSONArray items = new JSONArray();
        for (int i = 0; i < list.getSize(); i++) {
            WebHistoryItem item = list.getItemAtIndex(i);
            items.put(item == null ? JSONObject.NULL : new JSONObject()
                .put("url", JSONObject.wrap(item.getUrl())).put("originalUrl", JSONObject.wrap(item.getOriginalUrl()))
                .put("title", JSONObject.wrap(item.getTitle())));
        }
        return new JSONObject().put("size", list.getSize()).put("currentIndex", list.getCurrentIndex()).put("items", items);
    }

    private static JSONObject bundleShape(Bundle bundle, int depth) throws Exception {
        JSONObject shape = new JSONObject();
        ArrayList<String> keys = new ArrayList<>(bundle.keySet());
        Collections.sort(keys);
        for (String key : keys) {
            Object value = bundle.get(key);
            JSONObject entry = new JSONObject().put("class", value == null ? JSONObject.NULL : value.getClass().getName());
            if (value != null && value.getClass().isArray()) entry.put("length", Array.getLength(value));
            else if (value instanceof ArrayList) entry.put("size", ((ArrayList<?>) value).size());
            else if (value instanceof String) entry.put("length", ((String) value).length());
            else if (value instanceof Bundle && depth < 3) entry.put("keys", bundleShape((Bundle) value, depth + 1));
            shape.put(key, entry);
        }
        return shape;
    }

    private static JSONObject bundleObservation(Bundle bundle) throws Exception {
        Parcel parcel = Parcel.obtain();
        try {
            bundle.writeToParcel(parcel, 0);
            return new JSONObject().put("keys", bundleShape(bundle, 0)).put("parcelBytes", parcel.dataSize());
        } finally { parcel.recycle(); }
    }

    private static Bundle parcelCopy(Bundle bundle) {
        Parcel parcel = Parcel.obtain();
        try {
            bundle.writeToParcel(parcel, 0);
            parcel.setDataPosition(0);
            return Bundle.CREATOR.createFromParcel(parcel);
        } finally { parcel.recycle(); }
    }

    private static JSONObject viewObservation(WebView view) throws Exception {
        return new JSONObject().put("url", JSONObject.wrap(view.getUrl()))
            .put("originalUrl", JSONObject.wrap(view.getOriginalUrl())).put("title", JSONObject.wrap(view.getTitle()))
            .put("scrollX", view.getScrollX()).put("scrollY", view.getScrollY())
            .put("canGoBack", view.canGoBack()).put("canGoForward", view.canGoForward())
            .put("history", history(view.copyBackForwardList()));
    }

    private String url(String entry) {
        return base + (presentationMode ? "/saved-state-presentation" : "/history")
            + "?token=" + token + "&entry=" + entry;
    }

    private JSONObject evaluateObject(WebView view, String expression) throws Exception {
        CountDownLatch evaluated = new CountDownLatch(1);
        AtomicReference<JSONObject> observation = new AtomicReference<>();
        ui(() -> view.evaluateJavascript("JSON.stringify(" + expression + ")", raw -> {
            try {
                Object decoded = new JSONTokener(raw).nextValue();
                if (decoded instanceof String) observation.set(new JSONObject((String) decoded));
            } catch (Exception ignored) { }
            finally { evaluated.countDown(); }
        }));
        require(evaluated.await(5, TimeUnit.SECONDS), "Presentation observation timed out");
        require(observation.get() != null, "Presentation measurement did not produce JSON");
        return observation.get();
    }

    private JSONObject pagePresentation(WebView view) throws Exception {
        JSONObject observation = evaluateObject(view, "({title:document.title,"
            + "value:document.getElementById('note')?.value??null,scrollY:window.scrollY,"
            + "bodyHeight:document.documentElement.scrollHeight})");
        AtomicReference<Integer> viewScroll = new AtomicReference<>();
        AtomicReference<String> viewUrl = new AtomicReference<>();
        ui(() -> { viewScroll.set(view.getScrollY()); viewUrl.set(view.getUrl()); });
        return new JSONObject().put("page", observation)
            .put("viewScrollY", viewScroll.get()).put("url", JSONObject.wrap(viewUrl.get()));
    }

    private JSONObject enterPresentationState() throws Exception {
        long deadline = SystemClock.elapsedRealtime() + 2500;
        while (!evaluateObject(source, "({ready:window.notePainted===true})").optBoolean("ready")) {
            require(SystemClock.elapsedRealtime() < deadline, "Form never became ready for Android input");
            Thread.sleep(50);
        }
        JSONObject point = evaluateObject(source, "(()=>{const r=document.getElementById('note').getBoundingClientRect();"
            + "const v=visualViewport,s=devicePixelRatio*v.scale;"
            + "return {x:(r.left+r.width/2-v.offsetLeft)*s,y:(r.top+r.height/2-v.offsetTop)*s};})()");
        int[] origin = new int[2];
        ui(() -> source.getLocationOnScreen(origin));
        JSONObject input = null;
        for (int attempt = 0; attempt < 3; attempt++) {
            ProviderPopupInstrumentation.sendTouchTap(this, point, origin);
            Thread.sleep(300);
            input = evaluateObject(source, "({focused:document.activeElement.id==='note',"
                + "activated:navigator.userActivation.hasBeenActive,tapped:window.noteTapped===true})");
            if (input.optBoolean("focused")) break;
        }
        sendStringSync("ui-safe-note");
        CountDownLatch scrolled = new CountDownLatch(1);
        ui(() -> source.evaluateJavascript("document.activeElement.blur();window.scrollTo(0,640)",
            ignored -> scrolled.countDown()));
        require(scrolled.await(5, TimeUnit.SECONDS), "Scroll request timed out");
        Thread.sleep(500);
        return input;
    }

    private void navigate(String entry, Runnable action) throws Exception {
        expected = url(entry);
        loaded = new CountDownLatch(1);
        ui(action);
        require(loaded.await(12, TimeUnit.SECONDS), "Navigation timed out: " + entry);
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        JSONObject result = new JSONObject(), observations = new JSONObject();
        boolean passed = false;
        token = UUID.randomUUID().toString();
        try {
            require(base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}"), "Invalid baseUrl");
            require(provider != null && WebView.getCurrentWebViewPackage() != null
                && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            activity = startActivitySync(new Intent(getTargetContext(), HostActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            ui(() -> {
                root = new FrameLayout(activity);
                activity.setContentView(root);
                source = new WebView(activity);
                if (presentationMode) {
                    source.getSettings().setJavaScriptEnabled(true);
                    source.setFocusableInTouchMode(true);
                }
                root.addView(source, new FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
                source.setWebViewClient(new WebViewClient() {
                    @Override public void onPageFinished(WebView view, String url) {
                        CountDownLatch latch = loaded;
                        if (view == source && url != null && url.equals(expected) && latch != null) latch.countDown();
                    }
                });
            });
            for (String entry : new String[]{"A", "B", "C"}) {
                phase = "load-" + entry;
                navigate(entry, () -> source.loadUrl(url(entry)));
            }
            phase = "back-to-B";
            navigate("B", source::goBack);
            if (presentationMode) {
                phase = "set-presentation-state";
                observations.put("presentationInput", enterPresentationState());
            }
            Bundle saved = new Bundle();
            AtomicReference<JSONObject> sourceBefore = new AtomicReference<>(), saveList = new AtomicReference<>();
            phase = "save";
            ui(() -> {
                try {
                    sourceBefore.set(viewObservation(source));
                    saveList.set(history(source.saveState(saved)));
                } catch (Exception error) { throw new RuntimeException(error); }
            });
            observations.put("sourceBeforeSave", sourceBefore.get()).put("saveReturn", JSONObject.wrap(saveList.get()))
                .put("bundle", bundleObservation(saved));
            if (presentationMode) observations.put("presentationSource", pagePresentation(source));
            phase = "restore";
            Bundle restoredBundle = parcelCopy(saved);
            AtomicReference<JSONObject> restoreList = new AtomicReference<>(), immediately = new AtomicReference<>();
            ui(() -> {
                try {
                    restored = new WebView(activity);
                    if (presentationMode) restored.getSettings().setJavaScriptEnabled(true);
                    root.addView(restored, new FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
                    restored.setWebViewClient(new WebViewClient() {
                        @Override public void onPageStarted(WebView v, String url, Bitmap icon) {
                            recordRestoreCallback("start", v, url);
                        }
                        @Override public void onPageFinished(WebView v, String url) {
                            recordRestoreCallback("finish", v, url);
                        }
                    });
                    restoreList.set(history(restored.restoreState(restoredBundle)));
                    immediately.set(viewObservation(restored));
                } catch (Exception error) { throw new RuntimeException(error); }
            });
            observations.put("restoreReturn", JSONObject.wrap(restoreList.get())).put("restoreImmediate", immediately.get());
            Thread.sleep(2000);
            AtomicReference<JSONObject> settled = new AtomicReference<>();
            ui(() -> { try { settled.set(viewObservation(restored)); } catch (Exception error) { throw new RuntimeException(error); } });
            observations.put("restoreAfterTwoSeconds", settled.get());
            if (presentationMode) {
                Thread.sleep(500);
                observations.put("presentationRestored", pagePresentation(restored));
            }
            synchronized (restoreCallbacks) { observations.put("restoreCallbacks", restoreCallbacks); }
            phase = "malformed";
            AtomicReference<JSONObject> bad = new AtomicReference<>();
            ui(() -> {
                try {
                    malformed = new WebView(activity);
                    Bundle invalid = new Bundle();
                    invalid.putString("WEBVIEW_CHROMIUM_STATE", "not a state");
                    JSONObject outcome = new JSONObject();
                    try { outcome.put("return", JSONObject.wrap(history(malformed.restoreState(invalid)))); }
                    catch (Throwable error) { outcome.put("exceptionClass", error.getClass().getName()); }
                    outcome.put("view", viewObservation(malformed));
                    Bundle truncated = new Bundle();
                    for (String key : saved.keySet()) {
                        if (saved.get(key) instanceof byte[]) truncated.putByteArray(key, new byte[] {0, 1, 2});
                    }
                    if (!truncated.isEmpty()) {
                        outcome.put("truncatedReturn", JSONObject.wrap(history(malformed.restoreState(truncated))));
                        outcome.put("truncatedView", viewObservation(malformed));
                    }
                    bad.set(outcome);
                } catch (Exception error) { throw new RuntimeException(error); }
            });
            observations.put("malformed", bad.get());
            passed = true;
        } catch (Throwable error) {
            try { result.put("error", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        } finally {
            try { result.put("status", passed ? "passed" : "failed").put("phase", phase)
                .put("token", token).put("observations", observations); } catch (Exception ignored) { }
            if (activity != null) try { ui(() -> {
                if (source != null) { root.removeView(source); source.destroy(); }
                if (restored != null) { root.removeView(restored); restored.destroy(); }
                if (malformed != null) malformed.destroy();
                activity.finish();
            }); } catch (Exception ignored) { }
            output.putString("result", result.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }

    private void recordRestoreCallback(String kind, WebView view, String url) {
        try {
            JSONObject callback = new JSONObject().put("kind", kind).put("url", JSONObject.wrap(url))
                .put("owner", view == restored).put("onUi", Looper.myLooper() == Looper.getMainLooper());
            synchronized (restoreCallbacks) { restoreCallbacks.put(callback); }
        } catch (org.json.JSONException error) {
            throw new IllegalStateException(error);
        }
    }
}
