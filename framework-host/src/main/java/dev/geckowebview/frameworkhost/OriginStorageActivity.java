package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Application;
import android.content.pm.PackageInfo;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Process;
import android.os.SystemClock;
import android.util.Log;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebStorage;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.io.File;
import java.io.FileOutputStream;
import java.io.FileInputStream;
import java.io.ByteArrayOutputStream;
import java.security.MessageDigest;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import org.json.JSONArray;
import org.json.JSONObject;

/** Isolated, observational probe of the framework WebStorage origin APIs. */
public final class OriginStorageActivity extends Activity {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONArray events = new JSONArray();
    private final JSONArray calls = new JSONArray();
    private WebView view;
    private WebStorage storage;
    private JSONObject plan;
    private String runId, mode, suffix, provider, expectedProvider, status = "running", error, step, title;
    private boolean finished;
    private int callIndex;
    private boolean afterQuota, afterDelete;
    private String[] origins;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        runId = getIntent().getStringExtra("runId");
        mode = getIntent().getStringExtra("mode");
        suffix = getIntent().getStringExtra("profileSuffix");
        expectedProvider = getIntent().getStringExtra("expectedProvider");
        try {
            require(safe(runId) && safe(suffix), "Invalid runId or profileSuffix");
            require("diagnostic".equals(mode) || "full".equals(mode) || "warm".equals(mode), "Invalid mode");
            plan = new JSONObject(getIntent().getStringExtra("plan"));
            for (String key : new String[]{"seedA", "seedB", "verifyA", "verifyB", "rewriteA"})
                require(http(plan.getString(key)), "Invalid URL: " + key);
            JSONArray extra = plan.optJSONArray("extraOrigins");
            String third = plan.optString("originC", "");
            int count = 2 + (third.isEmpty() ? 0 : 1) + (extra == null ? 0 : extra.length());
            origins = new String[count];
            origins[0] = plan.getString("originA"); origins[1] = plan.getString("originB");
            int originIndex = 2;
            if (!third.isEmpty()) origins[originIndex++] = third;
            if (extra != null) for (int i = 0; i < extra.length(); i++)
                origins[originIndex++] = extra.isNull(i) ? null : extra.getString(i);
            require(http(origins[0]) && http(origins[1]) && !origins[0].equals(origins[1]), "Distinct origins required");
            WebView.setDataDirectorySuffix(suffix);
            PackageInfo selected = WebView.getCurrentWebViewPackage();
            provider = selected == null ? null : selected.packageName;
            require(expectedProvider != null && expectedProvider.equals(provider), "Unexpected provider: " + provider);
            storage = WebStorage.getInstance();
            event("storageSingleton", String.valueOf(storage == WebStorage.getInstance()));
            if ("warm".equals(mode)) { storage.deleteAllData(); event("warmDeleteAllData", "beforeView"); }
            view = new WebView(this);
            view.getSettings().setJavaScriptEnabled(true);
            view.setWebViewClient(new WebViewClient() {
                @Override public void onPageFinished(WebView v, String url) {
                    event("pageFinished", url);
                    if (step != null && url.equals(plan.optString(step))) { finished = true; checkTitle(); }
                }
                @Override public void onReceivedError(WebView v, WebResourceRequest request, WebResourceError e) {
                    event("pageError", String.valueOf(e.getDescription()));
                    if (request.isForMainFrame()) fail(new IllegalStateException("Main frame: " + e.getDescription()));
                }
            });
            view.setWebChromeClient(new WebChromeClient() {
                @Override public void onReceivedTitle(WebView v, String value) {
                    event("title", value); title = value; checkTitle();
                }
            });
            setContentView(view);
            load("seedA");
            main.postDelayed(() -> { if ("running".equals(status)) fail(new IllegalStateException("Probe timed out")); }, 120000);
        } catch (Throwable t) { fail(t); }
    }

    private void load(String next) {
        step = next; title = null; finished = false;
        event("load", next); publish(); view.loadUrl(plan.optString(next));
    }
    private void checkTitle() {
        if (!"running".equals(status) || !finished || step == null || !plan.optString(step).equals(view.getUrl())) return;
        String prefix = "ORIGIN_STORAGE:" + step + ":";
        if ((prefix + "PASS").equals(title)) {
            String completed = step; step = null;
            if ("seedA".equals(completed)) load("seedB");
            else if ("seedB".equals(completed)) {
                if ("warm".equals(mode)) { status = "passed"; publish(); inventoryPeriodically(0); }
                else { callIndex = 0; nextGetter(); }
            }
            else if ("verifyA".equals(completed)) load("verifyB");
            else if ("verifyB".equals(completed)) load("rewriteA");
            else { status = "passed"; publish(); }
        } else if (title != null && title.startsWith(prefix + "FAIL")) fail(new AssertionError(title));
    }
    private void nextGetter() {
        if (!"running".equals(status)) return;
        int count = origins.length;
        if (callIndex >= 1 + count * 2) {
            if ("diagnostic".equals(mode)) { status = "passed"; publish(); return; }
            try {
                if (afterDelete) { load("verifyA"); return; }
                if (!afterQuota) {
                    long quota = plan.optLong("quota", 1048576L);
                    event("setQuotaForOrigin", origins[0] + " " + quota);
                    storage.setQuotaForOrigin(origins[0], quota);
                    afterQuota = true; callIndex = 0; nextGetter(); return;
                }
                event("deleteOrigin", origins[0]);
                storage.deleteOrigin(origins[0]);
                afterDelete = true; callIndex = 0; nextGetter();
            } catch (Throwable t) { fail(t); }
            return;
        }
        final int index = callIndex++;
        final String method = index == 0 ? "getOrigins" : (index % 2 == 1 ? "getUsageForOrigin" : "getQuotaForOrigin");
        final String origin = index == 0 ? null : origins[(index - 1) / 2];
        final JSONObject record = new JSONObject();
        try {
            record.put("stage", afterDelete ? "afterDelete" : afterQuota ? "afterQuota" : "afterSeed").put("method", method).put("origin", origin == null ? JSONObject.NULL : origin)
                    .put("invoked", true).put("delivered", false).put("timedOut", false)
                    .put("invocationThread", Thread.currentThread().getName())
                    .put("invocationOnMainLooper", Looper.myLooper() == Looper.getMainLooper());
            calls.put(record); publish();
            final boolean[] advanced = {false};
            android.webkit.ValueCallback<Object> callback = value -> {
                final String thread = Thread.currentThread().getName();
                final boolean onMain = Looper.myLooper() == Looper.getMainLooper();
                main.post(() -> {
                    try {
                        record.put("delivered", true).put("callbackThread", thread).put("callbackOnMainLooper", onMain)
                                .put("value", encode(value)).put("valueClass", value == null ? JSONObject.NULL : value.getClass().getName())
                                .put("callbackElapsedRealtimeMs", SystemClock.elapsedRealtime());
                        publish();
                        if (!advanced[0]) { advanced[0] = true; nextGetter(); }
                    } catch (Throwable t) { fail(t); }
                });
            };
            try {
                if (index == 0) storage.getOrigins(value -> callback.onReceiveValue(value));
                else if (index % 2 == 1) storage.getUsageForOrigin(origin, value -> callback.onReceiveValue(value));
                else storage.getQuotaForOrigin(origin, value -> callback.onReceiveValue(value));
            } catch (Throwable t) {
                record.put("invocationException", Log.getStackTraceString(t));
                advanced[0] = true; publish(); nextGetter(); return;
            }
            main.postDelayed(() -> {
                if (!advanced[0]) {
                    advanced[0] = true;
                    try { record.put("timedOut", true); publish(); nextGetter(); } catch (Throwable t) { fail(t); }
                }
            }, plan.optLong("callbackTimeoutMs", 3000));
        } catch (Throwable t) { fail(t); }
    }
    private Object encode(Object value) throws Exception {
        if (value == null) return JSONObject.NULL;
        if (!(value instanceof Map)) return value;
        JSONObject result = new JSONObject();
        for (Object entryObject : ((Map<?, ?>) value).entrySet()) {
            Map.Entry<?, ?> entry = (Map.Entry<?, ?>) entryObject;
            Object v = entry.getValue();
            if (v instanceof WebStorage.Origin) {
                WebStorage.Origin o = (WebStorage.Origin) v;
                result.put(String.valueOf(entry.getKey()), new JSONObject().put("valueClass", v.getClass().getName())
                        .put("origin", o.getOrigin()).put("quota", o.getQuota()).put("usage", o.getUsage()));
            } else result.put(String.valueOf(entry.getKey()), new JSONObject()
                    .put("valueClass", v == null ? JSONObject.NULL : v.getClass().getName())
                    .put("invalidValue", v == null ? JSONObject.NULL : String.valueOf(v)));
        }
        return result;
    }
    private void event(String name, String value) {
        try { events.put(new JSONObject().put("event", name).put("value", value == null ? JSONObject.NULL : value)
                .put("thread", Thread.currentThread().getName()).put("onMainLooper", Looper.myLooper() == Looper.getMainLooper())
                .put("elapsedRealtimeMs", SystemClock.elapsedRealtime())); publish(); }
        catch (Throwable t) { Log.e("OriginStorageProbe", "event", t); }
    }
    private void fail(Throwable t) { if (!"running".equals(status)) return; error = Log.getStackTraceString(t); status = "failed"; publish(); }
    private void publish() {
        if (!safe(runId)) return;
        try {
            JSONObject result = new JSONObject().put("runId", runId).put("mode", mode).put("status", status)
                    .put("pid", Process.myPid()).put("process", Application.getProcessName())
                    .put("profileSuffix", suffix).put("provider", provider == null ? JSONObject.NULL : provider)
                    .put("expectedProvider", expectedProvider == null ? JSONObject.NULL : expectedProvider)
                    .put("plan", plan == null ? JSONObject.NULL : plan).put("step", step == null ? JSONObject.NULL : step)
                    .put("calls", calls).put("events", events).put("cacheInventory", cacheInventory())
                    .put("exception", error == null ? JSONObject.NULL : error);
            File dir = getExternalFilesDir(null);
            if (dir == null) throw new IllegalStateException("External files directory unavailable");
            File target = new File(dir, "origin-storage-" + runId + ".json");
            File temp = new File(dir, target.getName() + ".tmp");
            try (FileOutputStream out = new FileOutputStream(temp)) { out.write(result.toString().getBytes(StandardCharsets.UTF_8)); out.getFD().sync(); }
            if (!temp.renameTo(target)) throw new IllegalStateException("Cannot publish " + target);
            Log.i("OriginStorageProbe", result.toString());
        } catch (Throwable t) { Log.e("OriginStorageProbe", "Cannot publish", t); }
    }
    private void inventoryPeriodically(int elapsedSeconds) {
        if (elapsedSeconds >= 60 || isFinishing() || isDestroyed()) return;
        main.postDelayed(() -> { publish(); inventoryPeriodically(elapsedSeconds + 2); }, 2000);
    }
    private JSONArray cacheInventory() {
        JSONArray entries = new JSONArray();
        if (!safe(suffix)) return entries;
        try {
            String profileHash = hex(MessageDigest.getInstance("SHA-256").digest(suffix.getBytes(StandardCharsets.UTF_8)));
            File profile = new File(getApplicationInfo().dataDir, "app_geckoview_profiles/" + profileHash);
            File cache = getCacheDir();
            scanCache(profile, profile.getCanonicalPath(), "profile", 0, entries);
            scanCache(cache, cache.getCanonicalPath(), "cache", 0, entries);
        } catch (Throwable t) { Log.e("OriginStorageProbe", "Cache inventory", t); }
        return entries;
    }
    private void scanCache(File file, String root, String relative, int depth, JSONArray entries) throws Exception {
        if (file == null || depth > 8 || entries.length() >= 128 || !file.exists()) return;
        String canonical = file.getCanonicalPath();
        if (!canonical.equals(root) && !canonical.startsWith(root + File.separator)) return;
        if (file.isDirectory()) {
            File[] children = file.listFiles();
            if (children != null) for (File child : children) {
                if (entries.length() >= 128) break;
                scanCache(child, root, relative + "/" + child.getName(), depth + 1, entries);
            }
        } else if (relative.contains("startupCache")) {
            JSONObject item = new JSONObject().put("path", relative).put("size", file.length()).put("lastModified", file.lastModified());
            if (file.getName().endsWith(".bin") && file.length() <= 4 * 1024 * 1024) {
                MessageDigest digest = MessageDigest.getInstance("SHA-256");
                ByteArrayOutputStream contents = new ByteArrayOutputStream();
                try (FileInputStream in = new FileInputStream(file)) {
                    byte[] buffer = new byte[8192]; int n;
                    while ((n = in.read(buffer)) != -1) {
                        digest.update(buffer, 0, n);
                        contents.write(buffer, 0, n);
                    }
                }
                byte[] bytes = contents.toByteArray();
                String script = "GeckoViewStorageController.sys.mjs";
                item.put("sha256", hex(digest.digest())).put("containsStorageControllerScript",
                        contains(bytes, script.getBytes(StandardCharsets.UTF_8)) ||
                        contains(bytes, script.getBytes(StandardCharsets.UTF_16LE)));
            }
            entries.put(item);
        }
    }
    private static boolean contains(byte[] bytes, byte[] needle) {
        outer: for (int i = 0; i <= bytes.length - needle.length; i++) {
            for (int j = 0; j < needle.length; j++) if (bytes[i + j] != needle[j]) continue outer;
            return true;
        }
        return false;
    }
    private static String hex(byte[] bytes) {
        StringBuilder result = new StringBuilder();
        for (byte b : bytes) result.append(String.format(java.util.Locale.US, "%02x", b & 255));
        return result.toString();
    }
    private static boolean safe(String s) { return s != null && s.matches("[A-Za-z0-9_-]{1,100}"); }
    private static boolean http(String s) { return s != null && (s.startsWith("http://") || s.startsWith("https://")); }
    private static void require(boolean b, String message) { if (!b) throw new IllegalArgumentException(message); }
    @Override protected void onDestroy() {
        if (view != null) { if (view.getParent() instanceof android.view.ViewGroup) ((android.view.ViewGroup) view.getParent()).removeView(view); view.destroy(); view = null; }
        super.onDestroy();
    }
}
