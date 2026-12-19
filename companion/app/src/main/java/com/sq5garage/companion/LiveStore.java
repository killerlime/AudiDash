package com.sq5garage.companion;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;
import android.content.ContentValues;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;

/** Durable, transactional per-run outgoing telemetry journal. No device ID or location is stored. */
final class LiveStore extends SQLiteOpenHelper {
    static final long MAX_PENDING_BYTES = 128L * 1024 * 1024;
    private static final Object CAPTURE_LOCK = new Object();
    private static String activeRun;
    private final Context context;

    LiveStore(Context context) {
        super(context.getApplicationContext(), "live_queue.db", null, 1);
        this.context = context.getApplicationContext();
    }

    @Override public void onConfigure(SQLiteDatabase db) {
        db.setForeignKeyConstraintsEnabled(true);
    }

    @Override public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE runs (run_id TEXT PRIMARY KEY, endpoint TEXT NOT NULL, started_at TEXT NOT NULL, " +
                "next_seq INTEGER NOT NULL DEFAULT 0, state INTEGER NOT NULL DEFAULT 0)");
        db.execSQL("CREATE TABLE batches (run_id TEXT NOT NULL REFERENCES runs(run_id), seq INTEGER NOT NULL, " +
                "final INTEGER NOT NULL, body TEXT NOT NULL, size INTEGER NOT NULL, PRIMARY KEY(run_id,seq))");
        db.execSQL("CREATE INDEX runs_order ON runs(started_at,run_id)");
    }

    @Override public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {
        throw new IllegalStateException("Unsupported live queue migration. Existing records preserved.");
    }

    static final class Packet {
        final String runId;
        final long seq;
        final String body;
        final String endpoint;
        final boolean last;
        Packet(Cursor c) {
            runId = c.getString(0); seq = c.getLong(1); body = c.getString(2);
            endpoint = c.getString(3); last = c.getInt(4) == 1;
        }
    }

    String begin(String endpoint, String startIso) throws Exception {
        synchronized (CAPTURE_LOCK) {
            if (activeRun != null) throw new IOException("A capture is already active.");
            recoverInterruptedLocked();
            if (pendingBytes() >= MAX_PENDING_BYTES) throw new IOException("Live telemetry queue full. Upload pending data before logging again.");
            String id = UUID.randomUUID().toString();
            ContentValues cv = new ContentValues();
            cv.put("run_id", id); cv.put("endpoint", Settings.validateUrl(endpoint)); cv.put("started_at", startIso);
            getWritableDatabase().insertOrThrow("runs", null, cv);
            activeRun = id;
            return id;
        }
    }

    private long append(SQLiteDatabase db, String runId, JSONArray readings, boolean last) throws Exception {
        String start; long seq; int state;
        try (Cursor c = db.rawQuery("SELECT started_at,next_seq,state FROM runs WHERE run_id=?", new String[]{runId})) {
            if (!c.moveToFirst()) throw new IOException("Unknown live run.");
            start = c.getString(0); seq = c.getLong(1); state = c.getInt(2);
        }
        if (state != 0) throw new IOException("Run is already closed.");
        JSONObject obj = new JSONObject();
        obj.put("run_id", runId); obj.put("seq", seq); obj.put("started_at", start);
        obj.put("readings", readings); obj.put("final", last);
        String body = obj.toString();
        int size = body.getBytes(StandardCharsets.UTF_8).length;
        if (size > 64 * 1024 || readings.length() > 128) throw new IOException("Telemetry packet exceeds local bounds.");
        ContentValues packet = new ContentValues();
        packet.put("run_id", runId); packet.put("seq", seq); packet.put("body", body);
        packet.put("final", last ? 1 : 0); packet.put("size", size);
        db.insertOrThrow("batches", null, packet);
        ContentValues run = new ContentValues();
        run.put("next_seq", seq + 1);
        if (last) run.put("state", 1);
        if (db.update("runs", run, "run_id=?", new String[]{runId}) != 1) throw new IOException("Cannot update run journal.");
        return seq;
    }

    void append(String runId, JSONArray readings) throws Exception {
        if (readings.length() == 0) return;
        synchronized (CAPTURE_LOCK) {
            if (!runId.equals(activeRun)) throw new IOException("Live run is not active.");
            SQLiteDatabase db = getWritableDatabase();
            db.beginTransaction();
            try {
                append(db, runId, readings, false);
                db.setTransactionSuccessful();
            } finally { db.endTransaction(); }
        }
    }

    private void closeRun(SQLiteDatabase db, String runId) throws Exception {
        long seq; int state;
        try (Cursor c = db.rawQuery("SELECT next_seq,state FROM runs WHERE run_id=?", new String[]{runId})) {
            if (!c.moveToFirst()) return;
            seq = c.getLong(0); state = c.getInt(1);
        }
        if (state != 0) return;
        if (seq == 0) {
            // No observations exist and no packet could have been sent.
            db.delete("runs", "run_id=?", new String[]{runId});
        } else append(db, runId, new JSONArray(), true);
    }

    void finish(String runId) throws Exception {
        synchronized (CAPTURE_LOCK) {
            try {
                SQLiteDatabase db = getWritableDatabase();
                db.beginTransaction();
                try {
                    closeRun(db, runId);
                    db.setTransactionSuccessful();
                } finally { db.endTransaction(); }
            } finally {
                if (runId.equals(activeRun)) activeRun = null;
            }
        }
    }

    private void recoverInterruptedLocked() throws Exception {
        if (activeRun != null) return;
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            java.util.ArrayList<String> interrupted = new java.util.ArrayList<>();
            try (Cursor c = db.rawQuery("SELECT run_id FROM runs WHERE state=0", null)) {
                while(c.moveToNext()) interrupted.add(c.getString(0));
            }
            for (String id : interrupted) closeRun(db, id);
            db.setTransactionSuccessful();
            if (!interrupted.isEmpty()) new Settings(context).captureStatus("Previous interrupted capture recovered. No OBD connection is running.");
        } finally { db.endTransaction(); }
    }

    /** Invoked after a process restart; seals durable prior data, never restarts OBD. */
    void recoverInterrupted() throws Exception {
        synchronized (CAPTURE_LOCK) { recoverInterruptedLocked(); }
    }

    Packet next(String endpoint) {
        try (Cursor c = getReadableDatabase().rawQuery("SELECT b.run_id,b.seq,b.body,r.endpoint,b.final FROM batches b " +
                "JOIN runs r ON r.run_id=b.run_id WHERE r.endpoint=? ORDER BY r.started_at,r.run_id,b.seq LIMIT 1", new String[]{endpoint})) {
            return c.moveToFirst() ? new Packet(c) : null;
        }
    }

    void acknowledge(Packet packet) {
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            db.delete("batches", "run_id=? AND seq=?", new String[]{packet.runId, Long.toString(packet.seq)});
            // A closed run is retained until its final marker is acknowledged.
            if (packet.last) db.delete("runs", "run_id=? AND state=1 AND NOT EXISTS (SELECT 1 FROM batches WHERE run_id=?)",
                    new String[]{packet.runId, packet.runId});
            db.setTransactionSuccessful();
        } finally { db.endTransaction(); }
    }

    long pendingBytes() {
        try (Cursor c = getReadableDatabase().rawQuery("SELECT COALESCE(SUM(size),0) FROM batches", null)) {
            return c.moveToFirst() ? c.getLong(0) : 0;
        }
    }

    int pendingCount() {
        try (Cursor c = getReadableDatabase().rawQuery("SELECT COUNT(*) FROM batches", null)) {
            return c.moveToFirst() ? c.getInt(0) : 0;
        }
    }

    int pendingCount(String endpoint) {
        try (Cursor c = getReadableDatabase().rawQuery("SELECT COUNT(*) FROM batches b JOIN runs r ON r.run_id=b.run_id WHERE r.endpoint=?",
                new String[]{endpoint})) {
            return c.moveToFirst() ? c.getInt(0) : 0;
        }
    }
}
