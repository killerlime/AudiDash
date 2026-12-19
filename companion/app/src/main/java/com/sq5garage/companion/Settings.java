package com.sq5garage.companion;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import java.net.URI;
import java.util.Locale;

final class Settings {
    private static final String PREFS = "garage_private";
    private final SharedPreferences p;

    Settings(Context context) {
        p = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    String url() { return p.getString("url", ""); }
    boolean enabled() { return p.getBoolean("enabled", false); }
    boolean allowCellular() { return p.getBoolean("cellular", false); }
    String status() { return p.getString("status", "No uploads yet."); }
    void status(String msg) { p.edit().putString("status", msg).apply(); }
    String captureStatus() { return p.getString("capture_status", "No live capture yet."); }
    void captureStatus(String msg) { p.edit().putString("capture_status", msg).apply(); }
    String liveUploadStatus() { return p.getString("live_upload_status", "No live uploads yet."); }
    void liveUploadStatus(String msg) { p.edit().putString("live_upload_status", msg).apply(); }

    void save(String url, boolean enabled, boolean cellular) {
        String normalized = url.trim().isEmpty() ? "" : validateUrl(url);
        if (enabled && normalized.isEmpty()) throw new IllegalArgumentException("Enter your private Garage HTTPS URL first.");
        if (!p.edit().putString("url", normalized).putBoolean("enabled", enabled)
                .putBoolean("cellular", cellular).commit()) {
            throw new IllegalArgumentException("Could not save settings.");
        }
    }

    // Tailscale Serve (private), never Funnel. The backend must ALSO enforce
    // the user's tailnet ACL / identity. A .ts.net hostname alone is not proof
    // that the server is private.
    static String validateUrl(String value) {
        try {
            URI u = URI.create(value.trim());
            String host = u.getHost() == null ? "" : u.getHost().toLowerCase(Locale.ROOT);
            if (!"https".equalsIgnoreCase(u.getScheme()) || !host.endsWith(".ts.net")
                    || !host.matches("[a-z0-9-]+(?:\\.[a-z0-9-]+)+")
                    || u.getUserInfo() != null || u.getQuery() != null || u.getFragment() != null
                    || (u.getPort() != -1 && u.getPort() != 443)
                    || !(u.getPath().isEmpty() || u.getPath().equals("/"))) {
                throw new IllegalArgumentException();
            }
            return "https://" + host;
        } catch (RuntimeException e) {
            throw new IllegalArgumentException("Use a private Tailscale Serve address such as https://garage.tailnet-name.ts.net");
        }
    }

    static boolean permittedNetwork(Context ctx, boolean allowCellular) {
        ConnectivityManager cm = ctx.getSystemService(ConnectivityManager.class);
        if (cm == null) return false;
        Network net = cm.getActiveNetwork();
        NetworkCapabilities cap = net == null ? null : cm.getNetworkCapabilities(net);
        if (cap == null || !cap.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) return false;
        boolean wifi = cap.hasTransport(NetworkCapabilities.TRANSPORT_WIFI);
        boolean mobile = cap.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR);
        // Fail closed on ambiguous VPN-underlay or simultaneous cellular
        // transport when the user has not explicitly permitted mobile data.
        return allowCellular ? (wifi || mobile) : (wifi && !mobile);
    }
}
