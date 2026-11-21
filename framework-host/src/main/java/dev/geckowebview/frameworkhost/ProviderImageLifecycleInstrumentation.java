package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;

/** Stock framework observation matching ImageLifecycleProbeActivity. */
public final class ProviderImageLifecycleInstrumentation extends Instrumentation {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONObject observations = new JSONObject();
    private final JSONArray events = new JSONArray(), callbacks = new JSONArray();
    private final AtomicReference<Throwable> callbackError = new AtomicReference<>();
    private String base, provider, token, phase = "startup";
    private long deadline;
    private boolean cssProbe;
    private HostActivity activity;
    private WebView view;
    @Override public void onCreate(Bundle args) { super.onCreate(args); base = args.getString("baseUrl"); provider = args.getString("expectedProvider"); cssProbe = "true".equals(args.getString("cssProbe")); start(); }
    private long remaining(long max) { return Math.max(0, Math.min(max, deadline - SystemClock.elapsedRealtime())); }
    private static void require(boolean value, String message) { if (!value) throw new AssertionError(message); }
    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<Throwable> error = new AtomicReference<>();
        main.post(() -> { try { action.run(); } catch (Throwable failure) { error.set(failure); } finally { done.countDown(); } });
        require(done.await(remaining(8000), TimeUnit.MILLISECONDS), "UI timeout: " + phase);
        if (error.get() != null) throw new RuntimeException(error.get());
        if (callbackError.get() != null) throw new RuntimeException(callbackError.get());
    }
    private void event(String name) throws Exception { events.put(new JSONObject().put("name", name).put("elapsedMs", SystemClock.elapsedRealtime())); }
    private Object eval(String expression) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<String> value = new AtomicReference<>();
        ui(() -> view.evaluateJavascript(expression, result -> {
            boolean onUi = Looper.myLooper() == Looper.getMainLooper();
            try { synchronized (callbacks) { callbacks.put(new JSONObject().put("phase", phase).put("kind", "eval").put("onUi", onUi)); } }
            catch (Throwable error) { callbackError.compareAndSet(null, error); }
            if (!onUi) callbackError.compareAndSet(null, new AssertionError("Evaluation callback off UI"));
            value.set(result); done.countDown();
        }));
        require(done.await(remaining(8000), TimeUnit.MILLISECONDS), "Evaluation timeout: " + phase);
        if (callbackError.get() != null) throw new RuntimeException(callbackError.get());
        require(value.get() != null, "No evaluation result: " + phase);
        return new JSONTokener(value.get()).nextValue();
    }
    private String markerScript(String name) {
        return "(()=>{let x=new XMLHttpRequest();x.open('GET'," + JSONObject.quote(base + "/image-lifecycle-phase?token=" + token + "&case=" + name) + ",false);x.send();return x.status;})()";
    }
    private void marker(String name) throws Exception {
        Object value = eval(markerScript(name));
        require(value instanceof Number && ((Number) value).intValue() == 200, "Fixture marker failed: " + name + " " + value);
    }
    private JSONObject snapshot() throws Exception {
        Object value = eval("imageGate.snapshotAll()");
        require(value instanceof JSONObject, "Missing lifecycle snapshot: " + value);
        return (JSONObject) value;
    }
    @Override public void onStart() {
        deadline = SystemClock.elapsedRealtime() + 70000;
        Bundle output = new Bundle(); JSONObject result = new JSONObject(); boolean passed = false;
        try {
            require(provider != null && WebView.getCurrentWebViewPackage() != null && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}/?"), "Invalid fixture origin");
            if (base.endsWith("/")) base = base.substring(0, base.length() - 1);
            token = UUID.randomUUID().toString();
            String expected = base + "/image-lifecycle?token=" + token + (cssProbe ? "&css=1" : "");
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            view = activity.webView;
            CountDownLatch loaded = new CountDownLatch(1);
            ui(() -> {
                view.getSettings().setJavaScriptEnabled(true);
                view.getSettings().setLoadsImagesAutomatically(false);
                view.setWebViewClient(new WebViewClient() {
                    @Override public void onPageFinished(WebView actual, String url) {
                        boolean owner = actual == view, onUi = Looper.myLooper() == Looper.getMainLooper();
                        try { synchronized (callbacks) { callbacks.put(new JSONObject().put("phase", phase).put("kind", "pageFinished")
                            .put("url", url == null ? JSONObject.NULL : url).put("owner", owner).put("onUi", onUi)); } }
                        catch (Throwable error) { callbackError.compareAndSet(null, error); }
                        if (!owner || !onUi) callbackError.compareAndSet(null, new AssertionError("Page callback identity/thread"));
                        if (owner && expected.equals(url)) loaded.countDown();
                    }
                });
                view.loadUrl(expected);
            });
            event("disabled");
            require(loaded.await(remaining(15000), TimeUnit.MILLISECONDS), "Lifecycle fixture load timed out");
            if (callbackError.get() != null) throw new RuntimeException(callbackError.get());
            phase = "setup";
            String imageUrl = base + "/image-lifecycle-image?token=" + token + "&case=";
            eval("(()=>{const u=" + JSONObject.quote(imageUrl) + ";imageGate.start({top:u+'top',detached:u+'detached',shadow:u+'shadow',frame:u+'frame'});return true})()");
            long until = SystemClock.elapsedRealtime() + remaining(5000);
            while (!Boolean.TRUE.equals(eval("imageGate.ready")) && SystemClock.elapsedRealtime() < until) Thread.sleep(100);
            require(Boolean.TRUE.equals(eval("imageGate.ready")), "Frame did not become ready");
            eval("imageGate.exerciseExtras(" + JSONObject.quote(base) + "," + JSONObject.quote(token) + ");true");
            if (cssProbe) {
                eval("imageGate.exerciseCss(" + JSONObject.quote(base) + "," + JSONObject.quote(token) + ");true");
                long cssUntil = SystemClock.elapsedRealtime() + remaining(5000);
                while (!Boolean.TRUE.equals(eval("!!imageGate.cssFrameReady")) && SystemClock.elapsedRealtime() < cssUntil) Thread.sleep(100);
                require(Boolean.TRUE.equals(eval("!!imageGate.cssFrameReady")), "CSS frame did not become ready");
                marker("css-created");
            }
            Thread.sleep(500);
            phase = "disabled"; observations.put("disabled", snapshot()); event("disabled");
            marker("disabled-complete");
            if (cssProbe) marker("css-before-enable");
            phase = "reenabling"; ui(() -> view.getSettings().setLoadsImagesAutomatically(true)); event("enabled");
            marker("reenabled");
            Thread.sleep(1200);
            phase = "reenabled"; observations.put("reenabled", snapshot()); event("reenabled");
            if (cssProbe) marker("css-settled");
            AtomicReference<String> actual = new AtomicReference<>(); ui(() -> actual.set(view.getUrl()));
            require(expected.equals(actual.get()), "Wrong lifecycle document URL");
            result.put("documentUrl", actual.get());
            passed = true; result.put("status", "passed");
        } catch (Throwable error) { try { result.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { } }
        finally {
            try { result.put("token", token).put("baseUrl", base).put("cssProbe", cssProbe).put("observations", observations).put("events", events);
                synchronized (callbacks) { result.put("callbacks", callbacks); }
                result.put("limitations", "Observation only; no candidate parity claim or unobserved image types covered."); } catch (Exception ignored) { }
            if (activity != null) try { ui(activity::finish); } catch (Throwable ignored) { }
            output.putString("result", result.toString()); finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
