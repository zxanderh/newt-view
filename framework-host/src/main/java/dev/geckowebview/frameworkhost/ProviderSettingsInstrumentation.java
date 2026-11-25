package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.util.Base64;
import java.nio.charset.StandardCharsets;
import java.net.HttpURLConnection;
import java.net.URL;
import java.lang.reflect.Method;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.UUID;
import org.json.JSONObject;
import org.json.JSONArray;

/** Records framework WebSettings defaults, mutations and observable per-view effects. */
public final class ProviderSettingsInstrumentation extends Instrumentation {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONObject observations = new JSONObject();
    private final AtomicInteger loads = new AtomicInteger();
    private final AtomicInteger siblingLoads = new AtomicInteger();
    private HostActivity host;
    private WebView first, second;
    private String expectedProvider;
    private String baseUrl;
    private String token;
    private long deadline;
    private static final String URL = "data:text/html,<title>before</title><script>document.title='script-ran'</script>";
    @Override public void onCreate(Bundle args) { super.onCreate(args); expectedProvider = args.getString("expectedProvider"); baseUrl = args.getString("baseUrl"); start(); }
    private void require(boolean value, String text) { if (!value) throw new AssertionError(text); }
    private long remaining() { return Math.max(0, deadline - SystemClock.elapsedRealtime()); }
    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<Throwable> failure = new AtomicReference<>();
        main.post(() -> { try { action.run(); } catch (Throwable error) { failure.set(error); } finally { done.countDown(); } });
        require(done.await(Math.min(remaining(), 8000), TimeUnit.MILLISECONDS), "UI timed out");
        if (failure.get() != null) throw new RuntimeException(failure.get());
    }
    private JSONObject snapshot(WebSettings settings) throws Exception {
        JSONObject result = new JSONObject();
        String[] names = {"getJavaScriptEnabled", "getUserAgentString", "getDomStorageEnabled", "getDatabaseEnabled",
            "getLoadsImagesAutomatically", "getBlockNetworkImage", "getBlockNetworkLoads", "getCacheMode", "getTextZoom",
            "getDefaultFontSize", "getDefaultFixedFontSize", "getMinimumFontSize", "getMinimumLogicalFontSize",
            "getAllowFileAccess", "getAllowContentAccess", "getAllowFileAccessFromFileURLs", "getAllowUniversalAccessFromFileURLs",
            "getMixedContentMode", "getMediaPlaybackRequiresUserGesture", "getUseWideViewPort", "getLoadWithOverviewMode",
            "getBuiltInZoomControls", "getDisplayZoomControls", "supportZoom", "supportMultipleWindows", "getJavaScriptCanOpenWindowsAutomatically",
            "getDefaultTextEncodingName", "getStandardFontFamily", "getFixedFontFamily", "getSerifFontFamily", "getSansSerifFontFamily",
            "getCursiveFontFamily", "getFantasyFontFamily", "getSafeBrowsingEnabled"};
        for (String name : names) {
            try { Object value = WebSettings.class.getMethod(name).invoke(settings); result.put(name, value == null ? JSONObject.NULL : value); }
            catch (Throwable error) { result.put(name, new JSONObject().put("error", error.toString())); }
        }
        return result;
    }
    private void waitLoad(int target) throws Exception {
        long end = Math.min(deadline, SystemClock.elapsedRealtime() + 12000);
        while (loads.get() < target && SystemClock.elapsedRealtime() < end) Thread.sleep(50);
        require(loads.get() >= target, "Navigation timed out");
    }
    private JSONObject viewState(WebView view) throws Exception {
        AtomicReference<JSONObject> value = new AtomicReference<>();
        ui(() -> { try { value.set(new JSONObject().put("title", view.getTitle()).put("url", view.getUrl())); } catch (Exception error) { throw new RuntimeException(error); } });
        return value.get();
    }
    private String eval(WebView view, String source) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<String> value = new AtomicReference<>();
        ui(() -> view.evaluateJavascript(source, result -> { value.set(result); done.countDown(); }));
        require(done.await(Math.min(remaining(), 8000), TimeUnit.MILLISECONDS), "JS result timed out");
        return value.get();
    }
    private String measureAppliedTextZoom(String source, String initial, String firstMeasurementKey) throws Exception {
        JSONObject before = new JSONObject(initial);
        long end = Math.min(deadline, SystemClock.elapsedRealtime() + 5000);
        String measurement = eval(first, source);
        observations.put(firstMeasurementKey, measurement);
        while (SystemClock.elapsedRealtime() < end) {
            JSONObject current = new JSONObject(measurement);
            if (current.getDouble("height") >= before.getDouble("height") * 1.4
                    && current.getDouble("frameHeight") >= before.getDouble("frameHeight") * 1.4) {
                break;
            }
            Thread.sleep(50);
            measurement = eval(first, source);
        }
        return measurement;
    }
    private void marker(String phase) throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(baseUrl + "/settings-phase?token=" + token + "&phase=" + phase).openConnection();
        connection.setConnectTimeout((int) leftTime(5000));
        connection.setReadTimeout((int) leftTime(5000));
        try { require(connection.getResponseCode() == 200, "Fixture marker failed: " + phase); }
        finally { connection.disconnect(); }
    }
    private long leftTime(long maximum) { return Math.max(1, Math.min(maximum, remaining())); }
    @Override public void onStart() {
        deadline = SystemClock.elapsedRealtime() + 65000;
        Bundle output = new Bundle(); JSONObject result = new JSONObject(); boolean passed = false;
        try {
            require(expectedProvider != null && WebView.getCurrentWebViewPackage() != null && expectedProvider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(baseUrl != null && baseUrl.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}/?"), "Invalid fixture origin");
            if (baseUrl.endsWith("/")) baseUrl = baseUrl.substring(0, baseUrl.length() - 1);
            token = UUID.randomUUID().toString();
            host = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            first = host.webView;
            AtomicReference<JSONObject> defaultsA = new AtomicReference<>(), defaultsB = new AtomicReference<>();
            ui(() -> {
                try {
                    second = new WebView(host);
                    defaultsA.set(snapshot(first.getSettings())); defaultsB.set(snapshot(second.getSettings()));
                    first.setWebViewClient(new WebViewClient() { @Override public void onPageFinished(WebView v, String uri) { if (uri != null && uri.startsWith("data:text/html")) loads.incrementAndGet(); } });
                    second.setWebViewClient(new WebViewClient() { @Override public void onPageFinished(WebView v, String uri) { if (uri != null && uri.startsWith("data:text/html")) siblingLoads.incrementAndGet(); } });
                    first.loadUrl(URL);
                } catch (Exception error) { throw new RuntimeException(error); }
            });
            observations.put("defaultsA", defaultsA.get()).put("defaultsB", defaultsB.get());
            waitLoad(1); observations.put("javascriptDefaultPage", viewState(first));
            ui(() -> { first.getSettings().setJavaScriptEnabled(true); first.loadUrl(URL); });
            waitLoad(2); observations.put("javascriptEnabledPage", viewState(first));
            ui(() -> second.loadUrl(URL));
            long siblingDeadline = Math.min(deadline, SystemClock.elapsedRealtime() + 12000);
            while (siblingLoads.get() < 1 && SystemClock.elapsedRealtime() < siblingDeadline) Thread.sleep(50);
            require(siblingLoads.get() >= 1, "Sibling navigation timed out");
            observations.put("javascriptSiblingPage", viewState(second));
            observations.put("defaultNavigatorUserAgent", eval(first, "navigator.userAgent"));
            ui(() -> { first.getSettings().setUserAgentString("ProbeAgent/42"); first.loadUrl(URL); });
            waitLoad(3);
            observations.put("overrideNavigatorUserAgent", eval(first, "navigator.userAgent"));
            AtomicReference<JSONObject> changed = new AtomicReference<>(), sibling = new AtomicReference<>();
            ui(() -> { try { changed.set(snapshot(first.getSettings())); sibling.set(snapshot(second.getSettings())); } catch (Exception error) { throw new RuntimeException(error); } });
            observations.put("changedA", changed.get()).put("unchangedB", sibling.get());
            ui(() -> { first.getSettings().setUserAgentString(null); first.loadUrl(URL); });
            waitLoad(4); observations.put("resetNavigatorUserAgent", eval(first, "navigator.userAgent"));
            AtomicReference<JSONObject> reset = new AtomicReference<>();
            ui(() -> { try { reset.set(snapshot(first.getSettings())); } catch (Exception error) { throw new RuntimeException(error); } });
            observations.put("resetA", reset.get());
            String fixture = "<!doctype html><meta name='viewport' content='width=device-width,initial-scale=1'>" +
                "<span id='text' style='font-size:20px'>Zoom probe</span>" +
                "<img id='image' src='IMAGE_URL'>" +
                "<iframe id='frame' srcdoc=\"<span id='text' style='font-size:20px'>Frame probe</span>\"></iframe>";
            String urlA = baseUrl + "/settings-image-a?token=" + token;
            String urlB = baseUrl + "/settings-image-b?token=" + token;
            String urlC = baseUrl + "/settings-image-c?token=" + token;
            String fixtureA = "data:text/html;base64," + Base64.encodeToString(fixture.replace("IMAGE_URL", urlA).getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
            String fixtureB = "data:text/html;base64," + Base64.encodeToString(fixture.replace("IMAGE_URL", urlB).getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
            String fixtureC = "data:text/html;base64," + Base64.encodeToString(fixture.replace("IMAGE_URL", urlC).getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
            String measure = "(()=>{let t=document.getElementById('text'),i=document.getElementById('image'),f=document.getElementById('frame').contentDocument.getElementById('text');return {height:t.getBoundingClientRect().height,font:getComputedStyle(t).fontSize,frameHeight:f.getBoundingClientRect().height,frameFont:getComputedStyle(f).fontSize,imageComplete:i.complete,imageWidth:i.naturalWidth}})()";
            ui(() -> { first.loadUrl(fixtureA); });
            waitLoad(5);
            String initialMeasurement = eval(first, measure);
            observations.put("zoom100ImagesEnabled", initialMeasurement);
            ui(() -> first.getSettings().setTextZoom(200));
            observations.put("zoom200BeforeNavigation",
                measureAppliedTextZoom(measure, initialMeasurement, "zoom200FirstLiveMeasurement"));
            ui(() -> { first.getSettings().setLoadsImagesAutomatically(false); first.loadUrl(fixtureB); });
            waitLoad(6);
            observations.put("zoom200ImagesDisabled",
                measureAppliedTextZoom(measure, initialMeasurement, "zoom200FirstMeasurement"));
            marker("disabled-complete");
            AtomicReference<JSONObject> zoomA = new AtomicReference<>(), zoomB = new AtomicReference<>();
            ui(() -> { try { zoomA.set(snapshot(first.getSettings())); zoomB.set(snapshot(second.getSettings())); } catch (Exception error) { throw new RuntimeException(error); } });
            observations.put("zoomAndImagesA", zoomA.get()).put("zoomAndImagesB", zoomB.get());
            marker("reenabling");
            ui(() -> { first.getSettings().setLoadsImagesAutomatically(true); first.loadUrl(fixtureC); });
            waitLoad(7); observations.put("zoom200ImagesReenabled", eval(first, measure));
            marker("reenabled-complete");
            // Both documents are already loaded. Reverse the two settings and
            // issue both fresh parser loads in one owner-Looper task.
            AtomicReference<Boolean> firstSwapped = new AtomicReference<>(), secondSwapped = new AtomicReference<>();
            ui(() -> {
                first.getSettings().setJavaScriptEnabled(false);
                second.getSettings().setJavaScriptEnabled(true);
                firstSwapped.set(first.getSettings().getJavaScriptEnabled());
                secondSwapped.set(second.getSettings().getJavaScriptEnabled());
                first.loadUrl(URL + "%3C!--swap-first--%3E");
                second.loadUrl(URL + "%3C!--swap-second--%3E");
            });
            waitLoad(8);
            long swappedDeadline = Math.min(deadline, SystemClock.elapsedRealtime() + 12000);
            while (siblingLoads.get() < 2 && SystemClock.elapsedRealtime() < swappedDeadline) Thread.sleep(50);
            require(siblingLoads.get() >= 2, "Swapped sibling navigation timed out");
            observations.put("javascriptSwapSettings", new JSONObject().put("first", firstSwapped.get()).put("second", secondSwapped.get()));
            observations.put("javascriptSwapFirstPage", viewState(first));
            observations.put("javascriptSwapSecondPage", viewState(second));
            AtomicReference<JSONObject> legacy = new AtomicReference<>();
            ui(() -> {
                try {
                    WebSettings a = first.getSettings(), b = second.getSettings();
                    JSONObject values = new JSONObject();
                    JSONArray form = new JSONArray().put(a.getSaveFormData());
                    JSONArray password = new JSONArray().put(a.getSavePassword());
                    JSONArray light = new JSONArray().put(a.getLightTouchEnabled());
                    a.setSaveFormData(true); a.setSavePassword(true); a.setLightTouchEnabled(true);
                    form.put(a.getSaveFormData()); password.put(a.getSavePassword()); light.put(a.getLightTouchEnabled());
                    a.setSaveFormData(false); a.setSavePassword(false); a.setLightTouchEnabled(false);
                    form.put(a.getSaveFormData()); password.put(a.getSavePassword()); light.put(a.getLightTouchEnabled());
                    JSONArray zoom = new JSONArray().put(a.getDefaultZoom().name());
                    a.setDefaultZoom(WebSettings.ZoomDensity.FAR); zoom.put(a.getDefaultZoom().name());
                    a.setDefaultZoom(WebSettings.ZoomDensity.CLOSE); zoom.put(a.getDefaultZoom().name());
                    JSONArray databasePath = new JSONArray().put(a.getDatabasePath());
                    a.setDatabasePath("/example/legacy-a"); databasePath.put(a.getDatabasePath());
                    a.setDatabasePath("/example/legacy-b"); databasePath.put(a.getDatabasePath());
                    JSONArray plugins = new JSONArray().put(a.getPluginState().name());
                    JSONArray siblingPlugins = new JSONArray().put(b.getPluginState().name());
                    for (WebSettings.PluginState state : new WebSettings.PluginState[] {
                            WebSettings.PluginState.ON, WebSettings.PluginState.ON_DEMAND, WebSettings.PluginState.OFF}) {
                        a.setPluginState(state); plugins.put(a.getPluginState().name()); siblingPlugins.put(b.getPluginState().name());
                    }
                    legacy.set(values.put("saveFormData", form).put("savePassword", password)
                        .put("lightTouch", light).put("defaultZoom", zoom).put("databasePath", databasePath)
                        .put("pluginState", plugins).put("siblingPluginState", siblingPlugins));
                } catch (Exception error) { throw new RuntimeException(error); }
            });
            observations.put("legacySettings", legacy.get());
            passed = true; result.put("status", "passed");
        } catch (Throwable error) { try { result.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { } }
        finally {
            try { result.put("token", token).put("observations", observations).put("limitations", "Selected JavaScript, user-agent, text zoom and image observations only; broader settings remain untested."); } catch (Exception ignored) { }
            if (host != null) { try { ui(() -> { if (second != null) second.destroy(); host.finish(); }); } catch (Exception ignored) { } }
            output.putString("result", result.toString()); finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
