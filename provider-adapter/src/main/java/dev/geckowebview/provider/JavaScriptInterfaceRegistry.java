package dev.geckowebview.provider;

import android.content.Context;
import android.os.Handler;
import android.webkit.JavascriptInterface;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;
import org.mozilla.gecko.EventDispatcher;
import org.mozilla.gecko.util.GeckoBundle;
import org.mozilla.gecko.util.BundleEventListener;
import org.mozilla.geckoview.GeckoSession;

/** Per-WebView bridge registrations and generation-scoped strong object references. */
final class JavaScriptInterfaceRegistry implements AutoCloseable {
    static final String UPDATE = "GeckoView:JavaBridge:Update";
    static final String CALL = "GeckoView:JavaBridge:Call";
    static final class Entry {
        final String id;
        final Object object;
        long lease;
        final Map<String, List<Method>> methods;
        Entry(String id, Object object, Map<String, List<Method>> methods) {
            this.id = id; this.object = object; this.methods = methods;
        }
        JSONArray descriptors() throws Exception {
            JSONArray names = new JSONArray();
            for (String name : methods.keySet()) names.put(new JSONObject().put("name", name));
            return names;
        }
    }
    private final boolean requireAnnotation;
    private final String sessionId = UUID.randomUUID().toString();
    private final EventDispatcher dispatcher;
    private final JavaScriptInterfaceDispatcher calls;
    private final Map<String, Entry> registrations = new LinkedHashMap<>();
    private final Map<Long, Map<String, Entry>> generations = new LinkedHashMap<>();
    private final Map<String, Long> bindings = new LinkedHashMap<>();
    private final Map<String, Map<String, Entry>> returned = new LinkedHashMap<>();
    private final BundleEventListener lifecycle = (event, message, callback) -> {
        try {
            JSONObject payload = new JSONObject(message.getString("payload"));
            synchronized (this) {
                if (this.closed || payload.getInt("version") != 1 || !sessionId.equals(payload.getString("sessionId"))) return;
                long id = payload.getLong("generation");
                if (event.endsWith(":Bind")) {
                    if (!generations.containsKey(id)) throw new IllegalStateException("Binding unknown bridge generation");
                    String binding = payload.getString("bindingId");
                    Long previous = bindings.put(binding, id);
                    if (previous != null && previous != id) throw new IllegalStateException("Bridge binding reused");
                    returned.computeIfAbsent(binding, ignored -> new LinkedHashMap<>());
                } else if (event.endsWith(":ReleaseObject")) {
                    String binding = payload.getString("bindingId");
                    if (Long.valueOf(id).equals(bindings.get(binding))) {
                        Map<String, Entry> entries = returned.get(binding);
                        String objectId = payload.getString("objectId");
                        Entry entry = entries == null ? null : entries.get(objectId);
                        if (entry != null && entry.lease == payload.getLong("lease")) entries.remove(objectId);
                    }
                } else if (event.endsWith(":Release")) {
                    String binding = payload.getString("bindingId");
                    if (Long.valueOf(id).equals(bindings.get(binding))) {
                        bindings.remove(binding);
                        returned.remove(binding);
                    }
                } else if (event.endsWith(":Retire")) {
                    if (id != this.generation && !bindings.containsValue(id)) generations.remove(id);
                }
            }
            if (callback != null) callback.sendSuccess(null);
        } catch (Throwable error) {
            android.util.Log.e("JavaScriptInterface", "Invalid actor lifecycle event", error);
            if (callback != null) callback.sendError(error.toString());
        }
    };
    private long generation;
    private boolean closed;

