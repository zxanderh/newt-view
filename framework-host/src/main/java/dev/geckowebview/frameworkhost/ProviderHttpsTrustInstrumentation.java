package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.graphics.Bitmap;
import android.net.http.SslError;
import android.net.http.SslCertificate;
import android.os.Bundle;
import android.os.SystemClock;
import android.os.Looper;
import android.security.NetworkSecurityPolicy;
import android.webkit.SslErrorHandler;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.net.http.X509TrustManagerExtensions;
import android.util.Base64;
import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.CertPathValidatorException;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.List;
import javax.net.ssl.TrustManager;
import javax.net.ssl.TrustManagerFactory;
import javax.net.ssl.X509TrustManager;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONObject;
import org.json.JSONArray;
import org.json.JSONTokener;

/** Tests the host APK's localhost trust anchor with an IP outside that domain configuration. */
public final class ProviderHttpsTrustInstrumentation extends Instrumentation {
    private String expectedProvider, base, httpBase, tlsFixtureLeaf;
    private boolean cleartextOnly, sslCallbackProbe, pinMismatchProbe, lateSslDecisionProbe, hostnameMismatchProbe;
    private HostActivity activity;
    private JSONArray ipTrustFailure, pinTrustFailure;
    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        expectedProvider = args.getString("expectedProvider");
        base = args.getString("httpsBaseUrl");
        httpBase = args.getString("baseUrl");
        tlsFixtureLeaf = args.getString("tlsFixtureLeaf");
        cleartextOnly = Boolean.parseBoolean(args.getString("cleartextOnly", "false"));
        sslCallbackProbe = Boolean.parseBoolean(args.getString("sslCallbackProbe", "false"));
        lateSslDecisionProbe = Boolean.parseBoolean(args.getString("lateSslDecisionProbe", "false"));
        pinMismatchProbe = Boolean.parseBoolean(args.getString("pinMismatchProbe", "false"));
        hostnameMismatchProbe = Boolean.parseBoolean(args.getString("hostnameMismatchProbe", "false"));
        start();
    }
    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }
    private JSONObject load(String url) throws Exception {
        CountDownLatch finished = new CountDownLatch(1);
        AtomicInteger starts = new AtomicInteger(), finishes = new AtomicInteger(), ssl = new AtomicInteger(), errors = new AtomicInteger();
        AtomicInteger sslPrimary = new AtomicInteger(-1), mainErrorCode = new AtomicInteger(0);
        runOnMainSync(() -> {
            WebView view = activity.webView;
            view.setWebViewClient(new WebViewClient() {
                @Override public void onPageStarted(WebView v, String u, Bitmap icon) {
                    if (url.equals(u)) starts.incrementAndGet();
                }
                @Override public void onPageFinished(WebView v, String u) {
                    if (url.equals(u)) { finishes.incrementAndGet(); finished.countDown(); }
                }
                @Override public void onReceivedSslError(WebView v, SslErrorHandler handler, SslError error) {
                    if (url.equals(error.getUrl())) {
                        ssl.incrementAndGet(); sslPrimary.set(error.getPrimaryError());
                    }
                    handler.cancel();
                }
                @Override public void onReceivedError(WebView v, WebResourceRequest request, WebResourceError error) {
                    if (request.isForMainFrame() && url.equals(request.getUrl().toString())) {
                        errors.incrementAndGet(); mainErrorCode.set(error.getErrorCode());
                    }
                }
            });
            view.loadUrl(url);
        });
        boolean completed = finished.await(15, TimeUnit.SECONDS);
        return new JSONObject().put("starts", starts.get()).put("finishes", finishes.get())
            .put("sslErrors", ssl.get()).put("sslPrimary", sslPrimary.get()).put("mainErrors", errors.get())
            .put("mainErrorCode", mainErrorCode.get()).put("completed", completed);
    }
    // Records all top-level callbacks, including the redirected target URL.
    private JSONObject loadPolicy(String url) throws Exception {
        CountDownLatch finished = new CountDownLatch(1);
        JSONArray events = new JSONArray();
        runOnMainSync(() -> {
            WebView view = activity.webView;
            view.setWebViewClient(new WebViewClient() {
                private void record(String kind, String value, int code) {
                    try { synchronized (events) { events.put(new JSONObject().put("kind", kind)
                        .put("url", value == null ? JSONObject.NULL : value).put("code", code)); } }
                    catch (Exception e) { throw new RuntimeException(e); }
                }
                @Override public void onPageStarted(WebView v, String u, Bitmap icon) { record("start", u, 0); }
                @Override public void onPageFinished(WebView v, String u) { record("finish", u, 0); finished.countDown(); }
                @Override public void onReceivedSslError(WebView v, SslErrorHandler handler, SslError error) {
                    record("sslError", error.getUrl(), error.getPrimaryError()); handler.cancel();
                }
                @Override public void onReceivedError(WebView v, WebResourceRequest request, WebResourceError error) {
                    if (request.isForMainFrame()) record("error", request.getUrl().toString(), error.getErrorCode());
                }
            });
            view.loadUrl(url);
        });
        boolean completed = finished.await(15, TimeUnit.SECONDS);
        synchronized (events) {
            return new JSONObject().put("completed", completed).put("events", new JSONArray(events.toString()));
        }
    }
    // Separate views, cancellation first: a proceed decision may be cached by
    // the provider for later requests to the same host/certificate.
    private JSONObject loadSslDecision(String url, boolean proceed) throws Exception {
        CountDownLatch finished = new CountDownLatch(1);
        JSONArray events = new JSONArray();
        AtomicReference<WebView> target = new AtomicReference<>();
        AtomicReference<String> certificateSha256 = new AtomicReference<>();
        runOnMainSync(() -> {
            WebView view = new WebView(activity); target.set(view);
            view.setWebViewClient(new WebViewClient() {
                private void record(WebView v, String kind, String address, int code) {
                    try { synchronized (events) { events.put(new JSONObject().put("kind", kind)
                        .put("url", address == null ? JSONObject.NULL : address).put("code", code)
                        .put("owner", v == view).put("onUi", Looper.myLooper() == Looper.getMainLooper())); } }
                    catch (Exception e) { throw new RuntimeException(e); }
                }
                @Override public void onPageStarted(WebView v, String u, Bitmap icon) { record(v, "start", u, 0); }
                @Override public void onPageFinished(WebView v, String u) { record(v, "finish", u, 0); if (url.equals(u)) finished.countDown(); }
                @Override public void onReceivedSslError(WebView v, SslErrorHandler handler, SslError error) {
                    record(v, "sslError", error.getUrl(), error.getPrimaryError());
                    try {
                        Bundle state = SslCertificate.saveState(error.getCertificate());
                        byte[] encoded = state == null ? null : state.getByteArray("x509-certificate");
                        if (encoded != null) {
                            byte[] digest = MessageDigest.getInstance("SHA-256").digest(encoded);
                            StringBuilder hex = new StringBuilder();
                            for (byte b : digest) hex.append(String.format(java.util.Locale.ROOT, "%02x", b & 0xff));
                            certificateSha256.set(hex.toString());
                        }
                    } catch (Exception ignored) { }
                    if (proceed) handler.proceed(); else handler.cancel();
                }
                @Override public void onReceivedError(WebView v, WebResourceRequest request, WebResourceError error) {
                    if (request.isForMainFrame()) record(v, "error", request.getUrl().toString(), error.getErrorCode());
                }
            });
            view.loadUrl(url);
        });
        boolean completed = finished.await(15, TimeUnit.SECONDS);
        runOnMainSync(() -> { WebView view = target.get(); if (view != null) { view.stopLoading(); view.destroy(); } });
        synchronized (events) { return new JSONObject().put("completed", completed)
            .put("certificateSha256", certificateSha256.get() == null ? JSONObject.NULL : certificateSha256.get())
            .put("events", new JSONArray(events.toString())); }
    }
    private JSONObject loadLateSslDecision(String oldUrl, String replacementUrl) throws Exception {
        CountDownLatch held = new CountDownLatch(1), replaced = new CountDownLatch(1);
        AtomicReference<SslErrorHandler> pending = new AtomicReference<>();
        AtomicReference<WebView> target = new AtomicReference<>();
        JSONArray events = new JSONArray();
        runOnMainSync(() -> {
            WebView view = new WebView(activity); target.set(view);
            view.setWebViewClient(new WebViewClient() {
                private void record(WebView v, String kind, String url, int code) {
                    try { synchronized (events) { events.put(new JSONObject().put("kind", kind)
                        .put("url", url == null ? JSONObject.NULL : url).put("code", code)
                        .put("owner", v == view).put("onUi", Looper.myLooper() == Looper.getMainLooper())); } }
                    catch (Exception error) { throw new RuntimeException(error); }
                }
                @Override public void onPageStarted(WebView v, String url, Bitmap icon) { record(v, "start", url, 0); }
                @Override public void onPageFinished(WebView v, String url) {
                    record(v, "finish", url, 0); if (replacementUrl.equals(url)) replaced.countDown();
                }
                @Override public void onReceivedError(WebView v, WebResourceRequest request, WebResourceError error) {
                    if (request.isForMainFrame()) record(v, "error", request.getUrl().toString(), error.getErrorCode());
                }
                @Override public void onReceivedSslError(WebView v, SslErrorHandler handler, SslError error) {
                    record(v, "sslError", error.getUrl(), error.getPrimaryError());
                    if (oldUrl.equals(error.getUrl()) && pending.compareAndSet(null, handler)) held.countDown();
                    else handler.cancel();
                }
            });
            view.loadUrl(oldUrl);
        });
        boolean captured = held.await(15, TimeUnit.SECONDS), replacementFinished = false, proceeded = false;
        if (captured) {
            runOnMainSync(() -> target.get().loadUrl(replacementUrl));
            replacementFinished = replaced.await(15, TimeUnit.SECONDS);
            runOnMainSync(() -> pending.get().proceed());
            proceeded = true;
            Thread.sleep(500);
        }
        runOnMainSync(() -> { WebView view = target.get(); if (view != null) { view.stopLoading(); view.destroy(); } });
        synchronized (events) { return new JSONObject().put("handlerCaptured", captured)
            .put("replacementFinishedBeforeProceed", replacementFinished).put("staleProceedInvoked", proceeded)
            .put("events", new JSONArray(events.toString())); }
    }
    // Test-only diagnostic: retain the exact type/message/reason for each cause.
    private static JSONArray failureChain(Throwable error) throws Exception {
        JSONArray result = new JSONArray();
        java.util.Set<Throwable> seen = java.util.Collections.newSetFromMap(new java.util.IdentityHashMap<>());
        while (error != null && seen.add(error)) {
            Object reason = JSONObject.NULL;
            if (error instanceof CertPathValidatorException) {
                CertPathValidatorException.Reason value = ((CertPathValidatorException) error).getReason();
                if (value != null) reason = value.toString();
            }
            result.put(new JSONObject().put("class", error.getClass().getName())
                .put("message", error.getMessage() == null ? JSONObject.NULL : error.getMessage())
                .put("reason", reason));
            error = error.getCause();
        }
        return result;
    }
    private JSONObject platformTlsPolicy() throws Exception {
        require(tlsFixtureLeaf != null && !tlsFixtureLeaf.isEmpty(), "TLS fixture leaf missing");
        CertificateFactory certificates = CertificateFactory.getInstance("X.509");
        X509Certificate leaf = (X509Certificate) certificates.generateCertificate(
            new ByteArrayInputStream(Base64.decode(tlsFixtureLeaf, Base64.DEFAULT)));
        X509Certificate configuredAnchor;
        try (InputStream input = getTargetContext().getResources().openRawResource(R.raw.cookie_policy_test_ca)) {
            configuredAnchor = (X509Certificate) certificates.generateCertificate(input);
        }
        TrustManagerFactory factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        factory.init((KeyStore) null);
        X509TrustManager manager = null;
        for (TrustManager candidate : factory.getTrustManagers()) {
            if (candidate instanceof X509TrustManager) { manager = (X509TrustManager) candidate; break; }
        }
        require(manager != null, "Android X509 trust manager unavailable");
        X509TrustManagerExtensions extensions = new X509TrustManagerExtensions(manager);
        X509Certificate[] chain = {leaf};
        boolean accepted = false, anchorUsed = false, rejected = false;
        try {
            List<X509Certificate> validated = extensions.checkServerTrusted(chain, "RSA", "localhost");
            accepted = true;
            anchorUsed = !validated.isEmpty() && configuredAnchor.equals(validated.get(validated.size() - 1));
        } catch (CertificateException ignored) { }
        try {
            extensions.checkServerTrusted(chain, "RSA", "127.0.0.1");
        } catch (CertificateException expected) { rejected = true; ipTrustFailure = failureChain(expected); }
        return new JSONObject().put("trustedHostAccepted", accepted).put("configuredAnchorUsed", anchorUsed)
            .put("ipHostRejected", rejected);
    }
    private JSONObject platformPinMismatch() throws Exception {
        require(tlsFixtureLeaf != null && !tlsFixtureLeaf.isEmpty(), "TLS fixture leaf missing");
        CertificateFactory certificates = CertificateFactory.getInstance("X.509");
        X509Certificate leaf = (X509Certificate) certificates.generateCertificate(
            new ByteArrayInputStream(Base64.decode(tlsFixtureLeaf, Base64.DEFAULT)));
        X509Certificate ca;
        try (InputStream input = getTargetContext().getResources().openRawResource(R.raw.cookie_policy_test_ca)) {
            ca = (X509Certificate) certificates.generateCertificate(input);
        }
        KeyStore testRoots = KeyStore.getInstance(KeyStore.getDefaultType());
        testRoots.load(null); testRoots.setCertificateEntry("fixture-ca", ca);
        TrustManagerFactory controlFactory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        controlFactory.init(testRoots);
        X509TrustManager control = null;
        for (TrustManager value : controlFactory.getTrustManagers()) if (value instanceof X509TrustManager) { control = (X509TrustManager) value; break; }
        require(control != null, "Control X509 trust manager unavailable");
        boolean controlAccepted = false, pinUnmatched = false, appRejected = false;
        try {
            List<X509Certificate> validated = new X509TrustManagerExtensions(control)
                .checkServerTrusted(new X509Certificate[] {leaf}, "RSA", "localhost");
            controlAccepted = !validated.isEmpty() && ca.equals(validated.get(validated.size() - 1));
            pinUnmatched = true;
            for (X509Certificate certificate : validated) {
                byte[] hash = MessageDigest.getInstance("SHA-256").digest(certificate.getPublicKey().getEncoded());
                if (java.util.Arrays.equals(hash, new byte[32])) pinUnmatched = false;
            }
        } catch (CertificateException ignored) { }
        TrustManagerFactory appFactory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        appFactory.init((KeyStore) null);
        X509TrustManager app = null;
        for (TrustManager value : appFactory.getTrustManagers()) if (value instanceof X509TrustManager) { app = (X509TrustManager) value; break; }
        require(app != null, "App X509 trust manager unavailable");
        try { new X509TrustManagerExtensions(app).checkServerTrusted(new X509Certificate[] {leaf}, "RSA", "localhost"); }
        catch (CertificateException expected) { appRejected = true; pinTrustFailure = failureChain(expected); }
        return new JSONObject().put("controlAccepted", controlAccepted).put("pinUnmatched", pinUnmatched)
            .put("appRejected", appRejected);
    }
    private JSONObject hostnameMismatchOracle() throws Exception {
        require(tlsFixtureLeaf != null && !tlsFixtureLeaf.isEmpty(), "TLS fixture leaf missing");
        CertificateFactory factory = CertificateFactory.getInstance("X.509");
        X509Certificate leaf = (X509Certificate) factory.generateCertificate(
            new ByteArrayInputStream(Base64.decode(tlsFixtureLeaf, Base64.DEFAULT)));
        X509Certificate ca;
        try (InputStream input = getTargetContext().getResources().openRawResource(R.raw.cookie_policy_test_ca)) {
            ca = (X509Certificate) factory.generateCertificate(input);
        }
        boolean dnsLocalhost = false, ipAbsent = true;
        java.util.Collection<List<?>> sans = leaf.getSubjectAlternativeNames();
        if (sans != null) for (List<?> name : sans) {
            if (name.size() >= 2 && Integer.valueOf(2).equals(name.get(0)) && "localhost".equals(name.get(1))) dnsLocalhost = true;
            if (name.size() >= 2 && Integer.valueOf(7).equals(name.get(0)) && "127.0.0.1".equals(name.get(1))) ipAbsent = false;
        }
        TrustManagerFactory managers = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        managers.init((KeyStore) null);
        X509TrustManager manager = null;
        for (TrustManager item : managers.getTrustManagers()) if (item instanceof X509TrustManager) { manager = (X509TrustManager) item; break; }
        require(manager != null, "X509 trust manager unavailable");
        X509TrustManagerExtensions extensions = new X509TrustManagerExtensions(manager);
        boolean localhostTrusted = false, ipTrusted = false;
        try { List<X509Certificate> chain = extensions.checkServerTrusted(new X509Certificate[] {leaf}, "RSA", "localhost");
            localhostTrusted = !chain.isEmpty() && ca.equals(chain.get(chain.size() - 1)); } catch (CertificateException ignored) { }
        try { List<X509Certificate> chain = extensions.checkServerTrusted(new X509Certificate[] {leaf}, "RSA", "127.0.0.1");
            ipTrusted = !chain.isEmpty() && ca.equals(chain.get(chain.size() - 1)); } catch (CertificateException ignored) { }
        return new JSONObject().put("localhostDnsSan", dnsLocalhost).put("ipSanAbsent", ipAbsent)
            .put("localhostCaTrusted", localhostTrusted).put("ipCaTrusted", ipTrusted);
    }
    private Object workerResult() throws Exception {
        long deadline = SystemClock.elapsedRealtime() + 10000;
        Object last = JSONObject.NULL;
        while (SystemClock.elapsedRealtime() < deadline) {
            CountDownLatch done = new CountDownLatch(1);
            AtomicReference<String> raw = new AtomicReference<>();
            runOnMainSync(() -> activity.webView.evaluateJavascript(
                "document.getElementById('worker-result')?.textContent ?? null",
                value -> { raw.set(value); done.countDown(); }));
            if (!done.await(3, TimeUnit.SECONDS)) return last;
            last = raw.get() == null ? JSONObject.NULL : new JSONTokener(raw.get()).nextValue();
            if (!"pending".equals(last) && last != JSONObject.NULL) return last;
            Thread.sleep(100);
        }
        return last;
    }
    @Override public void onStart() {
        Bundle output = new Bundle(); JSONObject result = new JSONObject(); boolean passed = false;
        String token = UUID.randomUUID().toString().replace("-", "");
        try {
            require(expectedProvider != null && WebView.getCurrentWebViewPackage() != null
                && expectedProvider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected provider");
            require(httpBase != null && httpBase.matches("http://127\\.0\\.0\\.1:[0-9]{1,5}"), "Invalid HTTP fixture");
            if (!cleartextOnly) require(base != null && base.matches("https://localhost:[0-9]{1,5}"), "Invalid TLS fixture");
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            if (hostnameMismatchProbe) {
                result.put("hostnameOracle", hostnameMismatchOracle());
                result.put("hostnameTrusted", loadSslDecision(base + "/cookie-probe?token=" + token + "hostnametrusted", false));
                String wrongHost = base.replace("localhost", "127.0.0.1");
                result.put("hostnameCancel", loadSslDecision(wrongHost + "/cookie-probe?token=" + token + "hostnamecancel", false));
                result.put("hostnameProceed", loadSslDecision(wrongHost + "/cookie-probe?token=" + token + "hostnameproceed", true));
            } else if (pinMismatchProbe) {
                result.put("pinOracle", platformPinMismatch());
                result.put("pinTrustFailure", pinTrustFailure == null ? JSONObject.NULL : pinTrustFailure);
                result.put("pinProceed", loadSslDecision(base + "/cookie-probe?token=" + token + "pin", true));
            } else if (cleartextOnly) {
                NetworkSecurityPolicy policy = NetworkSecurityPolicy.getInstance();
                result.put("targetSdk", getTargetContext().getApplicationInfo().targetSdkVersion);
                result.put("networkSecurityPolicy", new JSONObject()
                    .put("127.0.0.1", policy.isCleartextTrafficPermitted("127.0.0.1"))
                    .put("localhost", policy.isCleartextTrafficPermitted("localhost")));
                result.put("allowed", loadPolicy(httpBase + "/cookie-probe?token=" + token + "allowed"));
                result.put("cleartext", loadPolicy(httpBase.replace("127.0.0.1", "localhost") + "/cookie-probe?token=" + token + "cleartext"));
                result.put("httpRedirect", loadPolicy(httpBase + "/cleartext-policy-redirect?token=" + token));
                runOnMainSync(() -> activity.webView.getSettings().setJavaScriptEnabled(true));
                result.put("page", loadPolicy(httpBase + "/cleartext-policy-page?token=" + token));
                result.put("workerResult", workerResult());
            } else {
                result.put("platformTlsPolicy", platformTlsPolicy());
                result.put("ipTrustFailure", ipTrustFailure == null ? JSONObject.NULL : ipTrustFailure);
                result.put("trusted", load(base + "/cookie-probe?token=" + token + "trusted"));
                result.put("rejected", load(base.replace("localhost", "127.0.0.1") + "/cookie-probe?token=" + token + "rejected"));
                String cleartextBase = httpBase.replace("127.0.0.1", "localhost");
                result.put("cleartext", loadPolicy(cleartextBase + "/cookie-probe?token=" + token + "cleartext"));
                String port = httpBase.substring(httpBase.lastIndexOf(':') + 1);
                result.put("redirect", loadPolicy(base + "/https-trust-redirect?token=" + token + "&port=" + port));
                if (lateSslDecisionProbe) {
                    String wrongHost = base.replace("localhost", "127.0.0.1");
                    result.put("lateSslDecision", loadLateSslDecision(
                        wrongHost + "/cookie-probe?token=" + token + "ssllateold",
                        base + "/cookie-probe?token=" + token + "ssllatereplacement"));
                }
                if (sslCallbackProbe) {
                    String wrongHost = base.replace("localhost", "127.0.0.1");
                    result.put("sslCancel", loadSslDecision(wrongHost + "/cookie-probe?token=" + token + "sslcancel", false));
                    result.put("sslProceed", loadSslDecision(wrongHost + "/cookie-probe?token=" + token + "sslproceed", true));
                }
            }
            passed = true;
        } catch (Throwable error) {
            try { result.put("error", android.util.Log.getStackTraceString(error)); } catch (Exception ignored) { }
        } finally {
            if (activity != null) try { runOnMainSync(activity::finish); } catch (Throwable ignored) { }
            try { result.put("token", token).put("status", passed ? "passed" : "failed"); } catch (Exception ignored) { }
            output.putString("result", result.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
