package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Base64;
import android.webkit.WebBackForwardList;
import android.webkit.WebHistoryItem;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.nio.charset.StandardCharsets;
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
    private static final String FRAGMENT_TRACKER =
        "window.inlineHashChanges=0;window.addEventListener('hashchange',()=>++window.inlineHashChanges);";
    private final Handler main = new Handler(Looper.getMainLooper());
    private final JSONArray callbacks = new JSONArray();
    private final AtomicReference<Throwable> callbackFailure = new AtomicReference<>();
    private String provider, base, httpsBase, token, phase, externalContentToken;
    private boolean replayInlineHistory, navigateInlineFragments, activateInlineFragment, freshInlineNull;
    private boolean checkInlineOriginPolicy, checkInlineMime, checkInlineCache, checkInlineCacheHttps, checkInlineCacheNull;
    private boolean checkInlineHistoryApi;
    private boolean checkInlineHistoryApiCold;
    private boolean checkAppInlineFragmentTraversal;
    private boolean checkContentUri, checkContentAccess, checkInlineContentImage;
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
        activateInlineFragment = Boolean.parseBoolean(args.getString("activatedInlineFragments"));
        freshInlineNull = Boolean.parseBoolean(args.getString("freshInlineNull"));
        checkInlineOriginPolicy = Boolean.parseBoolean(args.getString("inlineOriginPolicy"));
        checkInlineMime = Boolean.parseBoolean(args.getString("inlineMime"));
        checkInlineCache = Boolean.parseBoolean(args.getString("inlineCache"));
        checkInlineCacheHttps = Boolean.parseBoolean(args.getString("inlineCacheHttps"));
        checkInlineCacheNull = Boolean.parseBoolean(args.getString("inlineCacheNull"));
        checkInlineHistoryApi = Boolean.parseBoolean(args.getString("inlineHistoryApi"));
        checkInlineHistoryApiCold = Boolean.parseBoolean(args.getString("inlineHistoryApiCold"));
        checkAppInlineFragmentTraversal = Boolean.parseBoolean(args.getString("appInlineFragmentTraversal"));
        checkContentUri = Boolean.parseBoolean(args.getString("contentUri"));
        checkContentAccess = Boolean.parseBoolean(args.getString("contentAccess"));
        checkInlineContentImage = Boolean.parseBoolean(args.getString("inlineContentImage"));
        externalContentToken = args.getString("externalContentToken");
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

    private void fragment(JSONObject fragments, String label, int changes, int index, Runnable navigation) throws Exception {
        phase = label;
        ui(navigation);
        recordFragment(fragments, label, changes, index);
    }

    private void recordFragment(JSONObject fragments, String label, int changes, int index) throws Exception {
        String fields = DOCUMENT_FIELDS + ",hashChanges:window.inlineHashChanges??null";
        if (activateInlineFragment) fields += ",trustedClick:window.inlineTrustedClick===true";
        long settleDeadline = SystemClock.elapsedRealtime() + remaining(3000);
        do {
            JSONObject observation = observeDocument(fields);
            JSONObject document = observation.optJSONObject("document");
            if (document != null && document.optInt("hashChanges") == changes
                    && readHistory().optInt("index") == index) break;
            Thread.sleep(50);
        } while (SystemClock.elapsedRealtime() < settleDeadline);
        Thread.sleep(250);
        fragments.put(label, observeDocument(fields).put("history", readHistory()));
    }

    private void tapInlineAnchor() throws Exception {
        CountDownLatch prepared = new CountDownLatch(1);
        ui(() -> view.evaluateJavascript(FRAGMENT_TRACKER
            + "const a=document.createElement('a');a.id='fragment-link';a.href='#unicode';a.textContent='Go';"
            + "a.style.cssText='position:fixed;left:12px;top:12px;z-index:1;padding:16px;background:white';"
            + "a.addEventListener('click',e=>window.inlineTrustedClick=e.isTrusted&&navigator.userActivation.hasBeenActive);"
            + "document.body.append(a);", value -> prepared.countDown()));
        require(prepared.await(remaining(3000), TimeUnit.MILLISECONDS), "Could not create fragment anchor");
        JSONObject point = observeDocument("point:(()=>{"
            + "const r=document.getElementById('fragment-link').getBoundingClientRect(),v=visualViewport;"
            + "const s=devicePixelRatio*v.scale;"
            + "return {x:(r.left+r.width/2-v.offsetLeft)*s,y:(r.top+r.height/2-v.offsetTop)*s};})()")
            .getJSONObject("document").getJSONObject("point");
        int[] origin = new int[2];
        ui(() -> view.getLocationOnScreen(origin));
        ProviderPopupInstrumentation.sendTouchTap(this, point, origin);
    }

    private void recordFragmentHistory(JSONObject result) throws Exception {
        JSONObject fragments = new JSONObject();
        result.put("fragments", fragments);
        if (activateInlineFragment) {
            phase = "addFragment";
            tapInlineAnchor();
            recordFragment(fragments, phase, 1, 1);
            fragment(fragments, "backFromFragment", 2, 0, view::goBack);
            fragment(fragments, "forwardToFragment", 2, 1, view::goForward);
            fragment(fragments, "returnFromFragment", 2, 0, view::goBack);
        } else {
            fragment(fragments, "addFragment", 1, 1, () -> view.evaluateJavascript(
                FRAGMENT_TRACKER + "location.hash='unicode';", null));
            fragment(fragments, "backFromFragment", 2, 0, () -> view.evaluateJavascript("history.back()", null));
            fragment(fragments, "forwardToFragment", 2, 1, () -> view.evaluateJavascript("history.forward()", null));
            fragment(fragments, "returnFromFragment", 2, 0, () -> view.evaluateJavascript("history.back()", null));
        }
    }

    private void captureInlinePages(JSONObject result) throws Exception {
        String hostBase = base + "/local-content/" + token + "/base/";
        String history = base + "/local-content/" + token + "/history-entry";
        String html = "<!doctype html><meta charset='utf-8'><title>base probe</title>"
            + "<p id='unicode'>café 世界</p><img id='relative' src='relative.png'>";
        JSONObject withBase = load("withBase", hostBase, history, html);
        result.put("withBase", withBase);
        result.put("httpReload", observeLoad("httpReload", view::reload));
        if (navigateInlineFragments || activateInlineFragment) recordFragmentHistory(result);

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
    }

    private JSONObject probeOriginPolicy(String label, String baseUrl, JSONObject targets, boolean csp)
            throws Exception {
        String policy = csp ? "<meta http-equiv='Content-Security-Policy' "
            + "content=\"default-src 'none'; script-src 'nonce-inline-probe'; connect-src 'self'\">" : "";
        String html = "<!doctype html><meta charset='utf-8'>" + policy + "<p id='unicode'>" + label + "</p>"
            + "<script nonce='inline-probe'>window.inlineCspBlocked=false;"
            + "document.addEventListener('securitypolicyviolation',e=>{"
            + "if(e.effectiveDirective==='connect-src')window.inlineCspBlocked=true;});"
            + "(async()=>{const responses={}; const targets=" + targets + ";"
            + "for(const [name,url] of Object.entries(targets)){"
            + "try{const options=name==='preflight'?{headers:{'X-Inline-Origin':'probe'}}:{};"
            + "const response=await fetch(url,options);"
            + "responses[name==='preflight'?'allowed':name]=(await response.json()).body;"
            + "}catch{responses[name==='preflight'?'allowed':name]='blocked';}"
            + "}window.inlineOriginResponses=responses;})();</script>";
        JSONObject observation = load(label, baseUrl, baseUrl, html);
        String fields = "responses:window.inlineOriginResponses??null,cspConnectBlocked:window.inlineCspBlocked===true";
        long settleDeadline = SystemClock.elapsedRealtime() + remaining(5000);
        JSONObject evidence;
        do {
            evidence = observeDocument(fields).getJSONObject("document");
            if (evidence.optJSONObject("responses") != null
                    && (!csp || evidence.optBoolean("cspConnectBlocked"))) break;
            Thread.sleep(50);
        } while (SystemClock.elapsedRealtime() < settleDeadline);
        return observation.put("policy", evidence);
    }

    private void captureInlineOriginPolicy(JSONObject result) throws Exception {
        require(httpsBase != null && httpsBase.matches("https://localhost:[0-9]{1,5}"), "Invalid HTTPS fixture base");
        String path = "/local-content/" + token;
        String crossOrigin = httpsBase + path + "/origin/";
        result.put("httpOriginPolicy", probeOriginPolicy("httpOriginPolicy", base + path + "/http-policy/",
            new JSONObject().put("same", "../origin/same").put("preflight", crossOrigin + "allow")
                .put("denied", crossOrigin + "deny"), false));
        result.put("inlineCsp", probeOriginPolicy("inlineCsp", base + path + "/csp-policy/",
            new JSONObject().put("same", "../origin/same").put("blocked", crossOrigin + "csp-blocked"), true));
        result.put("opaqueOriginPolicy", probeOriginPolicy("opaqueOriginPolicy", null,
            new JSONObject().put("allowed", crossOrigin + "allow-null").put("denied", crossOrigin + "deny"), false));
    }

    private void probeInlineMime(JSONObject cases, String label, String baseUrl, String data,
                                 String mime, String encoding) throws Exception {
        String historyUrl = base + "/local-content/" + token + "/history-" + label;
        JSONObject loaded = observeLoad(label, () -> view.loadDataWithBaseURL(baseUrl, data, mime, encoding, historyUrl));
        JSONObject representation = observeDocument("mime:document.contentType,charset:document.characterSet,"
            + "body:document.body?.textContent??'',markup:!!document.querySelector('em')").getJSONObject("document");
        cases.put(label, loaded.put("representation", representation));
    }

    private void captureInlineMime(JSONObject result) throws Exception {
        String path = base + "/local-content/" + token + "/mime/";
        String html = "<!doctype html><meta charset='utf-8'><p id='unicode'>café 世界</p>";
        String encoded = Base64.encodeToString(html.getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
        JSONObject cases = new JSONObject();
        result.put("mimeCases", cases);
        probeInlineMime(cases, "base64Inline", path + "base64/", encoded, "text/html", "base64");
        probeInlineMime(cases, "plainUtf8Inline", path + "plain/", "café 世界 + %26 <em>literal</em>",
            "text/plain", "UTF-8");
        probeInlineMime(cases, "mimeCharsetInline", path + "charset/", html,
            "text/html; charset=windows-1252", "windows-1252");
        probeInlineMime(cases, "base64DataBase", "data:text/html,ignored", encoded,
            "text/html; charset=utf-8", "base64");
    }

    private void captureInlineCache(JSONObject result) throws Exception {
        String root = base + "/local-content/" + token;
        captureInlineCache(result, root);
    }

    private void captureInlineCacheHttps(JSONObject result) throws Exception {
        require(httpsBase != null && httpsBase.matches("https://localhost:[0-9]{1,5}"),
            "Invalid HTTPS fixture base for cache replay");
        String root = httpsBase + "/local-content/" + token;
        result.put("httpsBaseUrl", httpsBase);
        captureInlineCache(result, root);
    }

    private void captureInlineCacheNull(JSONObject result) throws Exception {
        String root = base + "/local-content/" + token;
        String html = "<!doctype html><meta charset='utf-8'><p id='unicode'>cold replay 世界</p>"
            + "<script>window.inlineRealmId=Date.now().toString(36)+'-'+Math.random().toString(36).slice(2);"
            + "addEventListener('pageshow',e=>window.inlineFromCache=e.persisted);</script>";
        String fields = "realmId:window.inlineRealmId??null,persisted:window.inlineFromCache??null,"
            + "secureContext:window.isSecureContext";
        JSONObject initial = load("cacheNullInitial", null, null, html);
        result.put("cacheNullInitial", initial.put("cacheState", observeDocument(fields).getJSONObject("document")));
        String spacer = root + "/cache/spacer-0/";
        result.put("cacheNullWarmSpacer0", load("cacheNullWarmSpacer0", spacer, spacer,
            "<!doctype html><p id='unicode'>spacer 0</p>"));
        JSONObject warm = observeLoad("cacheNullWarmBack", () -> view.goBackOrForward(-1));
        result.put("cacheNullWarmBack", warm.put("cacheState", observeDocument(fields).getJSONObject("document")));
        result.put("cacheNullWarmForward", observeLoad("cacheNullWarmForward", () -> view.goBackOrForward(1)));
        for (int index = 1; index < 10; index++) {
            spacer = root + "/cache/spacer-" + index + "/";
            String label = "cacheNullSpacer" + index;
            result.put(label, load(label, spacer, spacer, "<!doctype html><p id='unicode'>spacer " + index + "</p>"));
        }
        JSONObject restored = observeLoad("cacheNullRestored", () -> view.goBackOrForward(-10));
        result.put("cacheNullRestored", restored.put("cacheState", observeDocument(fields).getJSONObject("document")));
        result.put("cacheNullHistory", readHistory());
    }

    private void captureInlineHistoryApi(JSONObject result) throws Exception {
        String root = base + "/local-content/" + token + "/history-api/";
        String path = root.substring(base.length());
        String html = "<!doctype html><meta charset='utf-8'><p id='unicode'>history API 世界</p>"
            + "<script>window.inlineHistoryEvents=[];addEventListener('popstate',e=>window.inlineHistoryEvents.push("
            + "{type:'popstate',state:e.state,href:location.href}));</script>";
        result.put("inlineHistoryInitial", load("inlineHistoryInitial", root, root + "start", html)
            .put("history", readHistory()));
        captureInlineHistoryStep(result, "inlineHistoryReplace", "history.replaceState({step:'replace'},'',"
            + JSONObject.quote(path + "replaced?step=replace") + ")", "replace", "replaced?step=replace");
        captureInlineHistoryStep(result, "inlineHistoryPush", "history.pushState({step:'push'},'',"
            + JSONObject.quote(path + "pushed?step=push") + ")", "push", "pushed?step=push");
        captureInlineHistoryStep(result, "inlineHistoryBack", "history.back()", "replace", path);
        result.put("inlineHistoryApiEvents", observeDocument("events:window.inlineHistoryEvents||[]")
            .getJSONObject("document").getJSONArray("events"));
        result.put("inlineHistoryApiHistory", readHistory());
        JSONArray apiCallbacks = new JSONArray();
        synchronized (callbacks) {
            for (int index = 0; index < callbacks.length(); index++) {
                JSONObject callback = callbacks.getJSONObject(index);
                if (callback.optString("phase").startsWith("inlineHistory")) apiCallbacks.put(callback);
            }
        }
        result.put("inlineHistoryApiCallbacks", apiCallbacks);
    }

    private void captureInlineHistoryApiCold(JSONObject result) throws Exception {
        String root = base + "/local-content/" + token + "/history-api-cold/";
        String path = root.substring(base.length());
        String html = "<!doctype html><meta charset='utf-8'><p id='unicode'>history API cold 世界</p>"
            + "<script>window.inlineRealmId=Date.now().toString(36)+'-'+Math.random().toString(36).slice(2);"
            + "addEventListener('pageshow',e=>window.inlineFromCache=e.persisted);"
            + "window.inlineHistoryEvents=[];addEventListener('popstate',e=>window.inlineHistoryEvents.push("
            + "{type:'popstate',state:e.state,href:location.href}));</script>";
        String cacheFields = "realmId:window.inlineRealmId??null,persisted:window.inlineFromCache??null,"
            + "href:location.href,url:document.URL,baseURI:document.baseURI,state:history.state,"
            + "text:document.getElementById('unicode')?.textContent||''";
        JSONObject initial = load("inlineHistoryColdInitial", root, root + "start", html);
        result.put("inlineHistoryColdInitial", initial.put("history", readHistory())
            .put("cacheState", observeDocument(cacheFields).getJSONObject("document")));
        captureInlineHistoryStep(result, "inlineHistoryColdReplace", "history.replaceState({step:'replace'},'',"
            + JSONObject.quote(path + "replaced?step=replace") + ")", "replace", "replaced?step=replace");
        captureInlineHistoryStep(result, "inlineHistoryColdPush", "history.pushState({step:'push'},'',"
            + JSONObject.quote(path + "pushed?step=push") + ")", "push", "pushed?step=push");
        for (int index = 0; index < 10; index++) {
            String spacer = root + "cache/spacer-" + index + "/";
            String label = "inlineHistoryColdSpacer" + index;
            result.put(label, load(label, spacer, spacer,
                "<!doctype html><p id='unicode'>history spacer " + index + "</p>"));
        }
        JSONObject restored = observeLoad("inlineHistoryColdRestored", () -> view.goBackOrForward(-10));
        result.put("inlineHistoryColdRestored", restored.put("cacheState",
            observeDocument(cacheFields).getJSONObject("document")));
        result.put("inlineHistoryColdHistory", readHistory());
        result.put("inlineHistoryColdEvents", observeDocument("events:window.inlineHistoryEvents||[]")
            .getJSONObject("document").getJSONArray("events"));
        JSONArray apiCallbacks = new JSONArray();
        synchronized (callbacks) {
            for (int index = 0; index < callbacks.length(); index++) {
                JSONObject callback = callbacks.getJSONObject(index);
                if (callback.optString("phase").startsWith("inlineHistoryCold")) apiCallbacks.put(callback);
            }
        }
        result.put("inlineHistoryColdCallbacks", apiCallbacks);
    }

    private void captureAppInlineFragmentTraversal(JSONObject result) throws Exception {
        JSONObject cases = new JSONObject();
        String fields = DOCUMENT_FIELDS + ",hash:location.hash,hashChanges:window.inlineHashChanges??null,"
            + "trustedClick:window.inlineTrustedClick===true,"
            + "hasBeenActive:navigator.userActivation?navigator.userActivation.hasBeenActive:null";
        captureAppFragmentTraversalCase(cases, "goBack", false, fields);
        replaceWithFreshInlineWebView();
        captureAppFragmentTraversalCase(cases, "goBackOrForward", true, fields);
        result.put("appInlineFragmentTraversal", cases).put("history", readHistory());
    }

    private void captureAppFragmentTraversalCase(JSONObject cases, String name, boolean offset,
            String fields) throws Exception {
        String root = base + "/local-content/" + token + "/app-fragment-traversal/" + name + "/";
        String historyUrl = root + "history-entry";
        String html = "<!doctype html><meta charset='utf-8'><p id='unicode'>unactivated fragment 世界</p>"
            + "<script>" + FRAGMENT_TRACKER
            + "window.inlineTrustedClick=false;</script>";
        JSONObject initial = load(name + "Initial", root, historyUrl, html);
        initial.put("document", observeDocument(fields).getJSONObject("document"))
            .put("history", readHistory());

        String addPhase = name + "AddFragment";
        phase = addPhase;
        CountDownLatch added = new CountDownLatch(1);
        ui(() -> view.evaluateJavascript("location.hash='unactivated';", ignored -> added.countDown()));
        require(added.await(remaining(3000), TimeUnit.MILLISECONDS), "Fragment script action timed out: " + name);
        long settleEnd = SystemClock.elapsedRealtime() + remaining(2500);
        JSONObject fragment = null;
        boolean fragmentSettled = false;
        do {
            fragment = observeDocument(fields);
            if ("#unactivated".equals(fragment.getJSONObject("document").optString("hash"))
                    && readHistory().optInt("index") == 1) {
                fragmentSettled = true;
                break;
            }
            Thread.sleep(50);
        } while (SystemClock.elapsedRealtime() < settleEnd);
        require(fragmentSettled, "Script-created fragment did not create a same-document history entry: " + name);
        Thread.sleep(250);
        fragment.put("history", readHistory());

        int callbackStart;
        synchronized (callbacks) { callbackStart = callbacks.length(); }
        phase = name + "AppTraversal";
        ui(() -> { if (offset) view.goBackOrForward(-1); else view.goBack(); });
        Thread.sleep(800);
        JSONObject traversal = observeDocument(fields).put("history", readHistory());
        JSONArray traversalCallbacks = new JSONArray();
        synchronized (callbacks) {
            for (int index = callbackStart; index < callbacks.length(); index++) {
                traversalCallbacks.put(callbacks.getJSONObject(index));
            }
        }
        traversal.put("callbacks", traversalCallbacks);
        cases.put(name, new JSONObject().put("initial", initial).put("fragment", fragment)
            .put("traversal", traversal));
    }

    private void replaceWithFreshInlineWebView() throws Exception {
        ui(() -> {
            WebView previous = view;
            WebView fresh = new WebView(activity);
            activity.webView = fresh;
            activity.setContentView(fresh);
            view = fresh;
            previous.stopLoading();
            previous.destroy();
            fresh.getSettings().setJavaScriptEnabled(true);
        });
    }

    private void captureInlineHistoryStep(JSONObject result, String label, String action, String state, String path)
            throws Exception {
        phase = label;
        CountDownLatch evaluated = new CountDownLatch(1);
        ui(() -> view.evaluateJavascript(action, ignored -> evaluated.countDown()));
        require(evaluated.await(remaining(3000), TimeUnit.MILLISECONDS), "history API action timed out: " + label);
        String fields = "href:location.href,url:document.URL,state:history.state,"
            + "events:window.inlineHistoryEvents||[],text:document.getElementById('unicode')?.textContent||''";
        JSONObject observation = null;
        boolean settled = false;
        long settleBy = SystemClock.elapsedRealtime() + remaining(3000);
        do {
            observation = observeDocument(fields);
            JSONObject document = observation.optJSONObject("document");
            if (document != null && state.equals(document.optJSONObject("state") == null ? null
                    : document.optJSONObject("state").optString("step"))
                    && document.optString("url").endsWith(path)) {
                settled = true;
                break;
            }
            Thread.sleep(50);
        } while (SystemClock.elapsedRealtime() < settleBy);
        result.put(label, observation.put("stateObserved", settled).put("history", readHistory()));
    }

    private void captureInlineCache(JSONObject result, String root) throws Exception {
        String historyUrl = root + "/history-cache";
        String key = JSONObject.quote("inline-cache-" + token);
        String html = "<!doctype html><meta charset='utf-8'><p id='unicode'>cold replay 世界</p>"
            + "<script>window.inlineRealmId=crypto.randomUUID();"
            + "addEventListener('pageshow',e=>window.inlineFromCache=e.persisted);"
            + "addEventListener('pagehide',e=>{const key=" + key + ";"
            + "if(sessionStorage.getItem(key)===null)sessionStorage.setItem(key,JSON.stringify(e.persisted));});</script>";
        String fields = "realmId:window.inlineRealmId??null,persisted:window.inlineFromCache??null,"
            + "priorPagehide:JSON.parse(sessionStorage.getItem(" + key + ")),"
            + "secureContext:window.isSecureContext";
        ui(() -> view.getSettings().setDomStorageEnabled(true));
        JSONObject first = load("cacheInitial", root + "/cache/start/", historyUrl, html);
        result.put("cacheInitial", first.put("cacheState", observeDocument(fields).getJSONObject("document")));
        int spacerCount = 10;
        for (int index = 0; index < spacerCount; index++) {
            String spacer = root + "/cache/spacer-" + index + "/";
            String label = "cacheSpacer" + index;
            result.put(label, load(label, spacer, spacer, "<!doctype html><p id='unicode'>spacer " + index + "</p>"));
        }
        JSONObject restored = observeLoad("cacheRestored", () -> view.goBackOrForward(-spacerCount));
        result.put("cacheRestored", restored.put("cacheState", observeDocument(fields).getJSONObject("document")));
        result.put("history", readHistory());
    }

    private void captureContentUri(JSONObject result) throws Exception {
        InlineFixtureContentProvider.resetOpenCounts();
        result.put("contentUri", observeLoad("contentUri", () -> view.loadUrl(InlineFixtureContentProvider.PAGE_URI.toString())));
        result.put("providerOpens", new JSONObject()
            .put("page", InlineFixtureContentProvider.getOpenCount(InlineFixtureContentProvider.PAGE_PATH))
            .put("image", InlineFixtureContentProvider.getOpenCount(InlineFixtureContentProvider.IMAGE_PATH)));
        result.put("history", readHistory());

        InlineFixtureContentProvider.resetOpenCounts();
        String root = base + "/local-content/" + token + "/blocked-content/";
        result.put("blockedContentImage", observeLoad("blockedContentImage", () -> view.loadUrl(root)));
        result.put("blockedProviderOpens", InlineFixtureContentProvider.getOpenCount(InlineFixtureContentProvider.IMAGE_PATH));
    }

    private void captureInlineContentImage(JSONObject result) throws Exception {
        String address = base + "/local-content/" + token + "/blocked-content/";
        String image = "content://" + InlineFixtureContentProvider.AUTHORITY
            + InlineFixtureContentProvider.IMAGE_PATH;
        String html = "<!doctype html><meta charset='utf-8'><p id='unicode'>app inline content 世界</p>"
            + "<img id='relative' src='" + image + "'>";
        InlineFixtureContentProvider.resetOpenCounts();
        JSONObject appInline = load("inlineContentImageAppInline", address, address, html);
        result.put("inlineContentImageAppInline", appInline
            .put("providerImageOpens", InlineFixtureContentProvider.getOpenCount(InlineFixtureContentProvider.IMAGE_PATH))
            .put("history", readHistory()));

        InlineFixtureContentProvider.resetOpenCounts();
        JSONObject ordinary = observeLoad("inlineContentImageOrdinary", () -> view.loadUrl(address));
        result.put("inlineContentImageOrdinary", ordinary
            .put("providerImageOpens", InlineFixtureContentProvider.getOpenCount(InlineFixtureContentProvider.IMAGE_PATH))
            .put("history", readHistory()));
    }

    private void captureContentAccess(JSONObject result) throws Exception {
        AtomicReference<Boolean> initial = new AtomicReference<>(), disabled = new AtomicReference<>();
        AtomicReference<Boolean> enabled = new AtomicReference<>(), siblingDefault = new AtomicReference<>();
        ui(() -> {
            initial.set(view.getSettings().getAllowContentAccess());
            view.getSettings().setAllowContentAccess(false);
            disabled.set(view.getSettings().getAllowContentAccess());
            WebView sibling = new WebView(activity);
            try {
                siblingDefault.set(sibling.getSettings().getAllowContentAccess());
            } finally {
                sibling.destroy();
            }
        });
        result.put("initialAllowContentAccess", initial.get()).put("disabledAllowContentAccess", disabled.get())
            .put("siblingAllowContentAccess", siblingDefault.get());

        String uri = InlineFixtureContentProvider.PAGE_URI.toString();
        InlineFixtureContentProvider.resetOpenCounts();
        result.put("contentDenied", observeLoad("contentDenied", () -> view.loadUrl(uri)));
        result.put("deniedContentOpens", InlineFixtureContentProvider.getOpenCount(InlineFixtureContentProvider.PAGE_PATH)
            + InlineFixtureContentProvider.getOpenCount(InlineFixtureContentProvider.IMAGE_PATH));

        ui(() -> {
            view.getSettings().setAllowContentAccess(true);
            enabled.set(view.getSettings().getAllowContentAccess());
        });
        result.put("enabledAllowContentAccess", enabled.get());
        result.put("contentEnabled", observeLoad("contentEnabled", () -> view.loadUrl(uri)));
        result.put("enabledContentOpens", new JSONObject()
            .put("page", InlineFixtureContentProvider.getOpenCount(InlineFixtureContentProvider.PAGE_PATH))
            .put("image", InlineFixtureContentProvider.getOpenCount(InlineFixtureContentProvider.IMAGE_PATH)));
    }

    private boolean hasReadGrant(String uri) {
        return getTargetContext().checkUriPermission(Uri.parse(uri), android.os.Process.myPid(),
            android.os.Process.myUid(), Intent.FLAG_GRANT_READ_URI_PERMISSION) == PackageManager.PERMISSION_GRANTED;
    }

    private void captureExternalContent(JSONObject result) throws Exception {
        require(externalContentToken.matches("[0-9a-f]{32}"), "Invalid external fixture token");
        String owner = "content://dev.geckowebview.externalhostb.";
        Uri control = Uri.parse(owner + "inlinefixturecontrol");
        String directory = owner + "inlinefixtures/grant/" + externalContentToken + "/page/";
        String page = directory + "index.html", image = directory + "relative.png";
        require(!hasReadGrant(page) && !hasReadGrant(image), "Fixture grants already present");

        JSONObject observations = new JSONObject();
        result.put("phases", observations);
        try {
            for (String action : new String[] {"page", "both", "revoke"}) {
                Bundle reply = getTargetContext().getContentResolver().call(control, action, externalContentToken, null);
                JSONObject grant = new JSONObject(reply.getString("result"));
                JSONObject observation = new JSONObject().put("grant", grant);
                observations.put(action, observation);
                require("passed".equals(grant.optString("status")), "External fixture grant operation failed");
                observation.put("pageGrant", hasReadGrant(page)).put("imageGrant", hasReadGrant(image));
                ui(() -> {
                    WebView previous = view;
                    previous.setWebViewClient(null);
                    view = new WebView(activity);
                    view.getSettings().setJavaScriptEnabled(true);
                    activity.setContentView(view);
                    activity.webView = view;
                    previous.destroy();
                });
                observation.put("externalContent", observeLoad(action, () -> view.loadUrl(page)));
            }
        } finally {
            Bundle reply = getTargetContext().getContentResolver().call(control, "revoke", externalContentToken, null);
            result.put("grantCleanup", new JSONObject(reply.getString("result")));
            require(!hasReadGrant(page) && !hasReadGrant(image), "Unable to revoke fixture grants");
        }
    }

    @Override public void onStart() {
        deadline = SystemClock.elapsedRealtime() + 55000;
        Bundle output = new Bundle();
        JSONObject result = new JSONObject();
        boolean passed = false;
        try {
            require(provider != null && WebView.getCurrentWebViewPackage() != null
                && provider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(externalContentToken != null || base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}"),
                "Invalid fixture base");
            require((checkInlineCache ? 1 : 0) + (checkInlineCacheHttps ? 1 : 0) + (checkInlineCacheNull ? 1 : 0) <= 1,
                "Choose only one inline-cache origin");
            require(!checkInlineHistoryApi || base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}"),
                "Inline history API requires the HTTP fixture base");
            require(!(checkInlineHistoryApi && checkInlineHistoryApiCold), "Choose only one inline History API mode");
            require(!checkInlineHistoryApiCold || base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}"),
                "Cold inline history API requires the HTTP fixture base");
            require(!checkAppInlineFragmentTraversal || base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}"),
                "App fragment traversal requires the HTTP fixture base");
            require(!checkInlineContentImage || base != null && base.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}"),
                "Inline content image requires the HTTP fixture base");
            if (checkInlineCacheHttps) {
                require(httpsBase != null && httpsBase.matches("https://localhost:[0-9]{1,5}"),
                    "Invalid HTTPS fixture base for cache replay");
            }
            token = UUID.randomUUID().toString();
            result.put("token", token).put("baseUrl", base);
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            view = activity.webView;
            ui(() -> view.getSettings().setJavaScriptEnabled(true));

            if (freshInlineNull) {
                result.put("freshNullBase", load("freshNullBase", null, null,
                    "<!doctype html><meta charset='utf-8'><p id='unicode'>fresh null base 世界</p>"));
                result.put("history", readHistory());
            } else if (checkInlineOriginPolicy) {
                captureInlineOriginPolicy(result);
            } else if (checkInlineMime) {
                captureInlineMime(result);
            } else if (checkInlineCacheNull) {
                captureInlineCacheNull(result);
            } else if (checkInlineHistoryApiCold) {
                captureInlineHistoryApiCold(result);
            } else if (checkAppInlineFragmentTraversal) {
                captureAppInlineFragmentTraversal(result);
            } else if (checkInlineHistoryApi) {
                captureInlineHistoryApi(result);
            } else if (checkInlineCacheHttps) {
                captureInlineCacheHttps(result);
            } else if (checkInlineCache) {
                captureInlineCache(result);
            } else if (checkContentUri) {
                captureContentUri(result);
            } else if (checkInlineContentImage) {
                captureInlineContentImage(result);
            } else if (checkContentAccess) {
                captureContentAccess(result);
            } else if (externalContentToken != null) {
                captureExternalContent(result);
            } else {
                captureInlinePages(result);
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
