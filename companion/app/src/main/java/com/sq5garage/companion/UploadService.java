package com.sq5garage.companion;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import java.util.concurrent.atomic.AtomicBoolean;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

public final class UploadService extends JobService {
    private static final int JOB = 83904;
    private volatile Run run;

    static void schedule(Context ctx) {
        Settings settings = new Settings(ctx);
        JobScheduler js = ctx.getSystemService(JobScheduler.class);
        if (js == null) return;
        if (!settings.enabled() || new QueueStore(ctx).count() == 0) {
            js.cancel(JOB);
            return;
        }
        // ANY is intentional: metered Wi-Fi is still Wi-Fi. The worker checks
        // actual active transport itself, failing closed on ambiguity.
        JobInfo info = new JobInfo.Builder(JOB, new ComponentName(ctx, UploadService.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPersisted(true)
                .setBackoffCriteria(30_000L, JobInfo.BACKOFF_POLICY_EXPONENTIAL)
                .build();
        if (js.schedule(info) == JobScheduler.RESULT_FAILURE) {
            settings.status("Android could not schedule automatic retry. Open Garage and use Retry.");
        }
    }

    @Override public boolean onStartJob(JobParameters params) {
        Run worker = new Run(params);
        run = worker;
        new Thread(worker, "garage-upload").start();
        return true;
    }

    @Override public boolean onStopJob(JobParameters params) {
        Run worker = run;
        if (worker != null) worker.stop();
        return new Settings(this).enabled();
    }

    private final class Run implements Runnable {
        private final JobParameters params;
        private final AtomicBoolean stopped = new AtomicBoolean();
        private final AtomicBoolean lostNetwork = new AtomicBoolean();
        private volatile HttpsURLConnection conn;
        private final Settings settings = new Settings(UploadService.this);
        private String endpoint;
        Run(JobParameters params) { this.params = params; }

        void stop() {
            stopped.set(true);
            HttpsURLConnection active = conn;
            if (active != null) active.disconnect();
        }

        void checkAllowed() throws IOException {
            if (stopped.get() || lostNetwork.get() || !settings.enabled()
                    || !endpoint.equals(settings.url())
                    || !Settings.permittedNetwork(UploadService.this, settings.allowCellular())) {
                throw new IOException("Upload paused by network or settings.");
            }
        }

        private void networkChanged() {
            if (!Settings.permittedNetwork(UploadService.this, settings.allowCellular())) {
                lostNetwork.set(true);
                HttpsURLConnection active = conn;
                if (active != null) active.disconnect();
            }
        }

        @Override public void run() {
            boolean retry = false;
            ConnectivityManager cm = getSystemService(ConnectivityManager.class);
            ConnectivityManager.NetworkCallback callback = new ConnectivityManager.NetworkCallback() {
                @Override public void onCapabilitiesChanged(Network network, NetworkCapabilities caps) { networkChanged(); }
                @Override public void onLost(Network network) { networkChanged(); }
            };
            boolean registered = false;
            try {
                if (!settings.enabled()) return;
                endpoint = Settings.validateUrl(settings.url());
                if (cm == null || !Settings.permittedNetwork(UploadService.this, settings.allowCellular())) {
                    settings.status("Waiting for permitted Wi-Fi or approved mobile data.");
                    retry = true;
                    return;
                }
                // Watch for network changes throughout an upload; default
                // routing is preserved so Android/Tailscale handles the path.
                cm.registerDefaultNetworkCallback(callback);
                registered = true;
                checkAllowed();

                QueueStore queue = new QueueStore(UploadService.this);
                List<QueueStore.Item> items = queue.items();
                if (items.isEmpty()) {
                    settings.status(queue.count() == 0 ? "Queue empty." : "A queued recording could not be validated; it was preserved.");
                    return;
                }
                int sent = 0;
                for (QueueStore.Item item : items) {
                    checkAllowed();
                    verifyHash(item);
                    settings.status("Uploading recording " + (sent + 1) + " of " + items.size() + "…");
                    upload(item);
                    queue.markSent(item);
                    sent++;
                }
                retry = !queue.items().isEmpty();
                settings.status(sent + " recording(s) acknowledged and archived by Garage.");
            } catch (Exception ignored) {
                retry = settings.enabled();
                settings.status("Upload paused or failed. Recording retained for retry.");
            } finally {
                HttpsURLConnection active = conn;
                if (active != null) active.disconnect();
                if (registered) {
                    try { cm.unregisterNetworkCallback(callback); } catch (RuntimeException ignored) {}
                }
                if (!stopped.get()) jobFinished(params, retry);
            }
        }

        private void verifyHash(QueueStore.Item item) throws Exception {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            try (InputStream in = new FileInputStream(item.data)) {
                byte[] b = new byte[64 * 1024];
                int n;
                while ((n = in.read(b)) != -1) {
                    checkAllowed();
                    md.update(b, 0, n);
                }
            }
            StringBuilder hash = new StringBuilder();
            for (byte b : md.digest()) hash.append(String.format(Locale.ROOT, "%02x", b & 255));
            if (!item.hash.contentEquals(hash)) throw new IOException("Recording integrity check failed.");
        }

        private void upload(QueueStore.Item item) throws Exception {
            String query = "name=" + URLEncoder.encode(item.name, "UTF-8") + "&source=android-share";
            URL url = new URL(endpoint + "/api/import?" + query);
            HttpsURLConnection https = (HttpsURLConnection) url.openConnection(Proxy.NO_PROXY);
            conn = https;
            https.setInstanceFollowRedirects(false);
            https.setConnectTimeout(20_000);
            https.setReadTimeout(60_000);
            https.setRequestMethod("POST");
            https.setDoOutput(true);
            https.setRequestProperty("Content-Type", "application/octet-stream");
            https.setRequestProperty("Accept", "application/json");
            https.setFixedLengthStreamingMode(item.size);
            try {
                checkAllowed();
                try (InputStream in = new FileInputStream(item.data);
                     OutputStream out = https.getOutputStream()) {
                    byte[] b = new byte[32 * 1024];
                    int n;
                    while ((n = in.read(b)) != -1) {
                        checkAllowed();
                        out.write(b, 0, n);
                    }
                }
                checkAllowed();
                int code = https.getResponseCode();
                if (code != 200 && code != 201) throw new IOException("Server did not acknowledge recording.");
                ByteArrayOutputStream raw = new ByteArrayOutputStream();
                try (InputStream in = https.getInputStream()) {
                    byte[] b = new byte[4096];
                    int n;
                    while ((n = in.read(b)) != -1) {
                        checkAllowed();
                        if (raw.size() + n > 65_536) throw new IOException("Invalid acknowledgement.");
                        raw.write(b, 0, n);
                    }
                }
                JSONObject ack = new JSONObject(new String(raw.toByteArray(), StandardCharsets.UTF_8));
                if (ack.optLong("session_id", 0) <= 0
                        || !Arrays.asList("duplicate", "completed", "pending_decode", "failed_decode")
                                .contains(ack.optString("status"))) {
                    throw new IOException("Server did not return Garage acknowledgement.");
                }
            } finally {
                https.disconnect();
                conn = null;
            }
        }
    }
}
