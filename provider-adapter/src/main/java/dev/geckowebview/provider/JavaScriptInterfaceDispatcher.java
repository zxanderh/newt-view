package dev.geckowebview.provider;

import android.os.Looper;
import java.lang.reflect.Array;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import org.json.JSONArray;
import org.json.JSONObject;
import org.mozilla.gecko.EventDispatcher;
import org.mozilla.gecko.util.BundleEventListener;
import org.mozilla.gecko.util.EventCallback;

/** Executes application bridge methods away from UI and Gecko threads. */
final class JavaScriptInterfaceDispatcher implements AutoCloseable {
    private final JavaScriptInterfaceRegistry registry;
    private final EventDispatcher dispatcher;
    private final ExecutorService executor = Executors.newSingleThreadExecutor(r -> new Thread(r, "JavaBridge"));
    private volatile boolean closed;
    private final BundleEventListener listener = (event, message, callback) -> {
        if (callback == null) return;
        final String payload = message.getString("payload");
        try {
            executor.execute(() -> respond(payload, callback));
        } catch (RejectedExecutionException error) {
            callback.sendError("JavaScript interface dispatcher is closed");
        }
    };
    JavaScriptInterfaceDispatcher(JavaScriptInterfaceRegistry registry, EventDispatcher dispatcher) {
        this.registry = registry; this.dispatcher = dispatcher;
        dispatcher.registerUiThreadListener(listener, JavaScriptInterfaceRegistry.CALL);
    }
    private void respond(String payload, EventCallback callback) {
        String requestId = "";
        try {
            if (closed || Looper.myLooper() == Looper.getMainLooper()) throw new IllegalStateException("Bridge worker unavailable");
            JSONObject call = new JSONObject(payload);
            requestId = call.getString("requestId");
            if (call.getInt("version") != 1 || call.optString("browsingContextId").isEmpty()
                    || call.optString("innerWindowId").isEmpty()) throw new IllegalArgumentException("Invalid bridge request");
            long generation = call.getLong("generation");
            String binding = call.getString("bindingId");
            JavaScriptInterfaceRegistry.Entry entry = registry.find(call.getString("sessionId"), generation, binding, call.getString("objectId"));
            if (entry == null) throw new IllegalStateException("Stale bridge object");
            String name = call.getString("method");
            JSONArray args = call.getJSONArray("args");
            Method method = choose(entry.methods.get(name), args.length());
            if (method == null) { callback.sendSuccess(failure(requestId, "method", "Error invoking " + name + ": Method not found")); return; }
            Object[] converted = new Object[args.length()];
            Class<?>[] types = method.getParameterTypes();
            for (int i = 0; i < converted.length; i++) converted[i] = convert(args.getJSONObject(i), types[i], call.getString("sessionId"), generation, binding);
            Object result;
            try {
                method.setAccessible(true);
                result = method.invoke(entry.object, converted);
            } catch (InvocationTargetException error) {
                callback.sendSuccess(failure(requestId, "java", "Error invoking " + name + ": Java exception was raised during method invocation"));
                return;
            }
            if (closed || registry.find(call.getString("sessionId"), generation, binding, entry.id) == null) throw new IllegalStateException("Bridge request invalidated");
            JSONObject value = encode(result, method.getReturnType(), generation, binding, entry);
            callback.sendSuccess(new JSONObject().put("version", 1).put("requestId", requestId).put("ok", true).put("value", value).toString());
        } catch (Throwable error) {
            try { callback.sendSuccess(failure(requestId, "bridge", String.valueOf(error.getMessage()))); }
            catch (Throwable ignored) { callback.sendError("Bridge dispatch failed"); }
        }
    }
    private static String failure(String id, String kind, String message) throws Exception {
        return new JSONObject().put("version", 1).put("requestId", id).put("ok", false)
            .put("error", new JSONObject().put("kind", kind).put("message", message)).toString();
    }
    private static Method choose(List<Method> methods, int count) {
        if (methods == null) return null;
        Method best = null;
        int score = Integer.MIN_VALUE;
        for (Method m : methods) {
            if (m.getParameterCount() != count) continue;
            int rank = 0;
            for (Class<?> type : m.getParameterTypes()) rank += type.isPrimitive() ? 2 : 0;
            if (best == null || rank > score) { best = m; score = rank; }
        }
        return best;
    }
    private Object convert(JSONObject arg, Class<?> type, String session, long generation, String binding) throws Exception {
        String kind = arg.getString("type");
        Object value = arg.opt("value");
        if (type == String.class) {
            if ("null".equals(kind) || "undefined".equals(kind)) return null;
            if ("string".equals(kind) || "number".equals(kind) || "boolean".equals(kind)) return String.valueOf(value);
            return null;
        }
        if (type == boolean.class || type == Boolean.class) return "boolean".equals(kind) && Boolean.TRUE.equals(value);
        if (type.isPrimitive() || Number.class.isAssignableFrom(type)) {
            double number = "number".equals(kind) && value != null ? Double.parseDouble(value.toString()) : 0;
            if (type == double.class || type == Double.class) return number;
            if (type == float.class || type == Float.class) return (float) number;
            if (type == long.class || type == Long.class) return (long) number;
            if (type == int.class || type == Integer.class) return (int) number;
            if (type == short.class || type == Short.class) return (short) number;
            if (type == byte.class || type == Byte.class) return (byte) number;
            if (type == char.class || type == Character.class) return (char) (int) number;
        }
        if (type.isArray() && "array".equals(kind)) {
            JSONArray array = arg.getJSONArray("value");
            Object result = Array.newInstance(type.getComponentType(), array.length());
            for (int i = 0; i < array.length(); i++) {
                JSONObject element = array.getJSONObject(i);
                Object converted = type.getComponentType() == String.class && !"string".equals(element.optString("type"))
                    ? null : convert(element, type.getComponentType(), session, generation, binding);
                Array.set(result, i, converted);
            }
            return result;
        }
        if ("object".equals(kind) && arg.has("objectId")) {
            JavaScriptInterfaceRegistry.Entry entry = registry.find(session, generation, binding, arg.getString("objectId"));
            if (entry != null && type.isInstance(entry.object)) return entry.object;
        }
        return null;
    }
    private JSONObject encode(Object value, Class<?> type, long generation, String binding,
            JavaScriptInterfaceRegistry.Entry caller) throws Exception {
        if (type == void.class || value == null || type.isArray()) return new JSONObject().put("type", "undefined");
        if (type == boolean.class) return new JSONObject().put("type", "boolean").put("value", value);
        if (type == String.class) return new JSONObject().put("type", "string").put("value", value);
        if (type == char.class) return new JSONObject().put("type", "number").put("value", (int) ((Character) value).charValue());
        if (type.isPrimitive() && value instanceof Number) {
            double number = ((Number) value).doubleValue();
            return new JSONObject().put("type", "number").put("value", Double.isFinite(number) ? value : String.valueOf(number));
        }
        JavaScriptInterfaceRegistry.Entry returned = registry.retainReturned(generation, binding, value, caller);
        if (returned == null) throw new IllegalStateException("Bridge session closed");
        return new JSONObject().put("type", "object").put("objectId", returned.id).put("methods", returned.descriptors()).put("lease", returned.lease);
    }
    @Override public void close() {
        closed = true;
        dispatcher.unregisterUiThreadListener(listener, JavaScriptInterfaceRegistry.CALL);
        executor.shutdown();
    }
}
