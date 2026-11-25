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

/** Records storage behavior without asserting unmeasured platform semantics. */
public final class ProviderDomStorageInstrumentation extends Instrumentation {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONObject observations = new JSONObject();
    private final JSONArray events = new JSONArray();
    private final AtomicReference<Throwable> callbackError = new AtomicReference<>();
    private String base, provider, token, phase = "startup";
    private long deadline;
    private HostActivity host;
    private WebView a, b, c;
    @Override public void onCreate(Bundle args) { super.onCreate(args); base = args.getString("baseUrl"); provider = args.getString("expectedProvider"); start(); }
    private long left(long max) { return Math.max(0, Math.min(max, deadline - SystemClock.elapsedRealtime())); }
    private static void require(boolean condition, String text) { if (!condition) throw new AssertionError(text); }
    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<Throwable> failure = new AtomicReference<>();
        main.post(() -> { try { action.run(); } catch (Throwable error) { failure.set(error); } finally { done.countDown(); } });
        require(done.await(left(8000), TimeUnit.MILLISECONDS), "UI timeout: " + phase);
        if (failure.get() != null) throw new RuntimeException(failure.get());
        if (callbackError.get() != null) throw new RuntimeException(callbackError.get());
    }
    private String url(String entry) { return base + "/history?token=" + token + "&entry=" + entry; }
    private void load(WebView view, String entry, String label) throws Exception {
        loadExact(view, url(entry), label);
    }
    private void loadExact(WebView view, String expected, String label) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        ui(() -> {
            view.setWebViewClient(new WebViewClient() {
                @Override public void onPageFinished(WebView source, String uri) {
                    try {
                        boolean correctThread = Looper.myLooper() == Looper.getMainLooper();
                        boolean correctView = source == view;
                        synchronized (events) { events.put(new JSONObject().put("phase", phase).put("kind", "pageFinished")
                            .put("view", label).put("url", uri == null ? JSONObject.NULL : uri)
                            .put("correctThread", correctThread).put("correctView", correctView)); }
                        if (!correctThread || !correctView) callbackError.compareAndSet(null, new AssertionError("Page callback identity or thread"));
                        if (expected.equals(uri) && correctView) done.countDown();
                    } catch (Throwable error) { callbackError.compareAndSet(null, error); }
                }
            });
            view.loadUrl(expected);
        });
        require(done.await(left(12000), TimeUnit.MILLISECONDS), "Navigation timeout: " + label);
        if (callbackError.get() != null) throw new RuntimeException(callbackError.get());
    }
    private Object eval(WebView view, String source, String label) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<String> result = new AtomicReference<>();
        ui(() -> view.evaluateJavascript(source, value -> {
            if (Looper.myLooper() != Looper.getMainLooper()) callbackError.compareAndSet(null, new AssertionError("Evaluation callback off UI"));
            try { synchronized (events) { events.put(new JSONObject().put("phase", phase).put("kind", "eval")
                .put("view", label).put("correctThread", Looper.myLooper() == Looper.getMainLooper())); } }
            catch (Throwable error) { callbackError.compareAndSet(null, error); }
            result.set(value); done.countDown();
        }));
        require(done.await(left(8000), TimeUnit.MILLISECONDS), "Evaluation timeout: " + phase);
        if (callbackError.get() != null) throw new RuntimeException(callbackError.get());
        require(result.get() != null, "Missing evaluation result");
        return new JSONTokener(result.get()).nextValue();
    }
    private JSONObject sample(WebView view, String label) throws Exception {
        String key = JSONObject.quote("probe-" + token);
        String script = "(()=>{let o={href:location.href,origin:location.origin};" +
            "function run(n,f){try{let v=f();o[n]={ok:true,type:typeof v,value:v===undefined?'[undefined]':v}}catch(e){o[n]={ok:false,name:e.name,message:String(e.message)}}}" +
            "for(let n of ['localStorage','sessionStorage']){run(n+'Read',()=>window[n].getItem(" + key + "));" +
            "run(n+'Write',()=>{window[n].setItem(" + key + ", 'stored');return window[n].getItem(" + key + ")});" +
            "run(n+'Hold',()=>{window['held_'+n]=window[n];return true});" +
            "run(n+'HeldRead',()=>window['held_'+n].getItem(" + key + "))}" +
            "run('cookieSet',()=>{document.cookie='domprobe=" + token + "; Path=/';" +
            "return document.cookie.split(';').map(cookie=>cookie.trim()).find(cookie=>cookie.startsWith('domprobe='))||''});" +
            "o.indexedDBType=typeof indexedDB;window.domProbeResult=o;try{let q=indexedDB.open('probe-" + token + "');" +
            "q.onupgradeneeded=()=>{};q.onsuccess=()=>{o.indexedDB={ok:true};q.result.close()};q.onerror=()=>{o.indexedDB={ok:false,name:q.error&&q.error.name}};q.onblocked=()=>{o.indexedDB={ok:false,name:'blocked'}}}" +
            "catch(e){o.indexedDB={ok:false,name:e.name,message:String(e.message)}};return true})()";
        eval(view, script, label);
        long until = Math.min(deadline, SystemClock.elapsedRealtime() + 5000);
        JSONObject result = null;
        do {
            Object value = eval(view, "window.domProbeResult", label);
            if (value instanceof JSONObject) { result = (JSONObject) value; if (result.has("indexedDB")) break; }
            Thread.sleep(80);
        } while (SystemClock.elapsedRealtime() < until);
        require(result != null, "Storage sample missing");
        if (!result.has("indexedDB")) result.put("indexedDB", new JSONObject().put("pending", true));
        require(url(label.equals("A") ? "A" : "B").equals(result.optString("href")) && base.equals(result.optString("origin")), "Unexpected document identity");
        return result;
    }
    private Object held(WebView view, String label) throws Exception {
        String key = JSONObject.quote("probe-" + token);
        return eval(view, "(()=>{let o={};for(let n of ['localStorage','sessionStorage']){try{let x=window['held_'+n];o[n]={exists:!!x,value:x?x.getItem(" + key + "):null};if(x){x.setItem(" + key + ",'held');o[n].after=x.getItem(" + key + ")}}catch(e){o[n]={error:e.name,message:String(e.message)}}}return o})()", label);
    }
    private JSONObject blankState(WebView view, String label) throws Exception {
        AtomicReference<String> url = new AtomicReference<>();
        ui(() -> url.set(view.getUrl()));
        return new JSONObject().put("url", url.get() == null ? JSONObject.NULL : url.get())
            .put("href", eval(view, "location.href", label));
    }
    @Override public void onStart() {
        deadline = SystemClock.elapsedRealtime() + 70000;
        Bundle bundle = new Bundle(); JSONObject result = new JSONObject(); boolean passed = false;
        try {
            require(provider != null && WebView.getCurrentWebViewPackage() != null && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}/?"), "Invalid fixture base");
            if (base.endsWith("/")) base = base.substring(0, base.length() - 1);
            token = UUID.randomUUID().toString();
            host = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            a = host.webView;
            ui(() -> { b = new WebView(host); a.getSettings().setJavaScriptEnabled(true); b.getSettings().setJavaScriptEnabled(true); });
            load(a, "A", "A"); load(b, "B", "B");
            AtomicReference<Boolean> defaultsA = new AtomicReference<>(), defaultsB = new AtomicReference<>();
            ui(() -> { defaultsA.set(a.getSettings().getDomStorageEnabled()); defaultsB.set(b.getSettings().getDomStorageEnabled()); });
            observations.put("defaultA", defaultsA.get()).put("defaultB", defaultsB.get());
            phase = "disabledA"; observations.put("disabledA", sample(a, "A"));
            phase = "disabledB"; observations.put("disabledB", sample(b, "B"));
            phase = "enabledA"; ui(() -> a.getSettings().setDomStorageEnabled(true)); observations.put("enabledA", sample(a, "A"));
            phase = "siblingStillDisabled"; observations.put("siblingStillDisabled", sample(b, "B"));
            phase = "disabledLiveA"; ui(() -> a.getSettings().setDomStorageEnabled(false));
            observations.put("disabledLiveHeldA", held(a, "A")); observations.put("disabledLiveA", sample(a, "A"));
            phase = "enabledB"; ui(() -> b.getSettings().setDomStorageEnabled(true)); observations.put("enabledB", sample(b, "B"));
            phase = "disabledReloadA"; load(a, "A", "A"); observations.put("disabledReloadA", sample(a, "A"));
            phase = "explicitBlankA"; loadExact(a, "about:blank", "A");
            observations.put("explicitBlankA", blankState(a, "A"));
            phase = "firstBlankC"; ui(() -> { c = new WebView(host); c.getSettings().setJavaScriptEnabled(true); });
            loadExact(c, "about:blank", "C"); observations.put("firstBlankC", blankState(c, "C"));
            passed = true; result.put("status", "passed");
        } catch (Throwable error) { try { result.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { } }
        finally {
            try { result.put("token", token).put("baseUrl", base).put("observations", observations); synchronized (events) { result.put("events", events); } } catch (Exception ignored) { }
            if (host != null) try { ui(() -> { if (b != null) b.destroy(); if (c != null) c.destroy(); host.finish(); }); } catch (Throwable ignored) { }
            bundle.putString("result", result.toString()); finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, bundle);
        }
    }
}
