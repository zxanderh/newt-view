package dev.geckowebview.provider;

import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.io.InputStream;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.Semaphore;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Supplier;
import org.mozilla.gecko.EventDispatcher;
import org.mozilla.gecko.util.BundleEventListener;
import org.mozilla.gecko.util.EventCallback;
import org.mozilla.gecko.util.GeckoBundle;
import org.mozilla.geckoview.GeckoSession;

/** Per-WebView channel callback and bounded binary response bridge. */
final class WebResourceInterceptor implements AutoCloseable {
    private static final String PREFIX = "GeckoView:WebResourceInterception:";
    private static final String REQUEST = PREFIX + "Request", READ = PREFIX + "Read", CLOSE = PREFIX + "Close", CANCEL = PREFIX + "Cancel";
    private static final int MAX_STREAMS = 64;
    private final WebView host;
    private final Supplier<WebViewClient> clientSupplier;
    private final EventDispatcher dispatcher;
    private final Handler owner = new Handler(Looper.myLooper());
    private final ThreadPoolExecutor workers = new ThreadPoolExecutor(2, 4, 30, TimeUnit.SECONDS,
        new ArrayBlockingQueue<>(64), r -> new Thread(r, "GeckoInterception"));
    // Permits remain held until close finishes, bounding pending cleanup even for stuck streams.
    private final Semaphore slots = new Semaphore(MAX_STREAMS);
    private final ThreadPoolExecutor closer = new ThreadPoolExecutor(2, 2, 30, TimeUnit.SECONDS,
        new ArrayBlockingQueue<>(MAX_STREAMS), r -> {
            Thread thread = new Thread(r, "GeckoInterceptionClose");
            thread.setDaemon(true);
            return thread;
        });
    private final ConcurrentHashMap<Integer, AtomicBoolean> decisions = new ConcurrentHashMap<>();
    private final ConcurrentHashMap<Integer, SyntheticResponseStream> streams = new ConcurrentHashMap<>();
    private final AtomicInteger nextStream = new AtomicInteger();
    private final AtomicBoolean closed = new AtomicBoolean();
    private final BundleEventListener listener = this::onEvent;

