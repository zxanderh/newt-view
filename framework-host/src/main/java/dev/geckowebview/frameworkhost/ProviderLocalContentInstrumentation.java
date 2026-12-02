package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.webkit.WebBackForwardList;
import android.webkit.WebHistoryItem;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;

/** Stock-first observations for WebView.loadDataWithBaseURL. */
public final class ProviderLocalContentInstrumentation extends Instrumentation {
    private static final String DOCUMENT_FIELDS =
        "href:location.href,origin:location.origin,realmOrigin:self.origin,"
            + "baseURI:document.baseURI,url:document.URL,text:document.getElementById('unicode')?.textContent||'',"
            + "imageComplete:!!document.getElementById('relative')?.complete,"
            + "imageNaturalWidth:document.getElementById('relative')?.naturalWidth||0";
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONArray callbacks = new JSONArray();
    private final AtomicReference<Throwable> callbackFailure = new AtomicReference<>();
    private String provider, base, httpsBase, token, phase;
    private boolean replayInlineHistory, navigateInlineFragments;
    private long deadline;
    private HostActivity activity;
    private WebView view;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        provider = args.getString("expectedProvider");
        base = args.getString("baseUrl");
        httpsBase = args.getString("httpsBaseUrl");
        replayInlineHistory = Boolean.parseBoolean(args.getString("inlineReplay"));
        navigateInlineFragments = Boolean.parseBoolean(args.getString("inlineFragments"));
        start();
    }

    private long remaining(long cap) { return Math.max(0, Math.min(cap, deadline - SystemClock.elapsedRealtime())); }
    private static void require(boolean ok, String message) { if (!ok) throw new AssertionError(message); }

    private void ui(Runnable work) throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<Throwable> failure = new AtomicReference<>();
        main.post(() -> { try { work.run(); } catch (Throwable error) { failure.set(error); } finally { done.countDown(); } });
        require(done.await(remaining(8000), TimeUnit.MILLISECONDS), "UI timeout: " + phase);
        if (failure.get() != null) throw new RuntimeException(failure.get());
        if (callbackFailure.get() != null) throw new RuntimeException(callbackFailure.get());
    }

    private JSONObject load(String label, String baseUrl, String historyUrl, String html) throws Exception {
        return observeLoad(label, () -> view.loadDataWithBaseURL(baseUrl, html, "text/html", "UTF-8", historyUrl));
    }

    private JSONObject observeLoad(String label, Runnable navigate) throws Exception {
        phase = label;
        CountDownLatch finished = new CountDownLatch(1);
        AtomicReference<String> callbackUrl = new AtomicReference<>();
        ui(() -> {
            view.setWebViewClient(new WebViewClient() {
                @Override public void onPageStarted(WebView actual, String url, android.graphics.Bitmap icon) {
                    record("pageStarted", actual, url);
                }
                @Override public void onPageFinished(WebView actual, String url) {
                    record("pageFinished", actual, url);
                    callbackUrl.set(url);
                    finished.countDown();
                }
                @Override public void onReceivedError(
                        WebView actual, WebResourceRequest request, WebResourceError error) {
                    if (request.isForMainFrame()) {
                        record("pageError:" + error.getErrorCode(), actual, request.getUrl().toString());
                        finished.countDown();
                    }
                }
            });
            navigate.run();
        });
        boolean callbackCompleted = finished.await(remaining(10000), TimeUnit.MILLISECONDS);
        if (callbackFailure.get() != null) throw new RuntimeException(callbackFailure.get());
        if (callbackCompleted) Thread.sleep(700);
        return observeDocument(DOCUMENT_FIELDS)
            .put("callbackUrl", callbackUrl.get() == null ? JSONObject.NULL : callbackUrl.get());
    }

    private JSONObject observeDocument(String fields) throws Exception {
        CountDownLatch evaluated = new CountDownLatch(1);
        AtomicReference<String> raw = new AtomicReference<>();
        AtomicReference<String> current = new AtomicReference<>(), original = new AtomicReference<>();
        ui(() -> {
            current.set(view.getUrl());
            original.set(view.getOriginalUrl());
            view.evaluateJavascript("({" + fields + "})", value -> {
                if (Looper.myLooper() != Looper.getMainLooper()) callbackFailure.compareAndSet(null, new AssertionError("Evaluation callback off UI"));
                raw.set(value); evaluated.countDown();
            });
        });
        require(evaluated.await(remaining(8000), TimeUnit.MILLISECONDS), "evaluation timed out: " + phase);
        if (callbackFailure.get() != null) throw new RuntimeException(callbackFailure.get());
        Object value = new JSONTokener(raw.get()).nextValue();
        return new JSONObject().put("url", current.get() == null ? JSONObject.NULL : current.get())
            .put("originalUrl", original.get() == null ? JSONObject.NULL : original.get())
            .put("document", value);
    }

    private void record(String kind, WebView actual, String url) {
        try {
            boolean owner = actual == view, onUi = Looper.myLooper() == Looper.getMainLooper();
            synchronized (callbacks) { callbacks.put(new JSONObject().put("phase", phase).put("kind", kind)
                .put("url", url == null ? JSONObject.NULL : url).put("owner", owner).put("onUi", onUi)); }
            if (!owner || !onUi) callbackFailure.compareAndSet(null, new AssertionError("Wrong callback owner or Looper"));
        } catch (Throwable error) { callbackFailure.compareAndSet(null, error); }
    }

    private JSONObject readHistory() throws Exception {
        AtomicReference<WebBackForwardList> snapshot = new AtomicReference<>();
        ui(() -> snapshot.set(view.copyBackForwardList()));
        WebBackForwardList history = snapshot.get();
        JSONArray entries = new JSONArray();
        for (int index = 0; index < history.getSize(); index++) {
            WebHistoryItem item = history.getItemAtIndex(index);
            entries.put(new JSONObject().put("url", item.getUrl()).put("originalUrl", item.getOriginalUrl()));
        }
        return new JSONObject().put("index", history.getCurrentIndex()).put("entries", entries);
    }

    private void traverse(JSONObject replay, String label, Runnable navigation) throws Exception {
        replay.put(label, observeLoad(label, navigation).put("history", readHistory()));
    }

    private void fragment(JSONObject fragments, String label, int changes, Runnable navigation) throws Exception {
        phase = label;
        ui(navigation);
        String fields = DOCUMENT_FIELDS + ",hashChanges:window.inlineHashChanges??null";
        long settleDeadline = SystemClock.elapsedRealtime() + remaining(3000);
        do {
            JSONObject observation = observeDocument(fields);
            JSONObject document = observation.optJSONObject("document");
            if (document != null && document.optInt("hashChanges") == changes) break;
            Thread.sleep(50);
        } while (SystemClock.elapsedRealtime() < settleDeadline);
        Thread.sleep(250);
        fragments.put(label, observeDocument(fields).put("history", readHistory()));
    }

    @Override public void onStart() {
        deadline = SystemClock.elapsedRealtime() + 55000;
        Bundle output = new Bundle();
        JSONObject result = new JSONObject();
        boolean passed = false;
        try {
            require(provider != null && WebView.getCurrentWebViewPackage() != null
                && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}"), "Invalid fixture base");
            token = UUID.randomUUID().toString();
            result.put("token", token).put("baseUrl", base);
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            view = activity.webView;
            ui(() -> view.getSettings().setJavaScriptEnabled(true));

            String hostBase = base + "/local-content/" + token + "/base/";
            String history = base + "/local-content/" + token + "/history-entry";
            String html = "<!doctype html><meta charset='utf-8'><title>base probe</title>"
                + "<p id='unicode'>café 世界</p><img id='relative' src='relative.png'>";
            JSONObject withBase = load("withBase", hostBase, history, html);
            result.put("withBase", withBase);
            result.put("httpReload", observeLoad("httpReload", view::reload));
            if (navigateInlineFragments) {
                JSONObject fragments = new JSONObject();
                result.put("fragments", fragments);
                fragment(fragments, "addFragment", 1, () -> view.evaluateJavascript(
                    "window.inlineHashChanges=0;window.addEventListener('hashchange',()=>++window.inlineHashChanges);"
                        + "location.hash='unicode';", null));
                fragment(fragments, "backFromFragment", 2, () -> view.evaluateJavascript("history.back()", null));
            }

            String nullHtml = "<!doctype html><meta charset='utf-8'><p id='unicode'>null base 世界</p>";
            result.put("nullBase", load("nullBase", null, null, nullHtml));
            if (httpsBase != null) {
                require(httpsBase.matches("https://localhost:[0-9]{1,5}"), "Invalid HTTPS fixture base");
                String httpsPath = httpsBase + "/local-content/" + token;
                result.put("httpsBaseUrl", httpsBase);
                result.put("withHttps", load("withHttps", httpsPath + "/base/", httpsPath + "/history-entry", html));
            }
            result.put("history", readHistory());
            if (replayInlineHistory) {
                JSONObject replay = new JSONObject();
                result.put("replay", replay);
                traverse(replay, "backToNull", view::goBack);
                traverse(replay, "backToHttp", view::goBack);
                traverse(replay, "forwardToNull", view::goForward);
                traverse(replay, "forwardToHttps", view::goForward);
            }
            synchronized (callbacks) { result.put("callbacks", callbacks); }
            result.put("limitations", "Inline HTTP(S) and null-base document URLs, origins, callbacks and relative PNGs.");
            passed = true;
            result.put("status", "passed");
        } catch (Throwable error) {
            try { result.put("status", "failed").put("detail", android.util.Log.getStackTraceString(error)); }
            catch (Exception ignored) { }
        } finally {
            if (activity != null) try { ui(activity::finish); } catch (Throwable ignored) { }
            output.putString("result", result.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
