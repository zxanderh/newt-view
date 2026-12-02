package dev.geckowebview.frameworkhost;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.util.HashMap;
import java.util.Map;

/** Small, read-only same-app content fixture for local-document WebView probes. */
public final class InlineFixtureContentProvider extends ContentProvider {
    public static final String AUTHORITY = "dev.geckowebview.frameworkhost.inlinefixtures";
    public static final Uri PAGE_URI = Uri.parse("content://" + AUTHORITY + "/page/index.html");
    public static final String PAGE_PATH = "/page/index.html";
    public static final String IMAGE_PATH = "/page/relative.png";

    private static final byte[] PAGE = ("<!doctype html><meta charset='utf-8'>"
        + "<p id='unicode'>content provider 世界</p>"
        + "<img id='relative' src='relative.png'>").getBytes(java.nio.charset.StandardCharsets.UTF_8);
    // Same valid 1x1 PNG used by the stock loopback local-content fixture.
    private static final byte[] PNG = hex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
            + "0000000b49444154789c636000020000050001a5f645400000000049454e44ae426082");
    private static final Map<String, Integer> OPEN_COUNTS = new HashMap<>();

    private static byte[] hex(String value) {
        byte[] bytes = new byte[value.length() / 2];
        for (int i = 0; i < bytes.length; i++) {
            bytes[i] = (byte) Integer.parseInt(value.substring(i * 2, i * 2 + 2), 16);
        }
        return bytes;
    }

    public static synchronized void resetOpenCounts() { OPEN_COUNTS.clear(); }

    public static synchronized int getOpenCount(String path) {
        return OPEN_COUNTS.getOrDefault(path, 0);
    }

    private static String allowedPath(Uri uri) {
        if (uri == null || !"content".equals(uri.getScheme())
                || !AUTHORITY.equals(uri.getAuthority())
                || uri.getEncodedQuery() != null || uri.getEncodedFragment() != null) return null;
        String path = uri.getEncodedPath();
        return PAGE_PATH.equals(path) || IMAGE_PATH.equals(path) ? path : null;
    }

    @Override public boolean onCreate() { return true; }

    @Override public String getType(Uri uri) {
        String path = allowedPath(uri);
        if (PAGE_PATH.equals(path)) return "text/html";
        if (IMAGE_PATH.equals(path)) return "image/png";
        return null;
    }

    @Override public ParcelFileDescriptor openFile(Uri uri, String mode)
            throws FileNotFoundException {
        if (!"r".equals(mode)) throw new FileNotFoundException("Read only");
        String path = allowedPath(uri);
        byte[] data;
        if (PAGE_PATH.equals(path)) data = PAGE;
        else if (IMAGE_PATH.equals(path)) data = PNG;
        else throw new FileNotFoundException("Unknown fixture path: " + path);

        ParcelFileDescriptor[] pipe = null;
        try {
            pipe = ParcelFileDescriptor.createPipe();
            try (ParcelFileDescriptor.AutoCloseOutputStream output =
                    new ParcelFileDescriptor.AutoCloseOutputStream(pipe[1])) {
                output.write(data);
            }
        } catch (IOException error) {
            if (pipe != null) {
                try { pipe[0].close(); } catch (IOException closeError) { error.addSuppressed(closeError); }
            }
            throw new FileNotFoundException("Cannot open fixture path: " + path + " (" + error + ")");
        }
        synchronized (InlineFixtureContentProvider.class) {
            OPEN_COUNTS.put(path, OPEN_COUNTS.getOrDefault(path, 0) + 1);
        }
        return pipe[0];
    }

    @Override public Cursor query(Uri uri, String[] projection, String selection,
            String[] selectionArgs, String sortOrder) { return null; }
    @Override public Uri insert(Uri uri, ContentValues values) { return null; }
    @Override public int delete(Uri uri, String selection, String[] selectionArgs) { return 0; }
    @Override public int update(Uri uri, ContentValues values, String selection,
            String[] selectionArgs) { return 0; }
}