    WebResourceInterceptor(WebView host, GeckoSession session, Supplier<WebViewClient> clientSupplier) {
        this.host = host;
        this.clientSupplier = clientSupplier;
        this.dispatcher = session.getWebViewEventDispatcher();
        closer.allowCoreThreadTimeOut(true);
    }
    void enable() {
        dispatcher.registerUiThreadListener(listener, REQUEST, READ, CLOSE, CANCEL);
        dispatcher.dispatch(PREFIX + "Enable", null);
    }
    private void postSuccess(EventCallback callback, Object value) {
        owner.post(() -> { if (callback != null) callback.sendSuccess(value); });
    }
    private void postError(EventCallback callback, Throwable error) {
        owner.post(() -> { if (callback != null) callback.sendError(error.toString()); });
    }
    private void closeStream(SyntheticResponseStream stream) {
        if (stream != null && stream.scheduleClose()) closer.execute(() -> { try { stream.close(); } catch (Exception ignored) { } finally { slots.release(); } });
    }
    private void onEvent(String event, GeckoBundle message, EventCallback callback) {
        if (CLOSE.equals(event)) { closeStream(streams.remove(message.getInt("id"))); return; }
        if (CANCEL.equals(event)) { AtomicBoolean token = decisions.get(message.getInt("requestId")); if (token != null) token.set(true); return; }
        if (closed.get()) { postError(callback, new IllegalStateException("WebView destroyed")); return; }
        try {
            if (READ.equals(event)) {
                int id = message.getInt("id");
                SyntheticResponseStream stream = streams.get(id);
                if (stream == null) { postError(callback, new IllegalStateException("Stream closed")); return; }
                try {
                    workers.execute(() -> {
                        try {
                            GeckoBundle result = stream.read(message.getInt("maxBytes"));
                            if (result.getBoolean("eof")) closeStream(streams.remove(id));
                            postSuccess(callback, result);
                        } catch (Throwable error) { closeStream(streams.remove(id)); postError(callback, error); }
                    });
                } catch (RejectedExecutionException error) {
                    // A rejected read cannot reach the worker's error cleanup. Release
                    // its stream and slot even if Gecko never sends a later Close.
                    if (streams.remove(id, stream)) closeStream(stream);
                    postError(callback, error);
                }
                return;
            }
            WebViewClient client = clientSupplier.get();
            WebResourceRequest request = makeRequest(message);
            int requestId = message.getInt("requestId");
            AtomicBoolean canceled = new AtomicBoolean();
            decisions.put(requestId, canceled);
            try {
                workers.execute(() -> {
                    boolean reserved = false;
                    SyntheticResponseStream stream = null;
                    int streamId = 0;
                    boolean handedOff = false;
                    try {
                        if (canceled.get() || closed.get()) return;
                        if (!slots.tryAcquire()) throw new IllegalStateException("Too many response streams");
                        reserved = true;
                        WebResourceResponse response = client == null ? null : client.shouldInterceptRequest(host, request);
                        if (response == null) {
                            if (!canceled.get() && !closed.get()) {
                                GeckoBundle result = new GeckoBundle(); result.putBoolean("fallthrough", true);
                                handedOff = true;
                                owner.post(() -> { decisions.remove(requestId, canceled); if (!closed.get() && !canceled.get() && callback != null) callback.sendSuccess(result); });
                            }
                            return;
                        }
                        stream = new SyntheticResponseStream(response.getData());
                        streamId = nextStream.incrementAndGet();
                        if (closed.get() || canceled.get()) return;
                        streams.put(streamId, stream);
                        if ((closed.get() || canceled.get()) && streams.remove(streamId, stream)) return;
                        GeckoBundle result = new GeckoBundle();
                        result.putBoolean("fallthrough", false); result.putInt("id", streamId);
                        result.putString("mime", response.getMimeType()); result.putString("encoding", response.getEncoding());
                        int status = response.getStatusCode();
                        result.putInt("status", status == 0 ? 200 : status);
                        result.putString("reason", response.getReasonPhrase() == null ? "OK" : response.getReasonPhrase());
                        Map<String, String> headers = response.getResponseHeaders();
                        if (headers != null) { result.putStringArray("headerNames", headers.keySet().toArray(new String[0])); result.putStringArray("headerValues", headers.values().toArray(new String[0])); }
                        final int deliveredId = streamId;
                        reserved = false;
                        stream = null;
                        handedOff = true;
                        owner.post(() -> {
                            decisions.remove(requestId, canceled);
                            if (closed.get() || canceled.get()) closeStream(streams.remove(deliveredId));
                            else if (callback != null) callback.sendSuccess(result);
                        });
                    } catch (Throwable error) {
                        if (!canceled.get() && !closed.get()) postError(callback, error);
                    } finally {
                        if (!handedOff) decisions.remove(requestId, canceled);
                        if (stream != null) {
                            if (streamId != 0) streams.remove(streamId, stream);
                            closeStream(stream);
                            reserved = false;
                        }
                        if (reserved) slots.release();
                    }
                });
            } catch (Throwable error) { decisions.remove(requestId, canceled); throw error; }
        } catch (Throwable error) { postError(callback, error); }
    }
    private static WebResourceRequest makeRequest(GeckoBundle data) {
        String[] names = data.getStringArray("headerNames"), values = data.getStringArray("headerValues");
        Map<String, String> headers = new LinkedHashMap<>();
        if (names != null && values != null && names.length == values.length)
            for (int i = 0; i < names.length; i++) headers.put(names[i], values[i]);
        final Map<String, String> immutableHeaders = Collections.unmodifiableMap(headers);
        return new WebResourceRequest() {
            @Override public Uri getUrl() { return Uri.parse(data.getString("url")); }
            @Override public boolean isForMainFrame() { return data.getBoolean("mainFrame"); }
            @Override public boolean isRedirect() { return data.getBoolean("redirect"); }
            @Override public boolean hasGesture() { return data.getBoolean("gesture"); }
            @Override public String getMethod() { return data.getString("method"); }
            @Override public Map<String, String> getRequestHeaders() { return immutableHeaders; }
        };
    }
    void cancelPending() {
        for (AtomicBoolean token : decisions.values()) token.set(true);
        dispatcher.dispatch(PREFIX + "CancelPending", null);
    }
    @Override public void close() {
        if (!closed.compareAndSet(false, true)) return;
        cancelPending();
        dispatcher.dispatch(PREFIX + "Disable", null);
        dispatcher.unregisterUiThreadListener(listener, REQUEST, READ, CLOSE, CANCEL);
        for (Integer id : streams.keySet()) closeStream(streams.remove(id));
        workers.shutdown();
        // Idle threads time out. A late app callback can still schedule its stream close.
    }
}
