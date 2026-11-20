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
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;

/** Framework history observations, suitable for original/candidate paired trials. */
public final class ProviderHistoryInstrumentation extends Instrumentation {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final JSONObject checks = new JSONObject(), observations = new JSONObject();
    private final JSONArray pages = new JSONArray();
    private final AtomicInteger finished = new AtomicInteger();
    private volatile CountDownLatch page;
    private volatile String expected;
    private String base, provider, token, phase = "startup";
    private long deadline;
    private HostActivity activity;
    private WebView view;
    @Override public void onCreate(Bundle args) {
        super.onCreate(args); base = args.getString("baseUrl"); provider = args.getString("expectedProvider"); start();
    }
    private long remaining(long max) { return Math.max(0, Math.min(max, deadline - SystemClock.elapsedRealtime())); }
    private void require(boolean condition, String message) { if (!condition) throw new AssertionError(message); }
    private void ui(Runnable action) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<Throwable> error = new AtomicReference<>();
        ui.post(() -> { try { action.run(); } catch (Throwable t) { error.set(t); } finally { done.countDown(); } });
        require(done.await(remaining(8000), TimeUnit.MILLISECONDS), "UI timeout at " + phase);
        if (error.get() != null) throw new RuntimeException(error.get());
    }
    private String url(String entry) { return base + "/history?token=" + token + "&entry=" + entry; }
    private void navigate(String entry, Runnable action) throws Exception {
        expected = url(entry); page = new CountDownLatch(1);
        ui(action);
        require(page.await(remaining(12000), TimeUnit.MILLISECONDS), "History navigation timed out to " + entry);
    }
    private JSONObject snapshot() throws Exception {
        AtomicReference<JSONObject> output = new AtomicReference<>();
        ui(() -> {
            try {
                output.set(new JSONObject().put("url", view.getUrl()).put("back", view.canGoBack()).put("forward", view.canGoForward())
                    .put("minus3", view.canGoBackOrForward(-3)).put("minus2", view.canGoBackOrForward(-2))
                    .put("minus1", view.canGoBackOrForward(-1)).put("zero", view.canGoBackOrForward(0))
                    .put("plus1", view.canGoBackOrForward(1)).put("plus2", view.canGoBackOrForward(2))
                    .put("plus3", view.canGoBackOrForward(3)).put("minimum", view.canGoBackOrForward(Integer.MIN_VALUE))
                    .put("maximum", view.canGoBackOrForward(Integer.MAX_VALUE)));
            } catch (Exception error) { throw new RuntimeException(error); }
        });
        return output.get();
    }
    private JSONObject waitBounds(String current, boolean minus3, boolean minus2, boolean minus1,
                                  boolean plus1, boolean plus2, boolean plus3) throws Exception {
        long until = SystemClock.elapsedRealtime() + 5000;
        JSONObject last = null;
        do {
            last = snapshot();
            if (url(current).equals(last.optString("url")) && last.optBoolean("minus3") == minus3
                && last.optBoolean("minus2") == minus2 && last.optBoolean("minus1") == minus1
                && last.optBoolean("plus1") == plus1 && last.optBoolean("plus2") == plus2
                && last.optBoolean("plus3") == plus3) return last;
            Thread.sleep(50);
        } while (SystemClock.elapsedRealtime() < until && remaining(1) > 0);
        throw new AssertionError("Wrong history bounds for " + current + ": " + last);
    }
    @Override public void onStart() {
        Bundle bundle = new Bundle(); JSONObject result = new JSONObject(); boolean passed = false;
        deadline = SystemClock.elapsedRealtime() + 70000;
        try {
            require(base != null && provider != null, "baseUrl and expectedProvider required");
            require(WebView.getCurrentWebViewPackage() != null && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            base = base.replaceAll("/+$", ""); token = UUID.randomUUID().toString();
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            view = activity.webView;
            ui(() -> view.setWebViewClient(new WebViewClient() {
                @Override public void onPageFinished(WebView source, String url) {
                    finished.incrementAndGet(); synchronized (pages) { pages.put(url); }
                    CountDownLatch latch = page;
                    if (source == view && url != null && url.equals(expected) && latch != null) latch.countDown();
                }
            }));
            phase = "initial";
            observations.put("initial", snapshot());
            for (String entry : new String[] {"A", "B", "C", "D"}) navigate(entry, () -> view.loadUrl(url(entry)));
            phase = "four-entries";
            observations.put("fourEntries", waitBounds("D", true, true, true, false, false, false));
            checks.put("fourEntries", "passed");
            phase = "back-three";
            navigate("A", () -> view.goBackOrForward(-3));
            observations.put("backThree", waitBounds("A", false, false, false, true, true, true));
            checks.put("backThree", "passed");
            phase = "forward-two";
            navigate("C", () -> view.goBackOrForward(2));
            observations.put("forwardTwo", waitBounds("C", false, true, true, true, false, false));
            checks.put("forwardTwo", "passed");
            phase = "out-of-range";
            int before = finished.get();
            ui(() -> view.goBackOrForward(2));
            Thread.sleep(500);
            JSONObject out = snapshot();
            require(url("C").equals(out.optString("url")) && finished.get() == before, "Out-of-range history navigation changed page");
            observations.put("outOfRange", out); checks.put("outOfRange", "passed");
            phase = "replace-forward";
            navigate("D", () -> view.loadUrl(url("D")));
            observations.put("replacedForward", waitBounds("D", true, true, true, false, false, false));
            checks.put("forwardBranch", "passed");
            phase = "clear-history";
            ui(view::clearHistory);
            observations.put("cleared", waitBounds("D", false, false, false, false, false, false));
            checks.put("clearHistory", "passed");
            phase = "zero-action";
            JSONObject beforeZero = snapshot();
            int beforeZeroCount = finished.get();
            expected = url("D"); page = new CountDownLatch(1);
            ui(() -> view.goBackOrForward(0));
            page.await(remaining(2000), TimeUnit.MILLISECONDS);
            JSONObject afterZero = snapshot();
            observations.put("zeroAction", new JSONObject().put("before", beforeZero).put("after", afterZero)
                .put("finishedDelta", finished.get() - beforeZeroCount));
            for (int offset : new int[] {Integer.MIN_VALUE, Integer.MAX_VALUE}) {
                phase = offset == Integer.MIN_VALUE ? "minimum-action" : "maximum-action";
                JSONObject beforeExtreme = snapshot();
                int beforeCount = finished.get();
                ui(() -> view.goBackOrForward(offset));
                Thread.sleep(500);
                JSONObject afterExtreme = snapshot();
                observations.put(offset == Integer.MIN_VALUE ? "minimumAction" : "maximumAction",
                    new JSONObject().put("before", beforeExtreme).put("after", afterExtreme)
                        .put("finishedDelta", finished.get() - beforeCount));
            }
            passed = true;
        } catch (Throwable error) {
            try { result.put("error", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        } finally {
            try {
                synchronized (pages) { result.put("pages", pages); }
                result.put("status", passed ? "passed" : "failed").put("phase", phase).put("token", token)
                    .put("checks", checks).put("observations", observations);
            } catch (Exception ignored) { }
            if (activity != null) try { ui(activity::finish); } catch (Exception ignored) { }
            bundle.putString("result", result.toString()); finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, bundle);
        }
    }
}
