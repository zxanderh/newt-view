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
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;

/** CookieManager core behavior in a fresh profile, before and after first WebView. */
public final class ProviderCookieCoreInstrumentation extends Instrumentation {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONObject observations = new JSONObject(), checks = new JSONObject();
    private final JSONArray callbacks = new JSONArray();
    private String base, provider, token, phase = "startup";
    private long deadline;
    private CookieManager manager;
    private HostActivity activity;
    @Override public void onCreate(Bundle args) { super.onCreate(args); base=args.getString("baseUrl"); provider=args.getString("expectedProvider"); start(); }
    private long left(long max) { return Math.max(0, Math.min(max, deadline-SystemClock.elapsedRealtime())); }
    private void require(boolean ok, String error) { if (!ok) throw new AssertionError(error); }
    private void ui(Runnable work) throws Exception {
        CountDownLatch done=new CountDownLatch(1); AtomicReference<Throwable> error=new AtomicReference<>();
        main.post(() -> { try { work.run(); } catch (Throwable t) { error.set(t); } finally { done.countDown(); } });
        require(done.await(left(12000),TimeUnit.MILLISECONDS), "UI operation timed out: " + phase);
        if (error.get()!=null) throw new RuntimeException(error.get());
    }
    private String target() { return base + "/"; }
    private interface Call { void start(android.webkit.ValueCallback<Boolean> callback); }
    private void callback(String label, Call call) throws Exception {
        CountDownLatch done=new CountDownLatch(1); AtomicInteger count=new AtomicInteger();
        AtomicReference<Boolean> value=new AtomicReference<>(), creator=new AtomicReference<>();
        ui(() -> call.start(v -> { value.set(v); creator.set(Looper.myLooper()==Looper.getMainLooper()); count.incrementAndGet(); done.countDown(); }));
        // The first operation includes a cold engine/profile startup.
        require(done.await(left("valid".equals(label) ? 20000 : 8000),TimeUnit.MILLISECONDS), "Callback timed out: " + label);
        require(value.get()!=null, "Cookie callback returned null: " + label);
        callbacks.put(new JSONObject().put("name",label).put("result",value.get()).put("creatorLooper",creator.get()).put("count",count.get()));
    }
    private String get() throws Exception { AtomicReference<String> value=new AtomicReference<>(); ui(() -> value.set(manager.getCookie(target()))); return value.get(); }
    @Override public void onStart() {
        Bundle out=new Bundle(); JSONObject result=new JSONObject(); boolean passed=false; deadline=SystemClock.elapsedRealtime()+70000;
        try {
            require(base!=null && provider!=null, "baseUrl and expectedProvider required");
            base=base.replaceAll("/+$", ""); token=UUID.randomUUID().toString().replace("-", "");
            phase="manager-before-view";
            ui(() -> { WebView.setDataDirectorySuffix("core-"+token); manager=CookieManager.getInstance(); });
            require(WebView.getCurrentWebViewPackage()!=null && provider.equals(WebView.getCurrentWebViewPackage().packageName), "wrong provider");
            observations.put("managerBeforeView", manager!=null).put("suffix", "core-"+token);
            String name="core_"+token;
            callback("valid", c -> manager.setCookie(target(),name+"=one; Path=/",c));
            callback("idempotent", c -> manager.setCookie(target(),name+"=one; Path=/",c));
            callback("invalidDomain", c -> manager.setCookie(target(),name+"=bad; Domain=invalid.example; Path=/",c));
            callback("deleteMissing", c -> manager.setCookie(target(),name+"_missing=x; Max-Age=0; Path=/",c));
            callback("deleteExisting", c -> manager.setCookie(target(),name+"=x; Max-Age=0; Path=/",c));
            phase="sync";
            AtomicReference<Boolean> has=new AtomicReference<>();
            ui(() -> { manager.setCookie(target(),name+"_http=secret; HttpOnly; Path=/"); manager.setCookie(target(),name+"_persistent=keep; Max-Age=3600; Path=/"); has.set(manager.hasCookies()); manager.flush(); });
            String before=get(); require(before!=null && before.contains(name+"_http=secret") && before.contains(name+"_persistent=keep") && Boolean.TRUE.equals(has.get()),"sync cookie set/get/has failed: "+before);
            observations.put("beforeViewCookies",before).put("hasBefore",has.get()).put("syncFlushReturned",true); checks.put("managerCore", "passed");
            phase="network";
            activity=(HostActivity)startActivitySync(new Intent(getTargetContext(),HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            CountDownLatch loaded=new CountDownLatch(1); String page=base+"/cookie-probe?token="+token;
            ui(() -> { activity.webView.getSettings().setJavaScriptEnabled(true); activity.webView.setWebViewClient(new WebViewClient(){ @Override public void onPageFinished(WebView v,String url){ if(page.equals(url)) loaded.countDown(); } }); activity.webView.loadUrl(page); });
            require(loaded.await(left(10000),TimeUnit.MILLISECONDS), "cookie page timeout");
            AtomicReference<String> dom=new AtomicReference<>(); CountDownLatch evaluated=new CountDownLatch(1);
            ui(() -> activity.webView.evaluateJavascript("document.cookie",v -> { dom.set(v); evaluated.countDown(); }));
            require(evaluated.await(left(5000),TimeUnit.MILLISECONDS), "cookie DOM timeout");
            observations.put("domCookies",dom.get()).put("cookieName",name); checks.put("viewLoaded", "passed");
            phase="remove-session";
            callback("removeSession", c -> manager.removeSessionCookies(c));
            String afterSession=get(); observations.put("afterSession",afterSession==null?JSONObject.NULL:afterSession);
            phase="remove-all";
            callback("removeAll", c -> manager.removeAllCookies(c));
            callback("removeAllEmpty", c -> manager.removeAllCookies(c));
            ui(() -> { has.set(manager.hasCookies()); manager.flush(); });
            observations.put("hasAfter",has.get()).put("afterAll",get()==null?JSONObject.NULL:get()); checks.put("removal", "passed"); passed=true;
        } catch(Throwable error) { try { result.put("error",android.util.Log.getStackTraceString(error)); } catch(Exception ignored) {} }
        finally {
            try { result.put("status",passed?"passed":"failed").put("phase",phase).put("token",token).put("checks",checks).put("observations",observations).put("callbacks",callbacks); } catch(Exception ignored) {}
            if(activity!=null) try { ui(activity::finish); } catch(Throwable ignored) {}
            out.putString("result",result.toString()); finish(passed?Activity.RESULT_OK:Activity.RESULT_CANCELED,out);
        }
    }
}
