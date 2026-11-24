package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import android.os.Looper;
import android.webkit.HttpAuthHandler;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceError;
import java.net.URI;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONArray;
import org.json.JSONObject;

/** Paired HTTP Basic authentication callbacks; output never contains credentials. */
public final class ProviderHttpAuthInstrumentation extends Instrumentation {
    private enum Decision { ACCEPT, CANCEL, RETRY, REPLACE }

    private String expectedProvider;
    private String baseUrl;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        expectedProvider = args.getString("expectedProvider");
        baseUrl = args.getString("baseUrl");
        start();
    }

    private static void require(boolean ok, String message) {
        if (!ok) throw new AssertionError(message);
    }

    private JSONObject runCase(Activity activity, String token, String name, Decision decision) throws Exception {
        CountDownLatch authSeen = new CountDownLatch(decision == Decision.RETRY ? 2 : 1);
        CountDownLatch terminal = new CountDownLatch(1);
        AtomicInteger authCalls = new AtomicInteger();
        AtomicReference<HttpAuthHandler> held = new AtomicReference<>();
        JSONArray callbacks = new JSONArray();
        AtomicInteger finishes = new AtomicInteger(), mainErrors = new AtomicInteger();
        String url = baseUrl + "/http-auth-" + name + "/" + token + "/resource";
        String finishedTarget = decision == Decision.REPLACE ? baseUrl + "/navigation/b?token=" + token : url;
        WebView[] target = new WebView[1];
        runOnMainSync(() -> {
            WebView view = new WebView(activity);
            target[0] = view;
            view.setWebViewClient(new WebViewClient() {
                @Override public void onReceivedHttpAuthRequest(WebView callbackView,
                        HttpAuthHandler handler, String host, String realm) {
                    int call = authCalls.incrementAndGet();
                    boolean useStored = handler.useHttpAuthUsernamePassword();
                    boolean wrong = decision == Decision.RETRY && call == 1;
                    String inputClass = switch (decision) {
                        case CANCEL -> "cancel";
                        case REPLACE -> "hold";
                        default -> wrong ? "wrong" : "correct";
                    };
                    try {
                        synchronized (callbacks) {
                            callbacks.put(new JSONObject().put("host", host).put("realm", realm)
                                .put("call", call).put("inputClass", inputClass)
                                .put("useStoredCredentials", useStored)
                                .put("owner", callbackView == view)
                                .put("onUi", Looper.myLooper() == Looper.getMainLooper()));
                        }
                    } catch (Exception error) { throw new RuntimeException(error); }
                    authSeen.countDown();
                    if (decision == Decision.REPLACE && held.compareAndSet(null, handler)) return;
                    if (decision == Decision.CANCEL || decision == Decision.REPLACE) handler.cancel();
                    else handler.proceed("auth-user", wrong ? "bad-pass" : "auth-pass");
                }
                @Override public void onPageFinished(WebView callbackView, String finishedUrl) {
                    if (callbackView == view && finishedTarget.equals(finishedUrl)) {
                        finishes.incrementAndGet(); terminal.countDown();
                    }
                }
                @Override public void onReceivedError(WebView callbackView, WebResourceRequest request,
                        WebResourceError error) {
                    if (callbackView == view && request.isForMainFrame() && finishedTarget.equals(request.getUrl().toString())) {
                        mainErrors.incrementAndGet(); terminal.countDown();
                    }
                }
                @Override public void onReceivedError(WebView callbackView, int code, String description,
                        String failedUrl) {
                    if (callbackView == view && finishedTarget.equals(failedUrl)) {
                        mainErrors.incrementAndGet(); terminal.countDown();
                    }
                }
            });
            activity.setContentView(view);
            view.loadUrl(url);
        });
        boolean authCompleted = authSeen.await(20, TimeUnit.SECONDS);
        if (authCompleted && decision == Decision.REPLACE) {
            runOnMainSync(() -> target[0].loadUrl(finishedTarget));
        }
        boolean pageCompleted = terminal.await(20, TimeUnit.SECONDS);
        boolean staleProceedInvoked = decision == Decision.REPLACE && finishes.get() > 0 && held.get() != null;
        if (staleProceedInvoked) {
            runOnMainSync(() -> held.get().proceed("auth-user", "auth-pass"));
            Thread.sleep(500);
        }
        JSONObject result = new JSONObject().put("authCallbacksCompleted", authCompleted)
            .put("terminalObserved", pageCompleted).put("callbackCount", authCalls.get())
            .put("staleProceedInvoked", staleProceedInvoked)
            .put("callbacks", new JSONArray(callbacks.toString())).put("finishes", finishes.get())
            .put("mainErrors", mainErrors.get());
        runOnMainSync(() -> { if (target[0] != null) target[0].destroy(); });
        return result;
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        JSONObject observations = new JSONObject();
        Activity activity = null;
        boolean passed = false;
        String token = UUID.randomUUID().toString().replace("-", "");
        try {
            require(expectedProvider != null, "expectedProvider argument required");
            require(baseUrl != null && baseUrl.startsWith("http://"), "baseUrl required");
            require(WebView.getCurrentWebViewPackage() != null
                && expectedProvider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected selected provider");
            activity = (Activity) startActivitySync(new Intent(getTargetContext(), HostActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            observations.put("retry", runCase(activity, token, "retry", Decision.RETRY));
            observations.put("accept", runCase(activity, token, "accept", Decision.ACCEPT));
            observations.put("cancel", runCase(activity, token, "cancel", Decision.CANCEL));
            observations.put("replace", runCase(activity, token, "replace", Decision.REPLACE));
            observations.put("hostWithoutPort", URI.create(baseUrl).getHost());
            observations.put("token", token);
            passed = true;
        } catch (Throwable error) {
            output.putString("error", android.util.Log.getStackTraceString(error));
        } finally {
            if (activity != null) try { runOnMainSync(activity::finish); } catch (Throwable ignored) { }
            String status = passed ? "passed" : "failed";
            output.putString("status", status);
            try {
                output.putString("result", new JSONObject().put("token", token)
                    .put("status", status).put("observations", observations).toString());
            } catch (Exception error) {
                output.putString("result", "{}");
            }
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
