package dev.geckowebview.provider;

import android.app.Activity;
import android.app.Application;
import android.content.Context;
import android.os.Bundle;
import android.util.Log;
import java.io.File;
import java.util.Objects;
import org.mozilla.geckoview.GeckoRuntime;
import org.mozilla.geckoview.GeckoRuntimeSettings;

/** Owns the one GeckoRuntime and provider-backed Context for this consumer process. */
public final class GeckoRuntimeHost {
    public static final String PROVIDER_PACKAGE = "com.android.webview";

    private static GeckoRuntime runtime;
    private static Context runtimeContext;
    private static Context providerCodeContext;
    private static String ownerPackage;
    private static boolean remoteDebuggingEnabled;
    private static boolean suffixConfigured;
    private static String dataDirectorySuffix;
    private static ProfileLock profileLock;
    private static boolean runtimeCreationAttempted;

    private GeckoRuntimeHost() { }

    /** Capture the framework-selected suffix before creating the process runtime. */
    public static synchronized void configureDataDirectorySuffix(String suffix) {
        if (runtime != null && (!suffixConfigured || !Objects.equals(dataDirectorySuffix, suffix))) {
            throw new IllegalStateException("GeckoRuntime data directory is already configured");
        }
        dataDirectorySuffix = suffix;
        suffixConfigured = true;
    }

    public static synchronized GeckoRuntime getRuntime(Context hostContext) {
        ensureRuntime(hostContext);
        return runtime;
    }

    public static synchronized Context getRuntimeContext(Context hostContext) {
        ensureRuntime(hostContext);
        return runtimeContext;
    }

    /** Provider resources with the current Activity as base for GeckoView UI integration. */
    public static synchronized Context getViewContext(Context activityContext) {
        ensureRuntime(activityContext);
        return new ProviderProcessContext(activityContext, providerCodeContext);
    }

    public static synchronized void setRemoteDebuggingEnabled(boolean enabled) {
        remoteDebuggingEnabled = enabled;
        if (runtime != null) {
            runtime.getSettings().setRemoteDebuggingEnabled(enabled);
        }
    }

    private static File profileDirectory(Context host, String suffix) {
        File profile = new File(host.getDir("geckoview_profiles", Context.MODE_PRIVATE),
            ProfileLock.suffixHash(suffix));
        if (!profile.isDirectory() && !profile.mkdirs() && !profile.isDirectory()) {
            throw new IllegalStateException("Cannot create Gecko profile directory " + profile);
        }
        return profile;
    }

    private static void ensureRuntime(Context requestedContext) {
        if (requestedContext == null) {
            throw new IllegalArgumentException("hostContext must not be null");
        }
        Context host = requestedContext.getApplicationContext();
        if (host == null) {
            if (requestedContext instanceof Activity) {
                throw new IllegalStateException("Activity has no application context");
            }
            host = requestedContext;
        }
        String packageName = host.getPackageName();
        if (runtime != null) {
            if (!packageName.equals(ownerPackage)) {
                throw new IllegalStateException("GeckoRuntime already belongs to " + ownerPackage);
            }
            return;
        }
        if (runtimeCreationAttempted) {
            throw new IllegalStateException("GeckoRuntime creation was already attempted in this process");
        }
        profileLock = ProfileLock.acquire(host, dataDirectorySuffix);
        try {
            providerCodeContext = host.createPackageContext(
                PROVIDER_PACKAGE,
                Context.CONTEXT_INCLUDE_CODE | Context.CONTEXT_IGNORE_SECURITY);
            runtimeContext = new ProviderProcessContext(host, providerCodeContext);
            GeckoRuntimeSettings.Builder settingsBuilder = new GeckoRuntimeSettings.Builder()
                .isolatedProcessEnabled(true)
                .appZygoteProcessEnabled(false)
                .remoteDebuggingEnabled(remoteDebuggingEnabled);
            File profile = null;
            if (dataDirectorySuffix != null) {
                profile = profileDirectory(host, dataDirectorySuffix);
            }
            // JavaScript embedding overrides keep Gecko's upstream build ID. Purge compiled
            // startup scripts so a provider update cannot run a cached, older protocol module.
            settingsBuilder.arguments(profile == null
                ? new String[] {"-purgecaches"}
                : new String[] {"-purgecaches", "-profile", profile.getAbsolutePath()});
            // Only the provider-owned app-private profile tree may opt into the
            // native local-lock fast path. Unpatched engines ignore this value.
            String privateRoot = host.getApplicationInfo().dataDir;
            if (privateRoot != null && privateRoot.startsWith("/")) {
                Bundle environment = new Bundle();
                environment.putString("env0", "MOZ_WEBVIEW_PRIVATE_PROFILE_ROOT=" + privateRoot);
                settingsBuilder.extras(environment);
            }
            GeckoRuntimeSettings settings = settingsBuilder.build();
            // Once creation is entered Gecko may have started even if create throws.
            runtimeCreationAttempted = true;
            runtime = GeckoRuntime.createForWebViewProvider(runtimeContext, settings);
            ownerPackage = packageName;
            if (host instanceof Application) {
                ProcessLifecycleBridge.attach((Application) host, runtime);
            } else {
                Log.w("GeckoRuntimeHost", "Application context unavailable; process lifecycle unknown");
            }
            Log.i("GeckoRuntimeHost", "Profile: "
                + (profile == null ? "default" : profile.getAbsolutePath()));
        } catch (RuntimeException | Error error) {
            if (!runtimeCreationAttempted) {
                profileLock.close();
                profileLock = null;
            }
            runtime = null;
            runtimeContext = null;
            providerCodeContext = null;
            ownerPackage = null;
            throw error;
        } catch (Exception error) {
            if (!runtimeCreationAttempted) {
                profileLock.close();
                profileLock = null;
            }
            runtimeContext = null;
            providerCodeContext = null;
            throw new IllegalStateException("Cannot load Gecko provider package " + PROVIDER_PACKAGE, error);
        }
    }
}
