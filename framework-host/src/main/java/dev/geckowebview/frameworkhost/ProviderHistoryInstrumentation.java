package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.graphics.Bitmap;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.webkit.WebBackForwardList;
import android.webkit.WebChromeClient;
import android.webkit.WebHistoryItem;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.util.ArrayList;
import java.util.List;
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
    private final JSONObject listChecks = new JSONObject(), listObservations = new JSONObject();
    private final JSONObject faviconObservations = new JSONObject();
    private final List<JSONObject> faviconEvents = new ArrayList<>();
    private final JSONArray pages = new JSONArray();
    private final AtomicInteger finished = new AtomicInteger();
    private volatile CountDownLatch page;
    private volatile String expected;
    private String base, provider, token, phase = "startup";
    private boolean historyListMode, historyFaviconMode;
    private long deadline;
    private HostActivity activity;
    private WebView view;
    @Override public void onCreate(Bundle args) {
        super.onCreate(args); base = args.getString("baseUrl"); provider = args.getString("expectedProvider");
        historyListMode = "true".equals(args.getString("historyList"));
        historyFaviconMode = "true".equals(args.getString("historyFavicon"));
        start();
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
    private String faviconPageUrl(String entry) {
        return base + "/history-icon?token=" + token + "&entry=" + entry + "&marker=history-favicon";
    }
    private void navigate(String entry, Runnable action) throws Exception {
        navigateUrl(url(entry), action);
    }
    private void navigateUrl(String expectedUrl, Runnable action) throws Exception {
        expected = expectedUrl; page = new CountDownLatch(1);
        ui(action);
        require(page.await(remaining(12000), TimeUnit.MILLISECONDS), "History navigation timed out to " + expectedUrl);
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
            if (historyFaviconMode) {
                ui(() -> view.setWebChromeClient(new WebChromeClient() {
                    @Override public void onReceivedIcon(WebView source, Bitmap icon) {
                        synchronized (faviconEvents) {
                            try {
                                boolean onUi = Looper.myLooper() == Looper.getMainLooper();
                                faviconEvents.add(new JSONObject().put("owner", source == view).put("onUi", onUi)
                                    .put("url", onUi && source == view ? source.getUrl() : JSONObject.NULL)
                                    .put("bitmap", bitmapInfo(icon)));
                            } catch (Exception ignored) { }
                        }
                    }
                }));
                runHistoryFavicon();
                passed = true;
                return;
            } else if (historyListMode) {
                runHistoryList();
                passed = true;
                return;
            }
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
                    .put("observations", observations)
                    .put("historyListChecks", listChecks).put("historyListObservations", listObservations)
                    .put("historyFaviconObservations", faviconObservations);
                if (!historyFaviconMode) result.put("checks", historyListMode ? listChecks : checks);
            } catch (Exception ignored) { }
            if (activity != null) try { ui(activity::finish); } catch (Exception ignored) { }
            bundle.putString("result", result.toString()); finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, bundle);
        }
    }

    private Object bitmapInfo(Bitmap bitmap) throws Exception {
        if (bitmap == null) return JSONObject.NULL;
        int width = bitmap.getWidth(), height = bitmap.getHeight();
        long hash = 1;
        int strideX = Math.max(1, width / 8), strideY = Math.max(1, height / 8);
        for (int y = 0; y < height; y += strideY) {
            for (int x = 0; x < width; x += strideX) hash = 31 * hash + bitmap.getPixel(x, y);
        }
        return new JSONObject().put("width", width).put("height", height).put("sampleHash", Long.toHexString(hash));
    }

    private JSONObject itemIcons(WebBackForwardList list) throws Exception {
        JSONArray items = new JSONArray();
        for (int i = 0; i < list.getSize(); i++) {
            WebHistoryItem item = list.getItemAtIndex(i);
            items.put(item == null ? JSONObject.NULL : new JSONObject()
                .put("url", item.getUrl()).put("favicon", bitmapInfo(item.getFavicon())));
        }
        return new JSONObject().put("index", list.getCurrentIndex()).put("size", list.getSize()).put("items", items);
    }

    private JSONObject currentFavicon() throws Exception {
        try {
            return new JSONObject().put("bitmap", bitmapInfo(view.getFavicon()));
        } catch (RuntimeException error) {
            return new JSONObject().put("error", error.getClass().getName() + ": " + error.getMessage());
        }
    }

    private JSONObject observeIcons(AtomicReference<WebBackForwardList> retained) throws Exception {
        AtomicReference<JSONObject> observation = new AtomicReference<>();
        ui(() -> {
            try {
                WebBackForwardList history = view.copyBackForwardList();
                if (retained != null) retained.set(history);
                observation.set(new JSONObject().put("current", currentFavicon())
                    .put("history", itemIcons(history)).put("events", iconEvents()));
            } catch (Exception error) { throw new RuntimeException(error); }
        });
        return observation.get();
    }

    private int iconEventCount() {
        synchronized (faviconEvents) { return faviconEvents.size(); }
    }

    private void waitForIconUrl(String expectedUrl, int previousCount) throws Exception {
        long until = SystemClock.elapsedRealtime() + remaining(2500);
        while (SystemClock.elapsedRealtime() < until && remaining(1) > 0) {
            synchronized (faviconEvents) {
                for (int i = faviconEvents.size() - 1; i >= previousCount; i--) {
                    if (expectedUrl.equals(faviconEvents.get(i).optString("url"))) return;
                }
            }
            Thread.sleep(50);
        }
    }

    /** Records the observed icon callback/getter/history contract without assuming stock behavior. */
    private void runHistoryFavicon() throws Exception {
        phase = "favicon-A";
        int before = iconEventCount();
        navigateUrl(faviconPageUrl("A"), () -> view.loadUrl(faviconPageUrl("A")));
        waitForIconUrl(faviconPageUrl("A"), before);
        faviconObservations.put("afterA", observeIcons(null));

        phase = "favicon-B";
        before = iconEventCount();
        navigateUrl(faviconPageUrl("B"), () -> view.loadUrl(faviconPageUrl("B")));
        waitForIconUrl(faviconPageUrl("B"), before);
        AtomicReference<WebBackForwardList> retained = new AtomicReference<>();
        faviconObservations.put("afterB", observeIcons(retained));

        phase = "favicon-no-icon";
        before = iconEventCount();
        navigateUrl(faviconPageUrl("none"), () -> view.loadUrl(faviconPageUrl("none")));
        waitForIconUrl(faviconPageUrl("none"), before);
        faviconObservations.put("noIcon", observeIcons(null))
            .put("retainedSnapshotAfterNoIcon", itemIcons(retained.get()));

        phase = "favicon-back-to-B";
        before = iconEventCount();
        navigateUrl(faviconPageUrl("B"), () -> view.goBack());
        waitForIconUrl(faviconPageUrl("B"), before);
        faviconObservations.put("backToB", observeIcons(null));
        faviconObservations.put("callbackTrace", iconEvents());
    }

    private JSONArray iconEvents() throws Exception {
        JSONArray events = new JSONArray();
        synchronized (faviconEvents) { for (JSONObject event : faviconEvents) events.put(new JSONObject(event.toString())); }
        return events;
    }

    private JSONObject historyListSnapshot(WebBackForwardList list) throws Exception {
        JSONArray items = new JSONArray();
        for (int index = 0; index < list.getSize(); index++) {
            WebHistoryItem item = list.getItemAtIndex(index);
            items.put(item == null ? JSONObject.NULL : new JSONObject()
                .put("url", item.getUrl()).put("originalUrl", item.getOriginalUrl()).put("title", item.getTitle()));
        }
        return new JSONObject().put("size", list.getSize()).put("currentIndex", list.getCurrentIndex()).put("items", items);
    }

    private JSONObject copiedHistoryList() throws Exception {
        AtomicReference<JSONObject> snapshot = new AtomicReference<>();
        ui(() -> {
            try { snapshot.set(historyListSnapshot(view.copyBackForwardList())); }
            catch (Exception error) { throw new RuntimeException(error); }
        });
        return snapshot.get();
    }

    private JSONObject savedHistoryListSnapshot(WebBackForwardList list) throws Exception {
        AtomicReference<JSONObject> snapshot = new AtomicReference<>();
        ui(() -> {
            try { snapshot.set(historyListSnapshot(list)); }
            catch (Exception error) { throw new RuntimeException(error); }
        });
        return snapshot.get();
    }

    private void runHistoryList() throws Exception {
        phase = "list-initial";
        JSONObject initial = copiedHistoryList();
        listObservations.put("initial", initial);
        require(initial.optInt("size", -1) == 0 && initial.optInt("currentIndex", -2) == -1,
            "Initial WebBackForwardList was not empty: " + initial);
        listChecks.put("initialEmpty", "passed");

        for (String entry : new String[] {"A", "B", "C", "D"}) {
            phase = "list-load-" + entry;
            navigate(entry, () -> view.loadUrl(url(entry)));
        }
        AtomicReference<WebBackForwardList> savedReference = new AtomicReference<>();
        ui(() -> savedReference.set(view.copyBackForwardList()));
        WebBackForwardList saved = savedReference.get();
        JSONObject four = savedHistoryListSnapshot(saved);
        listObservations.put("fourEntries", four);
        require(four.optInt("size", -1) == 4 && four.optInt("currentIndex", -1) == 3,
            "Four-entry history size/index mismatch: " + four);
        checkListItems(four, new String[] {"A", "B", "C", "D"});
        listChecks.put("fourEntries", "passed");

        phase = "list-traverse-back";
        navigate("B", () -> view.goBackOrForward(-2));
        JSONObject afterTraversal = copiedHistoryList();
        JSONObject savedAfterTraversal = savedHistoryListSnapshot(saved);
        listObservations.put("afterTraversal", afterTraversal).put("savedAfterTraversal", savedAfterTraversal);
        require(afterTraversal.optInt("size", -1) == 4 && afterTraversal.optInt("currentIndex", -1) == 1,
            "Traversal current index mismatch: " + afterTraversal);
        require(four.toString().equals(savedAfterTraversal.toString()),
            "Previously copied history list changed after traversal");
        checkListItems(afterTraversal, new String[] {"A", "B", "C", "D"});
        listChecks.put("traversalAndSnapshot", "passed");

        AtomicReference<JSONObject> bounds = new AtomicReference<>();
        ui(() -> {
            try { bounds.set(new JSONObject().put("negativeIsNull", saved.getItemAtIndex(-1) == null)
                .put("sizeIsNull", saved.getItemAtIndex(saved.getSize()) == null)); }
            catch (Exception error) { throw new RuntimeException(error); }
        });
        listObservations.put("bounds", bounds.get());
        require(bounds.get().optBoolean("negativeIsNull") && bounds.get().optBoolean("sizeIsNull"),
            "History item bounds were not null: " + bounds.get());
        listChecks.put("bounds", "passed");

        phase = "list-branch-replacement";
        navigate("D", () -> view.loadUrl(url("D")));
        JSONObject replaced = copiedHistoryList();
        listObservations.put("branchReplacement", replaced);
        require(replaced.optInt("size", -1) == 3 && replaced.optInt("currentIndex", -1) == 2,
            "Forward branch was not replaced: " + replaced);
        checkListItems(replaced, new String[] {"A", "B", "D"});
        listChecks.put("branchReplacement", "passed");

        phase = "list-clear";
        ui(view::clearHistory);
        JSONObject cleared = copiedHistoryList();
        listObservations.put("clearHistory", cleared);
        require(cleared.optInt("size", -1) == 1 && cleared.optInt("currentIndex", -1) == 0,
            "clearHistory did not retain only the current item: " + cleared);
        checkListItems(cleared, new String[] {"D"});
        phase = "list-load-after-clear";
        navigate("E", () -> view.loadUrl(url("E")));
        JSONObject afterClear = copiedHistoryList();
        listObservations.put("loadAfterClear", afterClear);
        require(afterClear.optInt("size", -1) == 2 && afterClear.optInt("currentIndex", -1) == 1,
            "Entries removed by clearHistory reappeared: " + afterClear);
        checkListItems(afterClear, new String[] {"D", "E"});
        listChecks.put("clearHistory", "passed");

        phase = "list-redirect-original-url";
        String redirectStart = base + "/navigation/redirect";
        String redirectFinal = base + "/navigation/b";
        navigateUrl(redirectFinal, () -> view.loadUrl(redirectStart));
        JSONObject redirected = waitCurrentHistoryItem(redirectFinal, "Navigation B");
        listObservations.put("redirectHistory", redirected);
        JSONArray redirectedItems = redirected.getJSONArray("items");
        JSONObject redirectItem = redirectedItems.getJSONObject(redirected.optInt("currentIndex", -1));
        require(redirectFinal.equals(redirectItem.optString("url")) && "Navigation B".equals(redirectItem.optString("title")),
            "Redirect history URL/title did not settle: " + redirectItem);
        listChecks.put("redirectMetadata", "passed");

        phase = "list-cross-origin-redirect-chain";
        String chainStart = base + "/navigation/redirect-chain";
        String chainFinal = base.replaceFirst("127\\.0\\.0\\.1", "localhost") + "/navigation/c";
        navigateUrl(chainFinal, () -> view.loadUrl(chainStart));
        JSONObject chain = waitCurrentHistoryItem(chainFinal, "Navigation C");
        listObservations.put("redirectChainHistory", chain);
        JSONArray chainItems = chain.getJSONArray("items");
        JSONObject chainItem = chainItems.getJSONObject(chain.optInt("currentIndex", -1));
        require(chain.optInt("size", -1) == 4 && chain.optInt("currentIndex", -1) == 3
                && chainItems.length() == 4,
            "Multi-hop redirect created an unexpected number of history entries: " + chain);
        require(chainFinal.equals(chainItem.optString("url")) && chainStart.equals(chainItem.optString("originalUrl"))
                && "Navigation C".equals(chainItem.optString("title")),
            "Cross-origin redirect chain metadata mismatch: " + chainItem);
        listChecks.put("redirectChain", "passed");
    }

    private JSONObject waitCurrentHistoryItem(String expectedUrl, String expectedTitle) throws Exception {
        long until = SystemClock.elapsedRealtime() + remaining(7000);
        JSONObject previous = null, current = null;
        int stable = 0;
        do {
            current = copiedHistoryList();
            int index = current.optInt("currentIndex", -1);
            JSONArray items = current.optJSONArray("items");
            JSONObject item = items != null && index >= 0 && index < items.length() ? items.optJSONObject(index) : null;
            if (item != null && expectedUrl.equals(item.optString("url")) && expectedTitle.equals(item.optString("title"))
                    && previous != null && previous.toString().equals(current.toString())) {
                if (++stable >= 2) return current;
            } else {
                stable = 0;
            }
            previous = current;
            Thread.sleep(100);
        } while (SystemClock.elapsedRealtime() < until && remaining(1) > 0);
        throw new AssertionError("Redirect history title/list did not settle: " + current);
    }

    private void checkListItems(JSONObject snapshot, String[] entries) throws Exception {
        JSONArray items = snapshot.getJSONArray("items");
        require(items.length() == entries.length, "History item count mismatch: " + snapshot);
        for (int index = 0; index < entries.length; index++) {
            String entry = entries[index];
            JSONObject item = items.getJSONObject(index);
            require(url(entry).equals(item.optString("url")), "History URL mismatch at " + index + ": " + item);
            require(url(entry).equals(item.optString("originalUrl")), "History original URL mismatch at " + index + ": " + item);
            require(("History " + entry).equals(item.optString("title")), "History title mismatch at " + index + ": " + item);
        }
    }
}
