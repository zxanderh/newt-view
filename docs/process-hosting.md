# Gecko child-process hosting probe

This probe targets unchanged Android clients. Gecko runtime state and app-private files stay in the client process/context; only engine code, resources and native libraries come from the provider APK.

## API 33 content-process route

GeckoView 159 normally derives child-service component names from its application context. Content processes can use `bindIsolatedService` when the manifest service has `android:isolatedProcess="true"`. The isolated bind gets a distinct process instance name, so separate content children do not share one renderer process.

For external embedding, the service still has to be declared by the provider APK. The diagnostic host has no Gecko service declarations, and the provider's stock service is private. The narrow experiment changes only `GeckoChildProcessServices$isolatedTab0` in the engine probe manifest to `exported="true"` and `externalService="true"`, preserving its upstream `isolatedProcess="true"` setting. Android requires both `exported` and `isolatedProcess` for an external service.

The patched Gecko `ServiceUtils` reads `org.mozilla.gecko.process.servicePackage` from the context `ApplicationInfo` metadata to inspect the provider's service declaration without changing `Context.getPackageName()`. The patched `ServiceAllocator` sends only content-service intents to that provider package and adds `Context.BIND_EXTERNAL_SERVICE` when the resolved service has `FLAG_EXTERNAL_SERVICE`. This flag is required by Android's service manager; merely setting `android:externalService` is insufficient. The app zygote is disabled for this API 33 experiment.

`ProviderProcessContext` combines the two contexts: host identity, host data directories, and host system services; provider class loader, resources, code paths, native library path, and child-service package. It is a process-hosting experiment, not a selectable WebView provider implementation.

## Boundaries and remaining work

This route preserves host app identity for the runtime and keeps content renderers in Android isolated processes. The renderer has no Android permissions of its own. The service remains provider-owned and only the isolated content service is eligible for external binding.

GPU, socket, RDD, utility, media and other non-content services use Gecko's ordinary private service binding path. They are deliberately not exported or made external here. If startup requires one of them, it needs a separate supported design or an engine setting with a safe in-process fallback; weakening renderer isolation is not an acceptable workaround. In particular, a successful isolated content bind alone does not prove navigation or painting can complete.

Android's external-service contract attributes the isolated child to the calling app while denying direct access to app data. The engine must still be checked for assumptions about child-process package metadata, Gecko profile paths, and IPC caller identity. The probe does not establish a production policy for access to an exported Gecko child-service binder.

The provider manifest overlay is intentionally diagnostic. A production provider must review cross-package binding exposure, service authentication, process limits, cleanup, crash recovery, profile ownership, and platform compatibility before shipping this arrangement.

## Verified experiment

The combined three-class Java patch passes both the engine control and the external-host data-page probe, including expected title and first contentful paint. External HTTP fixtures also load and report `navigator.onLine=true`. Two distinct host UIDs maintain separate localStorage and persistent cookies on one origin, including A's persistence after force-stop/relaunch around a B visit.

Held concurrent hosts have distinct isolated child PIDs/UIDs, linked to each host through ActivityManager service records and live `ps` entries. Child process names retain the provider prefix, so name prefixes alone are insufficient attribution. The read-only inspector resolves each matching service's child PID and verifies its isolated UID and recorded caller package/UID. Evidence is recorded under `artifacts/concurrent-recheck-20261031-112612/` and `artifacts/20261031-112227-882652/`.

GPU-service binding failures remain visible in scoped logs while these pages still paint. Other non-content child services, broad network policy, media, crash recovery and hostile-host behavior remain unvalidated. No native engine libraries were changed; the current experiment uses three reviewed Java overrides in the stock engine AAR.
