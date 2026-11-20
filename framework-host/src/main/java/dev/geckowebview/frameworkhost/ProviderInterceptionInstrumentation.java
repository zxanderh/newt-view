package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.webkit.ValueCallback;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

/** Paired framework WebView interception, response and streaming diagnostic. */
public final class ProviderInterceptionInstrumentation extends Instrumentation {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final JSONObject checks = new JSONObject();
    private final JSONArray requests = new JSONArray();
    private final AtomicInteger scriptCloses = new AtomicInteger(), mainCloses = new AtomicInteger();
    private final AtomicInteger binaryReads = new AtomicInteger(), binaryCloses = new AtomicInteger();
    private final AtomicInteger cancelReads = new AtomicInteger(), cancelCloses = new AtomicInteger();
    private final AtomicBoolean allOffUi = new AtomicBoolean(true);
    private final CountDownLatch binaryRelease = new CountDownLatch(1);
    private final AtomicReference<CountDownLatch> pageLatch = new AtomicReference<>();
    private volatile String expectedPage;
    private String base, token;
    private long deadline;
    private HostActivity activity;
    private WebView view;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        base = args.getString("baseUrl");
        expectedProvider = args.getString("expectedProvider");
        start();
    }
    private String expectedProvider;
    private long remaining(long max) { return Math.max(0, Math.min(max, deadline - SystemClock.elapsedRealtime())); }
    private void require(boolean condition, String message) { if (!condition) throw new AssertionError(message); }
    private void ui(Runnable task) throws Exception {
        CountDownLatch latch = new CountDownLatch(1);
        AtomicReference<Throwable> error = new AtomicReference<>();
        ui.post(() -> { try { task.run(); } catch (Throwable t) { error.set(t); } finally { latch.countDown(); } });
        require(latch.await(remaining(8000), TimeUnit.MILLISECONDS), "UI timeout");
        if (error.get() != null) throw new RuntimeException(error.get());
    }
    private String url(String path) { return base + path + "?token=" + token; }
    private InputStream text(String content, AtomicInteger closes) {
        return new ByteArrayInputStream(content.getBytes(StandardCharsets.UTF_8)) {
            @Override public void close() throws IOException { closes.incrementAndGet(); super.close(); }
        };
    }
    private final class BinaryStream extends InputStream {
        private final AtomicInteger reads, closes;
        private final boolean gate;
        private final AtomicBoolean closed = new AtomicBoolean();
        private int offset;
        BinaryStream(boolean gate, AtomicInteger reads, AtomicInteger closes) { this.gate = gate; this.reads = reads; this.closes = closes; }
        @Override public int read() throws IOException { byte[] b = new byte[1]; return read(b, 0, 1) < 0 ? -1 : b[0] & 255; }
        @Override public int read(byte[] data, int start, int length) throws IOException {
            reads.incrementAndGet();
            if (closed.get()) throw new IOException("closed");
            if (gate && offset >= 16384) {
                try { if (!binaryRelease.await(remaining(12000), TimeUnit.MILLISECONDS)) throw new IOException("binary gate timed out"); }
                catch (InterruptedException e) { Thread.currentThread().interrupt(); throw new IOException(e); }
            }
            if (closed.get()) throw new IOException("closed");
            if (offset >= 262144) return -1;
            int count = Math.min(length, Math.min(4096, 262144 - offset));
            for (int i = 0; i < count; i++) { int p = offset++; data[start + i] = (byte) ((p * 31 + (p >>> 8)) & 255); }
            if (!gate) try { Thread.sleep(4); } catch (InterruptedException e) { Thread.currentThread().interrupt(); throw new IOException(e); }
            return count;
        }
        @Override public void close() { closes.incrementAndGet(); closed.set(true); binaryRelease.countDown(); }
    }
    private WebResourceResponse response(String mime, InputStream input) { return new WebResourceResponse(mime, "UTF-8", input); }
    private final WebViewClient client = new WebViewClient() {
        @Override public WebResourceResponse shouldInterceptRequest(WebView source, WebResourceRequest request) {
            try {
                String current = request.getUrl().toString();
                boolean offUi = Looper.myLooper() != Looper.getMainLooper();
                if (!offUi) allOffUi.set(false);
                JSONObject item = new JSONObject().put("url", current).put("mainFrame", request.isForMainFrame())
                    .put("redirect", request.isRedirect()).put("gesture", request.hasGesture())
                    .put("method", request.getMethod()).put("offUi", offUi)
                    .put("headers", new JSONObject(request.getRequestHeaders()));
                synchronized (requests) { requests.put(item); }
                if (current.equals(url("/probe-intercepted.js"))) return response("application/javascript", text("window.intercepted=73;", scriptCloses));
                if (current.equals(url("/probe-synthetic-main"))) return response("text/html", text(
                    "<!doctype html><title>Synthetic main</title><div id=marker>synthetic-main</div><script src='" + url("/probe-fallthrough.js") + "'></script>", mainCloses));
                if (current.equals(url("/probe-binary"))) return new WebResourceResponse("application/octet-stream", null, new BinaryStream(true, binaryReads, binaryCloses));
                if (current.equals(url("/probe-binary-cancel"))) return new WebResourceResponse("application/octet-stream", null, new BinaryStream(false, cancelReads, cancelCloses));
                if (current.equals(url("/probe-metadata"))) return new WebResourceResponse("text/plain", "UTF-8", 203, "Non-Authoritative Information",
                    Collections.singletonMap("X-Probe-Header", "framework-value"), text("metadata-body", new AtomicInteger()));
                return null;
            } catch (Exception error) { throw new RuntimeException(error); }
        }
        @Override public void onPageFinished(WebView source, String loaded) {
            if (loaded.equals(expectedPage)) { CountDownLatch latch = pageLatch.get(); if (latch != null) latch.countDown(); }
        }
    };
    private void load(String target) throws Exception {
        CountDownLatch latch = new CountDownLatch(1); expectedPage = target; pageLatch.set(latch);
        ui(() -> view.loadUrl(target));
        require(latch.await(remaining(15000), TimeUnit.MILLISECONDS), "Page load timed out: " + target);
    }
    private String evaluate(String script) throws Exception {
        CountDownLatch latch = new CountDownLatch(1); AtomicReference<String> value = new AtomicReference<>();
        ui(() -> view.evaluateJavascript(script, result -> { value.set(result); latch.countDown(); }));
        require(latch.await(remaining(5000), TimeUnit.MILLISECONDS), "JavaScript callback timed out");
        return value.get();
    }
    private JSONObject evaluateObject(String script) throws Exception {
        String raw = evaluate("JSON.stringify(" + script + ")");
        return new JSONObject(new JSONArray("[" + raw + "]").getString(0));
    }
    private JSONObject waitFor(String expression, String booleanField, long timeout) throws Exception {
        long until = SystemClock.elapsedRealtime() + timeout;
        while (SystemClock.elapsedRealtime() < until && remaining(1) > 0) {
            JSONObject value = evaluateObject(expression);
            if (value.optBoolean(booleanField)) return value;
            Thread.sleep(50);
        }
        throw new AssertionError("Timed out waiting for " + booleanField);
    }
    private JSONObject find(String target, boolean main) throws Exception {
        synchronized (requests) {
            for (int i = 0; i < requests.length(); i++) {
                JSONObject item = requests.getJSONObject(i);
                if (target.equals(item.optString("url")) && item.optBoolean("mainFrame") == main) {
                    require("GET".equals(item.optString("method")) && item.optBoolean("offUi") && item.optJSONObject("headers") != null, "Request metadata mismatch: " + item);
                    return item;
                }
            }
        }
        throw new AssertionError("Missing callback for " + target + " main=" + main);
    }
    @Override public void onStart() {
        Bundle output = new Bundle(); JSONObject result = new JSONObject(); boolean passed = false;
        deadline = SystemClock.elapsedRealtime() + 70000;
        try {
            require(base != null && expectedProvider != null, "baseUrl and expectedProvider required");
            require(WebView.getCurrentWebViewPackage() != null && expectedProvider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            base = base.replaceAll("/+$", ""); token = UUID.randomUUID().toString();
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            view = activity.webView;
            ui(() -> { view.getSettings().setJavaScriptEnabled(true); view.setWebViewClient(client); });
            load(url("/interception-probe"));
            JSONObject first = evaluateObject("({script:window.intercepted,fallthrough:window.fallthrough,href:location.href,origin:location.origin})");
            require(first.optInt("script") == 73 && first.optInt("fallthrough") == 91 && url("/interception-probe").equals(first.optString("href")) && base.equals(first.optString("origin")), "Subresource mismatch: " + first);
            find(url("/probe-intercepted.js"), false); find(url("/probe-fallthrough.js"), false);
            checks.put("subresourceAndFallthrough", "passed");
            load(url("/probe-synthetic-main"));
            JSONObject main = evaluateObject("({marker:document.getElementById('marker')?.textContent,fallthrough:window.fallthrough,href:location.href,origin:location.origin})");
            require("synthetic-main".equals(main.optString("marker")) && main.optInt("fallthrough") == 91 && url("/probe-synthetic-main").equals(main.optString("href")) && base.equals(main.optString("origin")), "Main mismatch: " + main);
            find(url("/probe-synthetic-main"), true);
            checks.put("mainOrigin", "passed");
            evaluate("window.bin={received:0,bad:0,first:false,done:false};fetch(" + JSONObject.quote(url("/probe-binary")) + ").then(async r=>{let x=window.bin,reader=r.body.getReader();while(true){let c=await reader.read();if(c.done)break;for(let b of c.value){if(b!==((x.received*31+(x.received>>>8))&255))x.bad++;x.received++;}x.first=true;await new Promise(r=>setTimeout(r,5));}x.done=true}).catch(e=>window.bin.error=String(e));true");
            JSONObject incremental = waitFor("window.bin", "first", 12000);
            require(!incremental.optBoolean("done") && incremental.optInt("received") > 0, "No incremental delivery");
            binaryRelease.countDown();
            JSONObject binary = waitFor("window.bin", "done", 15000);
            require(binary.optInt("received") == 262144 && binary.optInt("bad") == 0 && !binary.has("error"), "Binary mismatch: " + binary);
            checks.put("binaryIncremental", "passed");
            evaluate("window.abortResult={done:false,received:0};let c=new AbortController();fetch(" + JSONObject.quote(url("/probe-binary-cancel")) + ",{signal:c.signal}).then(async r=>{let q=r.body.getReader(),x=await q.read();window.abortResult.received=x.value?.length||0;c.abort();try{await q.read()}catch(e){}window.abortResult.done=true}).catch(()=>window.abortResult.done=true);true");
            JSONObject abort = waitFor("window.abortResult", "done", 10000);
            require(abort.optInt("received") > 0, "Abort delivered no bytes");
            long closeDeadline = SystemClock.elapsedRealtime() + 5000;
            while (cancelCloses.get() == 0 && SystemClock.elapsedRealtime() < closeDeadline) Thread.sleep(50);
            require(binaryCloses.get() == 1 && cancelCloses.get() == 1 && scriptCloses.get() == 1 && mainCloses.get() == 1
                && binaryReads.get() > 0 && cancelReads.get() > 0, "Stream closure mismatch");
            checks.put("streamClose", "passed");
            evaluate("window.meta={done:false};fetch(" + JSONObject.quote(url("/probe-metadata")) + ").then(async r=>window.meta={done:true,status:r.status,header:r.headers.get('X-Probe-Header'),body:await r.text()}).catch(e=>window.meta={done:true,error:String(e)});true");
            JSONObject meta = waitFor("window.meta", "done", 10000);
            require(meta.optInt("status") == 203 && "framework-value".equals(meta.optString("header")) && "metadata-body".equals(meta.optString("body")), "Metadata mismatch: " + meta);
            find(url("/probe-binary"), false); find(url("/probe-binary-cancel"), false); find(url("/probe-metadata"), false);
            require(allOffUi.get(), "Interception ran on UI thread");
            checks.put("metadataAndThreads", "passed");
            result.put("first", first).put("main", main).put("binary", binary).put("abort", abort).put("metadata", meta)
                .put("binaryReads", binaryReads.get()).put("binaryCloses", binaryCloses.get()).put("cancelReads", cancelReads.get())
                .put("cancelCloses", cancelCloses.get()).put("scriptCloses", scriptCloses.get()).put("mainCloses", mainCloses.get())
                .put("allOffUi", allOffUi.get());
            passed = true;
        } catch (Throwable error) {
            try { result.put("error", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        } finally {
            binaryRelease.countDown();
            try {
                synchronized (requests) { result.put("requests", requests); }
                result.put("checks", checks).put("token", token).put("status", passed ? "passed" : "failed");
            } catch (Exception ignored) { }
            if (activity != null) try { ui(activity::finish); } catch (Throwable ignored) { }
            output.putString("result", result.toString()); finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
