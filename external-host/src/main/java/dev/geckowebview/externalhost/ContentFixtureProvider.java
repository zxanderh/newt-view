package dev.geckowebview.externalhost;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.regex.Pattern;

/** Token-scoped, read-only external app fixture for Android content URI tests. */
public final class ContentFixtureProvider extends ContentProvider {
    static final String AUTHORITY_SUFFIX = ".inlinefixtures";
    private static final Pattern TOKEN = Pattern.compile("[0-9a-f]{32}");
    private static final String PAGE_SUFFIX = "/page/index.html";
    private static final String IMAGE_SUFFIX = "/page/relative.png";
    private static final byte[] PNG = hex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
            + "0000000b49444154789c636000020000050001a5f645400000000049454e44ae426082");

    static String authority(String packageName) { return packageName + AUTHORITY_SUFFIX; }

    static boolean validToken(String token) { return token != null && TOKEN.matcher(token).matches(); }

    static Uri pageUri(String packageName, String token) {
        return Uri.parse("content://" + authority(packageName) + "/grant/" + token + PAGE_SUFFIX);
    }

    static Uri imageUri(String packageName, String token) {
        return Uri.parse("content://" + authority(packageName) + "/grant/" + token + IMAGE_SUFFIX);
    }

    private static byte[] hex(String value) {
        byte[] bytes = new byte[value.length() / 2];
        for (int i = 0; i < bytes.length; i++) {
            bytes[i] = (byte) Integer.parseInt(value.substring(i * 2, i * 2 + 2), 16);
        }
        return bytes;
    }

    private String allowedPath(Uri uri) {
        if (uri == null || getContext() == null || !"content".equals(uri.getScheme())
                || !authority(getContext().getPackageName()).equals(uri.getAuthority())
                || uri.getEncodedQuery() != null || uri.getEncodedFragment() != null) return null;
        String path = uri.getEncodedPath();
        if (path == null || !path.startsWith("/grant/")) return null;
        int tokenEnd = path.indexOf('/', "/grant/".length());
        if (tokenEnd < 0 || !validToken(path.substring("/grant/".length(), tokenEnd))) return null;
        String suffix = path.substring(tokenEnd);
        return PAGE_SUFFIX.equals(suffix) || IMAGE_SUFFIX.equals(suffix) ? path : null;
    }

    @Override public boolean onCreate() { return true; }

    @Override public String getType(Uri uri) {
        String path = allowedPath(uri);
        if (path == null) return null;
        return path.endsWith(PAGE_SUFFIX) ? "text/html" : "image/png";
    }

    private byte[] content(String path) {
        if (path == null) return null;
        if (path.endsWith(PAGE_SUFFIX)) {
            String html = "<!doctype html><meta charset='utf-8'>"
                + "<p id='unicode'>external content provider 世界</p>"
                + "<img id='relative' src='relative.png'>";
            return html.getBytes(StandardCharsets.UTF_8);
        }
        if (path.endsWith(IMAGE_SUFFIX)) return PNG;
        return null;
    }

    @Override public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!"r".equals(mode)) throw new FileNotFoundException("Read only");
        String path = allowedPath(uri);
        byte[] data = content(path);
        if (data == null) throw new FileNotFoundException("Unknown fixture path");
        ParcelFileDescriptor[] pipe = null;
        try {
            pipe = ParcelFileDescriptor.createPipe();
            try (ParcelFileDescriptor.AutoCloseOutputStream output =
                    new ParcelFileDescriptor.AutoCloseOutputStream(pipe[1])) {
                output.write(data);
            }
            return pipe[0];
        } catch (IOException error) {
            if (pipe != null) {
                try { pipe[0].close(); } catch (IOException closeError) { error.addSuppressed(closeError); }
            }
            throw new FileNotFoundException("Cannot open fixture path (" + error + ")");
        }
    }

    @Override public Cursor query(Uri uri, String[] projection, String selection,
            String[] selectionArgs, String sortOrder) { return null; }
    @Override public Uri insert(Uri uri, ContentValues values) { return null; }
    @Override public int delete(Uri uri, String selection, String[] selectionArgs) { return 0; }
    @Override public int update(Uri uri, ContentValues values, String selection,
            String[] selectionArgs) { return 0; }
}
