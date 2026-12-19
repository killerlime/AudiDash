package com.sq5garage.companion;

import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothSocket;
import android.os.SystemClock;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Authenticated classic-Bluetooth SPP read-only OBDLink session.
 *
 * Exclusive user-selected bonded device; no discovery, remote commands, CAN
 * monitoring, ECU writes, DTC clearance or coding. Most vehicle requests
 * are allowlisted standard Mode 01 reads, addressed only to engine 7E0; only
 * engine 7E8 replies are accepted. The sole separately gated manufacturer-
 * specific read is cluster DID 22B8 (714 request / 77E response), with no UDS
 * session change, security access or write. The 2018 SQ5 profile expects ISO 15765-4
 * CAN 11-bit 500 kb/s. If that cannot be established, stop instead of probing
 * other protocols. Adapter-only initialization restores runtime defaults and
 * disables protocol-memory changes before selecting protocol 6 with ATTP6.
 *
 * connect() and poll() belong to one foreground-service worker. close() is
 * safe from another thread and interrupts blocking Bluetooth operations.
 */
final class ObdReader implements AutoCloseable {
    private static final UUID SPP = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB");
    private static final int MAX_REPLY_BYTES = 4096;
    private static final long CONNECT_TIMEOUT_MS = 10_000;
    private static final long COMMAND_TIMEOUT_MS = 1500;
    private static final long MIN_REQUEST_INTERVAL_MS = 90;
    private static final long POLL_BUDGET_MS = 1600;
    private static final long ENGINE_OFF_GRACE_MS = 30_000;
    private static final long SOURCE_PAIR_GAP_MS = 500;
    private static final int MAX_RPM_MISSES = 3;
    // Provisional read-only probe using the documented 2018 Q5 mapping and
    // synthetic response fixtures. This public build disables model-specific polling;
    // Garage's automatic mileage-update policy remains disabled until then.
    private static final boolean ENABLE_VERIFIED_CLUSTER_ODOMETER = false;
    private static final long ODOMETER_INTERVAL_MS = 5 * 60_000L;
    private static final String[] INIT = {
        "ATE0", "ATL0", "ATS1", "ATH1", "ATM0", "ATTP6", "ATCAF1",
        "ATAT1", "ATST32", "ATSH7E0"
    };
    private static final int[] SLOW = {
        0x05, 0x0F, 0x5C, 0x46, 0x06, 0x07, 0x10, 0x42, 0x2F, 0x52, 0x0E
    };

    static final class Sample {
        final String key;
        final double value;
        final long capturedAtMillis;
        final long capturedAtElapsedMillis;
        Sample(String key, double value, long wall, long monotonic) {
            this.key = key;
            this.value = value;
            capturedAtMillis = wall;
            capturedAtElapsedMillis = monotonic;
        }
    }

    private static final class Datum {
        final double value;
        final long wall;
        final long monotonic;
        Datum(double v, long w, long m) { value=v; wall=w; monotonic=m; }
        Sample sample(String key) { return new Sample(key, value, wall, monotonic); }
    }

    private final BluetoothDevice device;
    private final AtomicBoolean closed = new AtomicBoolean();
    private final ScheduledExecutorService watchdog =
        Executors.newSingleThreadScheduledExecutor(r -> {
            Thread t = new Thread(r, "garage-obd-watchdog");
            t.setDaemon(true);
            return t;
        });
    private final Object socketLock = new Object();
    private final Map<Integer, byte[]> support = new HashMap<>();
    private volatile BluetoothSocket socket;
    private InputStream input;
    private OutputStream output;
    private volatile boolean connected;
    private long lastVehicleRequest = 0;
    private long zeroRpmSince = -1;
    private long lastOdometerAttempt = -1;
    private boolean clusterOdometerSupported;
    private int rpmMisses;
    private int slowIndex;
    // Alternate optional core channels to avoid starving low-priority channels.
    private int cycle;
    private Thread workerThread;

    ObdReader(BluetoothDevice device) {
        if (device == null) throw new IllegalArgumentException("Choose a paired OBDLink first");
        this.device = device;
    }

