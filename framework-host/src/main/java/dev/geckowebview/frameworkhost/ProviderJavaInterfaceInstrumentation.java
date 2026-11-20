package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Base64;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;
import java.util.UUID;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;

/** Observes the stock framework bridge contract; it has no provider dependencies. */
public final class ProviderJavaInterfaceInstrumentation extends Instrumentation {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONArray events = new JSONArray();
    private final JSONObject observations = new JSONObject();
    private final AtomicInteger loads = new AtomicInteger();
    private final AtomicInteger heartbeats = new AtomicInteger();
    private final AtomicInteger slowHeartbeatDelta = new AtomicInteger(-1);
    private final AtomicLong slowDurationMs = new AtomicLong(-1);
    private volatile boolean heartbeatActive;
    private final Runnable heartbeat = new Runnable() {
        @Override public void run() { if (heartbeatActive) { heartbeats.incrementAndGet(); main.postDelayed(this, 50); } }
    };
    private long deadline;
    private String expectedProvider, baseUrl, pageUrl;
    private HostActivity activity;
    private WebView view;

    public static class ParentTarget {
        @JavascriptInterface public String inherited() { return "inherited"; }
        public String inheritedHidden() { return "hidden"; }
    }
    public final class Target extends ParentTarget {
        private final String label;
        Target(String label) { this.label = label; }
        private void called(String name) { event("java:" + label + ":" + name, Thread.currentThread().getName(), Looper.myLooper() == Looper.getMainLooper()); }
        @JavascriptInterface public int add(int a, int b) { called("add"); return a + b; }
        @JavascriptInterface public String identity() { called("identity"); return label; }
        @JavascriptInterface public String echo(String s) { called("echo"); return s; }
        @JavascriptInterface public boolean bool(boolean b) { called("bool"); return b; }
        @JavascriptInterface public String nullValue() { called("nullValue"); return null; }
        @JavascriptInterface public void voidValue() { called("voidValue"); }
        @JavascriptInterface public String throwsValue() { called("throwsValue"); throw new IllegalStateException("bridge fixture exception"); }
        @JavascriptInterface public String overloaded(int v) { called("overloaded-int"); return "int:" + v; }
        @JavascriptInterface public String overloaded(String v) { called("overloaded-string"); return "string:" + v; }
        @JavascriptInterface public int number(int v) { called("number"); return v; }
        @JavascriptInterface public long longNumber(long v) { called("longNumber"); return v; }
        @JavascriptInterface public double doubleNumber(double v) { called("doubleNumber"); return v; }
        @JavascriptInterface public char character(char v) { called("character"); return v; }
        @JavascriptInterface public String ints(int[] v) { called("ints"); return java.util.Arrays.toString(v); }
        @JavascriptInterface public String strings(String[] v) { called("strings"); return java.util.Arrays.toString(v); }
        @JavascriptInterface public int[] returnInts() { called("returnInts"); return new int[] {1, 2, 255}; }
        @JavascriptInterface public Target child() { called("child"); return new Target("returned"); }
        @JavascriptInterface public Target self() { called("self"); return this; }
        @JavascriptInterface public Object boxedNumber() { called("boxedNumber"); return Integer.valueOf(7); }
        @JavascriptInterface public Object boxedString() { called("boxedString"); return "boxed"; }
        @JavascriptInterface public String uiRoundTrip() throws InterruptedException {
            called("uiRoundTrip");
            CountDownLatch done = new CountDownLatch(1);
            main.post(() -> { event("ui:roundTrip", Thread.currentThread().getName(), Looper.myLooper() == Looper.getMainLooper()); done.countDown(); });
            if (!done.await(2, TimeUnit.SECONDS)) throw new IllegalStateException("UI round trip timed out");
            return "ui-roundtrip-ok";
        }
        @JavascriptInterface public String slow() throws InterruptedException {
            called("slow");
            int before = heartbeats.get();
            long start = SystemClock.elapsedRealtime();
            Thread.sleep(5600);
            slowDurationMs.set(SystemClock.elapsedRealtime() - start);
            slowHeartbeatDelta.set(heartbeats.get() - before);
            return "slow-return-ok";
        }
        public String hidden() { return "hidden"; }
    }

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        expectedProvider = args.getString("expectedProvider");
        baseUrl = args.getString("baseUrl");
        start();
    }
    private void event(String kind, String value, boolean ui) {
        try { synchronized (events) { events.put(new JSONObject().put("kind", kind).put("value", value)
            .put("mainThread", ui).put("elapsedMs", SystemClock.elapsedRealtime())); } }
        catch (Exception ignored) { }
    }
    private void require(boolean value, String message) { if (!value) throw new AssertionError(message); }
    private long remaining() { return Math.max(0, deadline - SystemClock.elapsedRealtime()); }
    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<Throwable> error = new AtomicReference<>();
        main.post(() -> { try { action.run(); } catch (Throwable t) { error.set(t); } finally { done.countDown(); } });
        require(done.await(Math.min(remaining(), 8000), TimeUnit.MILLISECONDS), "UI operation timed out");
        if (error.get() != null) throw new RuntimeException(error.get());
    }
    private Object evaluate(String expression) throws Exception { return evaluate(expression, 8000); }
    private Object evaluate(String expression, long timeoutMs) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<String> value = new AtomicReference<>();
        ui(() -> view.evaluateJavascript(expression, result -> { value.set(result); done.countDown(); }));
        require(done.await(Math.min(remaining(), timeoutMs), TimeUnit.MILLISECONDS), "evaluateJavascript timed out");
        require(value.get() != null, "evaluation returned no callback value");
        return new JSONTokener(value.get()).nextValue();
    }
    private void waitLoad(int expected) throws Exception {
        long until = Math.min(deadline, SystemClock.elapsedRealtime() + 12000);
        while (loads.get() < expected && SystemClock.elapsedRealtime() < until) Thread.sleep(50);
        require(loads.get() >= expected, "page load timed out: " + expected);
    }
    private void reload() throws Exception {
        int next = loads.get() + 1;
        ui(() -> view.reload());
        waitLoad(next);
    }
    private JSONObject snapshot() throws Exception {
        Object value = evaluate("(()=>{let b=window.nativeProbe;return {type:typeof b,identity:typeof b==='object'?b.identity():null,first:window.firstBridge||null}})()");
        require(value instanceof JSONObject, "snapshot was not an object: " + value);
        return (JSONObject) value;
    }
    @Override public void onStart() {
        deadline = SystemClock.elapsedRealtime() + 65000;
        Bundle output = new Bundle();
        JSONObject result = new JSONObject();
        boolean passed = false;
        try {
            require(expectedProvider != null && WebView.getCurrentWebViewPackage() != null &&
                expectedProvider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected selected provider");
            require(baseUrl != null && baseUrl.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}/?"), "baseUrl must be local fixture origin");
            if (baseUrl.endsWith("/")) baseUrl = baseUrl.substring(0, baseUrl.length() - 1);
            String token = UUID.randomUUID().toString();
            pageUrl = baseUrl + "/java-interface-main?token=" + token;
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            view = activity.webView;
            ui(() -> {
                view.getSettings().setJavaScriptEnabled(true);
                view.addJavascriptInterface(new Target("first"), "nativeProbe");
                view.setWebViewClient(new WebViewClient() {
                    @Override public void onPageFinished(WebView v, String url) {
                        event("finished", url, Looper.myLooper() == Looper.getMainLooper());
                        if (pageUrl.equals(url)) loads.incrementAndGet();
                    }
                });
                view.loadUrl(pageUrl);
            });
            waitLoad(1);
            observations.put("initial", snapshot());
            String cases = "(()=>{let b=window.nativeProbe,o={};let f=(n,fn)=>{try{let v=fn();o[n]={type:typeof v,value:v===undefined?'[undefined]':v}}catch(e){o[n]={threw:true,name:e.name,message:String(e.message)}}};" +
                "o.visibility={hidden:typeof b.hidden,inherited:typeof b.inherited,inheritedHidden:typeof b.inheritedHidden,toString:typeof b.toString,getClass:typeof b.getClass};" +
                "f('inherited',()=>b.inherited());f('add',()=>b.add(20,22));f('addString',()=>b.add('4',5));f('addMissing',()=>b.add(5));" +
                "f('echoString',()=>b.echo('hello'));f('echoNull',()=>b.echo(null));f('echoNumber',()=>b.echo(42));f('boolString',()=>b.bool('yes'));" +
                "f('null',()=>b.nullValue());f('void',()=>b.voidValue());f('throws',()=>b.throwsValue());" +
                "f('overloadNumber',()=>b.overloaded(7));f('overloadString',()=>b.overloaded('7'));" +
                "f('intFraction',()=>b.number(3.9));f('intLarge',()=>b.number(4294967297));f('intNan',()=>b.number(NaN));" +
                "f('intInfinity',()=>b.number(Infinity));f('intBool',()=>b.number(true));f('longLarge',()=>b.longNumber(9007199254740991));" +
                "f('doubleNan',()=>String(b.doubleNumber(NaN)));f('doubleInfinity',()=>String(b.doubleNumber(Infinity)));" +
                "f('charNumber',()=>b.character(65));f('charString',()=>b.character('A'));" +
                "f('intArray',()=>b.ints([1,2,3]));f('intArrayCoercion',()=>b.ints([1,'2',null,undefined,true,3.8]));" +
                "f('typedIntArray',()=>b.ints(new Uint8Array([1,2,255])));f('nullArray',()=>b.ints(null));" +
                "f('stringArray',()=>b.strings(['one',2,true,null,undefined]));" +
                "f('returnedArray',()=>{let a=b.returnInts();return {type:typeof a,array:Array.isArray(a),length:a?.length??null,values:a?[a[0],a[1],a[2]]:null,keys:a?Object.keys(a):null}});" +
                "f('returnedObject',()=>{let x=b.child();return {type:typeof x,identity:x.identity(),hidden:typeof x.hidden,getClass:typeof x.getClass}});" +
                "f('selfIdentity',()=>b.self()===b);f('boxedNumber',()=>{let x=b.boxedNumber();return {type:typeof x,intValue:typeof x.intValue}});" +
                "f('boxedString',()=>{let x=b.boxedString();return {type:typeof x,value:typeof x==='string'?x:null}});" +
                "f('enumeration',()=>Object.keys(b).sort());return o})()";
            JSONObject methods = (JSONObject) evaluate(cases);
            methods.put("uiRoundTrip", evaluate("(()=>{try{let v=nativeProbe.uiRoundTrip();return {type:typeof v,value:v}}catch(e){return {threw:true,name:e.name,message:String(e.message)}}})()"));
            ui(() -> { heartbeatActive = true; main.post(heartbeat); });
            try {
                methods.put("slow", evaluate("(()=>{try{let v=nativeProbe.slow();return {type:typeof v,value:v}}catch(e){return {threw:true,name:e.name,message:String(e.message)}}})()", 12000));
            } finally {
                ui(() -> { heartbeatActive = false; main.removeCallbacks(heartbeat); });
            }
            observations.put("methods", methods);
            observations.put("slowEvidence", new JSONObject().put("durationMs", slowDurationMs.get()).put("uiHeartbeatTicks", slowHeartbeatDelta.get()));
            String dynamicUrl = baseUrl + "/java-interface-frame?token=" + token + "&label=dynamic";
            evaluate("(()=>{let f=document.createElement('iframe');f.src=" + JSONObject.quote(dynamicUrl) + ";document.body.appendChild(f);return true})()");
            Object frames = null;
            long framesUntil = Math.min(deadline, SystemClock.elapsedRealtime() + 7000);
            while (SystemClock.elapsedRealtime() < framesUntil) {
                frames = evaluate("window.frameResults||[]");
                if (frames instanceof JSONArray && ((JSONArray) frames).length() >= 3) break;
                Thread.sleep(100);
            }
            observations.put("frames", frames == null ? JSONObject.NULL : frames);
            ui(() -> view.removeJavascriptInterface("nativeProbe"));
            observations.put("afterRemoveBeforeReload", snapshot());
            reload();
            observations.put("afterRemoveReload", snapshot());
            ui(() -> view.addJavascriptInterface(new Target("second"), "nativeProbe"));
            observations.put("afterAddBeforeReload", snapshot());
            reload();
            observations.put("afterAddReload", snapshot());
            ui(() -> view.addJavascriptInterface(new Target("replacement"), "nativeProbe"));
            observations.put("afterReplaceBeforeReload", snapshot());
            reload();
            observations.put("afterReplaceReload", snapshot());
            require(frames instanceof JSONArray && ((JSONArray) frames).length() >= 3, "Missing frame observations");
            int next = loads.get() + 1;
            pageUrl = baseUrl + "/java-interface-main?token=" + token + "&csp=1";
            ui(() -> view.loadUrl(pageUrl));
            waitLoad(next);
            observations.put("strictCsp", snapshot());
            Object cspFrames = null;
            long cspUntil = Math.min(deadline, SystemClock.elapsedRealtime() + 5000);
            while (SystemClock.elapsedRealtime() < cspUntil) {
                cspFrames = evaluate("window.frameResults||[]");
                if (cspFrames instanceof JSONArray && ((JSONArray) cspFrames).length() >= 2) break;
                Thread.sleep(100);
            }
            observations.put("strictCspFrames", cspFrames == null ? JSONObject.NULL : cspFrames);
            require(cspFrames instanceof JSONArray && ((JSONArray) cspFrames).length() >= 2, "Missing CSP frame observations");
            for (int index = 1; index <= 2; index++) {
                String html = "<!doctype html><title>Bridge data " + index + "</title>" +
                    "<script>let t=typeof window.nativeProbe;window.firstBridge={type:t,value:t==='object'?nativeProbe.add(20,22):null}</script>";
                String dataUrl = "data:text/html;base64," + Base64.encodeToString(html.getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
                int target = loads.get() + 1;
                pageUrl = dataUrl;
                ui(() -> view.loadUrl(dataUrl));
                waitLoad(target);
                observations.put(index == 1 ? "dataFirst" : "dataSecond", snapshot());
            }
            next = loads.get() + 1;
            pageUrl = baseUrl + "/java-interface-main?token=" + token;
            ui(() -> view.loadUrl(pageUrl));
            waitLoad(next);
            observations.put("afterDataHttp", snapshot());
            passed = true;
            result.put("status", "passed");
        } catch (Throwable error) {
            try { result.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        } finally {
            try { result.put("observations", observations); synchronized (events) { result.put("events", events); } }
            catch (Exception ignored) { }
            if (activity != null) { Activity closing = activity; try { ui(closing::finish); } catch (Throwable ignored) { } }
            output.putString("result", result.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
