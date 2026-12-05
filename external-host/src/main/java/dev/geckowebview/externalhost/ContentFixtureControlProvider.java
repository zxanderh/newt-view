package dev.geckowebview.externalhost;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.net.Uri;
import android.os.Binder;
import android.os.Bundle;

/** Applies exact test grants after the separate WebView app has started. */
public final class ContentFixtureControlProvider extends ContentProvider {
    @Override public boolean onCreate() { return true; }

    @Override public Bundle call(String method, String token, Bundle extras) {
        Context context = getContext();
        context.enforceCallingPermission(context.getPackageName() + ".CONTROL_CONTENT_FIXTURE",
            "Only the signed content fixture host can change grants");
        if (!ContentFixtureGrantInstrumentation.FRAMEWORK_PACKAGE.equals(getCallingPackage())) {
            throw new SecurityException("Unexpected content fixture host");
        }
        long caller = Binder.clearCallingIdentity();
        try {
            Bundle reply = new Bundle();
            reply.putString("result", ContentFixtureGrantInstrumentation.changeGrants(context, method, token).toString());
            return reply;
        } finally {
            Binder.restoreCallingIdentity(caller);
        }
    }

    @Override public String getType(Uri uri) { return null; }
    @Override public Cursor query(Uri uri, String[] projection, String selection, String[] args, String sort) { return null; }
    @Override public Uri insert(Uri uri, ContentValues values) { throw new UnsupportedOperationException(); }
    @Override public int delete(Uri uri, String selection, String[] args) { throw new UnsupportedOperationException(); }
    @Override public int update(Uri uri, ContentValues values, String selection, String[] args) { throw new UnsupportedOperationException(); }
}