    void connect() throws IOException {
        if (workerThread != null || closed.get()) throw new IOException("OBD session unavailable");
        workerThread = Thread.currentThread();
        try {
            if (device.getBondState() != BluetoothDevice.BOND_BONDED)
                throw new IOException("Choose an already paired OBDLink device");
            BluetoothSocket s = device.createRfcommSocketToServiceRecord(SPP);
            synchronized (socketLock) {
                if (closed.get()) { s.close(); throw new IOException("OBD connection stopped"); }
                socket = s;
            }
            ScheduledFuture<?> limit = timer(CONNECT_TIMEOUT_MS);
            try {
                s.connect();
                input = s.getInputStream();
                output = s.getOutputStream();
            } finally { limit.cancel(false); }
            checkOpen();

            // Reset only the serial adapter; never sends an ECU reset service.
            // Do not save a protocol preference in adapter nonvolatile memory.
            // Some adapters emit their initial prompt immediately after SPP
            // connect. Drain only currently available startup bytes, bounded.
            // Never send an empty ELM command (which repeats a previous request).
            SystemClock.sleep(180);
            int startupBytes = 0;
            while (input.available() > 0 && startupBytes++ < MAX_REPLY_BYTES) {
                if (input.read() < 0) throw new IOException("OBDLink disconnected");
            }
            if (startupBytes >= MAX_REPLY_BYTES) throw new IOException("Unexpected adapter startup data");
            String reset = command("ATZ", 3000);
            if (reset.trim().isEmpty() || hasFault(reset))
                throw new IOException("Adapter initialization failed");
            for (String cmd : INIT) {
                String reply = command(cmd, COMMAND_TIMEOUT_MS);
                if (hasFault(reply) || !isOk(reply))
                    throw new IOException("OBDLink adapter setup rejected");
            }

            byte[] bitmap = request(0x00);
            if (bitmap == null) throw new IOException("No verified engine ECU response; check ignition and close Car Scanner");
            support.put(0x00, bitmap);
            for (int base = 0x20; base <= 0x60; base += 0x20) {
                if (!ObdMode01.supported(base - 0x20, support.get(base - 0x20), base)) break;
                byte[] next = request(base);
                if (next == null) break;
                support.put(base, next);
            }
            if (!supports(0x0C)) throw new IOException("Engine RPM is not supported by this ECU");
            connected = true;
        } catch (SecurityException e) {
            close();
            throw new IOException("Bluetooth permission is required", e);
        } catch (IOException | RuntimeException e) {
            close();
            throw e;
        }
    }

    private boolean supports(int pid) {
        int base = ((pid - 1) / 32) * 32;
        return pid > 0 && ObdMode01.supported(base, support.get(base), pid);
    }

    private ScheduledFuture<?> timer(long timeout) throws IOException {
        checkOpen();
        try {
            return watchdog.schedule(this::close, timeout, TimeUnit.MILLISECONDS);
        } catch (RejectedExecutionException e) {
            throw new IOException("OBD connection stopped", e);
        }
    }

    private void checkOpen() throws IOException {
        if (closed.get()) throw new IOException("OBD connection closed");
    }

    private static boolean isOk(String reply) {
        for (String line : reply.split("[\\r\\n]+"))
            if ("OK".equals(line.trim().toUpperCase(Locale.ROOT))) return true;
        return false;
    }

    private static boolean hasFault(String reply) {
        String upper = reply.toUpperCase(Locale.ROOT);
        return upper.contains("CAN ERROR") || upper.contains("BUS ERROR")
            || upper.contains("BUFFER FULL") || upper.contains("UNABLE TO CONNECT")
            || upper.contains("STOPPED") || upper.contains("DATA ERROR")
            || upper.trim().equals("?") || upper.trim().equals("ERROR");
    }

    // All caller inputs are internal fixed adapter setup strings, a string
    // returned from the Mode 01 allowlist, or the sole gated read DID 2222B8.
    // No user/network text reaches here.
    private String command(String cmd, long timeoutMs) throws IOException {
        checkOpen();
        ScheduledFuture<?> limit = timer(timeoutMs);
        try {
            output.write((cmd + "\r").getBytes(StandardCharsets.US_ASCII));
            output.flush();
            ByteArrayOutputStream b = new ByteArrayOutputStream(128);
            while (b.size() < MAX_REPLY_BYTES) {
                int ch = input.read();
                if (ch == -1) throw new IOException("OBDLink disconnected");
                if (ch == '>') return new String(b.toByteArray(), StandardCharsets.US_ASCII);
                b.write(ch);
            }
            throw new IOException("OBD adapter response exceeded limit");
        } catch (IOException e) {
            close();
            throw e;
        } finally {
            limit.cancel(false);
        }
    }

    private void waitVehicleRequestInterval() throws IOException {
        checkOpen();
        // Rate-limit requests on the vehicle bus; transport may be faster but
        // this deliberately uses only moderate polling for the daily-drive view.
        long remaining = MIN_REQUEST_INTERVAL_MS - (SystemClock.elapsedRealtime() - lastVehicleRequest);
        if (remaining > 0) SystemClock.sleep(remaining);
        checkOpen();
        lastVehicleRequest = SystemClock.elapsedRealtime();
    }

