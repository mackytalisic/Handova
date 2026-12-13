package com.handova.android;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/** Everything PasSend keeps on the phone: senders, shares, settings and the transfer history. */
final class Store {
    private Store() {}

    static final int DEFAULT_PORT = 8765;

    static SharedPreferences prefs(Context c) {
        return c.getApplicationContext().getSharedPreferences("handova", 0);
    }

    // ------------------------------------------------------------------ senders (Receive)
    static class Sender {
        String name = "", host = "", port = "8765", pin = "";
        /** "http" for an ip:port sender on the local network, "https" for a public link (Cloudflare). */
        String scheme = "http";
        /** End-to-end key (base64url) of a public link: it comes only from the link's #key= fragment. "" for LAN senders. */
        String key = "";

        Sender() {}

        Sender(String name, String host, String port, String pin) {
            this(name, host, port, pin, "http");
        }

        Sender(String name, String host, String port, String pin, String scheme) {
            this.name = name == null || name.trim().isEmpty() ? host : name.trim();
            this.host = host;
            this.scheme = "https".equalsIgnoreCase(scheme) ? "https" : "http";
            this.port = port == null || port.isEmpty() ? (secure() ? "443" : Integer.toString(DEFAULT_PORT)) : port;
            this.pin = pin;
        }

        boolean secure() {
            return "https".equals(scheme);
        }

        int portNumber() {
            try {
                return Integer.parseInt(port.trim());
            } catch (Exception e) {
                return secure() ? 443 : DEFAULT_PORT;
            }
        }

        /** How the sender is typed and shown: ip:port, or the https link for a public link. */
        String address() {
            if (secure()) return "https://" + host + (portNumber() == 443 ? "" : ":" + portNumber());
            return host + ":" + port;
        }

        /** Base URL without a trailing slash, e.g. http://192.168.1.5:8765 or https://name.trycloudflare.com */
        String baseUrl() {
            return address().startsWith("http") ? address() : "http://" + address();
        }

        /** Value of the HTTP Host header. */
        String hostHeader() {
            boolean defaultPort = secure() ? portNumber() == 443 : portNumber() == 80;
            return defaultPort ? host : host + ":" + portNumber();
        }

        boolean same(Sender o) {
            return host.equalsIgnoreCase(o.host) && portNumber() == o.portNumber() && secure() == o.secure();
        }
    }

    static ArrayList<Sender> senders(Context c) {
        ArrayList<Sender> out = new ArrayList<>();
        try {
            JSONArray a = new JSONArray(prefs(c).getString("senders", "[]"));
            for (int i = 0; i < a.length(); i++) {
                JSONObject o = a.getJSONObject(i);
                String host = o.optString("host");
                if (host.isEmpty()) continue;
                String scheme = o.optString("scheme", "http");
                Sender sd = new Sender(o.optString("name"), host, o.optString("port", "https".equals(scheme) ? "443" : "8765"),
                        o.optString("pin"), scheme);
                sd.key = o.optString("key", "");
                out.add(sd);
            }
        } catch (Exception ignored) {
        }
        return out;
    }

    static void saveSenders(Context c, List<Sender> list) {
        try {
            JSONArray a = new JSONArray();
            for (Sender s : list) {
                a.put(new JSONObject().put("name", s.name).put("host", s.host).put("port", s.port).put("pin", s.pin)
                        .put("scheme", s.scheme).put("key", s.key));
            }
            prefs(c).edit().putString("senders", a.toString()).apply();
        } catch (Exception ignored) {
        }
    }

    // ------------------------------------------------------------------ shares (Send)
    static class Item {
        Uri uri;
        String name;
        boolean dir;

        Item(Uri uri, String name, boolean dir) {
            this.uri = uri;
            this.name = name;
            this.dir = dir;
        }
    }

    static class Share {
        String id, name, pin, port;
        /** Also make a free public https link (Cloudflare) when sharing starts. */
        boolean publicLink;
        final ArrayList<Item> items = new ArrayList<>();

        Share(String id, String name, String pin, String port) {
            this.id = id;
            this.name = name;
            this.pin = pin;
            this.port = port;
        }

        int portNumber() {
            try {
                return Integer.parseInt(port.trim());
            } catch (Exception e) {
                return -1;
            }
        }

        boolean has(Uri u) {
            for (Item i : items) if (i.uri.equals(u)) return true;
            return false;
        }
    }

    static String newId() {
        return Long.toHexString(System.nanoTime()) + Integer.toHexString(new SecureRandom().nextInt(0xffff));
    }

