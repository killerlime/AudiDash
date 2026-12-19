package com.sq5garage.companion;

import android.Manifest;
import android.app.Activity;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.content.pm.PackageManager;
import android.app.AlertDialog;
import android.content.*;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.*;
import android.view.View;
import android.widget.*;
import android.text.InputType;
import java.util.*;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class MainActivity extends Activity {
    private static final int PICK = 2309;
    private static final int LIVE_PERMISSIONS = 2310;
    private static final int BG = Color.rgb(17, 22, 28);
    private static final int TEXT = Color.rgb(234, 240, 245);
    private static final int MUTED = Color.rgb(168, 180, 192);
    private static final int RED = Color.rgb(240, 79, 84);
    private Settings settings;
    private QueueStore store;
    private LiveStore liveStore;
    private EditText url;
    private CheckBox enabled, cellular;
    private TextView count, status, liveStatus;
    private Button liveStart, liveStop;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ExecutorService copying = Executors.newSingleThreadExecutor();
    private final Runnable refresh = new Runnable() {
        @Override public void run() { refreshStatus(); handler.postDelayed(this, 2000); }
    };

    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        settings = new Settings(this);
        store = new QueueStore(this);
        liveStore = new LiveStore(this);
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(BG);
        scroll.setFillViewport(true);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(20), dp(18), dp(20), dp(18));
        scroll.addView(root, new ScrollView.LayoutParams(-1, -2));
        setContentView(scroll);
        scroll.setOnApplyWindowInsetsListener((v, insets) -> {
            // Includes system bars on Android versions enforcing edge-to-edge.
            v.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        getWindow().setStatusBarColor(BG);
        getWindow().setNavigationBarColor(BG);

        TextView title = text(root, "AUDIDASH", 28, TEXT);
        title.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        text(root, "Live telemetry & recording companion", 16, MUTED);
        space(root, 15);
        TextView liveTitle = text(root, "Live OBD recording", 20, TEXT);
        liveTitle.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        text(root, "Park before starting or stopping. Disconnect Car Scanner first, then select the paired OBDLink. Read-only data is saved on the phone and streamed when uploads are permitted.", 14, MUTED);
        liveStatus = text(root, "", 15, TEXT);
        liveStart = button(root, "Start live logging", v -> requestLiveStart());
        liveStop = button(root, "Stop live logging", v -> {
            try { LiveCaptureService.stop(this); }
            catch (RuntimeException e) { Toast.makeText(this, "Unable to send stop request. Use the logging notification.", Toast.LENGTH_LONG).show(); }
            refreshStatus();
        });
        button(root, "Test Garage connection", v -> testGarage());
        space(root, 18);
        TextView archiveTitle = text(root, "Car Scanner recordings", 20, TEXT);
        archiveTitle.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        count = text(root, "", 25, TEXT);
        count.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        status = text(root, "", 15, MUTED);
        space(root, 15);
        button(root, "Choose BRC / CSV recordings", v -> choose());
        button(root, "Retry queued uploads", v -> {
            UploadService.schedule(this);
            LiveUploadService.schedule(this, true);
            refreshStatus();
        });
        button(root, "Review queued recordings", v -> reviewQueue());
        space(root, 20);

        TextView settingsTitle = text(root, "Connection", 20, TEXT);
        settingsTitle.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        text(root, "Private Tailscale Serve URL", 14, MUTED);
        url = new EditText(this);
        url.setSingleLine(true);
        url.setTextColor(TEXT);
        url.setHintTextColor(MUTED);
        url.setHint("https://garage.tailnet.ts.net");
        url.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        url.setText(settings.url());
        root.addView(url, new LinearLayout.LayoutParams(-1, -2));
        enabled = checkbox(root, "Enable automatic uploads", settings.enabled());
        cellular = checkbox(root, "Allow cellular data (optional)", settings.allowCellular());
        button(root, "Save connection settings", v -> saveSettings());
        space(root, 12);
        text(root, "Share a recording from Car Scanner, or select an exported file above. Only files you choose enter the local queue. Uploads require a private HTTPS Garage address and an allowed network.", 14, MUTED);
        refreshStatus();
        UploadService.schedule(this);
        copying.execute(() -> {
            try (LiveStore q = new LiveStore(this)) {
                q.recoverInterrupted();
                LiveUploadService.schedule(this);
            } catch (Exception e) {
                settings.liveUploadStatus("Live queue recovery postponed. Data retained; reopen Garage to retry.");
            }
            runOnUiThread(this::refreshStatus);
        });
        if (state == null) acceptShare(getIntent());
    }

    @Override protected void onResume() {
        super.onResume();
        handler.removeCallbacks(refresh);
        handler.post(refresh);
    }

    @Override protected void onPause() {
        handler.removeCallbacks(refresh);
        super.onPause();
    }

    private TextView text(LinearLayout layout, String content, int size, int color) {
        TextView t = new TextView(this);
        t.setText(content);
        t.setTextSize(size);
        t.setTextColor(color);
        t.setPadding(0, dp(4), 0, dp(4));
        layout.addView(t, new LinearLayout.LayoutParams(-1, -2));
        return t;
    }

    private void space(LinearLayout layout, int height) {
        layout.addView(new View(this), new LinearLayout.LayoutParams(1, dp(height)));
    }

    private Button button(LinearLayout root, String label, View.OnClickListener listener) {
        Button b = new Button(this);
        b.setText(label);
        b.setTextColor(TEXT);
        b.setAllCaps(false);
        b.setTextSize(15);
        b.setBackgroundTintList(android.content.res.ColorStateList.valueOf(Color.rgb(48, 60, 70)));
        b.setOnClickListener(listener);
        root.addView(b, new LinearLayout.LayoutParams(-1, dp(54)));
        return b;
    }

    private CheckBox checkbox(LinearLayout root, String name, boolean value) {
        CheckBox c = new CheckBox(this);
        c.setText(name);
        c.setTextColor(TEXT);
        c.setChecked(value);
        c.setButtonTintList(android.content.res.ColorStateList.valueOf(RED));
        root.addView(c, new LinearLayout.LayoutParams(-1, dp(49)));
        return c;
    }

    private void refreshStatus() {
        if (count == null) return;
        count.setText(store.count() + " queued");
        status.setText((settings.enabled() ? "Automatic upload on · " : "Automatic upload off · ")
                + (settings.allowCellular() ? "Wi-Fi / cellular" : "Wi-Fi only") + "\n" + settings.status());
        if(liveStatus != null) {
            int pending = -1;
            try { pending = liveStore.pendingCount(); } catch(RuntimeException ignored) {}
            liveStatus.setText(settings.captureStatus() + "\n"
                    + (pending < 0 ? "Live queue status unavailable" : pending + " live packets pending") + " · "
                    + (settings.allowCellular() ? "Wi-Fi / cellular" : "Wi-Fi only")
                    + "\n" + settings.liveUploadStatus());
            liveStart.setEnabled(!LiveCaptureService.active());
            liveStop.setEnabled(LiveCaptureService.active());
        }
    }

    private void requestLiveStart() {
        if (LiveCaptureService.active()) return;
        if (settings.url().isEmpty()) {
            Toast.makeText(this, "Save the private Garage address in Connection first.", Toast.LENGTH_LONG).show();
            return;
        }
        List<String> missing = new ArrayList<>();
        if (Build.VERSION.SDK_INT >= 31 && checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED)
            missing.add(Manifest.permission.BLUETOOTH_CONNECT);
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            missing.add(Manifest.permission.POST_NOTIFICATIONS);
        if (!missing.isEmpty()) {
            requestPermissions(missing.toArray(new String[0]), LIVE_PERMISSIONS);
            return;
        }
        chooseAdapter();
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request != LIVE_PERMISSIONS) return;
        if (results.length != permissions.length || results.length == 0) return;
        for (int result : results) if (result != PackageManager.PERMISSION_GRANTED) {
            Toast.makeText(this, "Live capture requires Bluetooth connect and a visible stop notification. Enable permissions when parked.", Toast.LENGTH_LONG).show();
            return;
        }
        chooseAdapter();
    }

    private void chooseAdapter() {
        if (LiveCaptureService.active()) return;
        // Recheck immediately before using paired-device APIs: permission may
        // change after the initial request or while the activity was paused.
        if (Build.VERSION.SDK_INT >= 31 && checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
            Toast.makeText(this, "Bluetooth permission required. Enable it while parked.", Toast.LENGTH_LONG).show();
            return;
        }
        try {
            BluetoothManager manager = getSystemService(BluetoothManager.class);
            BluetoothAdapter adapter = manager == null ? null : manager.getAdapter();
            if (adapter == null || !adapter.isEnabled()) throw new IllegalStateException("Turn Bluetooth on and pair the OBDLink in Android Settings.");
            List<BluetoothDevice> paired = new ArrayList<>(adapter.getBondedDevices());
            if (paired.isEmpty()) throw new IllegalStateException("Pair your OBDLink adapter in Android Settings first.");
            Map<BluetoothDevice, String> names = new HashMap<>();
            for (BluetoothDevice d : paired) {
                String name = d.getName();
                names.put(d, name == null ? "" : name);
            }
            paired.sort(Comparator.comparing(d -> names.get(d).toLowerCase(Locale.ROOT)));
            CharSequence[] labels = new CharSequence[paired.size()];
            String[] addresses = new String[paired.size()];
            for (int n=0;n<paired.size();n++) {
                String name = names.get(paired.get(n));
                String addr = paired.get(n).getAddress();
                addresses[n] = addr;
                labels[n] = (name == null || name.isEmpty() ? "Paired Bluetooth device" : name)
                        + (addr == null || addr.length() < 5 ? "" : " · " + addr.substring(addr.length()-5));
            }
            new AlertDialog.Builder(this).setTitle("Choose paired OBDLink adapter")
                    .setItems(labels, (dialog, which) -> confirmLive(addresses[which], labels[which].toString()))
                    .setNegativeButton("Cancel", null).show();
        } catch (SecurityException e) {
            Toast.makeText(this, "Bluetooth permission was revoked. Enable it while parked.", Toast.LENGTH_LONG).show();
        } catch (RuntimeException e) {
            Toast.makeText(this, "Bluetooth unavailable. Check pairing and permissions while parked.", Toast.LENGTH_LONG).show();
        }
    }

    private void confirmLive(String address, String name) {
        new AlertDialog.Builder(this).setTitle("Start read-only live logging?")
                .setMessage(name + "\n\nConfirm you are parked and Car Scanner (or any other OBD app) is disconnected. This app will be the sole OBD connection. A persistent notification lets you stop logging. "
                        + (settings.enabled() ? "Data will upload using the saved Garage settings." : "Automatic upload is paused; samples will stay on this phone."))
                .setPositiveButton("Start logging", (d,w) -> {
                    try { LiveCaptureService.start(this,address); }
                    catch (RuntimeException e) { Toast.makeText(this, "Android could not start the logger. Keep the app open and try again while parked.", Toast.LENGTH_LONG).show(); }
                    refreshStatus();
                })
                .setNegativeButton("Cancel", null).show();
    }

    private void testGarage() {
        settings.liveUploadStatus("Testing private Garage connection…");
        refreshStatus();
        copying.execute(() -> {
            settings.liveUploadStatus(LiveSender.testConnection(this));
            runOnUiThread(this::refreshStatus);
        });
    }

    private void saveSettings() {
        String proposed = url.getText().toString();
        try {
            String normalized = proposed.trim().isEmpty() ? "" : Settings.validateUrl(proposed);
            if (enabled.isChecked() && normalized.isEmpty()) throw new IllegalArgumentException("Enter a private Garage HTTPS address.");
            final boolean allow = cellular.isChecked(), on = enabled.isChecked();
            if (on && (!settings.enabled() || !normalized.equals(settings.url())
                    || (allow && !settings.allowCellular()))) {
                new AlertDialog.Builder(this)
                        .setTitle("Confirm private upload destination")
                        .setMessage(normalized + "\n\nQueued records may upload automatically using "
                                + (allow ? "Wi-Fi or cellular data." : "Wi-Fi only.")
                                + "\n\nUse Tailscale Serve, not public Funnel.")
                        .setPositiveButton("Enable", (d, w) -> persist(normalized, on, allow))
                        .setNegativeButton("Cancel", null).show();
            } else {
                persist(normalized, on, allow);
            }
        } catch (IllegalArgumentException e) {
            Toast.makeText(this, e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    private void persist(String host, boolean on, boolean allow) {
        try {
            settings.save(host, on, allow);
            settings.status(on ? "Ready to retry queued recordings." : "Automatic uploads paused.");
            url.setText(settings.url());
            UploadService.schedule(this);
            LiveUploadService.schedule(this, true);
            refreshStatus();
        } catch (IllegalArgumentException e) {
            Toast.makeText(this, e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    private void reviewQueue() {
        List<QueueStore.Item> items = store.items();
        StringBuilder details = new StringBuilder();
        for (QueueStore.Item item : items) {
            if (details.length() > 10000) {
                details.append("\n…");
                break;
            }
            details.append(item.name).append("  ·  ")
                    .append(String.format(Locale.ROOT, "%.1f MiB", item.size / 1048576.0)).append("\n");
        }
        if (items.size() < store.count()) details.append("\nOne or more files failed validation and remain stored locally.");
        new AlertDialog.Builder(this).setTitle("Queued recordings")
                .setMessage(details.length() == 0 ? "No recordings waiting to upload." : details.toString())
                .setPositiveButton("Close", null).show();
    }

    private void choose() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        i.setType("*/*");
        i.addCategory(Intent.CATEGORY_OPENABLE);
        i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        startActivityForResult(i, PICK);
    }

    @Override protected void onActivityResult(int request, int result, Intent intent) {
        super.onActivityResult(request, result, intent);
        if (request == PICK && result == RESULT_OK && intent != null) {
            List<Uri> uris = uris(intent);
            confirm(uris);
        }
    }

    private void acceptShare(Intent intent) {
        if (Intent.ACTION_SEND.equals(intent.getAction()) || Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction())) {
            confirm(uris(intent));
        }
    }

    @SuppressWarnings("deprecation")
    private List<Uri> uris(Intent i) {
        LinkedHashSet<Uri> out = new LinkedHashSet<>();
        if (i.getData() != null) out.add(i.getData());
        try {
            if (Intent.ACTION_SEND_MULTIPLE.equals(i.getAction())) {
                ArrayList<?> many = i.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
                if (many != null) for (Object item : many) if (item instanceof Uri) out.add((Uri) item);
            } else {
                Object one = i.getParcelableExtra(Intent.EXTRA_STREAM);
                if (one instanceof Uri) out.add((Uri) one);
            }
        } catch (RuntimeException ignored) { /* Untrusted share extras; keep valid ClipData only. */ }
        ClipData clip = i.getClipData();
        if (clip != null) {
            for (int n = 0; n < clip.getItemCount(); n++) {
                Uri uri = clip.getItemAt(n).getUri();
                if (uri != null) out.add(uri);
            }
        }
        List<Uri> result = new ArrayList<>();
        for (Uri uri : out) if ("content".equals(uri.getScheme())) result.add(uri);
        return result;
    }

    private void confirm(List<Uri> uris) {
        if (uris.isEmpty()) {
            Toast.makeText(this, "No shared recording files were found.", Toast.LENGTH_LONG).show();
            return;
        }
        if (uris.size() > 100) {
            Toast.makeText(this, "Choose 100 recordings or fewer at a time.", Toast.LENGTH_LONG).show();
            return;
        }
        StringBuilder names = new StringBuilder();
        List<Uri> accepted = new ArrayList<>();
        for (Uri uri : uris) {
            try {
                String name = QueueStore.displayName(this, uri);
                if (accepted.size() < 5) names.append("\n").append(name);
                accepted.add(uri);
            } catch (Exception ignored) {}
        }
        if (accepted.isEmpty()) {
            Toast.makeText(this, "Select Car Scanner .brc or .csv files.", Toast.LENGTH_LONG).show();
            return;
        }
        if (accepted.size() > 5) names.append("\n+").append(accepted.size() - 5).append(" more");
        new AlertDialog.Builder(this).setTitle("Queue " + accepted.size() + " recording(s)?")
                .setMessage("Copy only these selected files into the private Garage queue:" + names
                        + "\n\nIf automatic uploads are enabled, they will be sent when the permitted network is available.")
                .setPositiveButton("Queue recordings", (d, w) -> copy(accepted))
                .setNegativeButton("Cancel", null).show();
    }

    private void copy(List<Uri> selected) {
        settings.status("Copying selected recordings into the local queue…");
        refreshStatus();
        copying.execute(() -> {
            int added = 0, duplicate = 0, failed = 0;
            for (Uri uri : selected) {
                try {
                    if (store.enqueue(this, uri)) added++; else duplicate++;
                } catch (Exception e) { failed++; }
            }
            final String message = "Added " + added + ", already queued/sent " + duplicate + ", unable to copy " + failed + ".";
            settings.status(message);
            UploadService.schedule(this);
            runOnUiThread(this::refreshStatus);
        });
    }

    @Override protected void onDestroy() {
        handler.removeCallbacks(refresh);
        count = null;
        liveStatus = null;
        if (liveStore != null) liveStore.close();
        copying.shutdown();
        super.onDestroy();
    }
}
