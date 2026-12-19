package com.sq5garage.companion;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.os.SystemClock;
import java.io.IOException;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.List;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.Locale;
import java.util.TimeZone;
import java.util.concurrent.atomic.AtomicBoolean;
import org.json.JSONArray;
import org.json.JSONObject;

/** Manual, read-only live OBD recorder. Only this foreground service owns the adapter. */
public final class LiveCaptureService extends Service {
    static final String START = "com.sq5garage.companion.LIVE_START";
    static final String STOP = "com.sq5garage.companion.LIVE_STOP";
    static final String DEVICE = "device";
    private static final String CHANNEL = "garage_live";
    private static final int NOTE = 83906;
    private static final long MAX_CAPTURE_MS = 8L * 60 * 60 * 1000;
    private static volatile boolean active;
    private final AtomicBoolean stopping = new AtomicBoolean();
    private volatile ObdReader reader;
    private volatile LiveSender sender;
    private volatile boolean captureDone;
    private volatile Thread worker;
    private long lastNotification;
    private PowerManager.WakeLock wakeLock;

    static boolean active() { return active; }

    static void start(Context c, String address) {
        Intent intent = new Intent(c, LiveCaptureService.class).setAction(START).putExtra(DEVICE,address);
        c.startForegroundService(intent);
    }

    static void stop(Context c) {
        c.startService(new Intent(c, LiveCaptureService.class).setAction(STOP));
    }

    @Override public IBinder onBind(Intent i) { return null; }

