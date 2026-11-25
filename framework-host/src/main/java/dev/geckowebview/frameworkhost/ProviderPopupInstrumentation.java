package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.graphics.Bitmap;
import android.os.Bundle;
import android.os.Looper;
import android.os.Message;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebChromeClient;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONObject;
import org.json.JSONTokener;

/** Bounded paired WebChromeClient popup/window transport observations. */
public final class ProviderPopupInstrumentation extends Instrumentation {
    static final String OPEN_BUTTON_POINT = "(()=>{const r=document.getElementById('open').getBoundingClientRect();"
        + "const v=visualViewport,s=devicePixelRatio*v.scale;"
        + "return {x:(r.left+r.width/2-v.offsetLeft)*s,y:(r.top+r.height/2-v.offsetTop)*s};})()";
    private String provider, base;
    private boolean touchscreen;
    private Activity activity;
    private FrameLayout root;
    private WebView mainView, popupView;
    private String phase;
    private final AtomicReference<Throwable> callbackFailure = new AtomicReference<>();
    private final AtomicInteger creates = new AtomicInteger(), popupStarts = new AtomicInteger();
    private final AtomicInteger popupFinishes = new AtomicInteger(), closes = new AtomicInteger();
    private final AtomicInteger popupTransportSent = new AtomicInteger();
    private final AtomicReference<Boolean> createUserGesture = new AtomicReference<>(false);
    private final AtomicReference<Boolean> createDialog = new AtomicReference<>(false);
    private final AtomicReference<Boolean> createOwner = new AtomicReference<>(false);
    private final AtomicReference<Boolean> createOnUi = new AtomicReference<>(false);
    private final AtomicReference<Boolean> closeOwner = new AtomicReference<>(false);
    private final AtomicReference<Boolean> closeOnUi = new AtomicReference<>(false);
    private final AtomicReference<Boolean> defaultJsAutoOpen = new AtomicReference<>(false);

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        provider = args.getString("expectedProvider");
        base = args.getString("baseUrl");
        touchscreen = "touch".equals(args.getString("popupInput"));
        start();
    }

    private static void require(boolean ok, String message) {
        if (!ok) throw new AssertionError(message);
    }

    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<Throwable> failure = new AtomicReference<>();
        runOnMainSync(() -> { try { action.run(); } catch (Throwable error) { failure.set(error); } finally { done.countDown(); } });
        require(done.await(8, TimeUnit.SECONDS), "UI operation timed out");
        if (failure.get() != null) throw new RuntimeException(failure.get());
        if (callbackFailure.get() != null) throw new RuntimeException(callbackFailure.get());
    }

    private JSONObject evaluate(WebView view, String script) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<String> value = new AtomicReference<>();
        ui(() -> view.evaluateJavascript(script, result -> { value.set(result); done.countDown(); }));
        require(done.await(8, TimeUnit.SECONDS), "JavaScript observation timed out");
        Object parsed = new JSONTokener(value.get()).nextValue();
        require(parsed instanceof JSONObject, "Invalid JavaScript observation: " + parsed);
        return (JSONObject) parsed;
    }

    private void installChromeClient(WebView view) {
        view.setWebChromeClient(new WebChromeClient() {
            @Override public boolean onCreateWindow(WebView source, boolean isDialog,
                    boolean isUserGesture, Message resultMsg) {
                if (source != mainView) {
                    callbackFailure.compareAndSet(null, new AssertionError("Popup request source mismatch"));
                    return false;
                }
                if (Looper.myLooper() != Looper.getMainLooper()) {
                    callbackFailure.compareAndSet(null, new AssertionError("onCreateWindow off UI"));
                }
                creates.incrementAndGet();
                createUserGesture.set(isUserGesture);
                createDialog.set(isDialog);
                createOwner.set(source == mainView);
                createOnUi.set(Looper.myLooper() == Looper.getMainLooper());
                if ("reject".equals(phase)) return false;

                WebView popup = popupView;
                root.addView(popup, new FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
                WebView.WebViewTransport transport = (WebView.WebViewTransport) resultMsg.obj;
                transport.setWebView(popup);
                source.post(() -> {
                    resultMsg.sendToTarget();
                    popupTransportSent.incrementAndGet();
                });
                return true;
            }

            @Override public void onCloseWindow(WebView window) {
                closeOwner.set(window == popupView);
                closeOnUi.set(Looper.myLooper() == Looper.getMainLooper());
                if (Looper.myLooper() != Looper.getMainLooper() || window != popupView) {
                    callbackFailure.compareAndSet(null, new AssertionError("Popup close callback ownership/thread mismatch"));
                }
                closes.incrementAndGet();
                root.removeView(window);
                window.destroy();
                popupView = null;
            }
        });
    }

    private WebView preparePopup() {
        WebView popup = new WebView(activity);
        popup.getSettings().setJavaScriptEnabled(true);
        popup.getSettings().setDomStorageEnabled(true);
        popup.setWebViewClient(new WebViewClient() {
            @Override public void onPageStarted(WebView view, String url, Bitmap icon) {
                popupStarts.incrementAndGet();
                if (view != popup) callbackFailure.compareAndSet(null, new AssertionError("Popup start owner mismatch"));
            }
            @Override public void onPageFinished(WebView view, String url) {
                popupFinishes.incrementAndGet();
                if (view != popup) callbackFailure.compareAndSet(null, new AssertionError("Popup finish owner mismatch"));
            }
        });
        installChromeClient(popup);
        return popup;
    }

    private void activateOpenButton() throws Exception {
        long deadline = SystemClock.elapsedRealtime() + 6000;
        while (!evaluate(mainView, "({ready:window.popupPainted===true})").getBoolean("ready")) {
            require(SystemClock.elapsedRealtime() < deadline, "Popup page never rendered");
            Thread.sleep(50);
        }
        for (int attempt = 0; attempt < 3; attempt++) {
            if (touchscreen) {
                tapOpenButton();
            } else {
                ui(() -> mainView.requestFocus());
                JSONObject focus = evaluate(mainView,
                    "(()=>{document.getElementById('open').focus();return {id:document.activeElement.id};})()");
                require("open".equals(focus.getString("id")), "Popup button could not receive Android key input");
                sendKeyDownUpSync(KeyEvent.KEYCODE_ENTER);
            }
            Thread.sleep(300);
            if (evaluate(mainView, "({received:window.trustedClick===true})").getBoolean("received")) return;
        }
        throw new AssertionError("Popup page did not receive trusted Android input");
    }

    private void tapOpenButton() throws Exception {
        JSONObject point = evaluate(mainView, OPEN_BUTTON_POINT);
        int[] origin = new int[2];
        ui(() -> mainView.getLocationOnScreen(origin));
        sendTouchTap(this, point, origin);
    }

    static void sendTouchTap(Instrumentation instrumentation, JSONObject point, int[] origin) throws Exception {
        MotionEvent.PointerProperties finger = new MotionEvent.PointerProperties();
        finger.id = 0;
        finger.toolType = MotionEvent.TOOL_TYPE_FINGER;
        MotionEvent.PointerCoords location = new MotionEvent.PointerCoords();
        location.x = origin[0] + (float) point.getDouble("x");
        location.y = origin[1] + (float) point.getDouble("y");
        location.size = 1;
        long down = SystemClock.uptimeMillis();
        for (int action : new int[] {MotionEvent.ACTION_DOWN, MotionEvent.ACTION_UP}) {
            location.pressure = action == MotionEvent.ACTION_DOWN ? 1 : 0;
            MotionEvent event = MotionEvent.obtain(down, SystemClock.uptimeMillis(), action, 1,
                new MotionEvent.PointerProperties[] {finger}, new MotionEvent.PointerCoords[] {location},
                0, 0, 1, 1, 0, 0, InputDevice.SOURCE_TOUCHSCREEN, 0);
            try { instrumentation.sendPointerSync(event); } finally { event.recycle(); }
        }
    }

    private void resetCase(String nextPhase) throws Exception {
        phase = nextPhase;
        creates.set(0); popupStarts.set(0); popupFinishes.set(0); closes.set(0); popupTransportSent.set(0);
        createUserGesture.set(false); createDialog.set(false);
        createOwner.set(false); createOnUi.set(false); closeOwner.set(false); closeOnUi.set(false);
        defaultJsAutoOpen.set(false);
        ui(() -> {
            if ("accept".equals(nextPhase)) popupView = preparePopup();
            if (mainView == null) {
                mainView = new WebView(activity);
                mainView.setFocusableInTouchMode(true);
                mainView.getSettings().setJavaScriptEnabled(true);
                mainView.getSettings().setSupportMultipleWindows(true);
                installChromeClient(mainView);
                root.addView(mainView, 0, new FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
            }
            defaultJsAutoOpen.set(mainView.getSettings().getJavaScriptCanOpenWindowsAutomatically());
        });
    }

    private JSONObject runCase(String token, String currentPhase, boolean accept) throws Exception {
        resetCase(currentPhase);
        String mainUrl = base + "/popup-main?token=" + token + "&phase=" + currentPhase;
        String targetUrl = base + "/popup-target?token=" + token + "&phase=" + currentPhase;
        CountDownLatch mainLoaded = new CountDownLatch(1);
        ui(() -> {
            mainView.setWebViewClient(new WebViewClient() {
                @Override public void onPageFinished(WebView view, String url) {
                    if (view == mainView && mainUrl.equals(url)) mainLoaded.countDown();
                }
            });
            mainView.loadUrl(mainUrl);
        });
        require(mainLoaded.await(12, TimeUnit.SECONDS), "Popup main document did not load: " + currentPhase);
        activateOpenButton();
        if (accept) {
            long end = SystemClock.elapsedRealtime() + 12000;
            while ((creates.get() == 0 || popupFinishes.get() == 0 || closes.get() == 0)
                    && SystemClock.elapsedRealtime() < end) Thread.sleep(50);
        } else {
            long end = SystemClock.elapsedRealtime() + 5000;
            while (creates.get() == 0 && SystemClock.elapsedRealtime() < end) Thread.sleep(50);
        }
        JSONObject page = evaluate(mainView,
            "({href:location.href,origin:location.origin,trusted:window.trustedClick===true,"
            + "activation:window.popupActivation===true,openResult:window.openResult||null,message:window.popupMessage||null,"
            + "sourceOk:window.popupSourceOk===true})");
        return new JSONObject().put("mainUrl", mainUrl).put("targetUrl", targetUrl)
            .put("createCount", creates.get()).put("isUserGesture", createUserGesture.get())
            .put("isDialog", createDialog.get()).put("createOwner", createOwner.get())
            .put("createOnUi", createOnUi.get())
            .put("defaultJsAutoOpen", defaultJsAutoOpen.get())
            .put("transportSent", popupTransportSent.get())
            .put("popupStarts", popupStarts.get()).put("popupFinishes", popupFinishes.get())
            .put("closeCallbacks", closes.get()).put("closeOwner", closeOwner.get())
            .put("closeOnUi", closeOnUi.get()).put("page", page);
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        JSONObject result = new JSONObject();
        boolean passed = false;
        String token = UUID.randomUUID().toString().replace("-", "");
        try {
            require(provider != null && WebView.getCurrentWebViewPackage() != null
                && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}"), "Invalid fixture base");
            base = base.replaceAll("/+$", "");
            activity = startActivitySync(new Intent(getTargetContext(), HostActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            root = new FrameLayout(activity);
            ui(() -> activity.setContentView(root));
            result.put("rejected", runCase(token, "reject", false));
            result.put("accepted", runCase(token, "accept", true));
            JSONObject rejected = result.getJSONObject("rejected");
            require(rejected.getInt("createCount") == 1 && rejected.getBoolean("isUserGesture"),
                "Rejected popup was not requested by a user gesture");
            require(rejected.getInt("transportSent") == 0 && rejected.getInt("popupStarts") == 0,
                "Rejected popup created a WebView");

            JSONObject accepted = result.getJSONObject("accepted");
            JSONObject acceptedPage = accepted.getJSONObject("page");
            require(accepted.getInt("createCount") == 1 && accepted.getBoolean("isUserGesture"),
                "Accepted popup was not requested by a user gesture");
            require(accepted.getInt("transportSent") == 1 && accepted.getInt("popupStarts") > 0
                && accepted.getInt("popupFinishes") > 0, "Popup WebView transport did not load target");
            require(acceptedPage.getBoolean("sourceOk"), "Popup opener message failed");
            require(accepted.getInt("closeCallbacks") == 1, "onCloseWindow was not called exactly once");
            if (callbackFailure.get() != null) throw new RuntimeException(callbackFailure.get());
            result.put("token", token).put("status", "passed");
            passed = true;
        } catch (Throwable error) {
            try { result.put("token", token).put("status", "failed")
                .put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        } finally {
            if (activity != null) {
                runOnMainSync(() -> {
                    if (popupView != null) { root.removeView(popupView); popupView.destroy(); }
                    if (mainView != null) { root.removeView(mainView); mainView.destroy(); }
                    activity.finish();
                });
            }
            output.putString("result", result.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
