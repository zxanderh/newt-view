package dev.geckowebview.provider;

import android.util.Base64;
import java.io.IOException;
import java.io.InputStream;
import java.util.concurrent.atomic.AtomicBoolean;
import org.mozilla.gecko.util.GeckoBundle;

/** Owns exactly one application response stream; reading is performed by a worker. */
final class SyntheticResponseStream {
    private final InputStream input;
    private final AtomicBoolean closed = new AtomicBoolean();
    private final AtomicBoolean closeScheduled = new AtomicBoolean();

    SyntheticResponseStream(InputStream input) { this.input = input; }

    GeckoBundle read(int requested) throws IOException {
        if (closed.get()) throw new IOException("Response stream closed");
        if (input == null) {
            GeckoBundle empty = new GeckoBundle(); empty.putBoolean("eof", true); return empty;
        }
        byte[] data = new byte[Math.max(1, Math.min(4096, requested))];
        int count = input.read(data);
        if (closed.get()) throw new IOException("Response stream canceled");
        if (count == 0) throw new IOException("Response stream returned zero bytes");
        GeckoBundle result = new GeckoBundle();
        result.putBoolean("eof", count < 0);
        if (count > 0) result.putString("base64", Base64.encodeToString(data, 0, count, Base64.NO_WRAP));
        return result;
    }

    boolean scheduleClose() { return closeScheduled.compareAndSet(false, true); }

    void close() throws IOException {
        if (closed.compareAndSet(false, true) && input != null) input.close();
    }
}
