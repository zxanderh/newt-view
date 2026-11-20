package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import org.json.JSONObject;
import org.mozilla.geckoview.GeckoRuntime;
import org.mozilla.geckoview.GeckoRuntimeSettings;
import org.mozilla.geckoview.GeckoSession;
import org.mozilla.geckoview.GeckoView;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.concurrent.atomic.AtomicBoolean;
import dev.geckowebview.engineprobe.process.ProviderProcessContext;

/** Loaded reflectively into the external host without a Gecko compile dependency. */
public final class EngineEntry {
    private static final Handler MAIN = new Handler(Looper.getMainLooper());

    public static void start(Activity host, boolean external) {
        AtomicBoolean finished = new AtomicBoolean();
        long start = System.nanoTime();
        write(host, external, "starting", "", start);
        MAIN.postDelayed(() -> {
            if (finished.compareAndSet(false, true)) write(host, external, "failed", "Gecko page load timed out", start);
        }, 40_000);
        try {
            String requestedUrl = host.getIntent().getStringExtra("probeUrl");
            if (requestedUrl == null) {
                requestedUrl = "data:text/html,<title>Gecko provider probe</title><h1>Gecko engine running</h1>";
            } else {
                android.net.Uri uri = android.net.Uri.parse(requestedUrl);
                if (!"http".equals(uri.getScheme()) || !"127.0.0.1".equals(uri.getHost())
                    || uri.getPort() < 1 || uri.getPort() > 65535 || uri.getUserInfo() != null) {
                    throw new IllegalArgumentException("Probe URL must use the local fixture origin");
                }
            }
            final String targetUrl = requestedUrl;
            // Provider resources/code, but host identity and private storage. No host Gecko services.
            Context runtimeContext = external ? new ProviderProcessContext(host,
                host.createPackageContext("dev.geckowebview.engineprobe",
                    Context.CONTEXT_INCLUDE_CODE | Context.CONTEXT_IGNORE_SECURITY))
                : host.getApplicationContext();
            GeckoRuntimeSettings.Builder settings = new GeckoRuntimeSettings.Builder();
            if (external) {
                settings.isolatedProcessEnabled(true).appZygoteProcessEnabled(false);
            }
            GeckoRuntime runtime = GeckoRuntime.create(runtimeContext, settings.build());
            GeckoSession session = new GeckoSession();
            GeckoView view = new GeckoView(external ? runtimeContext : host);
            boolean[] pageLoaded = {false};
            boolean[] painted = {false};
            String[] title = {""};
            AtomicBoolean requestedNavigation = new AtomicBoolean();
            Runnable maybeComplete = () -> {
                if (pageLoaded[0] && painted[0] && title[0].equals("Gecko provider probe")
                    && finished.compareAndSet(false, true)) {
                    write(host, external, "passed", "Requested page loaded, title matched, first contentful paint observed", start);
                }
            };
            session.setContentDelegate(new GeckoSession.ContentDelegate() {
                @Override public void onTitleChange(GeckoSession session, String value) {
                    title[0] = value;
                    maybeComplete.run();
                }
                @Override public void onFirstContentfulPaint(GeckoSession session) {
                    painted[0] = true;
                    maybeComplete.run();
                }
                @Override public void onCrash(GeckoSession session) {
                    if (finished.compareAndSet(false, true)) write(host, external, "failed", "Gecko content process crashed", start);
                }
            });
            session.setProgressDelegate(new GeckoSession.ProgressDelegate() {
                @Override public void onPageStart(GeckoSession session, String url) {
                    requestedNavigation.set(targetUrl.startsWith("data:")
                        ? url.startsWith("data:text/html,") : url.equals(targetUrl));
                }
                @Override public void onPageStop(GeckoSession session, boolean success) {
                    if (!requestedNavigation.get()) return;
                    if (!success && finished.compareAndSet(false, true)) {
                        write(host, external, "failed", "Requested page load failed", start);
                    }
                    pageLoaded[0] = success;
                    maybeComplete.run();
                }
            });
            session.open(runtime);
            view.setSession(session);
            host.setContentView((View) view);
            session.loadUri(targetUrl);
        } catch (Throwable error) {
            finished.set(true);
            write(host, external, "failed", android.util.Log.getStackTraceString(error), start);
        }
    }

    private static void write(Context host, boolean external, String status, String detail, long start) {
        try {
            JSONObject result = new JSONObject()
                .put("status", status).put("externalHost", external)
                .put("hostPackage", host.getPackageName())
                .put("geckoVersion", BuildConfig.GECKO_VERSION)
                .put("embeddingPatched", BuildConfig.EMBEDDING_PATCHED)
                .put("parentUid", android.os.Process.myUid())
                .put("hostFilesDir", host.getFilesDir().getAbsolutePath())
                .put("hostCacheDir", host.getCacheDir().getAbsolutePath())
                .put("networkStatePermissionGranted", host.checkSelfPermission(android.Manifest.permission.ACCESS_NETWORK_STATE)
                    == android.content.pm.PackageManager.PERMISSION_GRANTED)
                .put("engineClassLoader", EngineEntry.class.getClassLoader().toString())
                .put("detail", detail).put("durationMs", (System.nanoTime() - start) / 1_000_000);
            Files.write(new File(host.getFilesDir(), "probe-result.json").toPath(),
                result.toString(2).getBytes(StandardCharsets.UTF_8));
        } catch (Throwable error) {
            android.util.Log.e("GeckoProviderProbe", "Cannot persist result", error);
        }
    }
}