    @Override public void onCreate() {
        super.onCreate();
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm != null) {
            NotificationChannel channel = new NotificationChannel(CHANNEL, "Live OBD logging", NotificationManager.IMPORTANCE_LOW);
            channel.setDescription("Visible whenever AudiDash is reading the OBD adapter.");
            nm.createNotificationChannel(channel);
        }
    }

    private Notification notification(String text) {
        PendingIntent open = PendingIntent.getActivity(this, NOTE, new Intent(this, MainActivity.class),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        PendingIntent stop = PendingIntent.getService(this, NOTE + 1, new Intent(this, LiveCaptureService.class).setAction(STOP),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this, CHANNEL).setSmallIcon(android.R.drawable.stat_notify_sync)
                .setContentTitle("AudiDash · Live recording").setContentText(text)
                .setOnlyAlertOnce(true).setOngoing(true).setContentIntent(open)
                .addAction(new Notification.Action.Builder(android.R.drawable.ic_media_pause, "Stop logging", stop).build())
                .build();
    }

    private void showProgress(String message) {
        long time = SystemClock.elapsedRealtime();
        if (time - lastNotification < 4000) return;
        lastNotification = time;
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm != null) nm.notify(NOTE, notification(message));
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? null : intent.getAction();
        if (STOP.equals(action)) {
            requestStop();
            if (!active) stopSelf();
            return START_NOT_STICKY;
        }
        if (!START.equals(action)) { if (!active) stopSelf(); return START_NOT_STICKY; }
        if (active) return START_NOT_STICKY;
        Settings settings = new Settings(this);
        if (Build.VERSION.SDK_INT >= 31 && checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED
                || Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            settings.captureStatus("Bluetooth and notification permissions required. Start from the app when parked.");
            stopSelf(); return START_NOT_STICKY;
        }
        final String address = intent.getStringExtra(DEVICE);
        final String endpoint = settings.url();
        if (endpoint.isEmpty() || address == null || !BluetoothAdapter.checkBluetoothAddress(address)) {
            settings.captureStatus("Choose a paired adapter and save your private Garage URL first.");
            stopSelf(); return START_NOT_STICKY;
        }
        try {
            if (Build.VERSION.SDK_INT >= 29)
                startForeground(NOTE, notification("Connecting to paired OBD adapter…"), ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE);
            else startForeground(NOTE, notification("Connecting to paired OBD adapter…"));
        } catch (RuntimeException e) {
            settings.captureStatus("Android prevented foreground recording. Start again while parked from the app.");
            stopSelf(); return START_NOT_STICKY;
        }

        stopping.set(false); captureDone = false; active = true;
        settings.captureStatus("Connecting to the OBD adapter. Close Car Scanner if it is connected.");
        try {
            PowerManager power = getSystemService(PowerManager.class);
            if (power != null) {
                wakeLock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "AudiDash:LiveCapture");
                wakeLock.acquire(MAX_CAPTURE_MS + 120_000);
            }
        } catch (RuntimeException ignored) { /* Foreground capture may continue while awake. */ }
        worker = new Thread(() -> capture(address, endpoint), "garage-obd-readonly");
        worker.start();
        return START_NOT_STICKY;
    }

    private void requestStop() {
        stopping.set(true);
        ObdReader r = reader;
        if (r != null) new Thread(r::close, "garage-obd-stop").start();
    }

    private static String isoUtc() {
        SimpleDateFormat f = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.US);
        f.setTimeZone(TimeZone.getTimeZone("UTC"));
        return f.format(new Date());
    }

    private void capture(String address, String endpoint) {
        Settings settings = new Settings(this);
        String run = null;
        int batches = 0, samples = 0;
        String outcome = "Capture stopped.";
        Thread uploadThread = null;
        LiveStore q = null;
        try {
            q = new LiveStore(this);
            if (q.pendingBytes() >= LiveStore.MAX_PENDING_BYTES)
                throw new IOException("Local telemetry queue full.");
            // Check again on the worker immediately before using Bluetooth APIs.
            // The foreground-service start check is not sufficient if permission
            // was revoked between starting the service and entering this worker.
            if (Build.VERSION.SDK_INT >= 31 && checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED)
                throw new SecurityException("Bluetooth connect permission revoked");
            BluetoothManager manager = getSystemService(BluetoothManager.class);
            BluetoothAdapter adapter = manager == null ? null : manager.getAdapter();
            if (adapter == null || !adapter.isEnabled()) throw new IOException("Bluetooth disabled.");
            BluetoothDevice selected = null;
            for (BluetoothDevice d : adapter.getBondedDevices()) {
                if (address.equals(d.getAddress())) { selected = d; break; }
            }
            if (selected == null) throw new IOException("Selected adapter no longer paired.");
            if (stopping.get()) return;
            ObdReader obd = new ObdReader(selected);
            reader = obd;
            if (stopping.get()) return;
            obd.connect();
            if (stopping.get()) return;
            long base = SystemClock.elapsedRealtime();
            run = q.begin(endpoint, isoUtc());
            final LiveSender uploader = new LiveSender(this);
            sender = uploader;
            uploadThread = new Thread(() -> {
                while (!captureDone) {
                    uploader.drain(16);
                    if (!captureDone) SystemClock.sleep(2000);
                }
                // Try the final marker after capture has been durably sealed.
                uploader.drain(32);
            }, "garage-live-stream");
            uploadThread.start();
            double lastElapsed = -1;
            int emptyCycles = 0;
            while (!stopping.get()) {
                long now = SystemClock.elapsedRealtime();
                if (now - base >= MAX_CAPTURE_MS || batches >= 20_000 || samples >= 400_000) {
                    outcome = "Capture reached its per-run limit. Start another session when parked.";
                    break;
                }
                if (q.pendingBytes() >= LiveStore.MAX_PENDING_BYTES) {
                    outcome = "Local telemetry queue full. Saved data retained. Upload before another capture.";
                    break;
                }
                List<ObdReader.Sample> cycle = new ArrayList<>(obd.poll());
                cycle.sort(Comparator.comparingLong(s -> s.capturedAtElapsedMillis));
                JSONArray readings = new JSONArray();
                for (ObdReader.Sample sample : cycle) {
                    double elapsed = (sample.capturedAtElapsedMillis - base) / 1000.0;
                    if (!Double.isFinite(sample.value) || elapsed < 0 || elapsed < lastElapsed || elapsed >= 12 * 3600)
                        continue;
                    JSONObject values = new JSONObject().put(sample.key, sample.value);
                    readings.put(new JSONObject().put("elapsed_s", elapsed).put("values", values));
                    lastElapsed = elapsed;
                    if (readings.length() == 128) {
                        q.append(run, readings); batches++; samples += readings.length();
                        readings = new JSONArray();
                    }
                }
                if (readings.length() > 0) {
                    q.append(run, readings); batches++; samples += readings.length(); emptyCycles = 0;
                } else if (++emptyCycles >= 8) {
                    outcome = "No supported readings. Capture stopped; check ignition and adapter connection while parked.";
                    break;
                }
                if (batches == 1) {
                    // Persistent job remains available even if Android later kills this process.
                    LiveUploadService.schedule(this);
                }
                settings.captureStatus("Recording · " + samples + " readings stored locally.");
                showProgress(samples + " readings · tap to view or Stop logging");
                // Avoid a tight loop if the adapter answers instantly; timestamp each real response.
                if (!stopping.get()) SystemClock.sleep(Math.max(50, 900 - (SystemClock.elapsedRealtime() - now)));
            }
        } catch (SecurityException e) {
            outcome = "Bluetooth permission lost. Capture ended and saved packets retained.";
        } catch (Exception e) {
            if (!stopping.get()) outcome = "Capture ended (adapter disconnected, unsupported response, or local storage/permission issue). Saved packets retained. Restart manually when parked.";
        } finally {
            ObdReader obd = reader;
            if (obd != null) obd.close();
            reader = null;
            if (run != null && q != null) try { q.finish(run); }
            catch (Exception e) {
                outcome = "Capture stopped, but final marker could not yet be written. Saved packets remain; reopen Garage to retry recovery.";
            }
            if (q != null) try { q.close(); } catch (RuntimeException ignored) {}
            captureDone = true;
            if (uploadThread != null) try { uploadThread.join(5000); } catch (InterruptedException ignored) { Thread.currentThread().interrupt(); }
            LiveSender uploader = sender;
            if (uploader != null) uploader.cancel();
            sender = null;
            settings.captureStatus(outcome + " " + samples + " readings stored during capture.");
            // Retain and retry any backlog/final marker independent of Bluetooth.
            releaseWake();
            new android.os.Handler(getMainLooper()).post(() -> {
                active = false;
                LiveUploadService.schedule(this, true);
                stopForeground(STOP_FOREGROUND_REMOVE);
                stopSelf();
            });
        }
    }

    private void releaseWake() {
        PowerManager.WakeLock lock = wakeLock;
        if (lock != null && lock.isHeld()) try { lock.release(); } catch (RuntimeException ignored) {}
        wakeLock = null;
    }

    @Override public void onDestroy() {
        requestStop();
        // Worker's finally block seals the run, or the next process recovers it.
        releaseWake();
        super.onDestroy();
    }
}
