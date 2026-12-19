package com.sq5garage.companion;

import java.util.Arrays;

/** Host-JVM regression tests (no Android runtime or vehicle is required). */
public final class ObdMode01Test {
    private static int n;
    private static void yes(boolean b, String reason) {
        n++;
        if (!b) throw new AssertionError(reason);
    }
    private static void near(Double actual, double want, String reason) {
        yes(actual != null && Math.abs(actual-want) < 1e-6, reason + ": " + actual);
    }
    private static byte[] b(int... values) {
        byte[] data = new byte[values.length];
        for (int i=0;i<data.length;i++) data[i]=(byte)values[i];
        return data;
    }
    private static void failPid(int pid) {
        boolean rejected = false;
        try { ObdMode01.command(pid); } catch (IllegalArgumentException e) { rejected=true; }
        yes(rejected, "non-allowlisted PID " + pid);
    }
    public static void main(String[] args) {
        yes("010C".equals(ObdMode01.command(0x0c)), "fixed Mode01 prefix");
        yes("0163".equals(ObdMode01.command(0x63)), "fixed Mode01 torque ref");
        failPid(-1); failPid(0x100); failPid(0x09); failPid(0xA2); failPid(0x80); failPid(0x24);
        byte[] rpm=ObdMode01.payload("010C\r\n7E9 04 41 0C FF FF\r\n7E8 04 41 0C 0F A0 00 00 00\r\n", 0x0C);
        yes(Arrays.equals(rpm,b(0x0f,0xa0)),"accept exact engine response, ignore TCM and padding");
        near(ObdMode01.value(0x0C,rpm),1000,"RPM");
        yes(Arrays.equals(ObdMode01.payload("7E804410C0FA0",0x0C),rpm),"compact response");
        yes(ObdMode01.payload("41 0C 0F A0",0x0C)==null,"headerless rejected");
        yes(ObdMode01.payload("7E9 04 41 0C 0F A0",0x0C)==null,"other ECU rejected");
        yes(ObdMode01.payload("7E8 03 41 0C 0F",0x0C)==null,"bad length rejected");
        yes(ObdMode01.payload("7E8 04 41 0D 0F A0",0x0C)==null,"wrong PID rejected");
        yes(ObdMode01.payload("7E8 04 42 0C 0F A0",0x0C)==null,"wrong service rejected");
        yes(ObdMode01.payload("7E8 10 04 41 0C 00 01",0x0C)==null,"multi-frame rejected");
        yes(ObdMode01.payload("7E8 03 7F 01 12",0x0C)==null,"negative response rejected");
        yes(ObdMode01.payload("7E8 04 41 0C 0F A0\r7E8 04 41 0C 0F A1",0x0C)==null,"conflicting frames rejected");
        yes(Arrays.equals(ObdMode01.payload("7E8 04 41 0C 0F A0\r7E8 04 41 0C 0F A0",0x0C),rpm),"duplicate equal valid");
        byte[] bm=ObdMode01.payload("7E8 06 41 00 80 10 00 01 00",0);
        yes(ObdMode01.supported(0,bm,1),"bitmap top bit");
        yes(ObdMode01.supported(0,bm,0x0C),"bitmap PID 0C");
        yes(ObdMode01.supported(0,bm,0x20),"next support block");
        yes(!ObdMode01.supported(0,bm,0x0D),"unsupported speed");
        yes(!ObdMode01.supported(0,bm,0x21),"outside bitmap");
        yes(ObdMode01.supported(0x20,b(0,0,0,1),0x40),"second support range");
        near(ObdMode01.value(0x0D,b(100)),62.1371192237334,"kmh to mph");
        near(ObdMode01.value(0x05,b(100)),140,"coolant F");
        near(ObdMode01.value(0x5C,b(100)),140,"oil F");
        near(ObdMode01.value(0x06,b(128)),0,"STFT neutral");
        near(ObdMode01.value(0x07,b(136)),6.25,"LTFT");
        near(ObdMode01.value(0x04,b(255)),100,"load percent");
        near(ObdMode01.value(0x42,b(0x36,0xB0)),14,"voltage");
        near(ObdMode01.value(0x0E,b(148)),10,"timing advance");
        near(ObdMode01.value(0x52,b(255)),100,"reported alcohol");
        near(ObdMode01.value(0x5E,b(0,200)),10/3.785411784,"direct fuel rate");
        near(ObdMode01.value(0x34,b(0x80,0,0,0)),1,"wideband ratio");
        near(ObdMode01.value(0x44,b(0x60,0)),.75,"commanded ratio");
        yes("equiv_actual".equals(ObdMode01.key(0x34)),"standard ratio key");
        yes("rail_gauge".equals(ObdMode01.key(0x23)) && "rail_abs".equals(ObdMode01.key(0x59)),"separate pressure references");
        near(ObdMode01.value(0x23,b(0,100)),1000*ObdMode01.PSI_PER_KPA,"rail gauge");
        near(ObdMode01.value(0x59,b(0,100)),1000*ObdMode01.PSI_PER_KPA,"rail absolute");
        near(ObdMode01.manifoldGauge(20,14),6,"MAP relative");
        yes(ObdMode01.manifoldGauge(20,0)==null,"baro invalid");
        yes(ObdMode01.manifoldGauge(255*ObdMode01.PSI_PER_KPA,14)==null,"MAP saturation invalid derived");
        near(ObdMode01.engineTorque(100,500),500*ObdMode01.LBFT_PER_NM,"ECU torque");
        yes(ObdMode01.engineTorque(100,0)==null,"reference missing");
        yes(ObdMode01.engineTorque(130,65535)==null,"canonical torque range");
        near(ObdMode01.value(0x62,b(225)),100,"percent torque");
        near(ObdMode01.value(0x63,b(0x01,0xf4)),500,"reference torque");
        // Synthetic instrument-cluster odometer fixtures. These validate the
        // decoder and unit conversion, not compatibility with an untested car.
        near(ObdMode01.clusterOdometerMiles("77E076222B804C4B400"),
                80000000.0/1609.344, "documented cluster meter reading");
        near(ObdMode01.clusterOdometerMiles("  77e 07 62 22 b8 04 c5 00 00\r\n"),
                80019456.0/1609.344, "second fixture spaced/lower-case");
        near(ObdMode01.clusterOdometerMiles("2222B8\r77E076222B804C4B400\r\n77E076222B804C4B400"),
                80000000.0/1609.344, "exact echo and identical duplicate frame");
        yes(ObdMode01.clusterOdometerMiles("4C4B400") == null, "reject headerless data");
        yes(ObdMode01.clusterOdometerMiles("07 62 22 B8 04 C4 B4 00") == null, "reject headerless PCI");
        yes(ObdMode01.clusterOdometerMiles("7E8076222B804C4B400") == null, "wrong ECU");
        yes(ObdMode01.clusterOdometerMiles("77E076222B904C4B400") == null, "wrong DID");
        yes(ObdMode01.clusterOdometerMiles("77E076322B804C4B400") == null, "wrong service");
        yes(ObdMode01.clusterOdometerMiles("77E066222B804C4B4") == null, "wrong length");
        yes(ObdMode01.clusterOdometerMiles("77E076222B804C4B4B") == null, "truncated nibble");
        yes(ObdMode01.clusterOdometerMiles("77E076222B804C4B4CG") == null, "non-hex");
        yes(ObdMode01.clusterOdometerMiles("77E076222B804C4B40000") == null, "extra bytes");
        yes(ObdMode01.clusterOdometerMiles("77E10076222B804C4B4\r77E21BF000000000000") == null, "multi-frame not accepted");
        yes(ObdMode01.clusterOdometerMiles("77E037F2231") == null, "negative response");
        yes(ObdMode01.clusterOdometerMiles("77E037F2278\r77E076222B804C4B400") == null, "mixed negative and positive");
        yes(ObdMode01.clusterOdometerMiles("NO DATA") == null, "no-data");
        yes(ObdMode01.clusterOdometerMiles("CAN ERROR\r77E076222B804C4B400") == null, "error with otherwise positive frame");
        yes(ObdMode01.clusterOdometerMiles("77E076222B804C4B400\r77E076222B804C50000") == null, "conflicting replies");
        yes(ObdMode01.clusterOdometerMiles("77E076222B804C4B400\r7E8076222B804C4B400") == null, "mixed ECU replies");
        yes(ObdMode01.clusterOdometerMiles("77E076222B800000000") == null, "zero mileage rejected");
        yes(ObdMode01.clusterOdometerMiles("77E076222B8FFFFFFFF") == null, "unsigned sentinel rejected");
        yes(ObdMode01.clusterOdometerMiles("77E076222B880000000") == null, "implausibly large unsigned reading rejected");
        yes(ObdMode01.plausibleClusterPair(50000.0,50000.0), "equal pair");
        yes(ObdMode01.plausibleClusterPair(50000.0,50000.01), "small increasing pair");
        yes(!ObdMode01.plausibleClusterPair(50000.0,49999.9), "decreasing pair rejected");
        yes(!ObdMode01.plausibleClusterPair(50000.0,50001.0), "large inconsistent jump rejected");
        yes(!ObdMode01.plausibleClusterPair(50000.0,null), "missing corroboration rejected");
        yes(!ObdMode01.plausibleClusterPair(Double.NaN,50000.0), "non-finite rejected");
        System.out.println("Mode01 regression checks: "+n+" passed");
    }
}
