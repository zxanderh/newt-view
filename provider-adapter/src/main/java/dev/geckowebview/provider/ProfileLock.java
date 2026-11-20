package dev.geckowebview.provider;

import android.content.Context;
import java.io.File;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.channels.OverlappingFileLockException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;

/** Holds a host-private advisory lock until the owning process exits. */
final class ProfileLock implements AutoCloseable {
    private final RandomAccessFile file;
    private final FileChannel channel;
    private final FileLock lock;

    private ProfileLock(RandomAccessFile file, FileChannel channel, FileLock lock) {
        this.file = file;
        this.channel = channel;
        this.lock = lock;
    }

    static String suffixHash(String suffix) {
        final byte[] digest;
        try {
            digest = MessageDigest.getInstance("SHA-256").digest(suffix.getBytes(StandardCharsets.UTF_8));
        } catch (NoSuchAlgorithmException error) {
            throw new IllegalStateException("SHA-256 is unavailable", error);
        }
        StringBuilder name = new StringBuilder(digest.length * 2);
        for (byte value : digest) {
            name.append(Character.forDigit((value >>> 4) & 0xf, 16));
            name.append(Character.forDigit(value & 0xf, 16));
        }
        return name.toString();
    }

    static ProfileLock acquire(Context host, String suffix) {
        File directory = host.getDir("geckoview_profile_locks", Context.MODE_PRIVATE);
        File path = new File(directory, suffix == null ? "default.lock" : "suffix-" + suffixHash(suffix) + ".lock");
        RandomAccessFile file = null;
        try {
            file = new RandomAccessFile(path, "rw");
            FileChannel channel = file.getChannel();
            FileLock lock;
            try {
                lock = channel.tryLock();
            } catch (OverlappingFileLockException error) {
                throw new IllegalStateException("Gecko profile is already in use by another runtime", error);
            }
            if (lock == null) {
                throw new IllegalStateException("Gecko profile is already in use by another process");
            }
            return new ProfileLock(file, channel, lock);
        } catch (IOException error) {
            closeQuietly(file);
            throw new IllegalStateException("Cannot acquire Gecko profile lock " + path, error);
        } catch (RuntimeException error) {
            closeQuietly(file);
            throw error;
        }
    }

    @Override
    public void close() {
        try {
            lock.release();
        } catch (IOException ignored) { }
        try {
            channel.close();
        } catch (IOException ignored) { }
        closeQuietly(file);
    }

    private static void closeQuietly(RandomAccessFile file) {
        if (file != null) {
            try {
                file.close();
            } catch (IOException ignored) { }
        }
    }
}