    static ArrayList<Share> shares(Context c) {
        ArrayList<Share> out = new ArrayList<>();
        SharedPreferences p = prefs(c);
        try {
            if (p.contains("shares2")) {
                JSONArray a = new JSONArray(p.getString("shares2", "[]"));
                for (int i = 0; i < a.length(); i++) {
                    JSONObject o = a.getJSONObject(i);
                    Share s = new Share(o.optString("id", newId()), o.optString("name", "Share " + (i + 1)),
                            o.optString("pin"), o.optString("port", Integer.toString(DEFAULT_PORT + i)));
                    JSONArray items = o.optJSONArray("items");
                    if (items != null) {
                        for (int j = 0; j < items.length(); j++) {
                            JSONObject it = items.getJSONObject(j);
                            s.items.add(new Item(Uri.parse(it.getString("uri")), it.optString("name", "item"), it.optBoolean("dir")));
                        }
                    }
                    s.publicLink = o.optBoolean("publicLink", false);
                    out.add(s);
                }
            } else if (p.contains("phone_shares")) {                      // migrate the first app version
                JSONArray a = new JSONArray(p.getString("phone_shares", "[]"));
                for (int i = 0; i < a.length(); i++) {
                    JSONObject o = a.getJSONObject(i);
                    Share s = new Share(newId(), o.optString("name", "Share " + (i + 1)), o.optString("pin"),
                            o.optString("port", Integer.toString(DEFAULT_PORT + i)));
                    JSONArray fs = o.optJSONArray("files"), ds = o.optJSONArray("folders");
                    if (fs != null) {
                        for (int j = 0; j < fs.length(); j++) {
                            JSONObject f = fs.getJSONObject(j);
                            s.items.add(new Item(Uri.parse(f.getString("uri")), f.optString("name", "file"), false));
                        }
                    }
                    if (ds != null) {
                        for (int j = 0; j < ds.length(); j++) {
                            Uri u = Uri.parse(ds.getString(j));
                            String last = u.getLastPathSegment();
                            if (last != null && last.contains(":")) last = last.substring(last.lastIndexOf(':') + 1);
                            s.items.add(new Item(u, last == null || last.isEmpty() ? "Folder" : last, true));
                        }
                    }
                    out.add(s);
                }
            }
        } catch (Exception ignored) {
        }
        if (out.isEmpty()) out.add(new Share(newId(), "Share 1", randomPin(6, 0), Integer.toString(DEFAULT_PORT)));
        return out;
    }

    static void saveShares(Context c, List<Share> list) {
        try {
            JSONArray a = new JSONArray();
            for (Share s : list) {
                JSONArray items = new JSONArray();
                for (Item i : s.items) {
                    items.put(new JSONObject().put("uri", i.uri.toString()).put("name", i.name).put("dir", i.dir));
                }
                a.put(new JSONObject().put("id", s.id).put("name", s.name).put("pin", s.pin).put("port", s.port)
                        .put("publicLink", s.publicLink).put("items", items));
            }
            prefs(c).edit().putString("shares2", a.toString()).apply();
        } catch (Exception ignored) {
        }
    }

    // ------------------------------------------------------------------ settings
    static Uri destination(Context c) {
        String s = prefs(c).getString("destination", "");
        if (s.isEmpty()) return null;
        try {
            return Uri.parse(s);
        } catch (Exception e) {
            return null;
        }
    }

    static void setDestination(Context c, Uri u) {
        prefs(c).edit().putString("destination", u == null ? "" : u.toString()).apply();
    }

    /** End-to-end encryption of public (Cloudflare) links. On by default. */
    static boolean publicE2e(Context c) {
        return prefs(c).getBoolean("public_e2e", true);
    }

    static void setPublicE2e(Context c, boolean on) {
        prefs(c).edit().putBoolean("public_e2e", on).apply();
    }

    /** Receive page keeps the file list up to date by itself. On by default. */
    static boolean autoRefresh(Context c) {
        return prefs(c).getBoolean("auto_refresh", true);
    }

    static void setAutoRefresh(Context c, boolean on) {
        prefs(c).edit().putBoolean("auto_refresh", on).apply();
    }

    static int pinLength(Context c) {
        return prefs(c).getInt("pin_len", 6);
    }

    static int pinMode(Context c) {
        return prefs(c).getInt("pin_mode", 0);
    }

    static void setPinOptions(Context c, int len, int mode) {
        prefs(c).edit().putInt("pin_len", len).putInt("pin_mode", mode).apply();
    }

    static int lastSender(Context c) {
        return prefs(c).getInt("last_sender", -1);
    }

    static void setLastSender(Context c, int i) {
        prefs(c).edit().putInt("last_sender", i).apply();
    }

