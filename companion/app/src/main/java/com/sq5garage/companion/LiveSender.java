package com.sq5garage.companion;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;

import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.locks.ReentrantLock;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

/** Send immutable, ordered batches through the existing private HTTPS network policy. */
final class LiveSender {
    private static final ReentrantLock SENDER_LOCK = new ReentrantLock();
    private final Context ctx;
    private final Settings settings;
    private final AtomicBoolean stopped = new AtomicBoolean();
    private final AtomicBoolean lost = new AtomicBoolean();
    private volatile HttpsURLConnection connection;
    private String endpoint;
    // Only static phase labels and exception types/status codes are exposed.
    // Exception messages, request URLs, bodies, and response bodies may
    // contain private information and must not be put in persistent status.
    private String phase = "preparing local queue";

    private static final class HttpStatusException extends IOException {
        final int code;
        HttpStatusException(int code) { this.code = code; }
    }

    private static final class PolicyChangedException extends IOException {}

    private String safeFailure(Exception e) {
        String reason;
        if (e instanceof HttpStatusException) {
            reason = "HTTP " + ((HttpStatusException)e).code;
        } else if (e instanceof PolicyChangedException) {
            reason = "network or upload policy changed";
        } else {
            reason = e.getClass().getSimpleName();
            if (reason.isEmpty()) reason = "unexpected error";
        }
        return phase + "; " + reason;
    }

    LiveSender(Context ctx) {
        this.ctx = ctx.getApplicationContext();
        settings = new Settings(ctx);
    }

    void cancel() {
        stopped.set(true);
        HttpsURLConnection c = connection;
        if (c != null) c.disconnect();
    }

    private boolean permitted() {
        return !stopped.get() && !lost.get() && settings.enabled() && endpoint.equals(settings.url())
                && Settings.permittedNetwork(ctx, settings.allowCellular());
    }

    private void requireAllowed() throws IOException {
        if (!permitted()) throw new PolicyChangedException();
    }

    /** Attempt a bounded drain. False means wait/retry; pending data stays in SQLite. */
    boolean drain(int batchLimit) {
        if (stopped.get()) return false;
        if (!SENDER_LOCK.tryLock()) return false;
        phase = "preparing local queue";
        ConnectivityManager cm = ctx.getSystemService(ConnectivityManager.class);
        ConnectivityManager.NetworkCallback callback = new ConnectivityManager.NetworkCallback() {
            private void check() {
                if (!permitted()) {
                    lost.set(true);
                    HttpsURLConnection c = connection;
                    if (c != null) c.disconnect();
                }
            }
            @Override public void onCapabilitiesChanged(Network n, NetworkCapabilities caps) { check(); }
            @Override public void onLost(Network n) { check(); }
        };
        boolean registered = false;
        try (LiveStore q = new LiveStore(ctx)) {
            if (!settings.enabled() || settings.url().isEmpty()) {
                settings.liveUploadStatus("Live upload paused. Captured samples remain on this phone.");
                return true;
            }
            endpoint = Settings.validateUrl(settings.url());
            if (q.pendingCount(endpoint) == 0) {
                if (q.pendingCount() > 0)
                    settings.liveUploadStatus("Some live packets belong to a different saved Garage address. Retained locally.");
                return true;
            }
            lost.set(false);
            phase = "checking network policy";
            if (cm == null || !permitted()) {
                settings.liveUploadStatus("Waiting for permitted Wi-Fi or approved cellular data.");
                return false;
            }
            phase = "watching permitted network";
            cm.registerDefaultNetworkCallback(callback); registered = true;
            int sent = 0;
            while (sent < batchLimit) {
                phase = "reading queued packet";
                requireAllowed();
                LiveStore.Packet p = q.next(endpoint);
                if (p == null) break;
                send(p);
                phase = "committing acknowledgement";
                q.acknowledge(p);
                sent++;
                if (p.last) settings.liveUploadStatus("Live run finalized by Garage.");
                else settings.liveUploadStatus("Live samples acknowledged by Garage.");
            }
            phase = "checking remaining queue";
            return q.next(endpoint) == null;
        } catch (Exception e) {
            if (!stopped.get()) settings.liveUploadStatus("Live upload interrupted or rejected (" + safeFailure(e) + "). Packets retained for retry.");
            return false;
        } finally {
            HttpsURLConnection c = connection;
            if (c != null) c.disconnect();
            connection = null;
            if (registered && cm != null) try { cm.unregisterNetworkCallback(callback); } catch (RuntimeException ignored) {}
            SENDER_LOCK.unlock();
        }
    }

    /** User-initiated read-only connectivity check; never inserts telemetry. */
    static String testConnection(Context ctx) {
        LiveSender worker = new LiveSender(ctx);
        return worker.test();
    }

