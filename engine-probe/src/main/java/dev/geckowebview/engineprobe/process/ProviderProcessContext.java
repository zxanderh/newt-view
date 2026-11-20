package dev.geckowebview.engineprobe.process;

import android.content.Context;
import android.content.ContextWrapper;
import android.content.pm.ApplicationInfo;
import android.content.res.AssetManager;
import android.content.res.Resources;
import android.os.Bundle;

/**
 * Context used by Gecko when engine code is loaded from a provider APK inside a consumer app.
 * Host identity, data directories and Android services come from {@code host}; code/resources and
 * the Gecko package metadata come from {@code providerCode}.
 */
public final class ProviderProcessContext extends ContextWrapper {
    public static final String SERVICE_PACKAGE_METADATA =
        "org.mozilla.gecko.process.servicePackage";

    private final Context providerCode;
    private final ApplicationInfo applicationInfo;

    public ProviderProcessContext(Context host, Context providerCode) {
        super(host);
        this.providerCode = providerCode;
        this.applicationInfo = new ApplicationInfo(host.getApplicationInfo());

        final ApplicationInfo providerInfo = providerCode.getApplicationInfo();
        applicationInfo.sourceDir = providerInfo.sourceDir;
        applicationInfo.publicSourceDir = providerInfo.publicSourceDir;
        applicationInfo.nativeLibraryDir = providerInfo.nativeLibraryDir;
        applicationInfo.splitSourceDirs = providerInfo.splitSourceDirs;
        applicationInfo.splitPublicSourceDirs = providerInfo.splitPublicSourceDirs;
        applicationInfo.metaData = applicationInfo.metaData == null
            ? new Bundle() : new Bundle(applicationInfo.metaData);
        applicationInfo.metaData.putString(SERVICE_PACKAGE_METADATA, providerCode.getPackageName());
    }

    @Override public Context getApplicationContext() { return this; }
    @Override public ClassLoader getClassLoader() { return providerCode.getClassLoader(); }
    @Override public Resources getResources() { return providerCode.getResources(); }
    @Override public AssetManager getAssets() { return providerCode.getAssets(); }
    @Override public ApplicationInfo getApplicationInfo() { return applicationInfo; }
    @Override public String getPackageCodePath() { return applicationInfo.sourceDir; }
    @Override public String getPackageResourcePath() { return applicationInfo.publicSourceDir; }
}
