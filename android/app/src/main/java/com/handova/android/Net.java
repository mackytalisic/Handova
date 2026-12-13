package com.handova.android;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.DecodeHintType;
import com.google.zxing.LuminanceSource;
import com.google.zxing.MultiFormatReader;
import com.google.zxing.NotFoundException;
import com.google.zxing.RGBLuminanceSource;
import com.google.zxing.Result;
import com.google.zxing.common.BitMatrix;
import com.google.zxing.common.GlobalHistogramBinarizer;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeWriter;

import org.json.JSONObject;
import org.xmlpull.v1.XmlPullParser;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.io.StringReader;
import java.net.ConnectException;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.NoRouteToHostException;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.URLDecoder;
import java.net.URLEncoder;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Collections;
import java.util.EnumMap;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.atomic.AtomicInteger;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLException;
import javax.net.ssl.SSLPeerUnverifiedException;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

/** WebDAV client for PasSend senders (PC or phone), plus network helpers. */
final class Net {
    private Net() {}

    static class Entry {
        String name;
        boolean dir;
        long size;
    }

    static class HttpErr extends IOException {
        final int code;

        HttpErr(int code, String msg) {
            super(msg);
            this.code = code;
        }
    }

    interface Cancel {
        boolean cancelled();
    }

    interface Visitor {
        void entry(String path, boolean dir, long size);
    }

    static String auth(String pin) {
        return "Basic " + Base64.getEncoder().encodeToString(("fb:" + pin).getBytes(StandardCharsets.UTF_8));
    }

    /** Percent-encodes every segment of a path ("/a b/c" -> "/a%20b/c"). */
    static String encPath(String p) {
        StringBuilder b = new StringBuilder();
        for (String part : p.split("/")) {
            if (part.isEmpty()) continue;
            try {
                b.append('/').append(URLEncoder.encode(part, "UTF-8").replace("+", "%20"));
            } catch (Exception e) {
                b.append('/').append(part);
            }
        }
        if (b.length() == 0 || p.endsWith("/")) b.append('/');
        return b.toString();
    }

    static String decode(String s) {
        try {
            return URLDecoder.decode(s.replace("+", "%2B"), "UTF-8");
        } catch (Exception e) {
            return s;
        }
    }

    // ------------------------------------------------------------------ raw HTTP (PROPFIND is not available in HttpURLConnection)
    static class Resp {
        int code;
        final Map<String, String> headers = new HashMap<>();
        byte[] body = new byte[0];
    }

