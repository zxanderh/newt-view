package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.webkit.WebChromeClient;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;

/** Paired framework measurements for real document scroll ranges and offsets. */
public final class ProviderScrollMetricsInstrumentation extends Instrumentation {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONArray callbacks = new JSONArray();
    private String provider, base, url, phase = "startup";
    private long deadline;
    private HostActivity activity;
    private FrameworkScrollMetricsWebView view;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        provider = args.getString("expectedProvider");
        base = args.getString("baseUrl");
        start();
    }

    private long remaining(long cap) { return Math.max(0, Math.min(cap, deadline - SystemClock.elapsedRealtime())); }
    private static void require(boolean ok, String message) { if (!ok) throw new AssertionError(message); }

    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<Throwable> failure = new AtomicReference<>();
        main.post(() -> { try { action.run(); } catch (Throwable error) { failure.set(error); } finally { done.countDown(); } });
        require(done.await(remaining(8000), TimeUnit.MILLISECONDS), "UI timeout: " + phase);
        if (failure.get() != null) throw new RuntimeException(failure.get());
    }

    private JSONObject evaluate(String script) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<String> raw = new AtomicReference<>();
        ui(() -> view.evaluateJavascript(script, value -> { raw.set(value); done.countDown(); }));
        require(done.await(remaining(8000), TimeUnit.MILLISECONDS), "Evaluation timeout: " + phase);
        Object parsed = new JSONTokener(raw.get()).nextValue();
        require(parsed instanceof JSONObject, "Invalid document geometry: " + parsed);
        return (JSONObject) parsed;
    }

    private JSONObject sample(String label) throws Exception {
        JSONObject document = evaluate("({href:location.href,origin:location.origin,scrollX,scrollY,"
            + "scrollMaxX:window.scrollMaxX??(document.scrollingElement.scrollWidth-document.scrollingElement.clientWidth),"
            + "scrollMaxY:window.scrollMaxY??(document.scrollingElement.scrollHeight-document.scrollingElement.clientHeight),"
            + "width:document.scrollingElement.scrollWidth,height:document.scrollingElement.scrollHeight,"
            + "visualWidth:visualViewport.width,visualHeight:visualViewport.height,visualScale:visualViewport.scale,"
            + "devicePixelRatio,innerWidth,innerHeight})");
        AtomicReference<JSONObject> metrics = new AtomicReference<>();
        AtomicReference<String> currentUrl = new AtomicReference<>();
        ui(() -> {
            try {
                currentUrl.set(view.getUrl());
                metrics.set(new JSONObject().put("rangeX", view.rangeX()).put("rangeY", view.rangeY())
                    .put("extentX", view.extentX()).put("extentY", view.extentY())
                    .put("offsetX", view.offsetX()).put("offsetY", view.offsetY())
                    .put("viewWidth", view.getWidth()).put("viewHeight", view.getHeight())
                    .put("viewScrollX", view.getScrollX()).put("viewScrollY", view.getScrollY()));
            } catch (Exception error) { throw new RuntimeException(error); }
        });
        return new JSONObject().put("label", label).put("url", currentUrl.get()).put("document", document).put("metrics", metrics.get());
    }

    private JSONObject sampleContentHeight(String label) throws Exception {
        JSONObject document = evaluate("({href:location.href,origin:location.origin,documentHeight:document.documentElement.scrollHeight,"
            + "scrollingHeight:document.scrollingElement.scrollHeight,bodyHeight:document.body.scrollHeight,"
            + "visualHeight:visualViewport.height,visualScale:visualViewport.scale,devicePixelRatio})");
        AtomicReference<Integer> contentHeight = new AtomicReference<>();
        AtomicReference<String> currentUrl = new AtomicReference<>();
        ui(() -> { contentHeight.set(view.getContentHeight()); currentUrl.set(view.getUrl()); });
        return new JSONObject().put("label", label).put("url", currentUrl.get())
            .put("contentHeight", contentHeight.get()).put("document", document);
    }

    private JSONObject waitContentHeightStable(String label, double minimumDocumentHeight) throws Exception {
        long until = SystemClock.elapsedRealtime() + remaining(10000);
        JSONObject previous = null, current = null;
        int stable = 0;
        do {
            current = sampleContentHeight(label);
            JSONObject document = current.getJSONObject("document");
            boolean enough = document.optDouble("documentHeight") >= minimumDocumentHeight;
            if (enough && previous != null
                    && previous.optInt("contentHeight") == current.optInt("contentHeight")
                    && previous.getJSONObject("document").optDouble("documentHeight") == document.optDouble("documentHeight")
                    && previous.getJSONObject("document").optDouble("scrollingHeight") == document.optDouble("scrollingHeight")) {
                stable++;
            } else {
                stable = 0;
            }
            if (stable >= 2) return current;
            previous = current;
            Thread.sleep(100);
        } while (SystemClock.elapsedRealtime() < until && remaining(1) > 0);
        throw new AssertionError("WebView content height did not settle at " + label + ": " + current);
    }

    private JSONObject waitStable(String label, boolean expectScrolled) throws Exception {
        long until = SystemClock.elapsedRealtime() + remaining(9000);
        JSONObject previous = null, current = null;
        int stable = 0;
        do {
            current = sample(label);
            JSONObject doc = current.getJSONObject("document"), metrics = current.getJSONObject("metrics");
            boolean moved = doc.optDouble("scrollX") == 0 && Math.abs(doc.optDouble("scrollY") - 1500) < 1
                && metrics.optInt("offsetX") == 0 && metrics.optInt("offsetY") > 0;
            boolean atTop = doc.optDouble("scrollX") == 0 && doc.optDouble("scrollY") == 0
                && metrics.optInt("offsetX") == 0 && metrics.optInt("offsetY") == 0;
            if (previous != null && sameMetrics(previous.getJSONObject("metrics"), metrics)
                    && (expectScrolled ? moved : atTop)) stable++; else stable = 0;
            if (stable >= 2) return current;
            previous = current;
            Thread.sleep(100);
        } while (SystemClock.elapsedRealtime() < until && remaining(1) > 0);
        throw new AssertionError("Scroll metrics did not settle at " + label + ": " + current);
    }

    private static boolean sameMetrics(JSONObject left, JSONObject right) {
        for (String key : new String[] {"rangeX", "rangeY", "extentX", "extentY", "offsetX", "offsetY", "viewWidth", "viewHeight"}) {
            if (left.optInt(key, Integer.MIN_VALUE) != right.optInt(key, Integer.MAX_VALUE)) return false;
        }
        return true;
    }

    private static String geometryScript() {
        return "(()=>{let m=document.querySelector('meta[name=viewport]');if(!m){m=document.createElement('meta');m.name='viewport';document.head.appendChild(m)}"
            + "m.content='width=device-width, initial-scale=1';document.documentElement.style.cssText='margin:0;overflow:auto';"
            + "document.body.style.cssText='margin:0;overflow:visible';let e=document.createElement('div');e.id='scroll-metrics-target';"
            + "e.style.cssText='position:absolute;left:0;top:0;width:3000px;height:4500px;background:#eee';"
            + "document.body.replaceChildren(e);return {ok:true}})()";
    }

    @Override public void onStart() {
        deadline = SystemClock.elapsedRealtime() + 60000;
        Bundle output = new Bundle();
        JSONObject result = new JSONObject();
        boolean passed = false;
        try {
            require(provider != null && WebView.getCurrentWebViewPackage() != null
                && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}"), "Invalid fixture origin");
            base = base.replaceAll("/+$", "");
            url = base + "/javascript-page";
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            CountDownLatch loaded = new CountDownLatch(1);
            ui(() -> {
                activity.webView.destroy();
                view = new FrameworkScrollMetricsWebView(activity);
                activity.webView = view;
                activity.setContentView(view);
                view.getSettings().setJavaScriptEnabled(true);
                view.setWebViewClient(new WebViewClient() {
                    @Override public void onPageStarted(WebView actual, String pageUrl, android.graphics.Bitmap icon) {
                        addCallback("pageStarted", pageUrl, actual == view);
                    }
                    @Override public void onPageFinished(WebView actual, String pageUrl) {
                        addCallback("pageFinished", pageUrl, actual == view);
                        if (actual == view && url.equals(pageUrl)) loaded.countDown();
                    }
                });
                view.setWebChromeClient(new WebChromeClient() {
                    @Override public void onReceivedTitle(WebView actual, String title) {
                        addCallback("title", title, actual == view);
                    }
                });
                view.loadUrl(url);
            });
            require(loaded.await(remaining(15000), TimeUnit.MILLISECONDS), "Local fixture load timed out");
            JSONObject initialContentHeight = sampleContentHeight("initial");
            phase = "geometry";
            evaluate(geometryScript());
            Thread.sleep(800);
            evaluate("window.scrollTo(0,0);({ok:true})");
            result.put("top", waitStable("top", false));
            phase = "far-scroll";
            evaluate("window.scrollTo(0,1500);({ok:true})");
            result.put("far", waitStable("far", true));
            phase = "return-top";
            evaluate("window.scrollTo(0,0);({ok:true})");
            result.put("returnedTop", waitStable("returnedTop", false));

            phase = "content-height-fixed";
            JSONObject fixedContentHeight = waitContentHeightStable("fixed", 4000);
            phase = "content-height-expanded";
            evaluate("document.getElementById('scroll-metrics-target').style.height='6000px';({ok:true})");
            JSONObject expandedContentHeight = waitContentHeightStable("expanded", 5500);
            require(expandedContentHeight.optInt("contentHeight") > fixedContentHeight.optInt("contentHeight"),
                "WebView.getContentHeight did not increase after root content grew: " + fixedContentHeight + " -> " + expandedContentHeight);
            require(expandedContentHeight.getJSONObject("document").optDouble("documentHeight")
                    > fixedContentHeight.getJSONObject("document").optDouble("documentHeight"),
                "DOM document height did not increase after controlled mutation");
            result.put("contentHeights", new JSONObject().put("initial", initialContentHeight)
                .put("fixed", fixedContentHeight).put("expanded", expandedContentHeight));

            JSONObject topDoc = result.getJSONObject("top").getJSONObject("document");
            JSONObject farDoc = result.getJSONObject("far").getJSONObject("document");
            JSONObject topMetrics = result.getJSONObject("top").getJSONObject("metrics");
            JSONObject farMetrics = result.getJSONObject("far").getJSONObject("metrics");
            require(url.equals(result.getJSONObject("top").optString("url")) && url.equals(result.getJSONObject("far").optString("url")),
                "Scroll changed document URL");
            require((base).equals(topDoc.optString("origin")), "Unexpected fixture origin: " + topDoc);
            require(topDoc.optDouble("width") >= 2500 && topDoc.optDouble("height") >= 4000,
                "Fixture did not produce tall and wide document geometry: " + topDoc);
            require(topDoc.optDouble("visualWidth") > 0 && topDoc.optDouble("visualHeight") > 0
                && topDoc.optDouble("devicePixelRatio") > 0 && topDoc.optDouble("visualScale") > 0,
                "Missing viewport/scaling observations: " + topDoc);
            require(topMetrics.optInt("rangeX") > topMetrics.optInt("extentX")
                && topMetrics.optInt("rangeY") > topMetrics.optInt("extentY"),
                "Framework metrics did not report scrollable content: " + topMetrics);
            require(farDoc.optDouble("scrollX") == 0 && Math.abs(farDoc.optDouble("scrollY") - 1500) < 1
                && farMetrics.optInt("offsetX") == topMetrics.optInt("offsetX")
                && farMetrics.optInt("offsetY") > topMetrics.optInt("offsetY"),
                "Framework offsets did not track real document scrolling: " + farDoc + " / " + farMetrics);
            require(result.getJSONObject("returnedTop").getJSONObject("metrics").optInt("offsetX") == 0
                && result.getJSONObject("returnedTop").getJSONObject("metrics").optInt("offsetY") == 0,
                "Scroll did not return to top");
            result.put("scope", "Fixed document scroll ranges/offsets plus getContentHeight at initial, fixed-root, and expanded-root heights.");
            passed = true;
            result.put("status", "passed");
        } catch (Throwable error) {
            try { result.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        } finally {
            try { synchronized (callbacks) { result.put("callbacks", callbacks); } } catch (Exception ignored) { }
            if (activity != null) try { ui(activity::finish); } catch (Throwable ignored) { }
            output.putString("result", result.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }

    private void addCallback(String kind, String value, boolean owner) {
        try { synchronized (callbacks) { callbacks.put(new JSONObject().put("phase", phase).put("kind", kind)
            .put("value", value == null ? JSONObject.NULL : value).put("owner", owner)
            .put("onUi", Looper.myLooper() == Looper.getMainLooper())); } }
        catch (Exception ignored) { }
    }
}
