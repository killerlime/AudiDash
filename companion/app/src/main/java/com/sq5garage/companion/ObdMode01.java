package com.sq5garage.companion;

import java.util.Arrays;
import java.util.Locale;

/**
 * Fixed SAE J1979 Mode 01 decoder for 11-bit ISO 15765-4 CAN (engine ECU 7E8).
 * No arbitrary PID commands are accepted. Response lengths and origin are
 * checked before decoding; no default values are supplied for absent readings.
 *
 * References: OBD Solutions Reading Real-Time Data; SAE J1979; Elm Electronics
 * ELM327 datasheet (ATH1/CAF1 single frames); Pelican SAE J1979 implementation
 * parameter documentation. The SQ5 Car Scanner profile confirms 0134 / 0144
 * using AB/32768; preserve standard reported equivalence-ratio channels distinct
 * from the previously verified Car Scanner lambda signals until cross-check.
 */
final class ObdMode01 {
    static final double PSI_PER_KPA = .14503773773020923;
    static final double MPH_PER_KMH = .621371192237334;
    static final double LITRES_PER_US_GAL = 3.785411784;
    static final double LBFT_PER_NM = .7375621492772656;
    static final double METERS_PER_MILE = 1609.344;
    private ObdMode01() {}

    static String command(int pid) {
        if (dataLength(pid) < 1) throw new IllegalArgumentException("PID outside read-only allowlist");
        return String.format(Locale.ROOT, "01%02X", pid);
    }

    static int dataLength(int pid) {
        switch (pid) {
            // Support ranges; only query the next range if the bit is advertised.
            case 0x00: case 0x20: case 0x40: case 0x60:
                return 4;
            // Wide-band O2 B1S1: equivalence ratio + voltage/current.
            case 0x34:
                return 4;
            case 0x0C: case 0x10: case 0x23: case 0x42:
            case 0x44: case 0x59: case 0x5E: case 0x63:
                return 2;
            case 0x04: case 0x05: case 0x06: case 0x07:
            case 0x0B: case 0x0D: case 0x0E: case 0x0F:
            case 0x11: case 0x2F: case 0x33: case 0x46:
            case 0x49: case 0x52: case 0x5C: case 0x62:
                return 1;
            default:
                return -1;
        }
    }

    /**
     * Expect a CAN header and single-frame PCI length (ATH1, ATS1, CAF1).
     * Examples: 7E8 04 41 0C 0F A0 [padding], 7E8 06 41 00 xx xx xx xx.
     * Discard other ECUs, echoed commands, malformed lines, contradictory
     * repeat replies, multi-frame/negative replies and all headerless data.
     * Headerless data cannot prove engine ECU origin, so never decode it.
     */
    static byte[] payload(String reply, int pid) {
        int expected = dataLength(pid);
        if (expected < 1 || reply == null) return null;
        byte[] found = null;
        for (String line : reply.split("[\\r\\n]+")) {
            // Allow ATS0-compatible compact rendering as well as requested ATS1.
            String compact = line.trim().replace(" ", "").replace("\t", "").toUpperCase(Locale.ROOT);
            if (!compact.startsWith("7E8")) continue;
            String rest = compact.substring(3);
            if (rest.length() < 6 || rest.length() > 16 || (rest.length() & 1) != 0
                    || !rest.matches("[0-9A-F]+")) return null;
            byte[] frame = new byte[rest.length() / 2];
            for (int j = 0; j < frame.length; j++) {
                frame[j] = (byte)Integer.parseInt(rest.substring(2*j, 2*j+2), 16);
            }
            int pci = u(frame[0]);
            // Exact SAE Mode 01 single frame, declared payload only.
            if (pci != expected + 2 || frame.length < pci + 1
                    || u(frame[1]) != 0x41 || u(frame[2]) != pid) continue;
            byte[] data = Arrays.copyOfRange(frame, 3, 3 + expected);
            if (found != null && !Arrays.equals(found, data)) return null;
            found = data;
        }
        return found;
    }

    /** Fixed, separate read-only UDS cluster DID decoder (not a Mode 01 PID).
     * 2018 Audi Q5 OBDb fixture: 77E076222B806E372BF. The positive response
     * must be a complete ISO-TP single frame from 77E, with exactly four
     * unsigned big-endian meter bytes. No response without its CAN header,
     * other DID/address, negative response, extra bytes or error text is
     * permitted. The adapter's optional exact command echo is not a reply.
     */
    static Double clusterOdometerMiles(String reply) {
        if (reply == null) return null;
        Long meters = null;
        for (String line : reply.split("[\\r\\n]+")) {
            String compact = line.trim().replace(" ", "").replace("\t", "")
                    .toUpperCase(Locale.ROOT);
            if (compact.isEmpty() || "2222B8".equals(compact)) continue;
            // ID (3 hex digits) + PCI 07 + service 62 + DID 22B8 + 4 bytes.
            if (!compact.matches("77E076222B8[0-9A-F]{8}")) return null;
            long reading = Long.parseLong(compact.substring(11), 16);
            if (meters != null && meters.longValue() != reading) return null;
            meters = reading;
        }
        if (meters == null) return null;
        double miles = meters / METERS_PER_MILE;
        // Reject zero, erased/sentinel bytes and clearly impossible mileage.
        return miles >= 1 && miles <= 1_000_000 ? miles : null;
    }

