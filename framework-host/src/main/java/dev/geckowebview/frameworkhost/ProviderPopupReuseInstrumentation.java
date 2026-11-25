package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.Message;
import android.webkit.WebChromeClient;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONObject;
import org.json.JSONTokener;

/** Observe default single-window handling using one framework WebView. */
public final class ProviderPopupReuseInstrumentation extends Instrumentation {
    private Activity activity;
    private WebView view;
    private String base, provider;
    private final AtomicInteger creates = new AtomicInteger();

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        base = args.getString("baseUrl");
        provider = args.getString("expectedProvider");
        start();
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    private JSONObject evaluate(String script) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<String> result = new AtomicReference<>();
        runOnMainSync(() -> view.evaluateJavascript(script, value -> { result.set(value); done.countDown(); }));
        require(done.await(8, TimeUnit.SECONDS), "JavaScript observation timed out");
        return (JSONObject) new JSONTokener(result.get()).nextValue();
    }

    private JSONObject runCase(String token, String name) throws Exception {
        creates.set(0);
        String query = "?token=" + token + "&case=" + name;
        String main = base + "/popup-reuse-main" + query;
        String target = base + "/popup-reuse-target" + query;
        CountDownLatch mainLoaded = new CountDownLatch(1), targetLoaded = new CountDownLatch(1);
        AtomicReference<Boolean> sameView = new AtomicReference<>(false);
        AtomicReference<Boolean> defaultMultiple = new AtomicReference<>();
        runOnMainSync(() -> {
            defaultMultiple.set(view.getSettings().supportMultipleWindows());
            view.setWebViewClient(new WebViewClient() {
                @Override public void onPageFinished(WebView owner, String url) {
                    if (main.equals(url)) mainLoaded.countDown();
                    if (target.equals(url)) { sameView.set(owner == view); targetLoaded.countDown(); }
                }
            });
            view.loadUrl(main);
        });
        require(mainLoaded.await(12, TimeUnit.SECONDS), "Fixture main did not load: " + name);
        long deadline = android.os.SystemClock.elapsedRealtime() + 6000;
        while (!evaluate("({ready:window.fixtureReady===true})").getBoolean("ready")) {
            require(android.os.SystemClock.elapsedRealtime() < deadline, "Fixture did not render");
            Thread.sleep(50);
        }
        JSONObject point = evaluate(ProviderPopupInstrumentation.OPEN_BUTTON_POINT);
        int[] origin = new int[2];
        runOnMainSync(() -> { view.requestFocus(); view.getLocationOnScreen(origin); });
        String readGesture = "window.popupGesture||JSON.parse(sessionStorage.getItem('popup-gesture-"
            + name + "')||'{}')";
        JSONObject gesture = new JSONObject();
        for (int attempt = 0; attempt < 3; attempt++) {
            ProviderPopupInstrumentation.sendTouchTap(this, point, origin);
            targetLoaded.await(300, TimeUnit.MILLISECONDS);
            gesture = evaluate(readGesture);
            if (gesture.length() > 0) break;
        }
        boolean loaded = targetLoaded.await(8, TimeUnit.SECONDS);
        JSONObject result = new JSONObject().put("defaultMultipleWindows", defaultMultiple.get())
            .put("createCount", creates.get()).put("targetLoaded", loaded).put("sameView", sameView.get())
            .put("gesture", gesture);
        if (name.startsWith("script") && loaded) {
            result.put("windowOpenReturn",
                evaluate("({result:sessionStorage.getItem('popupReturn-" + name + "')})").optString("result"));
        }
        return result;
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        JSONObject result = new JSONObject();
        String token = UUID.randomUUID().toString().replace("-", "");
        boolean passed = false;
        try {
            require(provider != null && WebView.getCurrentWebViewPackage() != null
                && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}"), "Invalid fixture base");
            activity = startActivitySync(new Intent(getTargetContext(), HostActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            runOnMainSync(() -> {
                FrameLayout root = new FrameLayout(activity);
                activity.setContentView(root);
                view = new WebView(activity);
                view.setFocusableInTouchMode(true);
                view.getSettings().setJavaScriptEnabled(true);
                view.getSettings().setDomStorageEnabled(true);
                view.setWebChromeClient(new WebChromeClient() {
                    @Override public boolean onCreateWindow(WebView source, boolean dialog,
                            boolean gesture, Message message) {
                        creates.incrementAndGet();
                        return false;
                    }
                });
                root.addView(view, new FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
            });
            JSONObject cases = new JSONObject();
            for (String name : new String[]{"link", "form", "script", "script-noopener"}) {
                cases.put(name, runCase(token, name));
            }
            result.put("cases", cases).put("status", "passed");
            passed = true;
        } catch (Throwable error) {
            try { result.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); }
            catch (Exception ignored) { }
        } finally {
            try { result.put("token", token); } catch (Exception ignored) { }
            if (activity != null) runOnMainSync(() -> {
                if (view != null) view.destroy();
                activity.finish();
            });
            output.putString("result", result.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
