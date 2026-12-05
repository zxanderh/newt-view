package dev.geckowebview.externalhost;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/** Grants or revokes exact token fixture URIs to the framework host package. */
public final class ContentFixtureGrantInstrumentation extends Instrumentation {
    static final String FRAMEWORK_PACKAGE = "dev.geckowebview.frameworkhost";
    private static final int READ = Intent.FLAG_GRANT_READ_URI_PERMISSION;
    private Bundle arguments;

    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        arguments = args;
        start();
    }

    @Override public void onStart() {
        Bundle output = new Bundle();
        String action = arguments == null ? null : arguments.getString("action");
        String token = arguments == null ? null : arguments.getString("token");
        JSONObject result = "revoke".equals(action) ? changeGrants(getTargetContext(), action, token)
            : new JSONObject();
        output.putString("result", result.toString());
        finish("passed".equals(result.optString("status")) ? Activity.RESULT_OK : Activity.RESULT_CANCELED, output);
    }

    static JSONObject changeGrants(Context context, String action, String token) {
        JSONObject result = new JSONObject();
        boolean passed = false;
        Uri page = ContentFixtureProvider.pageUri(context.getPackageName(), token);
        Uri image = ContentFixtureProvider.imageUri(context.getPackageName(), token);
        List<Uri> granted = new ArrayList<>();
        JSONArray attempted = new JSONArray();
        JSONArray rolledBack = new JSONArray();
        String detail = null;
        try {
            require(ContentFixtureProvider.validToken(token), "Invalid fixture token");
            require("page".equals(action) || "both".equals(action) || "revoke".equals(action),
                "Invalid action");
            if ("revoke".equals(action)) {
                try {
                    revoke(context, page, attempted);
                } finally {
                    revoke(context, image, attempted);
                }
            } else {
                grant(context, page, attempted, granted);
                if ("both".equals(action)) grant(context, image, attempted, granted);
            }
            passed = true;
        } catch (Throwable error) {
            detail = android.util.Log.getStackTraceString(error);
            if (!granted.isEmpty()) {
                for (Uri uri : granted) {
                    try {
                        context.revokeUriPermission(FRAMEWORK_PACKAGE, uri, READ);
                        rolledBack.put(uri.toString());
                    } catch (Throwable ignored) { }
                }
            }
        } finally {
            try {
                result.put("action", action == null ? JSONObject.NULL : action)
                    .put("token", token == null ? JSONObject.NULL : token)
                    .put("targetPackage", FRAMEWORK_PACKAGE)
                    .put("pageUri", page.toString()).put("imageUri", image.toString())
                    .put("mode", "read").put("attempted", attempted)
                    .put("rolledBack", rolledBack).put("status", passed ? "passed" : "failed");
                if (detail != null) result.put("detail", detail);
            } catch (Exception ignored) { }
        }
        return result;
    }

    private static void grant(Context context, Uri uri, JSONArray attempted, List<Uri> granted)
            throws Exception {
        attempted.put(new JSONObject().put("operation", "grant").put("uri", uri.toString()));
        context.grantUriPermission(FRAMEWORK_PACKAGE, uri, READ);
        granted.add(uri);
    }

    private static void revoke(Context context, Uri uri, JSONArray attempted) throws Exception {
        attempted.put(new JSONObject().put("operation", "revoke").put("uri", uri.toString()));
        context.revokeUriPermission(FRAMEWORK_PACKAGE, uri, READ);
    }
}
