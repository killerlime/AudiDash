package com.sq5garage.companion;

import android.content.Context;
import android.database.Cursor;
import android.net.Uri;
import android.provider.OpenableColumns;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.util.*;
import org.json.JSONObject;

final class QueueStore {
    static final long LIMIT = 64L * 1024 * 1024;
    private final File root;
    private final File receipts;

    QueueStore(Context ctx) {
        root = new File(ctx.getFilesDir(), "queue");
        receipts = new File(ctx.getFilesDir(), "sent");
        root.mkdirs();
        receipts.mkdirs();
    }

    static String displayName(Context ctx, Uri uri) throws IOException {
        if (uri == null || !"content".equals(uri.getScheme())) throw new IOException("Only explicitly shared files are accepted.");
        String original = null;
        try (Cursor c = ctx.getContentResolver().query(uri,
                new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (c != null && c.moveToFirst()) original = c.getString(0);
        } catch (RuntimeException e) { throw new IOException("Couldn't read shared filename."); }
        if (original == null || !(original.toLowerCase(Locale.ROOT).endsWith(".brc")
                || original.toLowerCase(Locale.ROOT).endsWith(".csv"))) {
            throw new IOException("Select a Car Scanner BRC or CSV recording.");
        }
        // Keep a safe basename only; no control characters or path components.
        String name = original.replaceAll("[^a-zA-Z0-9 ._-]", "_");
        if (name.length() > 120 || name.startsWith(".") || name.trim().isEmpty()) throw new IOException("Recording filename is not supported.");
        return name;
    }

    private static String hex(byte[] value) {
        StringBuilder sb = new StringBuilder(value.length * 2);
        for (byte b : value) sb.append(String.format(Locale.ROOT, "%02x", b & 255));
        return sb.toString();
    }

    /** Copies only an explicitly granted content URI, never scans other apps. */
    synchronized boolean enqueue(Context ctx, Uri uri) throws Exception {
        String name = displayName(ctx, uri);
        if (!root.isDirectory()) throw new IOException("Queue is unavailable.");
        File stage = Files.createTempDirectory(root.toPath(), ".staging-").toFile();
        try {
            File data = new File(stage, "data.bin");
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            long length = 0;
            try (InputStream in = ctx.getContentResolver().openInputStream(uri);
                 FileOutputStream out = new FileOutputStream(data)) {
                if (in == null) throw new IOException("Shared recording is unavailable.");
                byte[] buf = new byte[64 * 1024];
                int count;
                while ((count = in.read(buf)) != -1) {
                    length += count;
                    if (length > LIMIT) throw new IOException("Maximum recording size is 64 MiB.");
                    out.write(buf, 0, count);
                    digest.update(buf, 0, count);
                }
                out.getFD().sync();
            }
            if (length == 0) throw new IOException("Recording is empty.");
            String sha = hex(digest.digest());
            File finalDir = new File(root, sha);
            if (finalDir.isDirectory() || new File(receipts, sha).isFile()) return false;

            JSONObject meta = new JSONObject();
            meta.put("name", name);
            meta.put("sha256", sha);
            meta.put("length", length);
            try (FileOutputStream out = new FileOutputStream(new File(stage, "meta.json"))) {
                out.write(meta.toString().getBytes(StandardCharsets.UTF_8));
                out.getFD().sync();
            }
            try {
                Files.move(stage.toPath(), finalDir.toPath(), StandardCopyOption.ATOMIC_MOVE);
            } catch (java.nio.file.FileAlreadyExistsException e) {
                return false;
            }
            return true;
        } finally {
            deleteFolder(stage);
        }
    }

    static final class Item {
        final File dir;
        final File data;
        final String name;
        final String hash;
        final long size;
        Item(File dir) throws Exception {
            this.dir = dir;
            data = new File(dir, "data.bin");
            JSONObject meta = new JSONObject(new String(Files.readAllBytes(
                    new File(dir, "meta.json").toPath()), StandardCharsets.UTF_8));
            name = meta.getString("name");
            hash = meta.getString("sha256");
            size = meta.getLong("length");
            if (!hash.equals(dir.getName()) || !hash.matches("[a-f0-9]{64}")
                    || !name.matches("[a-zA-Z0-9 ._-]{1,120}")
                    || !(name.toLowerCase(Locale.ROOT).endsWith(".brc") || name.toLowerCase(Locale.ROOT).endsWith(".csv"))
                    || size < 1 || size > LIMIT || data.length() != size) {
                throw new IOException("Queued file failed validation.");
            }
        }
    }

    synchronized List<Item> items() {
        ArrayList<Item> out = new ArrayList<>();
        File[] files = root.listFiles();
        if (files != null) {
            Arrays.sort(files, Comparator.comparingLong(File::lastModified));
            for (File f : files) {
                if (!f.isDirectory() || !f.getName().matches("[a-f0-9]{64}")) continue;
                try { out.add(new Item(f)); } catch (Exception ignored) { /* Preserve corrupt entries for review. */ }
            }
        }
        return out;
    }

    synchronized int count() {
        File[] fs = root.listFiles((dir, n) -> n.matches("[a-f0-9]{64}"));
        return fs == null ? 0 : fs.length;
    }

    // A backend acknowledgement is durable before queue removal. If the app
    // crashes between acknowledgement and deletion, the backend also deduplicates.
    synchronized void markSent(Item item) throws IOException {
        File marker = new File(receipts, item.hash);
        try (FileOutputStream out = new FileOutputStream(marker)) { out.write(1); out.getFD().sync(); }
        deleteFolder(item.dir);
    }

    private static void deleteFolder(File dir) {
        if (!dir.isDirectory()) return;
        File[] children = dir.listFiles();
        if (children != null) for (File file : children) file.delete();
        dir.delete();
    }
}
