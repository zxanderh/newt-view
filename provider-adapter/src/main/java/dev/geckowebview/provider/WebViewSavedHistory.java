package dev.geckowebview.provider;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.URI;
import java.net.URISyntaxException;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.util.zip.CRC32;
import org.mozilla.gecko.util.GeckoBundle;

/** Bounded versioned codec for ordinary HTTP(S) WebView history snapshots. */
final class WebViewSavedHistory {
    private static final int MAGIC = 0x47565748; // GVWH
    private static final int VERSION = 1;
    private static final int MAX_BYTES = 1024 * 1024;
    private static final int MAX_ENTRIES = 512;
    private static final int MAX_STRING_BYTES = 64 * 1024;
    private static final int CHECKSUM_BYTES = 4;

    private WebViewSavedHistory() { }

    static byte[] encode(HistorySnapshot snapshot) {
        if (snapshot == null) throw new IllegalArgumentException("Missing history snapshot");
        int count = snapshot.getSize();
        int index = snapshot.getCurrentIndex();
        validateShape(count, index);
        try {
            ByteArrayOutputStream bytes = new ByteArrayOutputStream();
            DataOutputStream out = new DataOutputStream(bytes);
            out.writeInt(MAGIC);
            out.writeInt(VERSION);
            out.writeInt(count);
            out.writeInt(index);
            for (int i = 0; i < count; i++) {
                android.webkit.WebHistoryItem item = snapshot.getItemAtIndex(i);
                if (item == null) throw new IllegalArgumentException("Missing history item");
                writeString(out, item.getUrl(), false);
                validateUrl(item.getUrl());
                writeString(out, item.getOriginalUrl(), true);
                if (item.getOriginalUrl() != null) validateUrl(item.getOriginalUrl());
                writeString(out, item.getTitle(), true);
                if (bytes.size() + CHECKSUM_BYTES > MAX_BYTES) {
                    throw new IllegalArgumentException("Saved history exceeds size limit");
                }
            }
            out.flush();
            byte[] body = bytes.toByteArray();
            if (body.length + CHECKSUM_BYTES > MAX_BYTES) {
                throw new IllegalArgumentException("Saved history exceeds size limit");
            }
            CRC32 crc = new CRC32();
            crc.update(body);
            out.writeInt((int) crc.getValue());
            out.flush();
            return bytes.toByteArray();
        } catch (IOException error) {
            throw new IllegalArgumentException("Unable to encode saved history", error);
        }
    }

    /** Returns null for malformed, unsupported, oversized, or non-HTTP(S) state. */
    static HistorySnapshot decode(byte[] encoded) {
        if (encoded == null || encoded.length < 20 || encoded.length > MAX_BYTES) return null;
        int bodyLength = encoded.length - CHECKSUM_BYTES;
        CRC32 crc = new CRC32();
        crc.update(encoded, 0, bodyLength);
        int storedCrc = ByteBuffer.wrap(encoded, bodyLength, CHECKSUM_BYTES).getInt();
        if ((int) crc.getValue() != storedCrc) return null;

        try {
            DataInputStream in = new DataInputStream(new ByteArrayInputStream(encoded, 0, bodyLength));
            if (in.readInt() != MAGIC || in.readInt() != VERSION) return null;
            int count = in.readInt();
            int index = in.readInt();
            validateShape(count, index);
            HistorySnapshot.Item[] items = new HistorySnapshot.Item[count];
            for (int i = 0; i < count; i++) {
                String url = readString(in, false);
                validateUrl(url);
                String originalUrl = readString(in, true);
                if (originalUrl != null) validateUrl(originalUrl);
                String title = readString(in, true);
                items[i] = new HistorySnapshot.Item(url, originalUrl, title);
            }
            if (in.available() != 0) return null;
            return new HistorySnapshot(index, items);
        } catch (IOException | IllegalArgumentException error) {
            return null;
        }
    }

    /** Convert a decoded snapshot to the allowlisted parent restore payload. */
    static GeckoBundle engineHistory(HistorySnapshot snapshot) {
        int count = snapshot.getSize();
        int index = snapshot.getCurrentIndex();
        GeckoBundle[] entries = new GeckoBundle[count];
        for (int i = 0; i < count; i++) {
            android.webkit.WebHistoryItem item = snapshot.getItemAtIndex(i);
            String url = item.getUrl();
            String originalUrl = item.getOriginalUrl();
            GeckoBundle entry = new GeckoBundle();
            entry.putString("url", url);
            entry.putString("title", item.getTitle());
            if (originalUrl != null) entry.putString("originalURI", originalUrl);
            entries[i] = entry;
        }
        GeckoBundle history = new GeckoBundle();
        history.putBundleArray("entries", entries);
        history.putInt("index", index + 1);
        return history;
    }

    private static void validateShape(int count, int index) {
        if (count < 0 || count > MAX_ENTRIES
                || (count == 0 ? index != -1 : index < 0 || index >= count)) {
            throw new IllegalArgumentException("Invalid history size or index");
        }
    }

    private static void validateUrl(String value) {
        if (value == null || value.isEmpty()) throw new IllegalArgumentException("Missing history URL");
        try {
            URI uri = new URI(value);
            String scheme = uri.getScheme();
            if (!uri.isAbsolute() || scheme == null
                    || !(scheme.equalsIgnoreCase("http") || scheme.equalsIgnoreCase("https"))
                    || uri.getHost() == null || uri.getHost().isEmpty()
                    || uri.getRawUserInfo() != null
                    || (uri.getPort() < -1 || uri.getPort() > 65535)) {
                throw new IllegalArgumentException("Invalid history URL");
            }
        } catch (URISyntaxException error) {
            throw new IllegalArgumentException("Invalid history URL", error);
        }
    }

    private static void writeString(DataOutputStream out, String value, boolean nullable)
            throws IOException {
        if (value == null) {
            if (!nullable) throw new IllegalArgumentException("Missing required history string");
            out.writeInt(-1);
            return;
        }
        if (value.length() > MAX_STRING_BYTES) {
            throw new IllegalArgumentException("Oversized history string");
        }
        byte[] bytes = value.getBytes(StandardCharsets.UTF_8);
        if (bytes.length > MAX_STRING_BYTES || !strictUtf8(bytes).equals(value)) {
            throw new IllegalArgumentException("Invalid or oversized history string");
        }
        out.writeInt(bytes.length);
        out.write(bytes);
    }

    private static String readString(DataInputStream in, boolean nullable) throws IOException {
        int length = in.readInt();
        if (length == -1 && nullable) return null;
        if (length < 0 || length > MAX_STRING_BYTES || length > in.available()) {
            throw new IOException("Invalid history string length");
        }
        byte[] bytes = new byte[length];
        in.readFully(bytes);
        try {
            return strictUtf8(bytes);
        } catch (IllegalArgumentException error) {
            throw new IOException("Invalid UTF-8", error);
        }
    }

    private static String strictUtf8(byte[] bytes) {
        try {
            return StandardCharsets.UTF_8.newDecoder()
                .onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT)
                .decode(ByteBuffer.wrap(bytes)).toString();
        } catch (CharacterCodingException error) {
            throw new IllegalArgumentException("Invalid UTF-8", error);
        }
    }
}