    JavaScriptInterfaceRegistry(Context context, GeckoSession session, Handler handler) {
        requireAnnotation = context.getApplicationInfo().targetSdkVersion >= 17;
        try {
            Method method = GeckoSession.class.getDeclaredMethod("getWebViewEventDispatcher");
            method.setAccessible(true);
            dispatcher = (EventDispatcher) method.invoke(session);
        } catch (ReflectiveOperationException error) {
            throw new IllegalStateException("GeckoView Java bridge dispatcher is unavailable", error);
        }
        dispatcher.registerUiThreadListener(lifecycle, "GeckoView:JavaBridge:Bind", "GeckoView:JavaBridge:Release", "GeckoView:JavaBridge:ReleaseObject", "GeckoView:JavaBridge:Retire");
        calls = new JavaScriptInterfaceDispatcher(this, dispatcher);
        synchronized (this) { publish(); }
    }
    synchronized void add(Object object, String name) {
        ensureOpen();
        if (object == null || name == null) return;
        registrations.put(name, entry(object));
        publish();
    }
    synchronized void remove(String name) {
        ensureOpen();
        if (name != null && registrations.remove(name) != null) publish();
    }
    private void ensureOpen() { if (closed) throw new IllegalStateException("JavaScript interface registry closed"); }
    private Entry entry(Object object) {
        Map<String, List<Method>> names = new LinkedHashMap<>();
        for (Method method : object.getClass().getMethods()) {
            if (!Modifier.isPublic(method.getModifiers()) || method.isSynthetic() || method.isBridge()) continue;
            if (requireAnnotation && !method.isAnnotationPresent(JavascriptInterface.class)) continue;
            names.computeIfAbsent(method.getName(), ignored -> new ArrayList<>()).add(method);
        }
        for (List<Method> methods : names.values()) methods.sort((left, right) -> left.toString().compareTo(right.toString()));
        return new Entry(UUID.randomUUID().toString(), object, Collections.unmodifiableMap(names));
    }
    private void publish() {
        try {
            long next = ++generation;
            Map<String, Entry> retained = new LinkedHashMap<>();
            JSONArray interfaces = new JSONArray();
            for (Map.Entry<String, Entry> item : registrations.entrySet()) {
                Entry entry = item.getValue(); retained.put(entry.id, entry);
                interfaces.put(new JSONObject().put("name", item.getKey()).put("objectId", entry.id).put("methods", entry.descriptors()));
            }
            generations.put(next, retained);
            JSONObject snapshot = new JSONObject().put("version", 1).put("sessionId", sessionId)
                .put("generation", next).put("interfaces", interfaces);
            GeckoBundle bundle = new GeckoBundle(); bundle.putString("payload", snapshot.toString());
            dispatcher.dispatch(UPDATE, bundle);
        } catch (Exception error) { throw new IllegalStateException("Cannot publish bridge registrations", error); }
    }
    synchronized Entry find(String requestedSession, long requestedGeneration, String binding, String id) {
        if (closed || !sessionId.equals(requestedSession) || !Long.valueOf(requestedGeneration).equals(bindings.get(binding))) return null;
        Map<String, Entry> entries = generations.get(requestedGeneration);
        Entry registered = entries == null ? null : entries.get(id);
        Map<String, Entry> transientEntries = returned.get(binding);
        return registered != null ? registered : transientEntries == null ? null : transientEntries.get(id);
    }
    synchronized Entry retainReturned(long requestedGeneration, String binding, Object object, Entry caller) {
        if (closed || !Long.valueOf(requestedGeneration).equals(bindings.get(binding))) return null;
        if (caller.object == object) {
            if (returned.get(binding).get(caller.id) == caller) caller.lease++;
            return caller;
        }
        for (Entry existing : generations.get(requestedGeneration).values()) if (existing.object == object) return existing;
        for (Entry existing : returned.get(binding).values()) {
            if (existing.object == object) { existing.lease++; return existing; }
        }
        Entry entry = entry(object);
        entry.lease = 1;
        returned.get(binding).put(entry.id, entry);
        return entry;
    }
    @Override public synchronized void close() {
        if (closed) return;
        closed = true;
        calls.close();
        dispatcher.unregisterUiThreadListener(lifecycle, "GeckoView:JavaBridge:Bind", "GeckoView:JavaBridge:Release", "GeckoView:JavaBridge:ReleaseObject", "GeckoView:JavaBridge:Retire");
        registrations.clear(); generations.clear(); bindings.clear(); returned.clear();
    }
}