    /** PIN generator: mode 0 = digits, 1 = letters and digits, 2 = easy to read (no look-alike characters). */
    static String randomPin(int len, int mode) {
        String set;
        switch (mode) {
            case 1: set = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"; break;
            case 2: set = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"; break;
            default: set = "0123456789"; break;
        }
        SecureRandom r = new SecureRandom();
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < len; i++) b.append(set.charAt(r.nextInt(set.length())));
        return b.toString();
    }

    // ------------------------------------------------------------------ history
    /** Sent and received logs, newest first when read. Entries are JSON objects shaped like the PC app's. */
    static final class History {
        private History() {}

        static final int LIMIT = 1000;
        private static final Object LOCK = new Object();
        private static final ArrayList<JSONObject> SENT = new ArrayList<>(), RECEIVED = new ArrayList<>();
        private static boolean loaded;
        private static boolean flushPending;
        private static volatile int version;
        private static File file;
        private static final ScheduledExecutorService TIMER = Executors.newSingleThreadScheduledExecutor();

        static int version() {
            return version;
        }

        private static void ensureLoaded(Context c) {
            synchronized (LOCK) {
                if (loaded) return;
                loaded = true;
                file = new File(c.getApplicationContext().getFilesDir(), "history.json");
                try (FileInputStream in = new FileInputStream(file)) {
                    byte[] data = new byte[(int) file.length()];
                    int off = 0;
                    while (off < data.length) {
                        int n = in.read(data, off, data.length - off);
                        if (n < 0) break;
                        off += n;
                    }
                    JSONObject o = new JSONObject(new String(data, 0, off, StandardCharsets.UTF_8));
                    fill(SENT, o.optJSONArray("sent"));
                    fill(RECEIVED, o.optJSONArray("received"));
                } catch (Exception ignored) {
                }
            }
        }

        private static void fill(ArrayList<JSONObject> into, JSONArray a) {
            if (a == null) return;
            for (int i = 0; i < a.length(); i++) {
                JSONObject o = a.optJSONObject(i);
                if (o != null) into.add(o);
            }
        }

        private static ArrayList<JSONObject> list(String kind) {
            return "sent".equals(kind) ? SENT : RECEIVED;
        }

        static void add(Context c, String kind, JSONObject entry) {
            ensureLoaded(c);
            try {
                if (!entry.has("ts")) entry.put("ts", System.currentTimeMillis() / 1000.0);
            } catch (Exception ignored) {
            }
            synchronized (LOCK) {
                ArrayList<JSONObject> l = list(kind);
                l.add(entry);
                while (l.size() > LIMIT) l.remove(0);
                version++;
                scheduleFlush();
            }
        }

        static ArrayList<JSONObject> items(Context c, String kind) {
            ensureLoaded(c);
            synchronized (LOCK) {
                ArrayList<JSONObject> out = new ArrayList<>(list(kind));
                java.util.Collections.reverse(out);
                return out;
            }
        }

        static void clear(Context c, String kind) {
            ensureLoaded(c);
            synchronized (LOCK) {
                list(kind).clear();
                version++;
                scheduleFlush();
            }
        }

        private static void scheduleFlush() {
            if (flushPending) return;
            flushPending = true;
            TIMER.schedule(History::flush, 2, TimeUnit.SECONDS);
        }

        static void flush() {
            String data;
            synchronized (LOCK) {
                flushPending = false;
                if (file == null) return;
                try {
                    JSONObject o = new JSONObject();
                    o.put("sent", new JSONArray(SENT));
                    o.put("received", new JSONArray(RECEIVED));
                    data = o.toString();
                } catch (Exception e) {
                    return;
                }
            }
            try (FileOutputStream out = new FileOutputStream(file)) {
                out.write(data.getBytes(StandardCharsets.UTF_8));
            } catch (Exception ignored) {
            }
        }
    }

    static String human(long n) {
        double v = Math.max(0, n);
        String[] units = {"B", "KB", "MB", "GB", "TB"};
        int u = 0;
        while (v >= 1024 && u < units.length - 1) {
            v /= 1024;
            u++;
        }
        return u == 0 ? String.format(Locale.US, "%.0f B", v) : String.format(Locale.US, "%.1f %s", v, units[u]);
    }

    static String eta(double s) {
        if (s < 0 || Double.isNaN(s) || Double.isInfinite(s)) return "--";
        long t = (long) s;
        long h = t / 3600, m = (t % 3600) / 60, sec = t % 60;
        if (h > 0) return String.format(Locale.US, "%dh %02dm", h, m);
        if (m > 0) return String.format(Locale.US, "%dm %02ds", m, sec);
        return sec + "s";
    }
}
