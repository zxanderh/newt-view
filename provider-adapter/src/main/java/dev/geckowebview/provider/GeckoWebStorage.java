package dev.geckowebview.provider;

import android.content.Context;
import android.net.Uri;
import android.os.Handler;
import android.util.Log;
import android.webkit.ValueCallback;
import android.webkit.WebStorage;
import java.util.HashMap;
import java.util.Map;
import java.util.Locale;
import org.mozilla.gecko.util.GeckoBundle;
import org.mozilla.gecko.util.ThreadUtils;
import org.mozilla.geckoview.GeckoResult;
import org.mozilla.geckoview.StorageController;

/** Process-wide access to the actual Gecko profile's DOM storage. */
final class GeckoWebStorage extends WebStorage {
    private static GeckoWebStorage instance;
    private static GeckoResult<Void> pendingClear;
    private final Context application;

    private GeckoWebStorage(Context context) {
        application = context.getApplicationContext();
        if (application == null) throw new IllegalArgumentException("Application context required");
    }

    static synchronized GeckoWebStorage getInstance(Context application) {
        if (instance == null) instance = new GeckoWebStorage(application);
        return instance;
    }

    static synchronized GeckoResult<Void> pendingClear() {
        return pendingClear;
    }

    @Override public void deleteAllData() {
        enqueueClear("DOM storage deletion", controller ->
            controller.clearData(StorageController.ClearFlags.DOM_STORAGES));
    }

    @Override public void deleteOrigin(String origin) {
        final String canonical = canonicalOrigin(origin);
        if (canonical == null) return;
        enqueueClear("Origin storage deletion for " + canonical,
            controller -> controller.deleteWebStorageOrigin(canonical));
    }

    private interface ClearOperation {
        GeckoResult<Void> run(StorageController controller);
    }

    private void enqueueClear(String label, ClearOperation operation) {
        // Acquisition alone does not start Gecko or choose its UI Looper. An actual manager
        // operation uses the existing Gecko UI binding, or Android main before the first view.
        final Handler ui = ThreadUtils.getUiHandler();
        final GeckoResult<Void> previous;
        final GeckoResult<Void> completion = new GeckoResult<>(ui);
        synchronized (GeckoWebStorage.class) {
            previous = pendingClear;
            pendingClear = completion;
        }
        ThreadUtils.runOnUiThread(() -> {
            if (previous == null) {
                clear(completion, label, operation);
            } else {
                previous.withHandler(ui).then(value -> {
                    clear(completion, label, operation);
                    return null;
                }, error -> {
                    // A new explicit deletion can retry a failed clear, after the older operation.
                    clear(completion, label, operation);
                    return null;
                });
            }
        });
    }

    private void clear(GeckoResult<Void> completion, String label, ClearOperation operation) {
        try {
            operation.run(GeckoRuntimeHost.getRuntime(application).getStorageController()).then(value -> {
                    synchronized (GeckoWebStorage.class) {
                        if (pendingClear == completion) pendingClear = null;
                    }
                    Log.i("GeckoWebStorage", label + " completed");
                    completion.complete(null);
                    return null;
                }, error -> {
                    failed(completion, label, error);
                    return null;
                });
        } catch (RuntimeException error) {
            failed(completion, label, error);
        }
    }

    private void failed(GeckoResult<Void> completion, String label, Throwable error) {
        Log.e("GeckoWebStorage", label + " failed", error);
        completion.completeExceptionally(error);
    }

    private static final class OriginValue extends WebStorage.Origin {
        OriginValue(String origin, long quota, long usage) { super(origin, quota, usage); }
    }

    @Override public void getOrigins(ValueCallback callback) {
        read(callback, new HashMap<String, WebStorage.Origin>(), controller ->
            controller.queryWebStorageOrigins().map(bundle -> {
                Map<String, WebStorage.Origin> result = new HashMap<>();
                GeckoBundle[] origins = bundle.getBundleArray("origins");
                if (origins == null) throw new IllegalStateException("Missing origin enumeration");
                for (GeckoBundle item : origins) {
                    String origin = item.getString("originCanonicalUriSpec");
                    if (origin == null) throw new IllegalStateException("Missing origin identity");
                    result.put(origin, new OriginValue(origin, item.getLong("quota"), item.getLong("usage")));
                }
                return result;
            }));
    }

    @Override public void getUsageForOrigin(String origin, ValueCallback callback) {
        final String canonical = canonicalOrigin(origin);
        if (canonical == null) {
            if (callback != null) ThreadUtils.getUiHandler().post(() -> callback.onReceiveValue(0L));
            return;
        }
        read(callback, 0L, controller -> controller.queryWebStorageOrigin(canonical)
            .map(bundle -> bundle.getLong("usage")));
    }

    @Override public void getQuotaForOrigin(String origin, ValueCallback callback) {
        String canonical = canonicalOrigin(origin);
        // Chromium returns its quota budget even for malformed input. Gecko exposes a group
        // estimate, so use a reserved, never-loaded principal for the default group in that case.
        final String quotaOrigin = canonical == null ? "https://webstorage.invalid/" : canonical;
        read(callback, 0L, controller -> controller.queryWebStorageOrigin(quotaOrigin)
            .map(bundle -> bundle.getLong("quota")));
    }

    @Override public void setQuotaForOrigin(String origin, long quota) {
        // The deprecated API is ignored by the captured stock provider; quotas are engine-managed.
    }

    private interface ReadOperation<T> { GeckoResult<T> run(StorageController controller); }

    private <T> void read(ValueCallback callback, T failureValue, ReadOperation<T> operation) {
        if (callback == null) return;
        final Handler ui = ThreadUtils.getUiHandler();
        final GeckoResult<Void> barrier = pendingClear();
        ThreadUtils.runOnUiThread(() -> {
            if (barrier == null) query(callback, failureValue, operation);
            else barrier.withHandler(ui).then(value -> {
                query(callback, failureValue, operation);
                return null;
            }, error -> {
                queryFailed(callback, failureValue, error);
                return null;
            });
        });
    }

    private <T> void query(ValueCallback callback, T failureValue, ReadOperation<T> operation) {
        try {
            operation.run(GeckoRuntimeHost.getRuntime(application).getStorageController()).then(value -> {
                callback.onReceiveValue(value);
                return null;
            }, error -> {
                queryFailed(callback, failureValue, error);
                return null;
            });
        } catch (RuntimeException error) {
            queryFailed(callback, failureValue, error);
        }
    }

    private void queryFailed(ValueCallback callback, Object failureValue, Throwable error) {
        Log.e("GeckoWebStorage", "Storage query failed", error);
        // The framework callback has no error channel. Keep delivery and leave diagnostics visible.
        callback.onReceiveValue(failureValue);
    }

    private static String canonicalOrigin(String origin) {
        if (origin == null) return null;
        try {
            Uri uri = Uri.parse(origin);
            String scheme = uri.getScheme();
            if (scheme == null || uri.getHost() == null || uri.getHost().isEmpty()) return null;
            scheme = scheme.toLowerCase(Locale.ROOT);
            if (!"http".equals(scheme) && !"https".equals(scheme)) return null;
            return new Uri.Builder().scheme(scheme).encodedAuthority(uri.getEncodedAuthority()).path("/").build().toString();
        } catch (IllegalArgumentException error) {
            return null;
        }
    }
}