    private String test() {
        if (!settings.enabled() || settings.url().isEmpty())
            return "Save the Garage URL and enable automatic uploads before testing.";
        ConnectivityManager cm = ctx.getSystemService(ConnectivityManager.class);
        ConnectivityManager.NetworkCallback callback = new ConnectivityManager.NetworkCallback() {
            private void check() {
                if (!permitted()) {
                    lost.set(true);
                    HttpsURLConnection c = connection;
                    if (c != null) c.disconnect();
                }
            }
            @Override public void onCapabilitiesChanged(Network n, NetworkCapabilities caps) { check(); }
            @Override public void onLost(Network n) { check(); }
        };
        boolean registered = false;
        try {
            phase = "checking network policy";
            endpoint = Settings.validateUrl(settings.url());
            if (cm == null || !permitted()) return "Waiting for permitted Wi-Fi or approved cellular data.";
            phase = "watching permitted network";
            cm.registerDefaultNetworkCallback(callback); registered = true;
            requireAllowed();
            phase = "opening HTTPS connection";
            HttpsURLConnection https = (HttpsURLConnection) new URL(endpoint + "/api/live").openConnection(Proxy.NO_PROXY);
            connection = https;
            https.setInstanceFollowRedirects(false);
            https.setConnectTimeout(8000); https.setReadTimeout(15000);
            https.setRequestMethod("GET"); https.setRequestProperty("Accept", "application/json");
            requireAllowed();
            phase = "waiting for HTTPS response";
            int code = https.getResponseCode();
            if (code != 200) throw new HttpStatusException(code);
            phase = "reading HTTPS response";
            ByteArrayOutputStream raw = new ByteArrayOutputStream();
            try (InputStream in = https.getInputStream()) {
                byte[] buf = new byte[8192]; int n;
                while ((n = in.read(buf)) != -1) {
                    requireAllowed();
                    if (raw.size() + n > 4 * 1024 * 1024) throw new IOException("Unexpectedly large response.");
                    raw.write(buf,0,n);
                }
            }
            phase = "validating Garage response";
            JSONObject reply = new JSONObject(new String(raw.toByteArray(), StandardCharsets.UTF_8));
            if (!"sq5_live_v1".equals(reply.optString("schema"))) throw new IOException("Not a recognized Garage live endpoint.");
            return "Private Garage HTTPS connection verified. No telemetry was sent.";
        } catch (Exception e) {
            return "Garage check failed (" + safeFailure(e) + "). Confirm Tailscale, saved address, and upload policy.";
        } finally {
            HttpsURLConnection c = connection;
            if(c != null) c.disconnect();
            if(registered && cm != null) try { cm.unregisterNetworkCallback(callback); } catch (RuntimeException ignored) {}
        }
    }

    private void send(LiveStore.Packet p) throws Exception {
        phase = "checking queued packet";
        requireAllowed();
        if (!endpoint.equals(p.endpoint)) throw new IOException("Packet destination mismatch.");
        byte[] bytes = p.body.getBytes(StandardCharsets.UTF_8);
        phase = "opening HTTPS connection";
        HttpsURLConnection https = (HttpsURLConnection) new URL(endpoint + "/api/live").openConnection(Proxy.NO_PROXY);
        connection = https;
        https.setInstanceFollowRedirects(false);
        https.setConnectTimeout(6_000);
        https.setReadTimeout(p.last ? 90_000 : 10_000);
        https.setRequestMethod("POST");
        https.setDoOutput(true);
        https.setRequestProperty("Content-Type", "application/json; charset=UTF-8");
        https.setRequestProperty("Accept", "application/json");
        https.setFixedLengthStreamingMode(bytes.length);
        try {
            requireAllowed();
            phase = "opening HTTPS upload";
            try (OutputStream out = https.getOutputStream()) {
                requireAllowed();
                phase = "writing queued packet";
                out.write(bytes);
            }
            requireAllowed();
            phase = "waiting for HTTPS response";
            int code = https.getResponseCode();
            if (code != 200 && code != 201) throw new HttpStatusException(code);
            phase = "reading acknowledgement";
            ByteArrayOutputStream raw = new ByteArrayOutputStream();
            try (InputStream in = https.getInputStream()) {
                byte[] buf = new byte[4096]; int n;
                while ((n = in.read(buf)) != -1) {
                    requireAllowed();
                    if (raw.size() + n > 65536) throw new IOException("Invalid live acknowledgement.");
                    raw.write(buf, 0, n);
                }
            }
            phase = "validating acknowledgement";
            JSONObject ack = new JSONObject(new String(raw.toByteArray(), StandardCharsets.UTF_8));
            String status = ack.optString("status");
            if ((!status.equals("accepted") && !status.equals("duplicate"))
                    || !p.runId.equals(ack.optString("run_id"))
                    || ack.optLong("seq", -1) != p.seq || ack.optLong("next_seq", -1) < p.seq + 1
                    || (p.last && (!ack.optBoolean("finalized", false)
                    || ack.optLong("sample_count", -1) < 0
                    || (ack.optLong("sample_count", -1) > 0 && ack.optLong("archived_session_id", 0) <= 0)))) {
                throw new IOException("Garage did not acknowledge this exact packet/final marker.");
            }
        } finally {
            https.disconnect();
            connection = null;
        }
    }
}