    private byte[] request(int pid) throws IOException {
        waitVehicleRequestInterval();
        String reply = command(ObdMode01.command(pid), COMMAND_TIMEOUT_MS);
        if (hasFault(reply)) throw new IOException("OBDLink communication error");
        return ObdMode01.payload(reply, pid);
    }

    /** Local adapter configuration; nothing except fixed, explicitly named
     * adapter commands reaches these callers. */
    private boolean setAdapter(String cmd) throws IOException {
        String reply = command(cmd, COMMAND_TIMEOUT_MS);
        return !hasFault(reply) && isOk(reply);
    }

    private Datum readClusterOdometer() throws IOException {
        waitVehicleRequestInterval();
        String reply = command("2222B8", COMMAND_TIMEOUT_MS);
        if (hasFault(reply)) throw new IOException("OBDLink cluster communication error");
        long mono = SystemClock.elapsedRealtime(), wall = System.currentTimeMillis();
        Double miles = ObdMode01.clusterOdometerMiles(reply);
        return miles == null ? null : new Datum(miles, wall, mono);
    }

    /** One bounded two-read attempt; the second sample corroborates the
     * first rather than creating a synthetic duplicate. Restore the exact
     * original engine header and default receive filter before any further
     * Mode 01 request. Parameterless ATCRA resets STN/ELM CAN filters to their
     * runtime defaults; the engine decoder still requires CAN ID 7E8.
     * No UDS session change/wakeup/reset/security access or write is sent. */
    private boolean sampleClusterOdometer(List<Sample> out) throws IOException {
        Datum first, second;
        try {
            // Never send the DID unless both address and receive filter are
            // positively acknowledged. A rejected setup skips this optional
            // signal; a communications error/timeout closes the socket.
            if (!setAdapter("ATSH714") || !setAdapter("ATCRA77E")) return false;
            first = readClusterOdometer();
            if (first == null) return false;
            // Distinct real observations must be separated by at least
            // 0.1s; use 160ms after the first reply, not the request start.
            SystemClock.sleep(160);
            second = readClusterOdometer();
            if (second == null || !ObdMode01.plausibleClusterPair(first.value, second.value)) return false;
        } finally {
            if (!closed.get()) {
                // The restoration is mandatory even after a negative reply,
                // unsupported filter or user cancellation. If no restore is
                // possible, never continue polling on an uncertain address.
                try {
                    if (!setAdapter("ATSH7E0") || !setAdapter("ATCRA"))
                        throw new IOException("OBDLink engine addressing could not be restored");
                } catch (IOException | RuntimeException e) {
                    close();
                    throw e;
                }
            }
        }
        checkOpen();
        out.add(first.sample("odometer_mi"));
        out.add(second.sample("odometer_mi"));
        return true;
    }

    private Datum read(int pid) throws IOException {
        if (!supports(pid)) return null;
        byte[] payload = request(pid);
        long mono = SystemClock.elapsedRealtime(), wall = System.currentTimeMillis();
        Double value = ObdMode01.value(pid, payload);
        // A zero ratio is implausible for valid combustion feedback and
        // commonly signifies unavailable data; leave it absent.
        if ((pid == 0x34 || pid == 0x44) && value != null && value <= 0) return null;
        return value == null ? null : new Datum(value, wall, mono);
    }

    private boolean timeLeft(long deadline) {
        return !closed.get() && SystemClock.elapsedRealtime() + MIN_REQUEST_INTERVAL_MS < deadline;
    }

    private Datum add(List<Sample> out, int pid) throws IOException {
        Datum d = read(pid);
        if (d != null) {
            String key = ObdMode01.key(pid);
            if (key != null) out.add(d.sample(key));
        }
        return d;
    }

    private static boolean paired(Datum a, Datum b) {
        return a != null && b != null && Math.abs(a.monotonic - b.monotonic) <= SOURCE_PAIR_GAP_MS;
    }

