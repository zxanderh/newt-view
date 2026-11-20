package dev.geckowebview.provider;

import android.content.Context;
import android.content.ContextWrapper;
import android.content.pm.ApplicationInfo;
import android.content.res.AssetManager;
import android.content.res.Resources;
import android.os.Bundle;

/** Provider code/resources with the consumer's package identity and private directories. */
final class ProviderProcessContext extends ContextWrapper {
    static final String SERVICE_PACKAGE_METADATA = "org.mozilla.gecko.process.servicePackage";

    private final Context providerCode;
    private final ApplicationInfo applicationInfo;

    ProviderProcessContext(Context host, Context providerCode) {
        super(host);
        this.providerCode = providerCode;
        applicationInfo = new ApplicationInfo(host.getApplicationInfo());
        ApplicationInfo provider = providerCode.getApplicationInfo();
        applicationInfo.sourceDir = provider.sourceDir;
        applicationInfo.publicSourceDir = provider.publicSourceDir;
        applicationInfo.nativeLibraryDir = provider.nativeLibraryDir;
        applicationInfo.splitSourceDirs = provider.splitSourceDirs;
        applicationInfo.splitPublicSourceDirs = provider.splitPublicSourceDirs;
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
