package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.webkit.CookieManager;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.view.ViewGroup;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;

/** Stock framework observations; values are recorded before defining candidate assertions. */
public final class ProviderCookiePolicyInstrumentation extends Instrumentation {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final JSONObject observations = new JSONObject(), checks = new JSONObject();
    private final JSONArray callbacks = new JSONArray();
    private final AtomicReference<CountDownLatch> page = new AtomicReference<>();
    private volatile String expectedPage;
    private String base, httpsBase, thirdPartyTopBase, expectedProvider, token, cookieName, phase = "startup";
    private long deadline;
    private HostActivity activity;
    private WebView view, secondView;
    private CookieManager manager;
    private Boolean originalAccept;
    private boolean globalOnly;
    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        base = args.getString("baseUrl");
        httpsBase = args.getString("httpsBaseUrl");
        thirdPartyTopBase = args.getString("thirdPartyTopBase", base);
        expectedProvider = args.getString("expectedProvider");
        globalOnly = Boolean.parseBoolean(args.getString("globalOnly", "false"));
        start();
    }
    private long remaining(long max) { return Math.max(0, Math.min(max, deadline - SystemClock.elapsedRealtime())); }
    private void require(boolean value, String message) { if (!value) throw new AssertionError(message); }
    private void ui(Runnable action) throws Exception {
        ui(action, 8000);
    }
    private void ui(Runnable action, long timeout) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<Throwable> error = new AtomicReference<>();
        ui.post(() -> { try { action.run(); } catch (Throwable t) { error.set(t); } finally { done.countDown(); } });
        require(done.await(remaining(timeout), TimeUnit.MILLISECONDS), "UI timeout: " + phase);
        if (error.get() != null) throw new RuntimeException(error.get());
    }
    private String path(String path) { return base + path + "?token=" + token; }
    private JSONObject set(String label, String value) throws Exception { return setFor(base + "/", label, value); }
    private JSONObject setFor(String target, String label, String value) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicInteger count = new AtomicInteger();
        AtomicReference<Boolean> returned = new AtomicReference<>(); AtomicReference<String> thread = new AtomicReference<>();
        AtomicReference<Boolean> onCreator = new AtomicReference<>();
        ui(() -> manager.setCookie(target, value, accepted -> {
            returned.set(accepted); thread.set(Thread.currentThread().getName());
            onCreator.set(Looper.myLooper() == Looper.getMainLooper()); count.incrementAndGet(); done.countDown();
        }));
        require(done.await(remaining(7000), TimeUnit.MILLISECONDS), "setCookie callback timeout: " + label);
        JSONObject item = new JSONObject().put("name", label).put("result", returned.get() == null ? JSONObject.NULL : returned.get())
            .put("thread", thread.get() == null ? JSONObject.NULL : thread.get()).put("creatorLooper", onCreator.get())
            .put("callbackCount", count.get());
        synchronized (callbacks) { callbacks.put(item); }
        return item;
    }
    private String nativeGet() throws Exception {
        AtomicReference<String> value = new AtomicReference<>(); ui(() -> value.set(manager.getCookie(base + "/"))); return value.get();
    }
    private boolean setGlobalAcceptance(boolean accept) throws Exception {
        AtomicReference<Boolean> value = new AtomicReference<>();
        ui(() -> { manager.setAcceptCookie(accept); value.set(manager.acceptCookie()); });
        return value.get();
    }
    private String evaluate(String script) throws Exception { return evaluate(view, script); }
    private String evaluate(WebView target, String script) throws Exception {
        CountDownLatch done = new CountDownLatch(1); AtomicReference<String> value = new AtomicReference<>();
        ui(() -> target.evaluateJavascript(script, result -> { value.set(result); done.countDown(); }));
        require(done.await(remaining(5000), TimeUnit.MILLISECONDS), "JavaScript timeout: " + phase); return value.get();
    }
    private JSONObject poll(String expression) throws Exception { return poll(view, expression); }
    private JSONObject poll(WebView target, String expression) throws Exception {
        long until = SystemClock.elapsedRealtime() + 10000;
        while (remaining(1) > 0 && SystemClock.elapsedRealtime() < until) {
            String raw = evaluate(target, "JSON.stringify(" + expression + ")");
            JSONObject value = new JSONObject(new JSONArray("[" + raw + "]").getString(0));
            if (value.optBoolean("done")) return value;
            Thread.sleep(50);
        }
        throw new AssertionError("Timed out waiting for " + expression);
    }
    private JSONObject live(String label) throws Exception {
        String name = cookieName + "_" + label;
        evaluate("window.cookiePolicy={done:false};(()=>{let before=document.cookie;document.cookie="
            + JSONObject.quote(name + "=written; Path=/; SameSite=Lax") + ";let after=document.cookie;fetch("
            + JSONObject.quote(path("/cookie-echo")) + ",{cache:'no-store'}).then(r=>r.json()).then(v=>window.cookiePolicy={done:true,before,after,network:v.cookie})"
            + ".catch(e=>window.cookiePolicy={done:true,error:String(e),before,after})})();true");
        JSONObject result = poll("window.cookiePolicy");
        result.put("nativeGet", nativeGet() == null ? JSONObject.NULL : nativeGet());
        return result;
    }
    private JSONObject responseCookie(String label) throws Exception {
        String url = base + "/cookie-policy-set-response?token=" + token + "&phase=" + label;
        evaluate("window.responseCookie={done:false};(async()=>{let before=document.cookie;try{let response=await fetch("
            + JSONObject.quote(url) + ",{cache:'no-store'});let after=document.cookie;let echo=await fetch("
            + JSONObject.quote(path("/cookie-echo")) + ",{cache:'no-store'});let network=(await echo.json()).cookie;"
            + "window.responseCookie={done:true,before,after,network,status:response.status}}"
            + "catch(e){window.responseCookie={done:true,error:String(e),before}}})();true");
        JSONObject value = poll("window.responseCookie");
        String nativeValue = nativeGet();
        value.put("nativeGet", nativeValue == null ? JSONObject.NULL : nativeValue);
        return value;
    }
    private JSONObject thirdParty(WebView target, String label, String route, String resultName) throws Exception {
        CountDownLatch loaded = new CountDownLatch(1);
        String targetUrl = thirdPartyTopBase + route + "?token=" + token + "&view=" + label;
        ui(() -> {
            target.setWebViewClient(new WebViewClient() {
                @Override public void onPageFinished(WebView source, String current) {
                    if (source == target && targetUrl.equals(current)) loaded.countDown();
                }
            });
            target.loadUrl(targetUrl);
        });
        require(loaded.await(remaining(10000), TimeUnit.MILLISECONDS), "Third-party top page timeout: " + route + " " + label);
        return poll(target, "window." + resultName + "||{done:false}");
    }
    private void observeThirdParty() throws Exception {
        phase = "third-party-seed";
        String localhost = httpsBase;
        String thirdSeed = cookieName + "_third_seed";
        JSONObject seed = setFor(localhost + "/", "thirdPartySeed", thirdSeed + "=seed; Path=/; SameSite=None; Secure");
        AtomicReference<String> seedGet = new AtomicReference<>();
        ui(() -> seedGet.set(manager.getCookie(localhost + "/")));
        observations.put("thirdPartySeed", seed).put("thirdPartySeedNative", seedGet.get() == null ? JSONObject.NULL : seedGet.get());
        require(Boolean.TRUE.equals(seed.opt("result")) && seedGet.get() != null && seedGet.get().contains(thirdSeed + "=seed"), "HTTPS Secure third-party seed unavailable; policy result inconclusive");
        AtomicReference<Boolean> firstDefault = new AtomicReference<>(), secondDefault = new AtomicReference<>();
        ui(() -> {
            secondView = new WebView(activity);
            activity.addContentView(secondView, new ViewGroup.LayoutParams(1, 1));
            secondView.getSettings().setJavaScriptEnabled(true);
            firstDefault.set(manager.acceptThirdPartyCookies(view));
            secondDefault.set(manager.acceptThirdPartyCookies(secondView));
            manager.setAcceptThirdPartyCookies(view, true);
            manager.setAcceptThirdPartyCookies(secondView, false);
        });
        observations.put("thirdPartyDefaultFirst", firstDefault.get()).put("thirdPartyDefaultSecond", secondDefault.get())
            .put("targetSdk", getTargetContext().getApplicationInfo().targetSdkVersion);
        AtomicReference<Boolean> allowSetting = new AtomicReference<>(), blockSetting = new AtomicReference<>();
        ui(() -> { allowSetting.set(manager.acceptThirdPartyCookies(view)); blockSetting.set(manager.acceptThirdPartyCookies(secondView)); });
        observations.put("thirdPartyAllowSetting", allowSetting.get()).put("thirdPartyBlockSetting", blockSetting.get());
        phase = "third-party-allow";
        JSONObject allowed = thirdParty(view, "allow", "/cookie-policy-top", "thirdPartyResult");
        observations.put("thirdPartyAllowed", allowed);
        require(allowed.isNull("error") && allowed.optString("before").contains(thirdSeed + "=seed")
            && allowed.optString("network").contains(thirdSeed + "=seed"), "Allowed third-party positive control unavailable: " + allowed);
        phase = "third-party-live-block";
        ui(() -> manager.setAcceptThirdPartyCookies(view, false));
        evaluate(view, "window.cookiePolicyProbe('blockedLive');true");
        JSONObject blockedLive = poll(view, "window.thirdPartyResult||{done:false}");
        require("blockedLive".equals(blockedLive.optString("step")) && blockedLive.isNull("error"), "Live blocked frame probe failed: " + blockedLive);
        observations.put("thirdPartyBlockedLive", blockedLive);
        phase = "third-party-live-reenable";
        ui(() -> manager.setAcceptThirdPartyCookies(view, true));
        evaluate(view, "window.cookiePolicyProbe('reenabledLive');true");
        JSONObject reenabledLive = poll(view, "window.thirdPartyResult||{done:false}");
        require("reenabledLive".equals(reenabledLive.optString("step")) && reenabledLive.isNull("error"), "Live reenabled frame probe failed: " + reenabledLive);
        observations.put("thirdPartyReenabledLive", reenabledLive);
        phase = "third-party-block";
        JSONObject blocked = thirdParty(secondView, "block", "/cookie-policy-top", "thirdPartyResult");
        observations.put("thirdPartyBlocked", blocked);
        require(blocked.isNull("error"), "Blocked view frame/echo unavailable: " + blocked);
        phase = "third-party-concurrent-allow";
        evaluate(view, "window.cookiePolicyProbe('reenabledLive');true");
        JSONObject concurrentAllowed = poll(view, "window.thirdPartyResult||{done:false}");
        require("reenabledLive".equals(concurrentAllowed.optString("step")) && concurrentAllowed.isNull("error"), "Concurrent allowed frame probe failed");
        observations.put("thirdPartyConcurrentAllowed", concurrentAllowed);
        phase = "third-party-blocked-to-allowed";
        ui(() -> manager.setAcceptThirdPartyCookies(secondView, true));
        AtomicReference<Boolean> firstAfter = new AtomicReference<>(), secondAfter = new AtomicReference<>();
        ui(() -> { firstAfter.set(manager.acceptThirdPartyCookies(view)); secondAfter.set(manager.acceptThirdPartyCookies(secondView)); });
        observations.put("thirdPartyTransitionFirstSetting", firstAfter.get()).put("thirdPartyTransitionSecondSetting", secondAfter.get());
        evaluate(secondView, "window.cookiePolicyProbe('reenabledLive');true");
        JSONObject transitioned = poll(secondView, "window.thirdPartyResult||{done:false}");
        require("reenabledLive".equals(transitioned.optString("step")) && transitioned.isNull("error")
            && transitioned.optString("network").contains(thirdSeed + "=seed"), "Second-view live allow shared-jar probe failed: " + transitioned);
        observations.put("thirdPartyBlockedToAllowed", transitioned);
        phase = "third-party-second-live-block";
        ui(() -> manager.setAcceptThirdPartyCookies(secondView, false));
        evaluate(secondView, "window.cookiePolicyProbe('blockedLive');true");
        JSONObject reblocked = poll(secondView, "window.thirdPartyResult||{done:false}");
        require("blockedLive".equals(reblocked.optString("step")) && reblocked.isNull("error"), "Second-view live block probe failed");
        observations.put("thirdPartySecondReblocked", reblocked);
        checks.put("thirdPartyPolicyRecorded", "passed");
        phase = "chips-allow";
        JSONObject chipsAllowed = thirdParty(view, "allow", "/cookie-chips-top", "chipsResult");
        observations.put("chipsAllowed", chipsAllowed);
        String chipsServer = cookieName + "_chips_allow=server";
        String chipsJs = cookieName + "_chips_js_allow_initial=written";
        require(chipsAllowed.isNull("error") && chipsAllowed.optString("before").contains(chipsServer)
            && chipsAllowed.optString("after").contains(chipsServer) && chipsAllowed.optString("after").contains(chipsJs)
            && chipsAllowed.optString("network").contains(chipsServer) && chipsAllowed.optString("network").contains(chipsJs),
            "CHIPS allowed-view positive control unavailable: " + chipsAllowed);
        phase = "chips-block";
        JSONObject chipsBlocked = thirdParty(secondView, "block", "/cookie-chips-top", "chipsResult");
        observations.put("chipsBlocked", chipsBlocked);
        require(chipsBlocked.isNull("error"), "CHIPS blocked-view probe failed: " + chipsBlocked);
        phase = "chips-blocked-to-allowed";
        ui(() -> manager.setAcceptThirdPartyCookies(secondView, true));
        evaluate(secondView, "window.cookiePolicyProbe('reenabledLive');true");
        JSONObject chipsTransitioned = poll(secondView, "window.chipsResult||{done:false}");
        require("reenabledLive".equals(chipsTransitioned.optString("step")) && chipsTransitioned.isNull("error"), "CHIPS live allow probe failed");
        observations.put("chipsBlockedToAllowed", chipsTransitioned);
        phase = "chips-second-live-block";
        ui(() -> manager.setAcceptThirdPartyCookies(secondView, false));
        evaluate(secondView, "window.cookiePolicyProbe('blockedLive');true");
        JSONObject chipsReblocked = poll(secondView, "window.chipsResult||{done:false}");
        require("blockedLive".equals(chipsReblocked.optString("step")) && chipsReblocked.isNull("error"), "CHIPS live block probe failed");
        observations.put("chipsSecondReblocked", chipsReblocked);
        checks.put("chipsPolicyRecorded", "passed");
    }
    @Override public void onStart() {
        Bundle out = new Bundle(); JSONObject result = new JSONObject(); boolean passed = false;
        deadline = SystemClock.elapsedRealtime() + 70000;
        try {
            require(base != null && expectedProvider != null && (globalOnly || (httpsBase != null && httpsBase.matches("https://localhost:[0-9]{1,5}"))), "baseUrl, provider and required HTTPS fixture missing");
            require(WebView.getCurrentWebViewPackage() != null && expectedProvider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            base = base.replaceAll("/+$", "");
            thirdPartyTopBase = thirdPartyTopBase.replaceAll("/+$", "");
            token = UUID.randomUUID().toString().replace("-", "");
            cookieName = "p" + token;
            phase = "manager-before-view";
            // The first synchronous query includes cold engine and profile startup.
            ui(() -> { manager = CookieManager.getInstance(); originalAccept = manager.acceptCookie(); }, 20000);
            observations.put("managerBeforeView", true).put("originalAccept", originalAccept)
                .put("acceptEnabled", setGlobalAcceptance(true));
            phase = "set-callbacks";
            observations.put("valid", set("valid", cookieName + "=one; Path=/"));
            observations.put("idempotent", set("idempotent", cookieName + "=one; Path=/"));
            observations.put("invalidDomain", set("invalidDomain", cookieName + "_invalid=x; Domain=invalid.invalid; Path=/"));
            observations.put("deleteMissing", set("deleteMissing", cookieName + "_missing=x; Max-Age=0; Path=/"));
            observations.put("deleteExisting", set("deleteExisting", cookieName + "=; Max-Age=0; Path=/"));
            observations.put("httpOnlySet", set("httpOnlySet", cookieName + "_http=secret; HttpOnly; Path=/"));
            observations.put("nativeBeforeView", nativeGet() == null ? JSONObject.NULL : nativeGet());
            checks.put("setCallbacksRecorded", "passed");
            phase = "view";
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            view = activity.webView;
            CountDownLatch loaded = new CountDownLatch(1); page.set(loaded); expectedPage = path("/cookie-probe");
            ui(() -> { view.getSettings().setJavaScriptEnabled(true); view.setWebViewClient(new WebViewClient() {
                @Override public void onPageFinished(WebView source, String url) { CountDownLatch latch = page.get(); if (source == view && url != null && url.equals(expectedPage) && latch != null) latch.countDown(); }
            }); view.loadUrl(expectedPage); });
            require(loaded.await(remaining(12000), TimeUnit.MILLISECONDS), "cookie fixture load timed out");
            phase = "global-enabled";
            observations.put("enabled", live("enabled"));
            observations.put("responseEnabled", responseCookie("enabled"));
            phase = "global-disabled";
            observations.put("acceptDisabled", setGlobalAcceptance(false));
            observations.put("disabled", live("disabled"));
            observations.put("responseDisabled", responseCookie("disabled"));
            phase = "global-disabled-manager-set";
            observations.put("disabledManagerSet", set("disabledManagerSet", cookieName + "_manager_disabled=manager; Path=/"));
            String disabledManagerNative = nativeGet();
            observations.put("disabledManagerNative", disabledManagerNative == null ? JSONObject.NULL : disabledManagerNative);
            phase = "global-disabled-new-document";
            CountDownLatch disabledReload = new CountDownLatch(1);
            page.set(disabledReload); expectedPage = path("/cookie-probe");
            ui(() -> view.loadUrl(expectedPage));
            require(disabledReload.await(remaining(12000), TimeUnit.MILLISECONDS), "disabled cookie fixture reload timed out");
            observations.put("disabledNewDocument", live("disabled_new"));
            phase = "global-reenabled";
            observations.put("acceptReenabled", setGlobalAcceptance(true));
            observations.put("reenabled", live("reenabled"));
            observations.put("responseReenabled", responseCookie("reenabled"));
            checks.put("livePolicyRecorded", "passed");
            if (!globalOnly) {
                observeThirdParty();
            }
            passed = true;
        } catch (Throwable error) {
            try { result.put("error", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        } finally {
            try {
                if (manager != null && cookieName != null) {
                    ui(() -> {
                        manager.setAcceptCookie(true);
                        for (String suffix : new String[] {"", "_http", "_enabled", "_disabled", "_disabled_new", "_manager_disabled", "_reenabled", "_response_enabled", "_response_disabled", "_response_reenabled", "_invalid", "_missing"})
                            manager.setCookie(base + "/", cookieName + suffix + "=; Max-Age=0; Path=/");
                        String localhost = httpsBase;
                        if (localhost != null) for (String suffix : new String[] {"_third_seed", "_js_allow", "_js_block", "_set_allow", "_set_block",
                                "_js_allow_initial", "_js_allow_blockedLive", "_js_allow_reenabledLive", "_js_block_initial", "_js_block_blockedLive", "_js_block_reenabledLive"})
                            manager.setCookie(localhost + "/", cookieName + suffix + "=; Max-Age=0; Path=/; SameSite=None; Secure");
                        manager.flush();
                        if (originalAccept != null) manager.setAcceptCookie(originalAccept);
                    });
                }
            } catch (Throwable error) { passed = false; try { result.put("cleanupError", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { } }
            if (activity != null) try { ui(() -> { if (secondView != null) { if (secondView.getParent() instanceof ViewGroup) ((ViewGroup) secondView.getParent()).removeView(secondView); secondView.destroy(); } activity.finish(); }); } catch (Throwable ignored) { }
            try {
                synchronized (callbacks) { result.put("callbacks", callbacks); }
                result.put("status", passed ? "passed" : "failed").put("phase", phase).put("token", token)
                    .put("cookieName", cookieName).put("observations", observations).put("checks", checks);
            } catch (Exception ignored) { }
            out.putString("result", result.toString()); finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, out);
        }
    }
}
