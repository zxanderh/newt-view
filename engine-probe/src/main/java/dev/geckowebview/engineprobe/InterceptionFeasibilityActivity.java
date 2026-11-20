package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import org.json.JSONObject;
import org.mozilla.gecko.EventDispatcher;
import org.mozilla.gecko.util.BundleEventListener;
import org.mozilla.gecko.util.EventCallback;
import org.mozilla.gecko.util.GeckoBundle;
import org.mozilla.geckoview.GeckoResult;
import org.mozilla.geckoview.GeckoRuntime;
import org.mozilla.geckoview.GeckoRuntimeSettings;
import org.mozilla.geckoview.GeckoSession;
import org.mozilla.geckoview.GeckoView;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

/** Tests a real Java InputStream via a bounded diagnostic bridge. */
public final class InterceptionFeasibilityActivity extends Activity {
    private static final String REQUEST = "GeckoView:InterceptionProbe:Request";
    private static final String READ = "GeckoView:InterceptionProbe:StreamRead";
    private static final String CLOSE = "GeckoView:InterceptionProbe:StreamClose";
    private final java.util.Map<Integer, InputStream> streams = new java.util.HashMap<>();
    private final AtomicInteger streamReads = new AtomicInteger(), streamCloses = new AtomicInteger(), streamCancelCloses = new AtomicInteger();
    private int nextStreamId = 1;
    private JSONObject mainResult;
    private JSONObject mainEngine;
    private boolean streamResumed;
    private long streamDeadline;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor(r -> new Thread(r, "InterceptionProofIO"));
    private final AtomicInteger reads = new AtomicInteger(), closes = new AtomicInteger(), requests = new AtomicInteger();
    private volatile boolean offUi;
    private int phase;
    private boolean evaluated;
    private JSONObject subresourceResult;
    private JSONObject subresourceEngine;
    private GeckoSession session;
    private GeckoView view;
    private String currentUri;
    private final BundleEventListener listener = (event, message, callback) -> {
        String url = message.getString("url");
        if (REQUEST.equals(event)) requests.incrementAndGet();
        worker.execute(() -> {
            try {
                if (READ.equals(event)) {
                    int id = message.getInt("id");
                    InputStream stream = streams.get(id);
                    if (id == 2) Thread.sleep(5); // Give cancellation a chance to race an active read.
                    if (stream == null) throw new IllegalStateException("Unknown stream " + id);
                    byte[] data = new byte[Math.min(4096, message.getInt("maxBytes"))];
                    int n = stream.read(data);
                    streamReads.incrementAndGet();
                    GeckoBundle chunk = new GeckoBundle();
                    chunk.putBoolean("eof", n < 0);
                    if (n >= 0) chunk.putString("base64", android.util.Base64.encodeToString(data, 0, n, android.util.Base64.NO_WRAP));
                    ui.post(() -> callback.sendSuccess(chunk));
                    return;
                }
                if (CLOSE.equals(event)) {
                    InputStream stream = streams.remove(message.getInt("id"));
                    if (stream != null) {
                        stream.close();
                        streamCloses.incrementAndGet();
                        if ("body-complete".equals(message.getString("reason"))) streamCancelCloses.incrementAndGet();
                    }
                    return;
                }
                offUi = Looper.myLooper() != Looper.getMainLooper();
                GeckoBundle response = new GeckoBundle();
                if (binaryUrl().equals(url) || binaryCancelUrl().equals(url)) {
                    int id = nextStreamId++;
                    streams.put(id, new InputStream() {
                        private int position;
                        @Override public int read() { return position >= 262144 ? -1 : ((position * 31 + (position++ >>> 8)) & 255); }
                        @Override public int read(byte[] b, int offset, int length) {
                            if (position >= 262144) return -1;
                            int count = Math.min(length, 262144 - position);
                            for (int i = 0; i < count; i++) { int p = position++; b[offset + i] = (byte) (p * 31 + (p >>> 8)); }
                            return count;
                        }
                    });
                    response.putBoolean("stream", true);
                    response.putInt("streamId", id);
                    response.putBoolean("cancelProbe", binaryCancelUrl().equals(url));
                    response.putInt("status", 200);
                    response.putString("reason", "OK");
                    response.putString("mime", "application/octet-stream");
                } else if (fallthroughUrl().equals(url)) {
                    response.putBoolean("fallthrough", true);
                } else if (scriptUrl().equals(url) || mainUrl().equals(url)) {
                    boolean main = mainUrl().equals(url);
                    String body = main ? "<!doctype html><title>Synthetic main</title><div id=marker>synthetic-main</div><script src=\""
                        + mainNetworkScriptUrl() + "\"></script>" : "window.intercepted=73;";
                    byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
                    ByteArrayOutputStream out = new ByteArrayOutputStream();
                    try (InputStream stream = new ByteArrayInputStream(bytes) {
                        @Override public synchronized int read(byte[] b, int off, int len) { reads.incrementAndGet(); return super.read(b, off, len); }
                        @Override public void close() throws java.io.IOException { closes.incrementAndGet(); super.close(); }
                    }) {
                        byte[] chunk = new byte[4096];
                        int n;
                        while ((n = stream.read(chunk)) != -1) {
                            if (out.size() + n > 65536) throw new IllegalStateException("Proof body exceeds 64 KiB");
                            out.write(chunk, 0, n);
                        }
                    }
                    response.putBoolean("fallthrough", false);
                    response.putString("body", out.toString("UTF-8"));
                    response.putInt("status", 200);
                    response.putString("reason", "OK");
                    response.putString("mime", main ? "text/html; charset=utf-8" : "application/javascript; charset=utf-8");
                } else throw new IllegalStateException("Unexpected request: " + url);
                ui.post(() -> callback.sendSuccess(response));
            } catch (Throwable error) {
                ui.post(() -> { callback.sendError(error.toString()); fail(error); });
            }
        });
    };
    private static String url(String path) { return InterceptionFeasibilityInstrumentation.baseUrl + path + "?token=" + InterceptionFeasibilityInstrumentation.nonce; }
    private static String scriptUrl() { return url("/probe-intercepted.js"); }
    private static String fallthroughUrl() { return url("/probe-fallthrough.js"); }
    private static String mainUrl() { return url("/probe-synthetic-main"); }
    private static String binaryUrl() { return url("/probe-binary"); }
    private static String binaryCancelUrl() { return url("/probe-binary-cancel"); }
    private static String mainNetworkScriptUrl() { return InterceptionFeasibilityInstrumentation.baseUrl
        + "/probe-fallthrough.js?token=" + InterceptionFeasibilityInstrumentation.nonce + "-main"; }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            EventDispatcher.getInstance().registerUiThreadListener(listener, REQUEST, READ, CLOSE);
            GeckoRuntimeSettings settings = new GeckoRuntimeSettings.Builder().arguments(new String[] {
                "-profile", InterceptionFeasibilityInstrumentation.profile, "-purgecaches"
            }).build();
            GeckoRuntime runtime = GeckoRuntime.create(getApplicationContext(), settings);
            session = new GeckoSession();
            session.setNavigationDelegate(new GeckoSession.NavigationDelegate() {
                @Override public void onLocationChange(GeckoSession s, String uri,
                    java.util.List<GeckoSession.PermissionDelegate.ContentPermission> permissions,
                    Boolean hasUserGesture) {
                    currentUri = uri;
                }
            });
            session.setProgressDelegate(new GeckoSession.ProgressDelegate() {
                @Override public void onPageStop(GeckoSession s, boolean success) {
                    if (evaluated || !(phase == 0 ? url("/interception-probe") : mainUrl()).equals(currentUri)) return;
                    evaluated = true;
                    if (!success) { fail(new IllegalStateException("Page failed to load")); return; }
                    evaluate(s);
                }
            });
            session.setContentDelegate(new GeckoSession.ContentDelegate() {
                @Override public void onCrash(GeckoSession s) { fail(new IllegalStateException("Content crashed")); }
            });
            session.open(runtime);
            view = new GeckoView(this); view.setSession(session); setContentView(view);
            GeckoBundle config = new GeckoBundle(); config.putStringArray("urls", new String[] {scriptUrl(), fallthroughUrl(), mainUrl(), binaryUrl(), binaryCancelUrl()});
            EventDispatcher.getInstance().queryString("GeckoView:InterceptionProbe:Enable", config).then(value -> {
                session.loadUri(url("/interception-probe")); return null;
            }, error -> { fail(error); return null; });
        } catch (Throwable error) { fail(error); }
    }
    @SuppressWarnings("unchecked") private void evaluate(GeckoSession s) {
        try {
            Method method = GeckoSession.class.getMethod("evaluateWebViewJavascript", String.class);
            GeckoResult<String> result = (GeckoResult<String>) method.invoke(s,
                phase == 0 ? "({intercepted:window.intercepted,fallthrough:window.fallthrough,href:location.href,origin:location.origin})"
                    : "({marker:document.getElementById('marker')?.textContent,fallthrough:window.fallthrough,href:location.href,origin:location.origin})");
            result.then(value -> {
                try {
                    JSONObject js = new JSONObject(value);
                    EventDispatcher.getInstance().queryString("GeckoView:InterceptionProbe:State").then(state -> {
                        try {
                            JSONObject probe = new JSONObject(state);
                            if (phase == 0) {
                                boolean passed = js.optInt("intercepted", -1) == 73 && js.optInt("fallthrough", -1) == 91
                                    && url("/interception-probe").equals(js.optString("href"))
                                    && InterceptionFeasibilityInstrumentation.baseUrl.equals(js.optString("origin"))
                                    && offUi && reads.get() > 0 && closes.get() == 1 && requests.get() == 2
                                    && probe.optInt("synthesized") == 1 && probe.optInt("fallthrough") == 1 && !probe.has("error");
                                if (!passed) {
                                    InterceptionFeasibilityInstrumentation.complete(new JSONObject().put("status", "failed")
                                        .put("phase", "subresources").put("javascript", js).put("engine", probe)
                                        .put("workerOffUi", offUi).put("readCalls", reads.get())
                                        .put("closeCalls", closes.get()).put("javaRequests", requests.get()));
                                    return null;
                                }
                                subresourceResult = js;
                                subresourceEngine = probe;
                                phase = 1;
                                evaluated = false;
                                session.loadUri(mainUrl());
                            } else {
                                boolean passed = "synthetic-main".equals(js.optString("marker"))
                                    && js.optInt("fallthrough", -1) == 91 && mainUrl().equals(js.optString("href"))
                                    && InterceptionFeasibilityInstrumentation.baseUrl.equals(js.optString("origin"))
                                    && offUi && reads.get() > 0 && closes.get() == 2 && requests.get() == 3
                                    && probe.optInt("synthesized") == 2 && probe.optInt("fallthrough") == 1 && !probe.has("error");
                                if (!passed) {
                                    InterceptionFeasibilityInstrumentation.complete(new JSONObject().put("status", "failed")
                                        .put("phase", "syntheticMain").put("mainJavascript", js).put("engine", probe));
                                    return null;
                                }
                                mainResult = js;
                                mainEngine = probe;
                                startBinary(s);
                            }
                        } catch (Throwable error) { fail(error); }
                        return null;
                    }, error -> { fail(error); return null; });
                } catch (Throwable error) { fail(error); }
                return null;
            }, error -> { fail(error); return null; });
        } catch (Throwable error) { fail(error); }
    }
    @SuppressWarnings("unchecked") private void runScript(String script, java.util.function.Consumer<String> success) {
        try {
            Method method = GeckoSession.class.getMethod("evaluateWebViewJavascript", String.class);
            GeckoResult<String> result = (GeckoResult<String>) method.invoke(session, script);
            result.then(value -> { success.accept(value); return null; }, error -> { fail(error); return null; });
        } catch (Throwable error) { fail(error); }
    }
    private void startBinary(GeckoSession s) {
        streamDeadline = android.os.SystemClock.elapsedRealtime() + 20000;
        String script = "(()=>{window.binaryProbe={received:0,bad:0,done:false,error:null};fetch(" + JSONObject.quote(binaryUrl()) + ")" +
            ".then(async r=>{let reader=r.body.getReader(),p=window.binaryProbe;while(true){let x=await reader.read();if(x.done)break;" +
            "for(let b of x.value){if(b!==((p.received*31+(p.received>>>8))&255))p.bad++;p.received++;}" +
            "await new Promise(resolve=>setTimeout(resolve,5));}p.done=true;}).catch(e=>window.binaryProbe.error=String(e));return true})()";
        runScript(script, ignored -> pollBinary());
    }
    private void pollBinary() {
        if (android.os.SystemClock.elapsedRealtime() > streamDeadline) { fail(new IllegalStateException("Binary stream timed out")); return; }
        runScript("window.binaryProbe", value -> {
            try {
                JSONObject js = new JSONObject(value);
                if (!js.isNull("error")) throw new IllegalStateException("Binary fetch failed: " + js.optString("error"));
                int received = js.optInt("received");
                if (!streamResumed && received > 0 && !js.optBoolean("done")) {
                    streamResumed = true;
                    GeckoBundle control = new GeckoBundle(); control.putBoolean("resumeStream", true);
                    EventDispatcher.getInstance().queryString("GeckoView:InterceptionProbe:State", control).then(state -> { pollBinary(); return null; }, error -> { fail(error); return null; });
                } else if (js.optBoolean("done")) {
                    if (!streamResumed || received != 262144 || js.optInt("bad") != 0) throw new IllegalStateException("Binary mismatch: " + js);
                    startCancellation(js);
                } else ui.postDelayed(this::pollBinary, 50);
            } catch (Throwable error) { fail(error); }
        });
    }
    private void startCancellation(JSONObject binary) {
        String script = "(()=>{window.cancelProbe={received:0,done:false};let c=new AbortController();fetch(" + JSONObject.quote(binaryCancelUrl()) +
            ",{signal:c.signal}).then(async r=>{let reader=r.body.getReader(),x=await reader.read();window.cancelProbe.received=x.value?.length||0;c.abort();" +
            "try{await reader.read()}catch(e){}window.cancelProbe.done=true}).catch(()=>window.cancelProbe.done=true);return true})()";
        runScript(script, ignored -> pollCancellation(binary));
    }
    private void pollCancellation(JSONObject binary) {
        if (android.os.SystemClock.elapsedRealtime() > streamDeadline) { fail(new IllegalStateException("Cancel stream timed out")); return; }
        runScript("window.cancelProbe", value -> {
            try {
                JSONObject cancel = new JSONObject(value);
                if (!cancel.optBoolean("done") || streamCloses.get() < 2) { ui.postDelayed(() -> pollCancellation(binary), 50); return; }
                EventDispatcher.getInstance().queryString("GeckoView:InterceptionProbe:State").then(state -> {
                    try {
                        JSONObject engine = new JSONObject(state);
                        JSONObject pressure = engine.optJSONObject("pipePressure");
                        JSONObject summaries = engine.optJSONObject("streams");
                        JSONObject full = summaries == null ? null : summaries.optJSONObject("1");
                        JSONObject aborted = summaries == null ? null : summaries.optJSONObject("2");
                        boolean passed = cancel.optInt("received") > 0 && streamCancelCloses.get() >= 1 && streamCloses.get() == 2
                            && !engine.has("error") && engine.optInt("pipeCapacity") == 8192
                            && pressure != null && pressure.optInt("capacity") == 8192 && pressure.optInt("filled") == 8192
                            && pressure.optBoolean("wouldBlock") && pressure.optBoolean("resumed")
                            && pressure.optInt("released") == 4096 && pressure.optInt("rewritten") > 0
                            && full != null && full.optInt("bytes", -1) == 262144 && full.optBoolean("eof")
                            && "eof".equals(full.optString("closeReason")) && !full.isNull("bodyResult") && full.optBoolean("bodySucceeded")
                            && aborted != null && aborted.optInt("bytes", 0) > 0 && aborted.optInt("bytes", 262144) < 262144
                            && !aborted.optBoolean("eof", true) && "body-complete".equals(aborted.optString("closeReason"))
                            && !aborted.isNull("bodyResult") && aborted.has("bodySucceeded") && !aborted.isNull("bodySucceeded") && !aborted.optBoolean("bodySucceeded", true);
                        InterceptionFeasibilityInstrumentation.complete(new JSONObject().put("status", passed ? "passed" : "failed")
                            .put("phase", "binaryStreaming").put("javascript", subresourceResult).put("subresourceEngine", subresourceEngine)
                            .put("mainJavascript", mainResult).put("mainEngine", mainEngine).put("binary", binary).put("cancel", cancel)
                            .put("engine", engine).put("workerOffUi", offUi).put("readCalls", reads.get()).put("closeCalls", closes.get())
                            .put("javaRequests", requests.get()).put("streamReadCalls", streamReads.get()).put("streamCloseCalls", streamCloses.get())
                            .put("streamCancelCloseCalls", streamCancelCloses.get()).put("incrementalBeforeEof", streamResumed)
                            .put("mainNetworkScriptUrl", mainNetworkScriptUrl()));
                    } catch (Throwable error) { fail(error); }
                    return null;
                }, error -> { fail(error); return null; });
            } catch (Throwable error) { fail(error); }
        });
    }
    private static void fail(Throwable error) {
        try { InterceptionFeasibilityInstrumentation.complete(new JSONObject().put("status", "failed")
            .put("detail", android.util.Log.getStackTraceString(error))); } catch (Exception ignored) { }
    }
    @Override protected void onDestroy() {
        try { EventDispatcher.getInstance().dispatch("GeckoView:InterceptionProbe:Disable", null); } catch (Throwable ignored) { }
        try { EventDispatcher.getInstance().unregisterUiThreadListener(listener, REQUEST, READ, CLOSE); } catch (Throwable ignored) { }
        worker.execute(() -> { for (InputStream stream : streams.values()) { try { stream.close(); } catch (Exception ignored) { } } streams.clear(); });
        worker.shutdown();
        if (view != null) view.releaseSession();
        if (session != null && session.isOpen()) session.close();
        super.onDestroy();
    }
}