    static String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        int c;
        while ((c = in.read()) != -1) {
            if (c == '\n') break;
            if (c != '\r') b.write(c);
            if (b.size() > 16384) throw new IOException("HTTP header too large");
        }
        return c == -1 && b.size() == 0 ? null : b.toString("UTF-8");
    }

    private static void readExactly(InputStream in, ByteArrayOutputStream out, long len) throws IOException {
        byte[] buf = new byte[8192];
        long remain = len;
        while (remain > 0) {
            int n = in.read(buf, 0, (int) Math.min(buf.length, remain));
            if (n < 0) throw new EOFException("Incomplete response from the sender");
            out.write(buf, 0, n);
            remain -= n;
        }
    }

    /** Opens a connection to a sender: plain TCP for ip:port senders, TLS (with host name check) for https public links. */
    private static Socket openSocket(Store.Sender s, int connectMs, int readMs) throws IOException {
        Socket raw = new Socket();
        try {
            raw.connect(new InetSocketAddress(s.host, s.portNumber()), connectMs);
            raw.setSoTimeout(readMs);
            if (!s.secure()) return raw;
            SSLSocket ssl = (SSLSocket) ((SSLSocketFactory) SSLSocketFactory.getDefault()).createSocket(raw, s.host, s.portNumber(), true);
            ssl.setSoTimeout(Math.max(readMs, connectMs));
            ssl.startHandshake();
            if (!HttpsURLConnection.getDefaultHostnameVerifier().verify(s.host, ssl.getSession())) {
                ssl.close();
                throw new SSLPeerUnverifiedException("The certificate does not match " + s.host);
            }
            ssl.setSoTimeout(readMs);
            return ssl;
        } catch (IOException | RuntimeException e) {
            try {
                raw.close();
            } catch (IOException ignored) {
            }
            throw e;
        }
    }

    static Resp request(Store.Sender s, String method, String target, String extraHeaders, int connectMs, int readMs)
            throws IOException {
        try (Socket socket = openSocket(s, connectMs, readMs)) {
            OutputStream out = socket.getOutputStream();
            String req = method + " " + target + " HTTP/1.1\r\nHost: " + s.hostHeader() + "\r\nAuthorization: "
                    + auth(s.pin) + "\r\n" + extraHeaders + "Accept-Encoding: identity\r\nConnection: close\r\n"
                    + "Content-Length: 0\r\n\r\n";
            out.write(req.getBytes(StandardCharsets.US_ASCII));
            out.flush();
            InputStream in = new BufferedInputStream(socket.getInputStream());
            String status = readLine(in);
            if (status == null) throw new IOException("Empty response from the sender");
            String[] parts = status.split(" ", 3);
            Resp r = new Resp();
            r.code = parts.length > 1 ? Integer.parseInt(parts[1].trim()) : 0;
            String line;
            while ((line = readLine(in)) != null && !line.isEmpty()) {
                int k = line.indexOf(':');
                if (k > 0) r.headers.put(line.substring(0, k).trim().toLowerCase(Locale.ROOT), line.substring(k + 1).trim());
            }
            ByteArrayOutputStream body = new ByteArrayOutputStream();
            String te = r.headers.get("transfer-encoding");
            String len = r.headers.get("content-length");
            if (te != null && te.toLowerCase(Locale.ROOT).contains("chunked")) {
                while (true) {
                    String sz = readLine(in);
                    if (sz == null) break;
                    int semi = sz.indexOf(';');
                    sz = (semi >= 0 ? sz.substring(0, semi) : sz).trim();
                    if (sz.isEmpty()) continue;
                    int n = Integer.parseInt(sz, 16);
                    if (n == 0) break;
                    readExactly(in, body, n);
                    readLine(in);
                }
            } else if (len != null) {
                readExactly(in, body, Long.parseLong(len.trim()));
            } else {
                byte[] buf = new byte[8192];
                int n;
                while ((n = in.read(buf)) != -1) {
                    body.write(buf, 0, n);
                    if (body.size() > 64 * 1024 * 1024) throw new IOException("Listing too large");
                }
            }
            r.body = body.toByteArray();
            return r;
        }
    }

    /** Lists one folder of a sender. `path` is relative to the share root ("" = root, "A/B" = folder). */
    static List<Entry> list(Store.Sender s, String path, int readMs) throws Exception {
        String folder = path.isEmpty() ? "/" : "/" + path + "/";
        Resp r = request(s, "PROPFIND", encPath(folder), "Depth: 1\r\n", 8000, readMs);
        if (r.code != 207) throw new HttpErr(r.code, "Server returned " + r.code);
        String current = folder;
        ArrayList<Entry> out = new ArrayList<>();
        XmlPullParser parser = android.util.Xml.newPullParser();
        parser.setFeature(XmlPullParser.FEATURE_PROCESS_NAMESPACES, true);
        try {
            parser.setFeature(XmlPullParser.FEATURE_PROCESS_DOCDECL, false);
        } catch (Exception ignored) {
        }
        parser.setInput(new StringReader(new String(r.body, StandardCharsets.UTF_8)));
        int ev;
        while ((ev = parser.next()) != XmlPullParser.END_DOCUMENT) {
            if (ev != XmlPullParser.START_TAG || !"DAV:".equals(parser.getNamespace()) || !"response".equals(parser.getName())) continue;
            String href = null;
            boolean dir = false;
            long size = 0;
            int depth = 1;
            while (depth > 0) {
                int e2 = parser.next();
                if (e2 == XmlPullParser.END_DOCUMENT) break;
                if (e2 == XmlPullParser.START_TAG) {
                    depth++;
                    if (!"DAV:".equals(parser.getNamespace())) continue;
                    String n = parser.getName();
                    if ("href".equals(n)) {
                        href = parser.nextText();
                        depth--;
                    } else if ("getcontentlength".equals(n)) {
                        try {
                            size = Long.parseLong(parser.nextText().trim());
                        } catch (NumberFormatException ignored) {
                        }
                        depth--;
                    } else if ("collection".equals(n)) {
                        dir = true;
                    }
                } else if (e2 == XmlPullParser.END_TAG) {
                    depth--;
                }
            }
            if (href == null) continue;
            String dec = href.startsWith("http") ? decode(new URL(href).getPath()) : decode(href);
            String norm = dec.endsWith("/") ? dec : dec + "/";
            if (norm.equals(current)) continue;
            String trimmed = dec.endsWith("/") ? dec.substring(0, dec.length() - 1) : dec;
            Entry e = new Entry();
            e.name = trimmed.substring(trimmed.lastIndexOf('/') + 1);
            if (e.name.isEmpty() || e.name.equals(".")) continue;
            e.dir = dir;
            e.size = Math.max(0, size);
            out.add(e);
        }
        Collections.sort(out, (a, b) -> a.dir == b.dir ? a.name.compareToIgnoreCase(b.name) : (a.dir ? -1 : 1));
        return out;
    }

    static String join(String base, String name) {
        return base.isEmpty() ? name : base + "/" + name;
    }

    /** Walks a folder tree (several folders at once) and reports every entry. Throws if the root can't be listed. */
    static void walk(final Store.Sender s, String root, final Visitor v, final Cancel cancel, int limit) throws Exception {
        ExecutorService pool = Executors.newFixedThreadPool(6);
        try {
            ArrayList<String> level = new ArrayList<>();
            level.add(root);
            int seen = 0;
            boolean first = true;
            while (!level.isEmpty() && seen < limit) {
                if (cancel != null && cancel.cancelled()) return;
                ArrayList<Future<List<Entry>>> futures = new ArrayList<>();
                for (final String dir : level) {
                    futures.add(pool.submit(new Callable<List<Entry>>() {
                        @Override public List<Entry> call() throws Exception {
                            return list(s, dir, 30000);
                        }
                    }));
                }
                ArrayList<String> next = new ArrayList<>();
                for (int i = 0; i < futures.size(); i++) {
                    List<Entry> entries;
                    try {
                        entries = futures.get(i).get();
                    } catch (Exception ex) {
                        if (first) {
                            Throwable t = ex.getCause() != null ? ex.getCause() : ex;
                            if (t instanceof Exception) throw (Exception) t;
                            throw ex;
                        }
                        continue;                                   // a sub-folder vanished meanwhile
                    }
                    String dir = level.get(i);
                    for (Entry e : entries) {
                        String p = join(dir, e.name);
                        v.entry(p, e.dir, e.size);
                        seen++;
                        if (e.dir) next.add(p);
                    }
                }
                first = false;
                level = next;
            }
        } finally {
            pool.shutdownNow();
        }
    }

    /** Long-poll for share changes. Throws HttpErr(404) when the sender does not support it (older senders). */
    static JSONObject changes(Store.Sender s, long since, int waitSec) throws Exception {
        URL u = new URL(s.baseUrl() + "/__fb__/changes?since=" + since + "&wait=" + waitSec);
        HttpURLConnection c = (HttpURLConnection) u.openConnection();
        try {
            c.setConnectTimeout(6000);
            c.setReadTimeout((waitSec + 15) * 1000);
            c.setRequestProperty("Authorization", auth(s.pin));
            int code = c.getResponseCode();
            if (code != 200) throw new HttpErr(code, "HTTP " + code);
            try (InputStream in = c.getInputStream()) {
                ByteArrayOutputStream b = new ByteArrayOutputStream();
                byte[] buf = new byte[1024];
                int n;
                while ((n = in.read(buf)) > 0) b.write(buf, 0, n);
                return new JSONObject(b.toString("UTF-8"));
            }
        } finally {
            c.disconnect();
        }
    }

    static HttpURLConnection openGet(Store.Sender s, String path, long from) throws IOException {
        URL u = new URL(s.baseUrl() + encPath("/" + path));
        HttpURLConnection c = (HttpURLConnection) u.openConnection();
        c.setConnectTimeout(10000);
        c.setReadTimeout(30000);
        c.setRequestProperty("Authorization", auth(s.pin));
        c.setRequestProperty("Accept-Encoding", "identity");
        if (from > 0) c.setRequestProperty("Range", "bytes=" + from + "-");
        return c;
    }

    static String friendly(Throwable e) {
        if (e instanceof HttpErr) {
            int c = ((HttpErr) e).code;
            if (c == 401) return "wrong PIN (check it and try again)";
            if (c == 403) return "this phone was blocked by the sender";
            if (c == 429) return "too many wrong PINs — wait 5 minutes";
            if (c == 404) return "not found on the sender (it may have been moved or deleted)";
            if (c == 502 || c == 503 || c == 504 || c == 520 || c == 521 || c == 522 || c == 523 || c == 530) {
                return "the public link is not answering (the sender may have stopped sharing or the link was turned off)";
            }
            return "the sender answered with error " + c;
        }
        if (e instanceof UnknownHostException) {
            return "can't find that address. Check it is typed correctly and that this phone is online";
        }
        if (e instanceof SSLException) {
            return "the secure connection failed (" + (e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage()) + ")";
        }
        if (e instanceof SocketTimeoutException || e instanceof ConnectException || e instanceof NoRouteToHostException) {
            return "can't reach the sender. Check the address and port, that sharing is on, and that both devices are on the same network";
        }
        String m = e.getMessage();
        return m == null || m.isEmpty() ? e.getClass().getSimpleName() : m;
    }

    // ------------------------------------------------------------------ this phone's addresses
    static class Addr {
        String ip, name, kind, label;
        int prefix;
    }

    static final String[] KIND_ORDER = {"wifi", "lan", "hotspot", "tailscale", "bluetooth", "other"};

    static String kindLabel(String kind) {
        switch (kind) {
            case "tailscale": return "Tailscale / VPN";
            case "wifi": return "Wi-Fi / same router";
            case "lan": return "LAN cable";
            case "hotspot": return "Hotspot";
            case "bluetooth": return "Bluetooth PAN";
            default: return "Network";
        }
    }

    static String classify(String name, String ip) {
        String n = name == null ? "" : name.toLowerCase(Locale.ROOT);
        int o2 = 0;
        try {
            o2 = Integer.parseInt(ip.split("\\.")[1]);
        } catch (Exception ignored) {
        }
        if (n.contains("tailscale") || (ip.startsWith("100.") && o2 >= 64 && o2 <= 127)) return "tailscale";
        if (n.startsWith("tun") || n.startsWith("wg") || n.startsWith("ppp") || n.startsWith("tap")) return "tailscale";
        if (n.contains("bt-pan") || n.startsWith("bnep") || n.contains("bluetooth")) return "bluetooth";
        if (n.startsWith("ap") || n.startsWith("swlan") || n.startsWith("softap") || ip.startsWith("192.168.43.")
                || ip.startsWith("192.168.137.") || ip.startsWith("172.20.10.")) return "hotspot";
        if (n.startsWith("wlan") || n.startsWith("wl") || n.startsWith("p2p")) return "wifi";
        if (n.startsWith("eth") || n.startsWith("en") || n.startsWith("usb") || n.startsWith("rndis")) return "lan";
        return "other";
    }

    /** IPv4 addresses of this phone that other devices can reach, best first. Mobile data is left out. */
    static ArrayList<Addr> localAddrs() {
        ArrayList<Addr> out = new ArrayList<>();
        try {
            for (NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!ni.isUp() || ni.isLoopback()) continue;
                String name = ni.getName() == null ? "" : ni.getName();
                if (name.startsWith("rmnet") || name.startsWith("ccmni") || name.startsWith("pdp") || name.startsWith("v4-rmnet")
                        || name.startsWith("dummy") || name.startsWith("lo")) continue;
                for (InterfaceAddress ia : ni.getInterfaceAddresses()) {
                    InetAddress a = ia.getAddress();
                    if (!(a instanceof Inet4Address) || a.isLoopbackAddress() || a.isLinkLocalAddress()) continue;
                    Addr d = new Addr();
                    d.ip = a.getHostAddress();
                    d.name = name;
                    d.prefix = ia.getNetworkPrefixLength();
                    d.kind = classify(name, d.ip);
                    out.add(d);
                }
            }
        } catch (Exception ignored) {
        }
        Collections.sort(out, (x, y) -> Integer.compare(order(x.kind), order(y.kind)));
        int[] perKind = new int[KIND_ORDER.length];
        for (Addr d : out) perKind[order(d.kind)]++;
        for (Addr d : out) {
            d.label = kindLabel(d.kind) + (perKind[order(d.kind)] > 1 ? " · " + d.name : "");
        }
        return out;
    }

    private static int order(String kind) {
        for (int i = 0; i < KIND_ORDER.length; i++) if (KIND_ORDER[i].equals(kind)) return i;
        return KIND_ORDER.length - 1;
    }

    // ------------------------------------------------------------------ route (does a connection use Internet data?)
    private static long ipToLong(byte[] b) {
        long v = 0;
        for (byte x : b) v = (v << 8) | (x & 0xff);
        return v;
    }

    private static boolean sameSubnet(byte[] a, byte[] b, int prefix) {
        if (a.length != 4 || b.length != 4) return false;
        long mask = prefix <= 0 ? 0 : (0xffffffffL << (32 - Math.min(prefix, 32))) & 0xffffffffL;
        return (ipToLong(a) & mask) == (ipToLong(b) & mask);
    }

    static class Route {
        String text;
        boolean local;
    }

    static Route route(Store.Sender s) {
        if (s.secure()) {
            Route r = new Route();
            r.text = "Public link (Cloudflare) · uses Internet data";
            return r;
        }
        return route(s.host);
    }

    static Route route(String host) {
        Route r = new Route();
        r.text = "Network route unknown · Internet data may apply";
        try {
            InetAddress target = null;
            for (InetAddress a : InetAddress.getAllByName(host)) {
                if (a instanceof Inet4Address) {
                    target = a;
                    break;
                }
            }
            if (target == null) return r;
            byte[] t = target.getAddress();
            for (NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!ni.isUp()) continue;
                for (InterfaceAddress ia : ni.getInterfaceAddresses()) {
                    InetAddress a = ia.getAddress();
                    if (!(a instanceof Inet4Address) || a.isLoopbackAddress()) continue;
                    if (!sameSubnet(a.getAddress(), t, ia.getNetworkPrefixLength())) continue;
                    String kind = classify(ni.getName(), a.getHostAddress());
                    r.local = true;
                    switch (kind) {
                        case "wifi": r.text = "Local Wi-Fi / same router · no Internet data"; break;
                        case "lan": r.text = "Local LAN · no Internet data"; break;
                        case "hotspot": r.text = "Local phone hotspot · no Internet data"; break;
                        case "bluetooth": r.text = "Local Bluetooth PAN · no Internet data"; break;
                        case "tailscale":
                            r.text = "Tailscale / VPN · data route depends on the peer";
                            r.local = false;
                            break;
                        default: r.text = "Local network · no Internet data"; break;
                    }
                    return r;
                }
            }
            r.text = target.isSiteLocalAddress() ? "Remote / private network · data use depends on your network"
                    : "Internet · Internet data may apply";
        } catch (Exception ignored) {
        }
        return r;
    }

    // ------------------------------------------------------------------ nearby senders
    static class Found {
        String ip, name, kind;
        int port;
    }

    interface Progress {
        void update(int done, int total);
    }

    /** Returns {hostname, shareName} when a PasSend sender answers on ip:port, otherwise null. */
    static String[] probe(String ip, int port, int timeoutMs) {
        try (Socket s = new Socket()) {
            s.connect(new InetSocketAddress(ip, port), timeoutMs);
            s.setSoTimeout(1500);
            s.getOutputStream().write(("GET / HTTP/1.1\r\nHost: " + ip + "\r\nConnection: close\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
            s.getOutputStream().flush();
            InputStream in = new BufferedInputStream(s.getInputStream());
            if (readLine(in) == null) return null;
            String host = null, share = "";
            String line;
            while ((line = readLine(in)) != null && !line.isEmpty()) {
                int k = line.indexOf(':');
                if (k <= 0) continue;
                String key = line.substring(0, k).trim().toLowerCase(Locale.ROOT), val = line.substring(k + 1).trim();
                if (key.equals("x-handova")) host = val;
                else if (key.equals("x-handova-share")) share = val;
            }
            return host == null ? null : new String[]{host.isEmpty() ? ip : host, share};
        } catch (Exception e) {
            return null;
        }
    }

    static List<Found> nearby(final Cancel cancel, final Progress progress) {
        ArrayList<String[]> jobs = new ArrayList<>();           // ip, port, kind
        final ArrayList<String> ownIps = new ArrayList<>();
        ArrayList<String> nets = new ArrayList<>();
        for (Addr d : localAddrs()) {
            ownIps.add(d.ip);
            if (d.kind.equals("tailscale")) continue;
            try {
                byte[] b = InetAddress.getByName(d.ip).getAddress();
                int prefix = d.prefix < 24 ? 24 : d.prefix;
                long mask = (0xffffffffL << (32 - prefix)) & 0xffffffffL;
                long net = ipToLong(b) & mask;
                String key = net + "/" + prefix;
                if (nets.contains(key)) continue;
                nets.add(key);
                long hosts = 1L << (32 - prefix);
                for (long h = 1; h < hosts - 1; h++) {
                    long v = net + h;
                    String ip = ((v >> 24) & 255) + "." + ((v >> 16) & 255) + "." + ((v >> 8) & 255) + "." + (v & 255);
                    if (ownIps.contains(ip)) continue;
                    for (int p = Store.DEFAULT_PORT; p < Store.DEFAULT_PORT + 16; p++) jobs.add(new String[]{ip, Integer.toString(p), d.kind});
                }
            } catch (Exception ignored) {
            }
        }
        final int total = jobs.size();
        final AtomicInteger done = new AtomicInteger();
        ExecutorService pool = Executors.newFixedThreadPool(160);
        ArrayList<Future<Found>> futures = new ArrayList<>();
        for (final String[] j : jobs) {
            futures.add(pool.submit(new Callable<Found>() {
                @Override public Found call() {
                    if (cancel != null && cancel.cancelled()) return null;
                    int port = Integer.parseInt(j[1]);
                    String[] r = probe(j[0], port, 450);
                    int n = done.incrementAndGet();
                    if (progress != null && n % 64 == 0) progress.update(n, total);
                    if (r == null) return null;
                    Found f = new Found();
                    f.ip = j[0];
                    f.port = port;
                    f.kind = j[2];
                    f.name = r[0] + (r[1].isEmpty() ? "" : " · " + r[1]);
                    return f;
                }
            }));
        }
        ArrayList<Found> out = new ArrayList<>();
        for (Future<Found> f : futures) {
            try {
                Found x = f.get();
                if (x != null) out.add(x);
            } catch (Exception ignored) {
            }
        }
        pool.shutdownNow();
        Collections.sort(out, (a, b) -> a.ip.equals(b.ip) ? Integer.compare(a.port, b.port) : a.ip.compareTo(b.ip));
        if (progress != null) progress.update(total, total);
        return out;
    }

    // ------------------------------------------------------------------ pairing
    static String payload(String host, int port, String pin, String name) {
        return "handova://" + host + ":" + port + "?pin=" + android.net.Uri.encode(pin)
                + (name == null || name.isEmpty() ? "" : "&name=" + android.net.Uri.encode(name));
    }

    /** Payload of a public link: the same https link plus the PIN, as the Windows app makes it. */
    static String linkPayload(String url, String pin, String name) {
        int h = url.indexOf('#');                              // the E2E key stays in the #fragment, after the query
        String base = h >= 0 ? url.substring(0, h) : url, frag = h >= 0 ? url.substring(h) : "";
        return base + "/?pin=" + android.net.Uri.encode(pin) + (name == null || name.isEmpty() ? "" : "&name=" + android.net.Uri.encode(name)) + frag;
    }

    /** Parses handova://host:port?pin=..&name=.. , "host[:port] pin", or an http(s):// link (+ ?pin=.. or a second word).
     *  Returns null when it isn't a share code. */
    static Store.Sender parsePayload(String text) {
        String t = text == null ? "" : text.trim();
        try {
            if (t.toLowerCase(Locale.ROOT).startsWith("handova://")) {
                android.net.Uri u = android.net.Uri.parse(t);
                if (u.getHost() == null) return null;
                String pin = u.getQueryParameter("pin");
                if (pin == null) pin = "";
                String name = u.getQueryParameter("name");
                int port = u.getPort() > 0 ? u.getPort() : Store.DEFAULT_PORT;
                return new Store.Sender(name == null || name.isEmpty() ? u.getHost() : name, u.getHost(), Integer.toString(port), pin);
            }
            String lower = t.toLowerCase(Locale.ROOT);
            if (lower.startsWith("https://") || lower.startsWith("http://")) {
                String[] words = t.split("\\s+");
                android.net.Uri u = android.net.Uri.parse(words[0]);
                if (u.getHost() == null) return null;
                boolean secure = "https".equalsIgnoreCase(u.getScheme());
                String pin = u.getQueryParameter("pin");
                if ((pin == null || pin.isEmpty()) && words.length == 2) pin = words[1];
                String name = u.getQueryParameter("name");
                int port = u.getPort() > 0 ? u.getPort() : (secure ? 443 : 80);
                Store.Sender sd = new Store.Sender(name == null || name.isEmpty() ? u.getHost() : name, u.getHost(), Integer.toString(port),
                        pin == null ? "" : pin, secure ? "https" : "http");
                if (secure) sd.key = E2E.keyFromFragment(u.getFragment());     // public links carry the E2E key after '#'
                return sd;
            }
            String[] parts = t.split("\\s+");
            if (parts.length == 2) {
                String host = parts[0], port = Integer.toString(Store.DEFAULT_PORT);
                int k = host.lastIndexOf(':');
                if (k > 0) {
                    port = host.substring(k + 1);
                    host = host.substring(0, k);
                    Integer.parseInt(port);
                }
                return new Store.Sender(host, host, port, parts[1]);
            }
        } catch (Exception ignored) {
        }
        return null;
    }

    static Bitmap qr(String payload, int px) throws Exception {
        BitMatrix m = new QRCodeWriter().encode(payload, BarcodeFormat.QR_CODE, px, px);
        int w = m.getWidth(), h = m.getHeight();
        int[] pixels = new int[w * h];
        for (int y = 0; y < h; y++) {
            for (int x = 0; x < w; x++) pixels[y * w + x] = m.get(x, y) ? 0xff111827 : 0xffffffff;
        }
        Bitmap bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888);
        bmp.setPixels(pixels, 0, w, 0, 0, w, h);
        return bmp;
    }

    // ------------------------------------------------------------------ QR code from a photo or screenshot
    private static Bitmap loadBitmap(Context c, Uri uri, int maxSide) throws IOException {
        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        try (InputStream in = c.getContentResolver().openInputStream(uri)) {
            if (in == null) throw new IOException("Could not open that image");
            BitmapFactory.decodeStream(in, null, bounds);
        }
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) throw new IOException("That file is not an image");
        int sample = 1;
        while (Math.max(bounds.outWidth, bounds.outHeight) / sample > maxSide) sample *= 2;
        BitmapFactory.Options o = new BitmapFactory.Options();
        o.inSampleSize = sample;
        o.inPreferredConfig = Bitmap.Config.ARGB_8888;
        try (InputStream in = c.getContentResolver().openInputStream(uri)) {
            if (in == null) throw new IOException("Could not open that image");
            Bitmap b = BitmapFactory.decodeStream(in, null, o);
            if (b == null) throw new IOException("Could not read that image");
            return b;
        }
    }

    private static String decodeBitmap(Bitmap b) {
        int w = b.getWidth(), h = b.getHeight();
        int[] px = new int[w * h];
        b.getPixels(px, 0, w, 0, 0, w, h);
        LuminanceSource plain = new RGBLuminanceSource(w, h, px);
        EnumMap<DecodeHintType, Object> hints = new EnumMap<>(DecodeHintType.class);
        hints.put(DecodeHintType.TRY_HARDER, Boolean.TRUE);
        hints.put(DecodeHintType.POSSIBLE_FORMATS, Collections.singletonList(BarcodeFormat.QR_CODE));
        MultiFormatReader reader = new MultiFormatReader();
        reader.setHints(hints);
        // normal and inverted (light-on-dark screenshots), each with two ways of turning grey into black and white
        LuminanceSource[] sources = {plain, plain.invert()};
        for (LuminanceSource src : sources) {
            for (int kind = 0; kind < 2; kind++) {
                try {
                    BinaryBitmap bb = new BinaryBitmap(kind == 0 ? new HybridBinarizer(src) : new GlobalHistogramBinarizer(src));
                    Result r = reader.decodeWithState(bb);
                    if (r != null && r.getText() != null) return r.getText();
                } catch (NotFoundException ignored) {
                } catch (Exception ignored) {
                } finally {
                    reader.reset();
                }
            }
        }
        return null;
    }

    /** Reads a QR code out of a picture (gallery photo or screenshot). Returns its text, or null when none was found. */
    static String decodeQr(Context c, Uri uri) throws IOException {
        for (int side : new int[]{2400, 1400, 800}) {
            Bitmap b = loadBitmap(c, uri, side);
            try {
                String text = decodeBitmap(b);
                if (text != null) return text;
            } finally {
                b.recycle();
            }
        }
        return null;
    }
}
