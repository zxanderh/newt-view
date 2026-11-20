package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.os.Bundle;
import org.json.JSONObject;
import org.mozilla.gecko.EventDispatcher;
import org.mozilla.gecko.util.GeckoBundle;
import org.mozilla.geckoview.GeckoResult;
import org.mozilla.geckoview.GeckoRuntime;
import org.mozilla.geckoview.GeckoRuntimeSettings;
import org.mozilla.geckoview.GeckoSession;
import org.mozilla.geckoview.GeckoView;
import java.lang.reflect.Method;

/** Compares unopened-channel cookie operations with real page/network behavior. */
public final class CookieProbeActivity extends Activity {
    private GeckoSession session;
    private GeckoView view;
    private JSONObject synthetic;
    private String currentUri;
    private boolean evaluated;
    private String pageUrl() { return CookieProbeInstrumentation.baseUrl + "/cookie-probe?token=" + CookieProbeInstrumentation.token; }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            GeckoRuntimeSettings settings = new GeckoRuntimeSettings.Builder().arguments(new String[] {
                "-profile", CookieProbeInstrumentation.profile, "-purgecaches"
            }).build();
            GeckoRuntime runtime = GeckoRuntime.create(getApplicationContext(), settings);
            session = new GeckoSession();
            session.setNavigationDelegate(new GeckoSession.NavigationDelegate() {
                @Override public void onLocationChange(GeckoSession s, String url,
                    java.util.List<GeckoSession.PermissionDelegate.ContentPermission> permissions, Boolean gesture) { currentUri = url; }
            });
            session.setContentDelegate(new GeckoSession.ContentDelegate() {
                @Override public void onTitleChange(GeckoSession s, String title) {
                    if (!evaluated && "Cookie probe done".equals(title) && pageUrl().equals(currentUri)) {
                        evaluated = true; evaluate(s);
                    } else if ("Cookie probe error".equals(title)) fail(new IllegalStateException("Fixture reported fetch failure"));
                }
                @Override public void onCrash(GeckoSession s) { fail(new IllegalStateException("Content crashed")); }
            });
            session.open(runtime);
            view = new GeckoView(this); view.setSession(session); setContentView(view);
            GeckoBundle data = new GeckoBundle();
            data.putString("baseUrl", CookieProbeInstrumentation.baseUrl);
            data.putString("token", CookieProbeInstrumentation.token);
            data.putString("phase", CookieProbeInstrumentation.phase);
            EventDispatcher.getInstance().queryString("GeckoView:CookieProbe:Run", data).then(value -> {
                try { synthetic = new JSONObject(value); session.loadUri(pageUrl()); }
                catch (Throwable error) { fail(error); }
                return null;
            }, error -> { fail(error); return null; });
        } catch (Throwable error) { fail(error); }
    }
    private static boolean has(String header, String name) {
        String target = name + "=" + CookieProbeInstrumentation.token;
        for (String part : header.split(";")) if (part.trim().equals(target)) return true;
        return false;
    }
    @SuppressWarnings("unchecked") private void evaluate(GeckoSession s) {
        try {
            Method method = GeckoSession.class.getMethod("evaluateWebViewJavascript", String.class);
            GeckoResult<String> result = (GeckoResult<String>) method.invoke(s,
                "({href:location.href,documentCookie:document.cookie,echo:window.cookieProbeEcho})");
            result.then(value -> {
                try {
                    JSONObject js = new JSONObject(value);
                    String doc = js.optString("documentCookie", "");
                    String network = js.getJSONObject("echo").optString("cookie", "");
                    String nativeCookie = synthetic.optString("after", "");
                    boolean passed = pageUrl().equals(js.optString("href"))
                        && (CookieProbeInstrumentation.phase.equals("verify")
                        ? has(nativeCookie, "gvHttpOnly") && has(network, "gvHttpOnly")
                            && !has(doc, "gvHttpOnly") && !has(nativeCookie, "gvExpired")
                            && !has(network, "gvExpired") && !has(doc, "gvExpired")
                            && synthetic.optBoolean("readOnly")
                        :
                        has(nativeCookie, "gvSession") && has(nativeCookie, "gvHttpOnly")
                        && !has(nativeCookie, "gvExpired")
                        && has(doc, "gvSession") && !has(doc, "gvHttpOnly") && !has(doc, "gvExpired")
                        && has(network, "gvSession") && has(network, "gvHttpOnly")
                        && !has(network, "gvExpired"));
                    CookieProbeInstrumentation.complete(new JSONObject().put("status", passed ? "passed" : "failed")
                        .put("synthetic", synthetic).put("page", js));
                } catch (Throwable error) { fail(error); }
                return null;
            }, error -> { fail(error); return null; });
        } catch (Throwable error) { fail(error); }
    }
    private static void fail(Throwable error) {
        try { CookieProbeInstrumentation.complete(new JSONObject().put("status", "failed")
            .put("detail", android.util.Log.getStackTraceString(error))); } catch (Exception ignored) { }
    }
    @Override protected void onDestroy() {
        if (view != null) view.releaseSession();
        if (session != null && session.isOpen()) session.close();
        super.onDestroy();
    }
}
