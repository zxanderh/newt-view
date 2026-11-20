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
import java.util.ArrayList;
import java.util.List;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;

/** Framework-only probe of evaluateJavascript's observable contract. */
public final class ProviderJavascriptInstrumentation extends Instrumentation {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONArray events = new JSONArray();
    private final JSONObject cases = new JSONObject();
    private final JSONObject restrictions = new JSONObject();
    private final Map<String, Observation> observedCases = new LinkedHashMap<>();
    private final Map<String, String> observedScripts = new LinkedHashMap<>();
    private String expectedProvider;
    private String baseUrl;
    private boolean diagnostic;
    private long deadline;
    private HostActivity activity;
    private WebView view;
    private volatile String phase = "startup";

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        expectedProvider = args.getString("expectedProvider");
        baseUrl = args.getString("baseUrl");
        diagnostic = Boolean.parseBoolean(args.getString("diagnostic", "false"));
        start();
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<Throwable> failure = new AtomicReference<>();
        main.post(() -> { try { action.run(); } catch (Throwable e) { failure.set(e); } finally { done.countDown(); } });
        require(done.await(Math.max(0, Math.min(8000, deadline - SystemClock.elapsedRealtime())), TimeUnit.MILLISECONDS), "UI timeout: " + phase);
        if (failure.get() != null) throw new RuntimeException("UI failure: " + phase, failure.get());
    }

    private void load(String url) throws Exception {
        CountDownLatch loaded = new CountDownLatch(1);
        AtomicReference<Throwable> error = new AtomicReference<>();
        ui(() -> {
            view.setWebViewClient(new WebViewClient() {
                @Override public void onPageFinished(WebView callbackView, String callbackUrl) {
                    if (callbackView != view) error.set(new AssertionError("Page callback WebView identity changed"));
                    if (url.equals(callbackUrl)) loaded.countDown();
                }
            });
            view.loadUrl(url);
        });
        require(loaded.await(Math.max(0, Math.min(15000, deadline - SystemClock.elapsedRealtime())), TimeUnit.MILLISECONDS), "Page load timed out: " + url);
        if (error.get() != null) throw new RuntimeException(error.get());
    }

    private static final class Observation {
        final AtomicInteger count = new AtomicInteger();
        final AtomicReference<String> value = new AtomicReference<>();
        final AtomicReference<String> thread = new AtomicReference<>();
        final AtomicReference<Boolean> creatorLooper = new AtomicReference<>();
        final AtomicReference<Boolean> creatorThread = new AtomicReference<>();
        final CountDownLatch done = new CountDownLatch(1);
        JSONObject json(String script) throws Exception {
            return new JSONObject().put("script", script).put("callbackCount", count.get())
                .put("callbackReceived", count.get() > 0).put("javaNull", count.get() > 0 && value.get() == null)
                .put("value", value.get() == null ? JSONObject.NULL : value.get())
                .put("callbackThread", thread.get() == null ? JSONObject.NULL : thread.get())
                .put("creatorLooper", creatorLooper.get() == null ? JSONObject.NULL : creatorLooper.get())
                .put("creatorThread", creatorThread.get() == null ? JSONObject.NULL : creatorThread.get());
        }
    }

    private Observation submit(WebView target, String script) throws Exception {
        Observation observation = new Observation();
        ui(() -> {
            Looper creator = Looper.myLooper();
            Thread creatorThread = Thread.currentThread();
            target.evaluateJavascript(script, result -> {
                observation.value.set(result);
                observation.thread.set(Thread.currentThread().getName());
                observation.creatorLooper.set(Looper.myLooper() == creator);
                observation.creatorThread.set(Thread.currentThread() == creatorThread);
                observation.count.incrementAndGet();
                observation.done.countDown();
            });
        });
        return observation;
    }

    private JSONObject evaluate(String name, String script, String known) throws Exception {
        phase = name;
        Observation observation = submit(view, script);
        observedCases.put(name, observation);
        observedScripts.put(name, script);
        boolean received = observation.done.await(Math.max(0, Math.min(3000, deadline - SystemClock.elapsedRealtime())), TimeUnit.MILLISECONDS);
        JSONObject item = observation.json(script);
        cases.put(name, item);
        if (!diagnostic) {
            require(received, "Missing callback for " + name);
            require(Boolean.TRUE.equals(observation.creatorLooper.get()) && Boolean.TRUE.equals(observation.creatorThread.get()), "Wrong callback thread for " + name);
            if (known != null) require(known.equals(observation.value.get()), name + " returned " + observation.value.get());
        }
        return item;
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        boolean passed = false;
        deadline = SystemClock.elapsedRealtime() + 70000;
        try {
            require(expectedProvider != null && baseUrl != null, "expectedProvider and baseUrl arguments required");
            require(WebView.getCurrentWebViewPackage() != null && expectedProvider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected selected provider");
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            view = activity.webView;
            ui(() -> view.getSettings().setJavaScriptEnabled(true));
            String base = baseUrl.replaceAll("/+$", "");
            phase = "load";
            load(base + "/javascript-page");
            evaluate("number", "42", "42");
            evaluate("string", "'hello'", "\"hello\"");
            evaluate("array", "[1,'x',null]", "[1,\"x\",null]");
            evaluate("object", "({answer:42,text:'hello'})", "{\"answer\":42,\"text\":\"hello\"}");
            evaluate("keyOrder", "({z:1,a:2,nested:{y:3,b:4}})", null);
            evaluate("unicode", "'\\u00e9\\ud83d\\ude00\\u2028\\u2029'", null);
            evaluate("null", "null", "null");
            evaluate("undefined", "undefined", null);
            evaluate("nan", "NaN", null);
            evaluate("infinity", "Infinity", null);
            evaluate("negativeZero", "-0", null);
            evaluate("function", "(function(){return 1;})", null);
            evaluate("bigint", "1n", null);
            evaluate("cyclic", "(()=>{let x={};x.self=x;return x;})()", null);
            evaluate("throw", "throw new Error('probe')", null);
            evaluate("syntaxError", "let = ;", null);
            evaluate("promise", "Promise.resolve(7)", null);
            evaluate("domElement", "document.body", null);
            evaluate("date", "new Date(0)", null);
            evaluate("dateNonZero", "new Date(1234567)", null);
            evaluate("dateInvalid", "new Date(NaN)", null);
            evaluate("intBoundary", "2147483647", null);
            evaluate("uintBoundary", "2147483648", null);
            evaluate("negativeIntBoundary", "-2147483649", null);
            evaluate("fraction", "1.25", null);
            evaluate("largeExponent", "1e20", null);
            evaluate("largerExponent", "1e21", null);
            evaluate("smallExponent", "1e-7", null);
            evaluate("maxNumber", "Number.MAX_VALUE", null);
            evaluate("minNumber", "Number.MIN_VALUE", null);
            evaluate("largeInteger", "9007199254740991", null);
            evaluate("negativeZeroNested", "({x:-0})", null);
            evaluate("nonFiniteNested", "({a:NaN,b:Infinity,c:-Infinity,d:1})", null);
            evaluate("arrayBuffer", "new ArrayBuffer(4)", null);
            evaluate("nestedTypedArray", "({a:1,b:new Uint8Array([1,2])})", null);
            evaluate("repeatedObject", "(()=>{let x={a:1};return {a:x,b:x};})()", null);
            evaluate("nonEnumerable", "(()=>{let o=Object.create({inherited:1});Object.defineProperty(o,'hidden',{value:2});o.visible=3;return o;})()", null);
            evaluate("numericKeys", "({'10':'ten','2':'two',z:9})", null);
            evaluate("htmlEscapes", "String.fromCharCode(60,62,38,47,34,8,9,10,92)", null);
            evaluate("loneHighSurrogate", "String.fromCharCode(0xd800)", null);
            evaluate("loneLowSurrogate", "String.fromCharCode(0xdc00)", null);
            evaluate("unicodeKeys", "({[String.fromCodePoint(0x1f600)]:1,[String.fromCodePoint(0xe000)]:2})", null);
            evaluate("toJSONGetter", "({get toJSON(){throw new Error('x');},a:1})", null);
            evaluate("arrayGetter", "(()=>{let a=[1,2];Object.defineProperty(a,'0',{get(){throw 0;}});return a;})()", null);
            evaluate("symbol", "Symbol('x')", null);
            evaluate("nestedBigint", "({a:1n,b:1})", null);
            evaluate("boxedNumber", "new Number(2)", null);
            evaluate("boxedBoolean", "new Boolean(false)", null);
            evaluate("boxedString", "new String('foo')", null);
            evaluate("toJSON", "({a:1,toJSON(){return 'custom';}})", null);
            evaluate("objectUnsupported", "({a:undefined,b:function(){},c:Symbol('x'),d:1})", null);
            evaluate("arrayHoles", "[1,,undefined,function(){},Symbol('x')]", null);
            evaluate("typedArray", "new Uint8Array([1,2,255])", null);
            evaluate("getterThrow", "({get x(){throw new Error('getter');},y:2})", null);
            evaluate("regexp", "/abc/gi", null);
            evaluate("nestedCyclic", "(()=>{let x={};let y={child:x};x.parent=y;return {outer:y};})()", null);
            evaluate("pageJSONOverrideSetup", "window.evalOriginalStringify=JSON.stringify; JSON.stringify=()=> 'tampered'; 1", null);
            evaluate("pageJSONOverride", "({x:1})", null);
            evaluate("pageJSONOverrideRestore", "JSON.stringify=window.evalOriginalStringify; delete window.evalOriginalStringify; 1", null);
            evaluate("globalWrite", "window.evalProbeGlobal=123; window.evalProbeGlobal", "123");
            evaluate("globalRead", "window.evalProbeGlobal", "123");
            evaluate("fixture", "window.fixture", null);
            evaluate("pageGlobal", "window.pageGlobal", null);
            evaluate("pageOnly", "window.pageOnly", "41");
            evaluate("lexicalFixture", "lexicalFixture", "19");
            evaluate("frameGlobal", "window.frames[0].frameGlobal", "733");
            phase = "cspLoad";
            load(base + "/javascript-page?csp=1");
            restrictions.put("fixture", evaluate("cspFixture", "window.fixture", null));
            restrictions.put("pageGlobal", evaluate("cspPageGlobal", "window.pageGlobal", null));
            restrictions.put("pageOnly", evaluate("cspPageOnly", "window.pageOnly", "41"));
            restrictions.put("lexicalFixture", evaluate("cspLexicalFixture", "lexicalFixture", "19"));
            restrictions.put("frameGlobal", evaluate("cspFrameGlobal", "window.frames[0].frameGlobal", "733"));
            restrictions.put("evalBlocked", evaluate("cspEvalBlocked", "window.cspEvalBlocked", null));
            restrictions.put("write", evaluate("cspWrite", "window.evalProbeCsp=456; window.evalProbeCsp", "456"));
            restrictions.put("read", evaluate("cspRead", "window.evalProbeCsp", "456"));
            phase = "ordering";
            List<Observation> ordered = new ArrayList<>();
            for (int i = 0; i < 100; i++) ordered.add(submit(view, "window.evalOrder=(window.evalOrder||0)+1"));
            JSONArray order = new JSONArray();
            for (Observation item : ordered) {
                boolean received = item.done.await(Math.max(0, Math.min(3000, deadline - SystemClock.elapsedRealtime())), TimeUnit.MILLISECONDS);
                order.put(item.json("window.evalOrder=(window.evalOrder||0)+1"));
                if (!diagnostic) require(received && Integer.toString(order.length()).equals(item.value.get()) && Boolean.TRUE.equals(item.creatorThread.get()), "Evaluation ordering mismatch at " + order.length());
            }
            restrictions.put("ordering", order);
            phase = "javascriptDisabled";
            ui(() -> view.getSettings().setJavaScriptEnabled(false));
            Observation disabled = submit(view, "window.evalDisabled=987; window.evalDisabled");
            disabled.done.await(Math.max(0, Math.min(3000, deadline - SystemClock.elapsedRealtime())), TimeUnit.MILLISECONDS);
            restrictions.put("javascriptDisabled", disabled.json("window.evalDisabled=987; window.evalDisabled"));
            ui(() -> view.getSettings().setJavaScriptEnabled(true));
            evaluate("disabledSideEffect", "typeof window.evalDisabled", "\"undefined\"");
            ui(() -> view.evaluateJavascript("window.nullCallbackEffect=732", null));
            evaluate("nullCallbackSideEffect", "window.nullCallbackEffect", "732");
            events.put(new JSONObject().put("event", "complete").put("elapsedMs", SystemClock.elapsedRealtime()));
            passed = true;
        } catch (Throwable error) {
            output.putString("error", android.util.Log.getStackTraceString(error));
        } finally {
            try {
                // Snapshot after all work so late duplicate callbacks remain visible.
                for (Map.Entry<String, Observation> entry : observedCases.entrySet()) {
                    cases.put(entry.getKey(), entry.getValue().json(observedScripts.get(entry.getKey())));
                }
            } catch (Exception error) {
                passed = false;
                output.putString("error", android.util.Log.getStackTraceString(error));
            }
            if (activity != null) try { ui(activity::finish); } catch (Throwable ignored) { }
            output.putString("status", passed ? "passed" : "failed");
            output.putString("phase", phase);
            output.putString("cases", cases.toString());
            output.putString("events", events.toString());
            output.putString("restrictions", restrictions.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
