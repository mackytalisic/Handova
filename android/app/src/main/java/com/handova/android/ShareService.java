package com.handova.android;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.content.res.AssetFileDescriptor;
import android.database.Cursor;
import android.graphics.drawable.Icon;
import android.net.Uri;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.provider.DocumentsContract;

import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.text.SimpleDateFormat;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Collections;
import java.util.Date;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TimeZone;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Serves selected files and folders over WebDAV so a computer running PasSend (or any browser) can download them.
 * Every share has its own port and PIN. The UI reads the live state straight from {@link #LIVE}.
 */
public class ShareService extends Service {
    static final String ACTION_START = "com.handova.android.START";
    static final String ACTION_STOP = "com.handova.android.STOP";
    static final String ACTION_STOP_ALL = "com.handova.android.STOP_ALL";
    static final String ACTION_UPDATE = "com.handova.android.UPDATE";
    static final String ACTION_ADDR = "com.handova.android.ADDR";
    static final int NOTE = 412;
    static final String LOOPBACK = "127.0.0.1";
    static final String CHANNEL = "handova";

    // ------------------------------------------------------------------ shared state (read by the UI)
    static class Active {
        final long rid;
        final String name;
        volatile long done, total;

        Active(long rid, String name, long total) {
            this.rid = rid;
            this.name = name;
            this.total = total;
        }
    }

    static class Client {
        final String ip;
        volatile boolean viaLink;                       // reached through the public Cloudflare link
        final long first = System.currentTimeMillis();
        volatile long last = first, bytes, lastBytes;
        volatile double speed;
        volatile int files;
        final ConcurrentHashMap<Long, Active> active = new ConcurrentHashMap<>();

        Client(String ip) {
            this.ip = ip;
        }
    }

    static class Node {
        String name;
        boolean dir;
        long size, mtime;
        Uri uri;
        final ArrayList<String> kids = new ArrayList<>();
    }

    static class Index {
        final HashMap<String, Node> nodes = new HashMap<>();
        long sig;
        int missing;
    }

    /** One listening address of a share; each can be switched off on its own. */
    static class Listener {
        final String ip;
        volatile ServerSocket ss;
        volatile boolean on;
        volatile String err = "";
        Listener(String ip) { this.ip = ip; }
    }

    static class Live {
        final String id, name, pin, host, via;
        final int port;
        final ArrayList<Store.Item> items;
        volatile String state = "starting";           // starting | running
        final java.util.concurrent.CopyOnWriteArrayList<Listener> listeners = new java.util.concurrent.CopyOnWriteArrayList<>();
        ArrayList<String> ips = new ArrayList<>();     // addresses to listen on at start
        volatile Index index = new Index();
        final Object lock = new Object();
        final Object itemUpdateLock = new Object();
        int version = 1;
        final String epoch = Long.toHexString(System.nanoTime());
        final ConcurrentHashMap<String, Client> clients = new ConcurrentHashMap<>();
        final Set<String> blocked = ConcurrentHashMap.newKeySet();
        final HashMap<String, ArrayDeque<Long>> fails = new HashMap<>();
        final HashMap<String, Long> locked = new HashMap<>();
        final Set<Socket> sockets = ConcurrentHashMap.newKeySet();
        final AtomicLong rid = new AtomicLong();
        volatile long totalBytes, lastTotal;
        volatile double totalSpeed;
        volatile String event = " ";
        volatile boolean stop;
        volatile Tunnel tunnel;                       // the public https link, when one was made
        /** Per-session end-to-end key. Used only for requests that arrive through the public tunnel; LAN requests stay plaintext. */
        final byte[] e2eKey = E2E.newKey();
        /** Whether public-link requests are encrypted (Store.publicE2e when the link was made). Off = plaintext over https only. */
        volatile boolean e2e = true;
        boolean wantLink;

        Live(String id, String name, String pin, int port, String host, String via, ArrayList<Store.Item> items) {
            this.id = id;
            this.name = name;
            this.pin = pin;
            this.port = port;
            this.host = host;
            this.via = via;
            this.items = items;
        }

        int online() {
            long now = System.currentTimeMillis();
            int n = 0;
            for (Client c : clients.values()) if (now - c.last < 30000 && !blocked.contains(c.ip)) n++;
            return n;
        }

        boolean busy() {
            for (Client c : clients.values()) if (!c.active.isEmpty()) return true;
            return false;
        }
    }

    static final ConcurrentHashMap<String, Live> LIVE = new ConcurrentHashMap<>();
    /** Why a share could not start (or stopped by itself); the UI shows and clears these. */
    static final ConcurrentHashMap<String, String> ERRORS = new ConcurrentHashMap<>();

    static boolean isRunning(String id) {
        return LIVE.containsKey(id);
    }

    static int activeCount() {
        return LIVE.size();
    }

    // ------------------------------------------------------------------ helpers called by the UI
    /** Makes (or remakes) the public Cloudflare link of a running share. */
    static void startLink(Context c, String id) {
        Live l = LIVE.get(id);
        if (l == null) return;
        Tunnel old = l.tunnel;
        if (old != null && (old.state() == Tunnel.STARTING || old.state() == Tunnel.ON)) return;
        if (old != null) old.stop();
        l.e2e = Store.publicE2e(c);
        Tunnel t = new Tunnel(c, l.port);
        l.tunnel = t;
        t.start();
    }

    static void stopLink(String id) {
        Live l = LIVE.get(id);
        if (l == null || l.tunnel == null) return;
        l.tunnel.stop();
        l.tunnel = null;
    }

    static void start(Context c, Store.Share s, String host, String via, ArrayList<String> ips) {
        Intent i = new Intent(c, ShareService.class).setAction(ACTION_START);
        ArrayList<String> uris = new ArrayList<>(), names = new ArrayList<>();
        boolean[] dirs = new boolean[s.items.size()];
        for (int k = 0; k < s.items.size(); k++) {
            Store.Item it = s.items.get(k);
            uris.add(it.uri.toString());
            names.add(it.name);
            dirs[k] = it.dir;
        }
        i.putExtra("id", s.id).putExtra("name", s.name).putExtra("pin", s.pin).putExtra("port", s.portNumber())
                .putStringArrayListExtra("ips", ips).putExtra("host", host).putExtra("via", via).putExtra("link", s.publicLink).putStringArrayListExtra("uris", uris)
                .putStringArrayListExtra("names", names).putExtra("dirs", dirs);
        c.startForegroundService(i);
    }

    static void stop(Context c, String id) {
        c.startService(new Intent(c, ShareService.class).setAction(ACTION_STOP).putExtra("id", id));
    }

    /** Turns one address of a running share on or off without touching the others. */
    static void setAddress(Context c, String id, String ip, boolean on) {
        c.startService(new Intent(c, ShareService.class).setAction(ACTION_ADDR).putExtra("id", id).putExtra("ip", ip).putExtra("on", on));
    }

    static void update(Context c, Store.Share s) {
        Intent i = new Intent(c, ShareService.class).setAction(ACTION_UPDATE);
        ArrayList<String> uris = new ArrayList<>(), names = new ArrayList<>();
        boolean[] dirs = new boolean[s.items.size()];
        for (int k = 0; k < s.items.size(); k++) {
            Store.Item it = s.items.get(k);
            uris.add(it.uri.toString()); names.add(it.name); dirs[k] = it.dir;
        }
        i.putExtra("id", s.id).putStringArrayListExtra("uris", uris).putStringArrayListExtra("names", names)
                .putExtra("dirs", dirs);
        c.startService(i);
    }

    static void stopAll(Context c) {
        c.startService(new Intent(c, ShareService.class).setAction(ACTION_STOP_ALL));
    }

    // ------------------------------------------------------------------ service
    private final ExecutorService pool = Executors.newCachedThreadPool();
    private PowerManager.WakeLock wake;
    private WifiManager.WifiLock wifi;
    private volatile boolean ticking;

    @Override public int onStartCommand(Intent i, int flags, int startId) {
        String action = i == null ? null : i.getAction();
        if (ACTION_START.equals(action) || !LIVE.isEmpty()) foreground("Starting PasSend shares…");
        if (ACTION_STOP_ALL.equals(action)) {
            for (String id : new ArrayList<>(LIVE.keySet())) stopShare(id);
        } else if (ACTION_STOP.equals(action)) {
            stopShare(i.getStringExtra("id"));
        } else if (ACTION_START.equals(action)) {
            startShare(i);
        } else if (ACTION_ADDR.equals(action)) {
            Live l = LIVE.get(i.getStringExtra("id"));
            if (l != null) toggleAddress(l, i.getStringExtra("ip"), i.getBooleanExtra("on", true));
        } else if (ACTION_UPDATE.equals(action)) {
            updateShare(i);
        }
        if (LIVE.isEmpty()) shutdown();
        return START_NOT_STICKY;
    }

    private void updateShare(Intent i) {
        Live l = LIVE.get(i.getStringExtra("id"));
        if (l == null || l.stop) return;
        ArrayList<String> uris = i.getStringArrayListExtra("uris"), names = i.getStringArrayListExtra("names");
        boolean[] dirs = i.getBooleanArrayExtra("dirs");
        ArrayList<Store.Item> fresh = new ArrayList<>();
        if (uris != null && names != null && dirs != null) {
            for (int k = 0; k < uris.size() && k < names.size() && k < dirs.length; k++)
                fresh.add(new Store.Item(Uri.parse(uris.get(k)), names.get(k), dirs[k]));
        }
        synchronized (l.items) { l.items.clear(); l.items.addAll(fresh); }
        pool.execute(() -> {
            synchronized (l.itemUpdateLock) {
                if (l.stop) return;
                l.index = buildIndex(l);
                synchronized (l.lock) { l.version++; l.lock.notifyAll(); }
            }
        });
    }

    private void foreground(String text) {
        Notification n = note(text);
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTE, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE);
        } else {
            startForeground(NOTE, n);
        }
    }

    private Notification note(String text) {
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(new NotificationChannel(CHANNEL, "PasSend sharing", NotificationManager.IMPORTANCE_LOW));
        }
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class)
                .setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        PendingIntent stopAll = PendingIntent.getService(this, 1, new Intent(this, ShareService.class).setAction(ACTION_STOP_ALL),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        return new Notification.Builder(this, CHANNEL).setContentTitle("PasSend is sharing").setContentText(text)
                .setSmallIcon(android.R.drawable.stat_sys_upload).setContentIntent(open).setOngoing(true)
                .addAction(new Notification.Action.Builder(Icon.createWithResource(this, android.R.drawable.ic_menu_close_clear_cancel),
                        "Stop sharing", stopAll).build()).build();
    }

    private void shutdown() {
        releaseLocks();
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    private void acquireLocks() {
        try {
            if (wake == null) {
                PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
                wake = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "PasSend:share");
                wake.setReferenceCounted(false);
            }
            if (!wake.isHeld()) wake.acquire();
            if (wifi == null) {
                WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
                wifi = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_LOW_LATENCY, "PasSend:share");
                wifi.setReferenceCounted(false);
            }
            if (!wifi.isHeld()) wifi.acquire();
        } catch (Exception ignored) {
        }
    }

    private void releaseLocks() {
        try {
            if (wake != null && wake.isHeld()) wake.release();
            if (wifi != null && wifi.isHeld()) wifi.release();
        } catch (Exception ignored) {
        }
    }

    private void startShare(Intent i) {
        final String id = i.getStringExtra("id");
        if (id == null || LIVE.containsKey(id)) return;
        ERRORS.remove(id);
        ArrayList<String> uris = i.getStringArrayListExtra("uris"), names = i.getStringArrayListExtra("names");
        boolean[] dirs = i.getBooleanArrayExtra("dirs");
        ArrayList<Store.Item> items = new ArrayList<>();
        if (uris != null && names != null && dirs != null) {
            for (int k = 0; k < uris.size() && k < names.size() && k < dirs.length; k++) {
                items.add(new Store.Item(Uri.parse(uris.get(k)), names.get(k), dirs[k]));
            }
        }
        final Live l = new Live(id, i.getStringExtra("name"), i.getStringExtra("pin"), i.getIntExtra("port", Store.DEFAULT_PORT),
                i.getStringExtra("host"), i.getStringExtra("via"), items);
        ArrayList<String> ips = i.getStringArrayListExtra("ips");
        if (ips != null) l.ips.addAll(ips);
        if (l.ips.isEmpty() && l.host != null && !l.host.isEmpty()) l.ips.add(l.host);
        l.wantLink = i.getBooleanExtra("link", false);
        LIVE.put(id, l);
        acquireLocks();
        pool.execute(() -> run(l));
        startTicker();
    }

    private void run(Live l) {
        StringBuilder errs = new StringBuilder();
        for (String ip : l.ips) {
            String e = openListener(l, ip);
            if (e != null) errs.append(errs.length() > 0 ? " " : "").append(ip).append(": ").append(e);
        }
        boolean any = false;
        for (Listener x : l.listeners) if (x.on) any = true;
        if (any) {
            String le = openListener(l, LOOPBACK);
            if (le != null && l.ips.isEmpty()) {
                ERRORS.put(l.id, "Port " + l.port + " is not available (" + le + ").");
                LIVE.remove(l.id);
                l.stop = true;
                afterStop();
                return;
            }
        }          // lets the public link (Cloudflare) reach the share on this phone
        if (!any && l.ips.isEmpty() && l.wantLink) any = true;   // public link only: just the loopback listener below
        if (!any) {
            ERRORS.put(l.id, "Port " + l.port + " is not available (" + (errs.length() == 0 ? "no address" : errs) + ").");
            LIVE.remove(l.id);
            l.stop = true;
            afterStop();
            return;
        }
        l.index = buildIndex(l);
        l.state = "running";
        if (l.wantLink && !l.stop) startLink(getApplicationContext(), l.id);
        pool.execute(() -> watch(l));
    }

    /** Binds one address and starts accepting on it. Returns an error text, or null. */
    private String openListener(final Live l, String ip) {
        Listener x = null;
        for (Listener o : l.listeners) if (o.ip.equals(ip)) x = o;
        if (x == null) {
            x = new Listener(ip);
            l.listeners.add(x);
        }
        final Listener lis = x;
        if (lis.on) return null;
        try {
            ServerSocket ss = new ServerSocket();
            ss.setReuseAddress(true);
            ss.bind(new InetSocketAddress(java.net.InetAddress.getByName(ip), l.port), 50);
            lis.ss = ss;
            lis.err = "";
            lis.on = true;
        } catch (Exception e) {
            lis.err = e.getMessage() == null ? "in use" : e.getMessage();
            lis.on = false;
            return lis.err;
        }
        pool.execute(() -> accept(l, lis));
        return null;
    }

    private void accept(final Live l, final Listener lis) {
        ServerSocket ss = lis.ss;
        try {
            while (!l.stop && lis.on) {
                final Socket s = ss.accept();
                l.sockets.add(s);
                pool.execute(() -> {
                    try {
                        handle(l, s);
                    } catch (Exception ignored) {
                    } finally {
                        l.sockets.remove(s);
                        try {
                            s.close();
                        } catch (Exception ignored) {
                        }
                    }
                });
            }
        } catch (Exception e) {
            if (!l.stop && lis.on) {
                lis.err = "stopped unexpectedly";
                lis.on = false;
                checkAnyListener(l);
            }
        } finally {
            try {
                ss.close();
            } catch (Exception ignored) {
            }
        }
    }

    private void checkAnyListener(Live l) {
        for (Listener x : l.listeners) if (x.on && !LOOPBACK.equals(x.ip)) return;
        Tunnel t = l.tunnel;
        if (t != null && (t.state() == Tunnel.STARTING || t.state() == Tunnel.ON)) return;   // the public link keeps it alive
        ERRORS.put(l.id, "The share on port " + l.port + " has no address left, so it stopped.");
        stopShare(l.id);
    }

    private void toggleAddress(Live l, String ip, boolean on) {
        if (ip == null || l.stop) return;
        if (on) {
            String e = openListener(l, ip);
            if (e != null) l.event = ip + ": " + e;
            return;
        }
        for (Listener x : l.listeners) {
            if (!x.ip.equals(ip)) continue;
            x.on = false;
            try {
                if (x.ss != null) x.ss.close();
            } catch (Exception ignored) {
            }
        }
        // Devices already connected through that address are dropped with it.
        for (Socket s : new ArrayList<>(l.sockets)) {
            try {
                if (s.getLocalAddress() != null && ip.equals(s.getLocalAddress().getHostAddress())) s.close();
            } catch (Exception ignored) {
            }
        }
        checkAnyListener(l);
    }

    private void afterStop() {
        if (activeCount() == 0) {
            releaseLocks();
            if (LIVE.isEmpty()) shutdown();
            else stopForeground(STOP_FOREGROUND_REMOVE);
        }
    }

    private void stopShare(String id) {
        if (id == null) return;
        Live l = LIVE.remove(id);
        if (l == null) return;
        l.stop = true;
        if (l.tunnel != null) l.tunnel.stop();
        for (Listener x : l.listeners) {
            x.on = false;
            try {
                if (x.ss != null) x.ss.close();
            } catch (Exception ignored) {
            }
        }
        for (Socket s : new ArrayList<>(l.sockets)) {
            try {
                s.close();
            } catch (Exception ignored) {
            }
        }
        synchronized (l.lock) {
            l.version++;
            l.lock.notifyAll();
        }
        afterStop();
    }

    // ------------------------------------------------------------------ notification + speed ticker
    private void startTicker() {
        if (ticking) return;
        ticking = true;
        pool.execute(() -> {
            int n = 0;
            long lastTick = System.currentTimeMillis();
            while (!LIVE.isEmpty()) {
                try {
                    Thread.sleep(1000);
                } catch (InterruptedException e) {
                    break;
                }
                long now = System.currentTimeMillis();
                double dt = Math.max(0.001, (now - lastTick) / 1000.0);
                lastTick = now;
                double total = 0;
                int online = 0, running = 0;
                for (Live l : LIVE.values()) {
                    running++;
                    for (Client c : l.clients.values()) {
                        long b = c.bytes;
                        c.speed = (b - c.lastBytes) / dt;
                        c.lastBytes = b;
                    }
                    long t = l.totalBytes;
                    l.totalSpeed = (t - l.lastTotal) / dt;
                    l.lastTotal = t;
                    total += l.totalSpeed;
                    online += l.online();
                }
                if (running > 0 && ++n % 2 == 0) {
                    try {
                        getSystemService(NotificationManager.class).notify(NOTE, note(running + (running == 1 ? " share" : " shares")
                                + " · ↑ " + Store.human((long) total) + "/s · " + online + " online"));
                    } catch (Exception ignored) {
                    }
                }
            }
            ticking = false;
        });
    }

    // ------------------------------------------------------------------ index of what is shared
    private static String clean(String n) {
        String s = n == null ? "" : n.replace('/', '_').replace('\\', '_').trim();
        return s.isEmpty() ? "item" : s;
    }

    private static String unique(Set<String> used, String base) {
        String n = base;
        int i = 2;
        while (used.contains(n)) n = base + " (" + (i++) + ")";
        used.add(n);
        return n;
    }

    private static class Doc {
        String name;
        boolean dir;
        long size = -1, mtime;
    }

    private Doc queryDoc(Uri u) {
        try (Cursor c = getContentResolver().query(u, null, null, null, null)) {
            if (c == null || !c.moveToFirst()) return null;
            Doc d = new Doc();
            int n = c.getColumnIndex("_display_name"), s = c.getColumnIndex("_size"), m = c.getColumnIndex("last_modified"),
                    t = c.getColumnIndex("mime_type");
            d.name = n >= 0 ? c.getString(n) : null;
            if (s >= 0 && !c.isNull(s)) d.size = c.getLong(s);
            if (m >= 0 && !c.isNull(m)) d.mtime = c.getLong(m);
            d.dir = t >= 0 && DocumentsContract.Document.MIME_TYPE_DIR.equals(c.getString(t));
            return d;
        } catch (Exception e) {
            return null;
        }
    }

    private Index buildIndex(Live l) {
        Index idx = new Index();
        Node root = new Node();
        root.name = "";
        root.dir = true;
        idx.nodes.put("", root);
        HashSet<String> used = new HashSet<>();
        ArrayList<Store.Item> selected;
        synchronized (l.items) { selected = new ArrayList<>(l.items); }
        for (Store.Item it : selected) {
            if (l.stop) break;
            try {
                if (it.dir) {
                    Uri doc = DocumentsContract.buildDocumentUriUsingTree(it.uri, DocumentsContract.getTreeDocumentId(it.uri));
                    Doc d = queryDoc(doc);
                    if (d == null) {
                        idx.missing++;
                        idx.sig += ("missing" + it.uri).hashCode();
                        continue;
                    }
                    String name = unique(used, clean(d.name != null ? d.name : it.name));
                    Node top = new Node();
                    top.name = name;
                    top.dir = true;
                    top.mtime = d.mtime;
                    idx.nodes.put(name, top);
                    root.kids.add(name);
                    walk(idx, it.uri, DocumentsContract.getTreeDocumentId(it.uri), name, 0, new int[]{0});
                } else {
                    Doc d = queryDoc(it.uri);
                    if (d == null) {
                        idx.missing++;
                        idx.sig += ("missing" + it.uri).hashCode();
                        continue;
                    }
                    String name = unique(used, clean(d.name != null ? d.name : it.name));
                    Node f = new Node();
                    f.name = name;
                    f.uri = it.uri;
                    f.size = d.size;
                    f.mtime = d.mtime;
                    idx.nodes.put(name, f);
                    root.kids.add(name);
                    idx.sig += mix(name, f.size, f.mtime);
                }
            } catch (Exception e) {
                idx.missing++;
            }
        }
        Collections.sort(root.kids, String::compareToIgnoreCase);
        return idx;
    }

    private static long mix(String path, long size, long mtime) {
        return path.hashCode() * 1000003L + size * 131L + mtime;
    }

    private void walk(Index idx, Uri tree, String docId, String path, int depth, int[] count) {
        if (depth > 40 || count[0] > 300000) return;
        Uri children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, docId);
        String[] cols = {DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                DocumentsContract.Document.COLUMN_MIME_TYPE, DocumentsContract.Document.COLUMN_SIZE,
                DocumentsContract.Document.COLUMN_LAST_MODIFIED};
        ArrayList<String[]> dirs = new ArrayList<>();
        HashSet<String> used = new HashSet<>();
        Node parent = idx.nodes.get(path);
        try (Cursor c = getContentResolver().query(children, cols, null, null, null)) {
            if (c == null) return;
            while (c.moveToNext()) {
                String id = c.getString(0), name = unique(used, clean(c.getString(1))), mime = c.getString(2);
                long size = c.isNull(3) ? -1 : c.getLong(3), mtime = c.isNull(4) ? 0 : c.getLong(4);
                String p = path + "/" + name;
                Node n = new Node();
                n.name = name;
                n.mtime = mtime;
                if (DocumentsContract.Document.MIME_TYPE_DIR.equals(mime)) {
                    n.dir = true;
                    dirs.add(new String[]{id, p});
                } else {
                    n.uri = DocumentsContract.buildDocumentUriUsingTree(tree, id);
                    n.size = size;
                }
                idx.nodes.put(p, n);
                parent.kids.add(name);
                idx.sig += mix(p, n.dir ? 0 : size, n.dir ? 0 : mtime);
                count[0]++;
            }
        } catch (Exception ignored) {
            idx.sig += ("unreadable" + path).hashCode();
        }
        Collections.sort(parent.kids, String::compareToIgnoreCase);
        for (String[] d : dirs) walk(idx, tree, d[0], d[1], depth + 1, count);
    }

    /** Re-reads the shared files every few seconds; bumps the version so connected receivers refresh at once. */
    private void watch(Live l) {
        long delay = 3000;
        while (!l.stop) {
            long waited = 0;
            while (waited < delay && !l.stop) {
                try {
                    Thread.sleep(250);
                } catch (InterruptedException e) {
                    return;
                }
                waited += 250;
            }
            if (l.stop) return;
            long t0 = System.currentTimeMillis();
            Index fresh;
            try {
                fresh = buildIndex(l);
            } catch (Exception e) {
                continue;
            }
            delay = Math.max(l.busy() ? 8000 : 3000, (System.currentTimeMillis() - t0) * 4);
            Index old = l.index;
            l.index = fresh;
            if (old.sig != fresh.sig || old.missing != fresh.missing || old.nodes.size() != fresh.nodes.size()) {
                synchronized (l.lock) {
                    l.version++;
                    l.lock.notifyAll();
                }
            }
        }
    }

    // ------------------------------------------------------------------ HTTP
    private static String ascii(String s) {
        return s == null ? "" : s.replaceAll("[^\\x20-\\x7e]", "").trim();
    }

    private static boolean pinMatches(Live l, String header) {
        if (header == null || !header.regionMatches(true, 0, "Basic ", 0, 6)) return false;
        try {
            String dec = new String(Base64.getDecoder().decode(header.substring(6).trim()), StandardCharsets.UTF_8);
            int k = dec.indexOf(':');
            String pass = k >= 0 ? dec.substring(k + 1) : dec;
            return MessageDigest.isEqual(pass.getBytes(StandardCharsets.UTF_8), l.pin.getBytes(StandardCharsets.UTF_8));
        } catch (Exception e) {
            return false;
        }
    }

    private void event(Live l, String text) {
        l.event = new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date()) + "   " + text;
    }

    private void authFailed(Live l, String ip) {
        long now = System.currentTimeMillis();
        boolean lock;
        synchronized (l.fails) {
            ArrayDeque<Long> dq = l.fails.get(ip);
            if (dq == null) {
                dq = new ArrayDeque<>();
                l.fails.put(ip, dq);
            }
            dq.add(now);
            while (!dq.isEmpty() && now - dq.peekFirst() > 60000) dq.pollFirst();
            lock = dq.size() >= 8;
            if (lock) l.locked.put(ip, now + 300000);
        }
        event(l, ip + (lock ? " is locked out (too many wrong PINs)" : " entered a wrong PIN"));
    }

    private boolean isLocked(Live l, String ip) {
        synchronized (l.fails) {
            Long until = l.locked.get(ip);
            return until != null && until > System.currentTimeMillis();
        }
    }

    private static void reply(OutputStream o, int code, byte[] body, String headers) throws IOException {
        String reason = code == 200 ? "OK" : code == 206 ? "Partial Content" : code == 207 ? "Multi-Status" : code == 401 ? "Unauthorized"
                : code == 403 ? "Forbidden" : code == 404 ? "Not Found" : code == 405 ? "Method Not Allowed" : code == 429 ? "Too Many Requests"
                : code == 416 ? "Range Not Satisfiable" : "Error";
        o.write(("HTTP/1.1 " + code + " " + reason + "\r\nContent-Length: " + body.length + "\r\nConnection: close\r\n" + headers + "\r\n")
                .getBytes(StandardCharsets.UTF_8));
        if (body.length > 0) o.write(body);
        o.flush();
    }

    private static void reply(OutputStream o, int code, String body, String headers) throws IOException {
        reply(o, code, body.getBytes(StandardCharsets.UTF_8), headers);
    }

    private void handle(Live l, Socket s) throws Exception {
        s.setSoTimeout(30000);
        BufferedInputStream in = new BufferedInputStream(s.getInputStream());
        OutputStream out = s.getOutputStream();
        String line = Net.readLine(in);
        if (line == null) return;
        String[] req = line.split(" ");
        if (req.length < 2) return;
        String method = req[0], target = req[1];
        Map<String, String> h = new HashMap<>();
        while ((line = Net.readLine(in)) != null && !line.isEmpty()) {
            int k = line.indexOf(':');
            if (k > 0) h.put(line.substring(0, k).trim().toLowerCase(Locale.ROOT), line.substring(k + 1).trim());
        }
        InetAddress remote = ((InetSocketAddress) s.getRemoteSocketAddress()).getAddress();
        String ip = remote.getHostAddress();
        boolean viaLink = false;
        if (remote.isLoopbackAddress()) {
            // cloudflared connects from this phone; the visitor's own address is in CF-Connecting-IP
            String fwd = h.get("cf-connecting-ip");
            viaLink = true;
            ip = fwd != null && fwd.length() <= 45 && fwd.matches("[0-9a-fA-F:.]+") ? fwd : "Public link";
        }
        // Public tunnel request = cloudflared on this phone (loopback) carrying the edge's visitor header. Only these
        // get end-to-end encryption; direct LAN / hotspot connections never do.
        boolean tunnel = remote.isLoopbackAddress() && h.containsKey("cf-connecting-ip") && l.e2e;
        if (l.blocked.contains(ip)) {
            reply(out, 403, "", "");
            return;
        }
        if (isLocked(l, ip)) {
            reply(out, 429, "", "");
            return;
        }
        String authz = h.get("authorization");
        String challenge = "WWW-Authenticate: Basic realm=\"Handova\"\r\nX-Handova: " + ascii(Build.MODEL) + "\r\nX-Handova-Share: "
                + ascii(l.name) + "\r\n";
        if (authz == null || authz.isEmpty()) {
            reply(out, 401, "", challenge);
            return;
        }
        if (!pinMatches(l, authz)) {
            authFailed(l, ip);
            reply(out, 401, "", challenge);
            return;
        }
        Client c = l.clients.get(ip);
        if (c == null) {
            c = new Client(ip);
            if (l.clients.putIfAbsent(ip, c) == null) event(l, ip + " connected");
            else c = l.clients.get(ip);
        }
        c.last = System.currentTimeMillis();
        if (viaLink) c.viaLink = true;
        String query = "";
        int q = target.indexOf('?');
        if (q >= 0) {
            query = target.substring(q + 1);
            target = target.substring(0, q);
        }
        String path = Net.decode(target);
        while (path.startsWith("/")) path = path.substring(1);
        while (path.endsWith("/")) path = path.substring(0, path.length() - 1);

        if (method.equals("GET") && path.startsWith("__fb__/")) {
            changes(l, out, query, path);
            return;
        }
        if (method.equals("OPTIONS")) {
            reply(out, 200, "", "DAV: 1\r\nAllow: OPTIONS, GET, HEAD, PROPFIND\r\n");
            return;
        }
        Node n = l.index.nodes.get(path);
        if (method.equals("PROPFIND")) {
            propfind(l, out, h.get("depth"), path, n);
            return;
        }
        if (method.equals("GET") || method.equals("HEAD")) {
            if (n == null) {
                reply(out, 404, "Not found", "");
            } else if (n.dir) {
                reply(out, 200, listingPage(l, path, n, tunnel), "Content-Type: text/html; charset=utf-8\r\n");
            } else {
                download(l, c, s, out, method, n, h.get("range"), ip, tunnel);
            }
            return;
        }
        reply(out, 405, "Method not allowed", "");
    }

    private void changes(Live l, OutputStream out, String query, String path) throws Exception {
        if (!path.equals("__fb__/changes")) {
            reply(out, 404, "", "");
            return;
        }
        long since = 0;
        double wait = 0;
        for (String kv : query.split("&")) {
            int k = kv.indexOf('=');
            if (k < 0) continue;
            try {
                if (kv.startsWith("since")) since = Long.parseLong(kv.substring(k + 1));
                else if (kv.startsWith("wait")) wait = Double.parseDouble(kv.substring(k + 1));
            } catch (NumberFormatException ignored) {
            }
        }
        wait = Math.min(Math.max(wait, 0), 30);
        long end = System.currentTimeMillis() + (long) (wait * 1000);
        int ver;
        synchronized (l.lock) {
            while (l.version == since && !l.stop) {
                long left = end - System.currentTimeMillis();
                if (left <= 0) break;
                l.lock.wait(left);
            }
            ver = l.version;
        }
        JSONObject o = new JSONObject();
        o.put("version", ver).put("epoch", l.epoch).put("share", l.name);
        reply(out, 200, o.toString(), "Content-Type: application/json\r\n");
    }

    private static String rfc1123(long ms) {
        SimpleDateFormat f = new SimpleDateFormat("EEE, dd MMM yyyy HH:mm:ss 'GMT'", Locale.US);
        f.setTimeZone(TimeZone.getTimeZone("GMT"));
        return f.format(new Date(ms));
    }

    private static String xml(String s) {
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;");
    }

    private static void item(StringBuilder x, String path, Node n) {
        String href = Net.encPath("/" + path);
        if (n.dir && !href.endsWith("/")) href += "/";
        x.append("<d:response><d:href>").append(xml(href)).append("</d:href><d:propstat><d:prop><d:resourcetype>");
        if (n.dir) x.append("<d:collection/>");
        x.append("</d:resourcetype><d:getcontentlength>").append(n.dir ? 0 : Math.max(0, n.size)).append("</d:getcontentlength>");
        if (n.mtime > 0) x.append("<d:getlastmodified>").append(rfc1123(n.mtime)).append("</d:getlastmodified>");
        x.append("</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>");
    }

    private void propfind(Live l, OutputStream out, String depth, String path, Node n) throws IOException {
        if (n == null) {
            reply(out, 404, "Not found", "");
            return;
        }
        StringBuilder x = new StringBuilder("<?xml version=\"1.0\" encoding=\"utf-8\"?><d:multistatus xmlns:d=\"DAV:\">");
        if ("0".equals(depth) || !n.dir) {
            item(x, path, n);
        } else {
            Index idx = l.index;
            for (String kid : n.kids) {
                String p = path.isEmpty() ? kid : path + "/" + kid;
                Node k = idx.nodes.get(p);
                if (k != null) item(x, p, k);
            }
        }
        x.append("</d:multistatus>");
        reply(out, 207, x.toString(), "Content-Type: application/xml; charset=utf-8\r\n");
    }

    private static volatile String e2eScript;

    /** The page script that decrypts public-link downloads in a browser (assets/e2e.js). */
    private String e2eScript() {
        String js = e2eScript;
        if (js == null) {
            try (InputStream in = getAssets().open("e2e.js")) {
                java.io.ByteArrayOutputStream b = new java.io.ByteArrayOutputStream();
                byte[] buf = new byte[4096];
                int k;
                while ((k = in.read(buf)) > 0) b.write(buf, 0, k);
                js = b.toString("UTF-8");
            } catch (Exception e) {
                js = "";
            }
            e2eScript = js;
        }
        return js;
    }

    private String listingPage(Live l, String path, Node n, boolean e2e) {
        StringBuilder b = new StringBuilder("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                + "<title>PasSend</title><style>body{margin:0;background:#0d0f13;color:#e7eaf0;font:15px system-ui,sans-serif}"
                + "header{padding:18px 16px;background:#12151b;border-bottom:1px solid #272d38;font-weight:600}"
                + "header small{display:block;color:#8b94a5;font-weight:400;margin-top:4px;word-break:break-all}"
                + "a{display:flex;justify-content:space-between;gap:12px;padding:14px 16px;color:#e7eaf0;text-decoration:none;border-bottom:1px solid #1b2029}"
                + "span.s{color:#8b94a5;white-space:nowrap}span.n{overflow-wrap:anywhere}</style><header>PasSend · ")
                .append(xml(l.name)).append("<small>/").append(xml(path)).append("</small></header>");
        if (e2e) b.append("<div id=e2e style='padding:10px 16px;color:#8b94a5;font-size:13px'></div>");
        if (!path.isEmpty()) {
            int k = path.lastIndexOf('/');
            String parent = k < 0 ? "/" : Net.encPath("/" + path.substring(0, k)) + "/";
            b.append("<a href='").append(parent).append("'").append(e2e ? " data-dir=1" : "").append("><span class=n>⬆ ..</span></a>");
        }
        if (n.kids.isEmpty()) b.append("<a><span class=n>(empty)</span></a>");
        ArrayList<String> kids = new ArrayList<>(n.kids);
        Index idx = l.index;
        Collections.sort(kids, (a, c) -> {
            Node na = idx.nodes.get(path.isEmpty() ? a : path + "/" + a), nc = idx.nodes.get(path.isEmpty() ? c : path + "/" + c);
            boolean da = na != null && na.dir, dc = nc != null && nc.dir;
            return da == dc ? a.compareToIgnoreCase(c) : (da ? -1 : 1);
        });
        for (String kid : kids) {
            String p = path.isEmpty() ? kid : path + "/" + kid;
            Node k = idx.nodes.get(p);
            if (k == null) continue;
            String href = Net.encPath("/" + p) + (k.dir ? "/" : "");
            b.append("<a href='").append(href).append("'")
                    .append(e2e ? (k.dir ? " data-dir=1" : " data-d='" + href + "'") : (k.dir ? "" : " download")).append("><span class=n>")
                    .append(k.dir ? "📁 " : "📄 ").append(xml(kid)).append("</span><span class=s>")
                    .append(k.dir ? "" : Store.human(Math.max(0, k.size))).append("</span></a>");
        }
        if (e2e) b.append("<script>").append(e2eScript()).append("</script>");
        return b.toString();
    }

    private long sizeOf(Node n) {
        if (n.size > 0) return n.size;
        try (AssetFileDescriptor afd = getContentResolver().openAssetFileDescriptor(n.uri, "r")) {
            if (afd != null && afd.getLength() >= 0) return afd.getLength();
        } catch (Exception ignored) {
        }
        return n.size;
    }

    private void download(Live l, Client c, Socket s, OutputStream out, String method, Node n, String range, String ip, boolean tunnel) throws Exception {
        long size = sizeOf(n);
        try (AssetFileDescriptor probe = n.uri == null ? null : getContentResolver().openAssetFileDescriptor(n.uri, "r")) {
            if (probe == null) {
                reply(out, 404, "This item is no longer available on the sender.", "");
                return;
            }
        } catch (Exception e) {
            reply(out, 404, "This item is no longer available on the sender.", "");
            return;
        }
        long start = 0, end = size - 1;
        boolean partial = false;
        if (range != null && range.startsWith("bytes=") && size > 0) {
            try {
                String[] r = range.substring(6).split(",")[0].trim().split("-", -1);
                if (r[0].isEmpty()) {
                    start = Math.max(0, size - Long.parseLong(r[1]));
                } else {
                    start = Long.parseLong(r[0]);
                    if (!r[1].isEmpty()) end = Math.min(end, Long.parseLong(r[1]));
                }
                if (start > end || start >= size) {
                    reply(out, 416, "", "Content-Range: bytes */" + size + "\r\n");
                    return;
                }
                partial = true;
            } catch (Exception ignored) {
                start = 0;
                end = size - 1;
            }
        }
        long encStart = 0;
        if (tunnel) {
            // Public link: the body is end-to-end encrypted in 64 KiB chunks (E2E.java). A resume restarts on the chunk
            // boundary at or below the requested offset and is answered with a plain 200 + X-Handova-Enc (start/size).
            boolean openRange = partial && range != null && range.trim().matches("bytes=\\d+-");
            encStart = openRange ? start / E2E.CHUNK * E2E.CHUNK : 0;
            start = encStart;
            end = size - 1;
            partial = false;
        }
        long length = size > 0 ? end - start + 1 : -1;
        String fname = Net.encPath("/" + n.name).substring(1);
        StringBuilder hd = new StringBuilder(partial ? "HTTP/1.1 206 Partial Content\r\n" : "HTTP/1.1 200 OK\r\n");
        if (length >= 0) hd.append("Content-Length: ").append(tunnel ? E2E.encLength(length) : length).append("\r\n");
        if (partial) hd.append("Content-Range: bytes ").append(start).append('-').append(end).append('/').append(size).append("\r\n");
        if (tunnel) hd.append(E2E.HEADER_NAME).append(": ").append(E2E.headerValue(encStart, Math.max(size, 0))).append("\r\n");
        else hd.append("Accept-Ranges: bytes\r\n");
        hd.append("Content-Type: application/octet-stream\r\nContent-Disposition: attachment; filename*=UTF-8''")
                .append(fname).append("\r\n");
        if (n.mtime > 0) hd.append("Last-Modified: ").append(rfc1123(n.mtime)).append("\r\n");
        hd.append("Connection: close\r\n\r\n");
        out.write(hd.toString().getBytes(StandardCharsets.UTF_8));
        if (method.equals("HEAD")) {
            out.flush();
            return;
        }
        long rid = l.rid.incrementAndGet();
        Active a = new Active(rid, n.name, length >= 0 ? length : 0);
        c.active.put(rid, a);
        c.files++;
        boolean ok = false;
        try (InputStream src = getContentResolver().openInputStream(n.uri)) {
            if (src == null) throw new IOException("Cannot open file");
            long skip = start;
            while (skip > 0) {
                long k = src.skip(skip);
                if (k <= 0) break;
                skip -= k;
            }
            if (tunnel) {
                final Active act = a;
                long sent = E2E.encryptTo(l.e2eKey, src, out, length, start, plain -> {
                    if (l.blocked.contains(ip) || l.stop) return false;
                    act.done += plain;
                    c.bytes += plain;
                    c.last = System.currentTimeMillis();
                    l.totalBytes += plain;
                    return true;
                });
                ok = length < 0 || sent >= length;
            } else {
                byte[] buf = new byte[65536];
                long left = length >= 0 ? length : Long.MAX_VALUE;
                int r;
                while (left > 0 && (r = src.read(buf, 0, (int) Math.min(buf.length, left))) != -1) {
                    if (l.blocked.contains(ip) || l.stop) break;
                    out.write(buf, 0, r);
                    left -= r;
                    a.done += r;
                    c.bytes += r;
                    c.last = System.currentTimeMillis();
                    l.totalBytes += r;
                }
                ok = left <= 0 || length < 0;
            }
            if (!ok) throw new IOException("The source item disappeared or changed during transfer");
            out.flush();
        } finally {
            c.active.remove(rid);
            c.last = System.currentTimeMillis();
            if (a.done > 0) {
                try {
                    Store.History.add(this, "sent", new JSONObject().put("ip", ip).put("device", ip).put("share", l.name)
                            .put("file", n.name).put("bytes", a.done).put("size", length >= 0 ? length : a.done)
                            .put("status", ok ? "complete" : "interrupted"));
                } catch (Exception ignored) {
                }
            }
        }
    }

    // ------------------------------------------------------------------ misc
    static void block(String shareId, String ip, boolean on) {
        Live l = LIVE.get(shareId);
        if (l == null) return;
        if (on) {
            l.blocked.add(ip);
            l.event = new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date()) + "   " + ip + " was blocked";
        } else {
            l.blocked.remove(ip);
        }
    }

    @Override public void onDestroy() {
        for (String id : new ArrayList<>(LIVE.keySet())) stopShare(id);
        releaseLocks();
        pool.shutdownNow();
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent i) {
        return null;
    }
}
