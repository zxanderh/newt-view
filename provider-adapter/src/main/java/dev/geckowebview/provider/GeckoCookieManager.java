package dev.geckowebview.provider;

import android.content.Context;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.webkit.CookieManager;
import android.webkit.ValueCallback;
import android.webkit.WebView;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import org.mozilla.gecko.EventDispatcher;
import org.mozilla.gecko.util.GeckoBundle;
import org.mozilla.geckoview.WebViewEmbeddingCapabilities;

/** Process-wide bridge to Gecko's profile cookie service. */
final class GeckoCookieManager extends CookieManager {
    private static final String PREFIX = "GeckoView:CookieManager:";
    private static GeckoCookieManager instance;
    private final HandlerThread thread;
    private final Handler worker;
    private final EventDispatcher dispatcher = EventDispatcher.getInstance();

    private GeckoCookieManager() {
        thread = new HandlerThread("GeckoCookieManager");
        thread.start();
        worker = new Handler(thread.getLooper());
    }
    /** Call on the bound Gecko UI/creator looper before any blocking operation. */
    static synchronized GeckoCookieManager getInstance(Context application) {
        GeckoRuntimeHost.getRuntime(application);
        if (instance == null) instance = new GeckoCookieManager();
        return instance;
    }
    private interface Operation<T> { T run() throws Throwable; }
    private <T> T submitAndWait(Operation<T> op) {
        if (Looper.myLooper() == thread.getLooper()) throw new IllegalStateException("Cookie manager worker cannot wait on itself");
        FutureTask<T> task = new FutureTask<>(() -> {
            try { return op.run(); }
            catch (Exception e) { throw e; }
            catch (Throwable e) { throw new IllegalStateException(e); }
        });
        if (!worker.post(task)) throw new IllegalStateException("Cookie manager worker is unavailable");
        try { return task.get(35, TimeUnit.SECONDS); }
        catch (ExecutionException error) { throw new IllegalStateException("Gecko cookie operation failed", error.getCause()); }
        catch (Exception error) { throw new IllegalStateException("Gecko cookie operation did not complete", error); }
    }
    private <T> void submit(Operation<T> op, ValueCallback<T> callback) {
        final Handler callbackHandler;
        if (callback == null) callbackHandler = null;
        else {
            Looper looper = Looper.myLooper();
            if (looper == null) throw new IllegalStateException("Cookie callback requires a Looper");
            callbackHandler = new Handler(looper);
        }
        if (!worker.post(() -> {
            T result;
            try { result = op.run(); }
            catch (Throwable error) { android.util.Log.e("GeckoCookieManager", "Cookie operation failed", error); result = null; }
            if (callbackHandler != null) {
                T completed = result;
                callbackHandler.post(() -> callback.onReceiveValue(completed));
            }
        })) throw new IllegalStateException("Cookie manager worker is unavailable");
    }
    private String get(String url) throws Throwable {
        GeckoBundle data = new GeckoBundle(); data.putString("url", url);
        return dispatcher.queryString(PREFIX + "Get", data).poll(30000);
    }
    private Boolean set(String url, String value) throws Throwable {
        GeckoBundle data = new GeckoBundle(); data.putString("url", url); data.putString("value", value);
        return dispatcher.queryBoolean(PREFIX + "Set", data).poll(30000);
    }
    private Boolean remove(String kind) throws Throwable { return dispatcher.queryBoolean(PREFIX + kind).poll(30000); }
    @Override public String getCookie(String url) { return submitAndWait(() -> get(url)); }
    @Override public void setCookie(String url, String value) { submitAndWait(() -> set(url, value)); }
    @Override public void setCookie(String url, String value, ValueCallback<Boolean> callback) { submit(() -> set(url, value), callback); }
    @Override public boolean hasCookies() { return Boolean.TRUE.equals(submitAndWait(() -> dispatcher.queryBoolean(PREFIX + "Has").poll(30000))); }
    @Override public void removeAllCookies(ValueCallback<Boolean> callback) { submit(() -> remove("RemoveAll"), callback); }
    @Override public void removeSessionCookies(ValueCallback<Boolean> callback) { submit(() -> remove("RemoveSession"), callback); }
    @Override public void removeAllCookie() { submitAndWait(() -> remove("RemoveAll")); }
    @Override public void removeSessionCookie() { submitAndWait(() -> remove("RemoveSession")); }
    @Override public void removeExpiredCookie() { throw new UnsupportedOperationException("Expired cookie removal is not implemented"); }
    @Override public void flush() { submitAndWait(() -> { dispatcher.queryVoid(PREFIX + "Flush").poll(30000); return null; }); }
    @Override public void setAcceptCookie(boolean accept) {
        requireGlobalCookiePolicy();
        GeckoBundle data = new GeckoBundle();
        data.putBoolean("accept", accept);
        submitAndWait(() -> { dispatcher.queryVoid(PREFIX + "SetAccept", data).poll(30000); return null; });
    }
    @Override public boolean acceptCookie() {
        requireGlobalCookiePolicy();
        return submitAndWait(() -> dispatcher.queryBoolean(PREFIX + "GetAccept").poll(30000));
    }
    private static void requireGlobalCookiePolicy() {
        if (!WebViewEmbeddingCapabilities.hasNativeGlobalCookiePolicy()) {
            throw new UnsupportedOperationException("Gecko cookie acceptance policy is not integrated");
        }
    }
    @Override public void setAcceptThirdPartyCookies(WebView view, boolean accept) { throw new UnsupportedOperationException("Per-view third-party cookie policy is not integrated"); }
    @Override public boolean acceptThirdPartyCookies(WebView view) { throw new UnsupportedOperationException("Per-view third-party cookie policy is not integrated"); }
}
