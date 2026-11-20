package dev.geckowebview.providerloader;

import android.app.Activity;
import android.content.Context;
import android.os.Bundle;
import org.json.JSONObject;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;

/**
 * Exercises provider-package class loading without creating or selecting a WebView provider.
 * This deliberately does not invoke the provider's static create method.
 */
public final class ProviderLoaderActivity extends Activity {
    public static final String DEFAULT_PROVIDER_PACKAGE = "com.android.webview";
    public static final String DEFAULT_FACTORY_CLASS =
        "com.android.webview.chromium.WebViewChromiumFactoryProviderForT";
    private static final String DELEGATE_CLASS = "android.webkit.WebViewDelegate";
    private static final String PROVIDER_INTERFACE = "android.webkit.WebViewFactoryProvider";
    private static final String FACTORY_DESCRIPTOR =
        "(Landroid/webkit/WebViewDelegate;)Landroid/webkit/WebViewFactoryProvider;";

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        JSONObject result = probe();
        try {
            Files.write(new File(getFilesDir(), "provider-loader-result.json").toPath(),
                result.toString(2).getBytes(StandardCharsets.UTF_8));
        } catch (Throwable error) {
            android.util.Log.e("ProviderLoaderProbe", "Could not write probe result", error);
        }
    }

    private JSONObject probe() {
        JSONObject result = new JSONObject();
        String providerPackage = getIntent().getStringExtra("providerPackage");
        String factoryClassName = getIntent().getStringExtra("factoryClass");
        if (providerPackage == null) providerPackage = DEFAULT_PROVIDER_PACKAGE;
        if (factoryClassName == null) factoryClassName = DEFAULT_FACTORY_CLASS;
        try {
            Context providerContext = createPackageContext(providerPackage,
                Context.CONTEXT_INCLUDE_CODE | Context.CONTEXT_IGNORE_SECURITY);
            ClassLoader providerLoader = providerContext.getClassLoader();
            ClassLoader frameworkLoader = getClassLoader();
            Class<?> delegateClass = Class.forName(DELEGATE_CLASS, false, frameworkLoader);
            Class<?> providerInterface = Class.forName(PROVIDER_INTERFACE, false, frameworkLoader);
            Class<?> factoryClass = Class.forName(factoryClassName, false, providerLoader);
            Method create = factoryClass.getMethod("create", delegateClass);
            boolean signatureMatches = create.getReturnType() == providerInterface
                && Modifier.isPublic(create.getModifiers())
                && Modifier.isStatic(create.getModifiers());
            result.put("status", signatureMatches ? "passed" : "failed")
                .put("providerPackage", providerPackage)
                .put("providerSourceDir", providerContext.getApplicationInfo().sourceDir)
                .put("factoryClass", factoryClassName)
                .put("factoryClassLoader", String.valueOf(factoryClass.getClassLoader()))
                .put("factoryMethod", "create")
                .put("factoryMethodDescriptor", FACTORY_DESCRIPTOR)
                .put("factoryMethodModifiers", Modifier.toString(create.getModifiers()))
                .put("factoryMethodReturnType", create.getReturnType().getName())
                .put("factorySignatureMatches", signatureMatches)
                .put("factoryClassInitialized", false)
                .put("factoryInvoked", false)
                .put("providerInstanceCreated", false)
                .put("nativeLibraryLoaded", false)
                .put("currentProviderQueried", false)
                .put("webViewCreated", false)
                .put("capability", "Provider APK class load and factory method linkage only; no provider invocation or selection");
        } catch (Throwable error) {
            try {
                result.put("status", "failed")
                    .put("providerPackage", providerPackage)
                    .put("factoryClass", factoryClassName)
                    .put("factoryClassInitialized", false)
                    .put("factoryInvoked", false)
                    .put("providerInstanceCreated", false)
                    .put("nativeLibraryLoaded", false)
                    .put("currentProviderQueried", false)
                    .put("webViewCreated", false)
                    .put("detail", android.util.Log.getStackTraceString(error))
                    .put("capability", "Provider APK class load and factory method linkage only; no provider invocation or selection");
            } catch (org.json.JSONException ignored) { }
        }
        return result;
    }
}