    static boolean plausibleClusterPair(Double first, Double second) {
        return first != null && second != null && Double.isFinite(first) && Double.isFinite(second)
                && first >= 1 && second <= 1_000_000
                && second >= first && second - first <= .25;
    }

    static boolean supported(int base, byte[] bitmap, int pid) {
        if (bitmap == null || bitmap.length != 4 || pid <= base || pid > base + 32) return false;
        int bit = pid - base - 1;
        return (u(bitmap[bit / 8]) & (0x80 >>> (bit % 8))) != 0;
    }

    private static int u(byte b) { return b & 0xFF; }
    private static int word(byte[] b) { return 256 * u(b[0]) + u(b[1]); }
    private static double pct(int a) { return a * 100.0 / 255; }
    private static double tempF(int a) { return (a - 40) * 1.8 + 32; }

    static String key(int pid) {
        switch(pid) {
            case 0x0C: return "rpm";
            case 0x0D: return "speed";
            case 0x04: return "load";
            case 0x11: return "throttle";
            case 0x49: return "pedal";
            case 0x05: return "coolant_temp";
            case 0x0F: return "iat";
            case 0x5C: return "oil_temp";
            case 0x46: return "ambient_temp";
            case 0x06: return "stft";
            case 0x07: return "ltft";
            case 0x0B: return "map_abs";
            case 0x33: return "barometric";
            case 0x42: return "ecu_voltage";
            case 0x10: return "maf";
            case 0x2F: return "fuel_level";
            case 0x52: return "ethanol";
            case 0x5E: return "fuel_rate";
            case 0x23: return "rail_gauge";
            case 0x59: return "rail_abs";
            case 0x0E: return "ignition_timing";
            case 0x34: return "equiv_actual";
            case 0x44: return "equiv_target";
            default: return null;
        }
    }

    static Double value(int pid, byte[] b) {
        if (b == null || b.length != dataLength(pid)) return null;
        int a = u(b[0]);
        double x;
        switch (pid) {
            case 0x0C: x = word(b) / 4.0; break;
            case 0x0D: x = a * MPH_PER_KMH; break;
            case 0x04: case 0x11: case 0x49: case 0x2F: case 0x52:
                x = pct(a); break;
            case 0x05: case 0x0F: case 0x5C: case 0x46: x = tempF(a); break;
            case 0x06: case 0x07: x = (a - 128) * 100.0 / 128; break;
            case 0x0B: case 0x33: x = a * PSI_PER_KPA; break;
            case 0x42: x = word(b) / 1000.0; break;
            case 0x10: x = word(b) / 100.0; break;
            case 0x5E: x = word(b) * .05 / LITRES_PER_US_GAL; break;
            // Rail pressure with explicit pressure reference; do not conflate
            // gauge versus absolute or infer low-side pressure / target.
            case 0x23: case 0x59: x = word(b) * 10.0 * PSI_PER_KPA; break;
            case 0x0E: x = a / 2.0 - 64; break;
            case 0x34: case 0x44: x = word(b) / 32768.0; break;
            // Internal inputs used only to calculate ECU-modeled torque, not
            // directly uploaded as canonical torque values.
            case 0x62: x = a - 125.; break;
            case 0x63: x = word(b); break;
            default: return null;
        }
        return Double.isFinite(x) ? x : null;
    }

    static Double manifoldGauge(double map, double baro) {
        // BARO 0 kPa is invalid for a running vehicle on Earth; do not invent a
        // fixed atmospheric reference. At 255 kPa code saturation, retain the
        // original MAP reading without deriving an unreliable gauge estimate.
        // Distinct from Audi charge-air boost.
        if (!Double.isFinite(map) || !Double.isFinite(baro) || map < 0 || baro <= 0
                || map >= 255 * PSI_PER_KPA) return null;
        return map - baro;
    }

    static Double engineTorque(double actualPct, double referenceNm) {
        if (!Double.isFinite(actualPct) || !Double.isFinite(referenceNm)
                || referenceNm <= 0 || actualPct < -125 || actualPct > 130) return null;
        double torque = actualPct / 100.0 * referenceNm * LBFT_PER_NM;
        // Respect the bounded canonical upload range; invalid ref/torque
        // combinations must not invalidate otherwise valid batch values.
        return torque >= -2000 && torque <= 4000 ? torque : null;
    }
}