    /**
     * One bounded sequential cycle. Fast parameters are prioritized, slow
     * parameters rotate. Each reading is stamped at receipt, not falsely
     * assigned a common instant. Never extrapolate missing parameters.
     */
    List<Sample> poll() throws IOException {
        if (!connected || Thread.currentThread() != workerThread) throw new IOException("OBD worker is not connected");
        checkOpen();
        List<Sample> out = new ArrayList<>(20);
        long deadline = SystemClock.elapsedRealtime() + POLL_BUDGET_MS;
        try {
            // Always check RPM before further traffic; after consecutive misses
            // or sustained zero RPM, disconnect to avoid keeping the ECU awake.
            Datum rpm = add(out, 0x0C);
            if (rpm == null) {
                if (++rpmMisses >= MAX_RPM_MISSES) throw new IOException("Engine ECU is no longer responding; reconnect manually");
                return out;
            }
            rpmMisses = 0;
            long now = SystemClock.elapsedRealtime();
            boolean running = rpm.value > 0;
            if (!running) {
                if (zeroRpmSince < 0) zeroRpmSince = now;
                if (now - zeroRpmSince >= ENGINE_OFF_GRACE_MS)
                    throw new IOException("Engine stopped; live logging ended");
            } else zeroRpmSince = -1;

            // Documented cluster mileage is probed once when a manually
            // initiated run first proves the engine's RPM response. Thereafter
            // only low-rate probes while running, never repeatedly while
            // parked with the engine stopped. Failed/unsupported pairs disable
            // further probes for this run. This special bounded cycle returns
            // immediately so the usual short RPM/Mode01 loop isn't starved.
            if (ENABLE_VERIFIED_CLUSTER_ODOMETER && (lastOdometerAttempt < 0
                    || (running && clusterOdometerSupported
                        && now - lastOdometerAttempt >= ODOMETER_INTERVAL_MS))) {
                lastOdometerAttempt = now;
                clusterOdometerSupported = sampleClusterOdometer(out);
                return out;
            }
            // During key-on/engine-off grace, keep polling only RPM after the
            // initial one-time odometer attempt. Don't keep the ECU awake.
            if (!running) return out;

            // Prioritize torque immediately after the RPM reply and reference
            // immediately after torque so the derived sample can be aligned.
            if (supports(0x62) && supports(0x63) && timeLeft(deadline)) {
                Datum actual = read(0x62);
                Datum ref = timeLeft(deadline) ? read(0x63) : null;
                Double torque = paired(actual, ref) ? ObdMode01.engineTorque(actual.value, ref.value) : null;
                if (torque != null)
                    out.add(new Sample("engine_torque", torque, actual.wall, actual.monotonic));
            }
            if (timeLeft(deadline)) add(out, 0x0D);
            if (timeLeft(deadline)) add(out, 0x04);
            if (timeLeft(deadline)) add(out, 0x5E);

            // Guarantee a rotating slow-channel opportunity every cycle,
            // before optional fast groups can exhaust the time budget.
            sampleSlow(out, deadline, 1);

            // Rotate paired fast groups across cycles. On a healthy connection
            // all will fit. On a slow adapter, none are indefinitely starved.
            final int first = (cycle++ & 0x7fffffff) % 4;
            for (int g = 0; g < 4 && timeLeft(deadline); g++) {
                switch ((first + g) % 4) {
                    case 0:
                        // Consecutive MAP and BARO replies; never assume fixed
                        // atmospheric pressure. SAE MAP is intake manifold
                        // pressure and can saturate at its 255 kPa range.
                        Datum baro = add(out, 0x33);
                        Datum map = timeLeft(deadline) ? add(out, 0x0B) : null;
                        Double gauge = paired(map, baro) ? ObdMode01.manifoldGauge(map.value, baro.value) : null;
                        if (gauge != null)
                            out.add(new Sample("map_gauge", gauge, map.wall, map.monotonic));
                        break;
                    case 1:
                        // Different pressure references, both may be supported.
                        if ((cycle & 1) == 0) {
                            add(out, 0x23);
                            if (timeLeft(deadline)) add(out, 0x59);
                        } else {
                            add(out, 0x59);
                            if (timeLeft(deadline)) add(out, 0x23);
                        }
                        break;
                    case 2:
                        // The 2018 SQ5's existing profile verifies AB/32768 for
                        // these two commands. Preserve their standard reported
                        // equivalence ratios until independently cross-checked.
                        add(out, 0x44);
                        if (timeLeft(deadline)) add(out, 0x34);
                        break;
                    case 3:
                        add(out, 0x49);
                        if (timeLeft(deadline)) add(out, 0x11);
                        break;
                    default: break;
                }
            }
            sampleSlow(out, deadline, 2);
            return out;
        } catch (IOException | RuntimeException e) {
            close();
            throw e;
        }
    }

    private void sampleSlow(List<Sample> out, long deadline, int max) throws IOException {
        int sent = 0, checked = 0;
        while (sent < max && checked < SLOW.length && timeLeft(deadline)) {
            int pid = SLOW[slowIndex];
            slowIndex = (slowIndex + 1) % SLOW.length;
            checked++;
            if (supports(pid)) {
                add(out, pid);
                sent++;
            }
        }
    }

    @Override public void close() {
        if (!closed.compareAndSet(false, true)) return;
        connected = false;
        BluetoothSocket active;
        synchronized (socketLock) { active = socket; socket = null; }
        if (active != null) {
            try { active.close(); } catch (IOException | RuntimeException ignored) {}
        }
        watchdog.shutdownNow();
    }
}
