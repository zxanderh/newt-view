package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.os.Bundle;
import android.util.Base64;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.nio.charset.StandardCharsets;
import java.io.File;
import java.io.FileOutputStream;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONObject;

/** First genuine-provider test: this APK has no engine or provider implementation dependency. */
public final class ProviderNavigationInstrumentation extends Instrumentation {
    private String expectedProvider;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        expectedProvider = args.getString("expectedProvider");
        start();
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        JSONObject checks = new JSONObject();
        HostActivity activity = null;
        boolean passed = false;
        try {
            require(expectedProvider != null, "expectedProvider argument required");
            require(WebView.getCurrentWebViewPackage() != null
                && expectedProvider.equals(WebView.getCurrentWebViewPackage().packageName), "Unexpected selected provider");
            activity = (HostActivity) startActivitySync(new Intent(getTargetContext(), HostActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            HostActivity host = activity;
            CountDownLatch loaded = new CountDownLatch(1);
            AtomicReference<String> finishedUrl = new AtomicReference<>();
            String html = "<!doctype html><html style='background:#1858a0'><head><title>Gecko system provider</title></head>"
                + "<body style='margin:0;background:#1858a0;min-height:100vh;color:white'><h1>Gecko system provider</h1></body></html>";
            String uri = "data:text/html;base64," + Base64.encodeToString(html.getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
            runOnMainSync(() -> {
                host.webView.getSettings().setJavaScriptEnabled(true);
                host.webView.setWebViewClient(new WebViewClient() {
                    @Override public void onPageFinished(WebView view, String url) {
                        require(view == host.webView, "Callback received a substitute WebView");
                        if (url != null && url.startsWith("data:text/html")) {
                            finishedUrl.set(url);
                            loaded.countDown();
                        }
                    }
                });
                host.webView.loadUrl(uri);
            });
            require(loaded.await(45, TimeUnit.SECONDS), "No onPageFinished callback for data document");
            runOnMainSync(() -> {
                try {
                    int[] location = new int[2];
                    host.webView.getLocationOnScreen(location);
                    checks.put("viewWidth", host.webView.getWidth()).put("viewHeight", host.webView.getHeight())
                        .put("viewX", location[0]).put("viewY", location[1])
                        .put("childCount", host.webView.getChildCount())
                        .put("title", host.webView.getTitle()).put("progress", host.webView.getProgress());
                    if (host.webView.getChildCount() > 0) {
                        android.view.View child = host.webView.getChildAt(0);
                        checks.put("childWidth", child.getWidth()).put("childHeight", child.getHeight())
                            .put("childShown", child.isShown());
                    }
                } catch (org.json.JSONException error) { throw new RuntimeException(error); }
            });
            boolean painted = false;
            for (int attempt = 0; attempt < 25; attempt++) {
                Bitmap screenshot = getUiAutomation().takeScreenshot();
                if (screenshot != null) {
                    int matches = 0;
                    int samples = 0;
                    for (int y = screenshot.getHeight() / 3; y < screenshot.getHeight() * 9 / 10; y += 10) {
                        for (int x = screenshot.getWidth() / 10; x < screenshot.getWidth() * 9 / 10; x += 10) {
                            int pixel = screenshot.getPixel(x, y);
                            samples++;
                            if (Math.abs(Color.red(pixel) - 24) <= 8 && Math.abs(Color.green(pixel) - 88) <= 8
                                && Math.abs(Color.blue(pixel) - 160) <= 8) matches++;
                        }
                    }
                    checks.put("screenshotWidth", screenshot.getWidth()).put("screenshotHeight", screenshot.getHeight())
                        .put("matchingSamples", matches).put("sampleCount", samples);
                    if (attempt == 24 || (samples > 0 && matches > samples / 2)) {
                        File directory = getTargetContext().getExternalFilesDir(null);
                        if (directory != null) {
                            File saved = new File(directory, "provider-navigation.png");
                            try (FileOutputStream stream = new FileOutputStream(saved)) {
                                screenshot.compress(Bitmap.CompressFormat.PNG, 100, stream);
                            }
                            checks.put("screenshotPath", saved.getAbsolutePath());
                        }
                    }
                    screenshot.recycle();
                    painted = samples > 0 && matches > samples / 2;
                    if (painted) break;
                }
                Thread.sleep(200);
            }
            require(painted, "Expected document background was not visible in screenshot");
            AtomicReference<String> title = new AtomicReference<>();
            int[] progress = {0};
            runOnMainSync(() -> {
                title.set(host.webView.getTitle());
                progress[0] = host.webView.getProgress();
            });
            require("Gecko system provider".equals(title.get()), "Wrong page title: " + title.get());
            require(progress[0] == 100, "Page progress did not reach 100: " + progress[0]);
            checks.put("provider", expectedProvider).put("frameworkWebView", true)
                .put("pageFinished", finishedUrl.get() != null).put("title", title.get())
                .put("progress", progress[0]).put("paintPixelsMatched", painted).put("status", "passed");
            passed = true;
        } catch (Throwable error) {
            output.putString("error", android.util.Log.getStackTraceString(error));
        } finally {
            if (activity != null) {
                HostActivity closing = activity;
                try { runOnMainSync(closing::finish); } catch (Throwable ignored) { }
            }
            output.putString("status", passed ? "passed" : "failed");
            output.putString("checks", checks.toString());
            finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
        }
    }
}
