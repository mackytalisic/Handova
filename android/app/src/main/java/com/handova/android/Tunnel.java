package com.handova.android;

import android.content.Context;
import android.os.Build;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * A free public https link (Cloudflare "trycloudflare.com") for one running share, the same kind of link the Windows app makes.
 *
 * Android has no /etc/resolv.conf, so the cloudflared program (a Go program) cannot look up host names by itself. Everything it
 * would resolve is therefore done here with Android's own resolver instead:
 *  - the request that creates the link (api.trycloudflare.com) goes through a tiny local forwarder (--quick-service),
 *  - the Cloudflare edge addresses are looked up here and handed over as fixed addresses (--edge).
 * cloudflared itself ships inside the APK as libcloudflared.so (the only place Android lets an app run a program from).
 */
final class Tunnel {
    static final int STARTING = 0, ON = 1, FAILED = 2, STOPPED = 3;

    private static final String API = "https://api.trycloudflare.com/tunnel";
    private static final String[] EDGE_HOSTS = {"region1.v2.argotunnel.com", "region2.v2.argotunnel.com"};
    private static final int EDGE_PORT = 7844;
    private static final long REGISTER_TIMEOUT_MS = 60000;
    private static final Pattern URL_RE = Pattern.compile("https://([a-z0-9][a-z0-9-]*)\\.trycloudflare\\.com", Pattern.CASE_INSENSITIVE);

    private final Context app;
    private final int localPort;
    private final ArrayDeque<String> log = new ArrayDeque<>();
    private final Object lock = new Object();

    private volatile int state = STARTING;
    private volatile String url = "";
    private volatile String detail = "Starting…";
    private volatile String proxyError = "";
    private volatile boolean stopped;
    private Process proc;
    private ServerSocket proxy;

    Tunnel(Context c, int localPort) {
        this.app = c.getApplicationContext();
        this.localPort = localPort;
    }

    int state() {
        return state;
    }

    /** https://something.trycloudflare.com once cloudflared has printed it (it may not answer yet while state is STARTING). */
    String url() {
        return url;
    }

    /** One line saying what is happening, or what went wrong. */
    String detail() {
        return detail;
    }

    /** The last lines cloudflared printed, for a "copy log" button. */
    String logText() {
        synchronized (log) {
            StringBuilder b = new StringBuilder();
            for (String l : log) b.append(l).append('\n');
            return b.toString();
        }
    }

    // ------------------------------------------------------------------ availability
    static File binary(Context c) {
        return new File(c.getApplicationInfo().nativeLibraryDir, "libcloudflared.so");
    }

    /** Why public links cannot work on this phone, or null when they can. */
    static String unavailableReason(Context c) {
        File f = binary(c);
        if (f.isFile()) return null;
        boolean arm64 = false;
        for (String abi : Build.SUPPORTED_ABIS) if ("arm64-v8a".equals(abi)) arm64 = true;
        return arm64 ? "Public links are not included in this build of Handova."
                : "Public links need a 64-bit ARM phone (arm64). This phone is " + (Build.SUPPORTED_ABIS.length > 0 ? Build.SUPPORTED_ABIS[0] : "unknown") + ".";
    }

    // ------------------------------------------------------------------ run
    void start() {
        Thread t = new Thread(this::run, "fb-tunnel");
        t.setDaemon(true);
        t.start();
    }

    void stop() {
        stopped = true;
        synchronized (lock) {
            if (state != FAILED) {
                state = STOPPED;
                detail = "Stopped";
            }
        }
        killProcess();
        closeProxy();
    }

    private void fail(String why) {
        synchronized (lock) {
            if (stopped) return;
            state = FAILED;
            detail = why;
        }
        killProcess();
        closeProxy();
    }

    private void note(String line) {
        synchronized (log) {
            log.addLast(line);
            while (log.size() > 60) log.pollFirst();
        }
    }

    private void run() {
        String missing = unavailableReason(app);
        if (missing != null) {
            fail(missing);
            return;
        }
        File exe = binary(app);
        if (!exe.canExecute()) exe.setExecutable(true, false);
        try {
            detail = "Preparing…";
            int proxyPort = startProxy();
            detail = "Finding Cloudflare…";
            ArrayList<String> edges = resolveEdges();
            if (edges.isEmpty()) {
                fail("Can't reach Cloudflare. Check that this phone is online, then try again.");
                return;
            }
            if (stopped) return;

            File home = new File(app.getFilesDir(), "cloudflared");
            home.mkdirs();
            ArrayList<String> cmd = new ArrayList<>();
            cmd.add(exe.getAbsolutePath());
            cmd.add("tunnel");
            cmd.add("--no-autoupdate");
            cmd.add("--edge-ip-version");
            cmd.add("4");
            cmd.add("--quick-service");
            cmd.add("http://127.0.0.1:" + proxyPort);
            cmd.add("--metrics");
            cmd.add("127.0.0.1:0");
            for (String e : edges) {
                cmd.add("--edge");
                cmd.add(e);
            }
            cmd.add("--url");
            cmd.add("http://127.0.0.1:" + localPort);
            ProcessBuilder pb = new ProcessBuilder(cmd);
            pb.directory(home);
            pb.environment().put("HOME", home.getAbsolutePath());
            pb.environment().put("TMPDIR", app.getCacheDir().getAbsolutePath());
            pb.redirectErrorStream(true);
            detail = "Creating the link…";
            Process p = pb.start();
            synchronized (lock) {
                proc = p;
                if (stopped) {
                    p.destroy();
                    return;
                }
            }
            watchdog(p);
            read(p);
        } catch (Exception e) {
            fail("Could not start the public link: " + (e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage()));
        }
    }

    /** Fails the link when it never registers with Cloudflare. */
    private void watchdog(final Process p) {
        Thread t = new Thread(() -> {
            long end = System.currentTimeMillis() + REGISTER_TIMEOUT_MS;
            while (!stopped && state == STARTING && System.currentTimeMillis() < end) {
                try {
                    Thread.sleep(500);
                } catch (InterruptedException e) {
                    return;
                }
            }
            if (!stopped && state == STARTING) {
                fail("Cloudflare did not answer in time. Your network may block it. Try another network, then turn the link on again.");
            }
        }, "fb-tunnel-watch");
        t.setDaemon(true);
        t.start();
    }

    private void read(Process p) throws IOException {
        try (BufferedReader r = new BufferedReader(new InputStreamReader(p.getInputStream(), StandardCharsets.UTF_8))) {
            String line;
            while ((line = r.readLine()) != null) {
                note(line);
                if (url.isEmpty()) {
                    Matcher m = URL_RE.matcher(line);
                    while (m.find()) {
                        if (m.group(1).equalsIgnoreCase("api")) continue;
                        url = "https://" + m.group(1).toLowerCase(Locale.ROOT) + ".trycloudflare.com";
                        detail = "Connecting to Cloudflare…";
                        break;
                    }
                }
                if (state == STARTING && !url.isEmpty() && line.contains("Registered tunnel connection")) {
                    synchronized (lock) {
                        if (!stopped) {
                            state = ON;
                            detail = "Live · encrypted https link, works from any network";
                        }
                    }
                }
            }
        }
        int code = -1;
        try {
            code = p.waitFor();
        } catch (InterruptedException ignored) {
        }
        if (!stopped) {
            if (state == STARTING || url.isEmpty()) {
                String why = proxyError.isEmpty() ? lastError() : proxyError;
                fail("Could not create the public link" + (why.isEmpty() ? " (cloudflared stopped, code " + code + ")." : ": " + why));
            } else {
                fail("The public link stopped (code " + code + "). Turn it on again to get a new link.");
            }
        }
    }

    private String lastError() {
        synchronized (log) {
            String best = "";
            for (String l : log) {
                int i = l.indexOf(" ERR ");
                if (i >= 0) best = l.substring(i + 5).trim();
            }
            return best.length() > 200 ? best.substring(0, 200) + "…" : best;
        }
    }

    /** Asks cloudflared to quit; a helper thread makes sure it is really gone (never blocks the caller). */
    private void killProcess() {
        final Process p;
        synchronized (lock) {
            p = proc;
            proc = null;
        }
        if (p == null) return;
        p.destroy();
        Thread t = new Thread(() -> {
            try {
                if (!p.waitFor(3, java.util.concurrent.TimeUnit.SECONDS)) p.destroyForcibly();
            } catch (InterruptedException e) {
                p.destroyForcibly();
            }
        }, "fb-tunnel-kill");
        t.setDaemon(true);
        t.start();
    }

    // ------------------------------------------------------------------ edge addresses (looked up with Android's resolver)
    private ArrayList<String> resolveEdges() {
        LinkedHashSet<String> out = new LinkedHashSet<>();
        for (String host : EDGE_HOSTS) {
            try {
                int n = 0;
                for (InetAddress a : InetAddress.getAllByName(host)) {
                    if (a instanceof Inet4Address && n < 2) {
                        out.add(a.getHostAddress() + ":" + EDGE_PORT);
                        n++;
                    }
                }
            } catch (Exception ignored) {
            }
        }
        return new ArrayList<>(out);
    }

    // ------------------------------------------------------------------ local forwarder for "create a quick tunnel"
    private int startProxy() throws IOException {
        ServerSocket ss = new ServerSocket();
        ss.bind(new InetSocketAddress(InetAddress.getByName("127.0.0.1"), 0), 8);
        proxy = ss;
        Thread t = new Thread(() -> {
            while (!stopped) {
                try {
                    final Socket s = ss.accept();
                    Thread h = new Thread(() -> serve(s), "fb-tunnel-api");
                    h.setDaemon(true);
                    h.start();
                } catch (IOException e) {
                    return;
                }
            }
        }, "fb-tunnel-proxy");
        t.setDaemon(true);
        t.start();
        return ss.getLocalPort();
    }

    private void closeProxy() {
        ServerSocket ss = proxy;
        proxy = null;
        if (ss != null) {
            try {
                ss.close();
            } catch (IOException ignored) {
            }
        }
    }

    private static void respond(OutputStream out, int code, byte[] body) throws IOException {
        String reason = code >= 200 && code < 300 ? "OK" : "Error";
        out.write(("HTTP/1.1 " + code + " " + reason + "\r\nContent-Type: application/json\r\nContent-Length: " + body.length
                + "\r\nConnection: close\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
        out.write(body);
        out.flush();
    }

    private static byte[] readAll(InputStream in, int limit) throws IOException {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        byte[] buf = new byte[4096];
        int n;
        while ((n = in.read(buf)) > 0) {
            b.write(buf, 0, n);
            if (b.size() > limit) throw new IOException("Cloudflare's answer was too large");
        }
        return b.toByteArray();
    }

    /** Answers cloudflared's "POST /tunnel" by repeating it to api.trycloudflare.com with Android's networking. */
    private void serve(Socket s) {
        try (Socket sock = s) {
            sock.setSoTimeout(15000);
            InputStream in = new java.io.BufferedInputStream(sock.getInputStream());
            OutputStream out = sock.getOutputStream();
            String request = Net.readLine(in);
            if (request == null) return;
            String[] parts = request.split(" ");
            String contentType = "application/json", agent = "cloudflared";
            int length = 0;
            String line;
            while ((line = Net.readLine(in)) != null && !line.isEmpty()) {
                int k = line.indexOf(':');
                if (k <= 0) continue;
                String name = line.substring(0, k).trim().toLowerCase(Locale.ROOT), value = line.substring(k + 1).trim();
                if (name.equals("content-length")) {
                    try {
                        length = Math.min(Math.max(Integer.parseInt(value), 0), 65536);
                    } catch (NumberFormatException ignored) {
                    }
                } else if (name.equals("content-type")) {
                    contentType = value;
                } else if (name.equals("user-agent")) {
                    agent = value;
                }
            }
            byte[] body = new byte[length];
            int got = 0;
            while (got < length) {
                int n = in.read(body, got, length - got);
                if (n < 0) break;
                got += n;
            }
            if (parts.length < 2 || !parts[0].equals("POST") || !parts[1].startsWith("/tunnel")) {
                respond(out, 404, "{}".getBytes(StandardCharsets.US_ASCII));
                return;
            }
            try {
                HttpURLConnection c = (HttpURLConnection) new URL(API).openConnection();
                c.setRequestMethod("POST");
                c.setConnectTimeout(10000);
                c.setReadTimeout(12000);
                c.setRequestProperty("Content-Type", contentType);
                c.setRequestProperty("User-Agent", agent);
                c.setRequestProperty("Accept-Encoding", "identity");
                c.setDoOutput(true);
                c.setFixedLengthStreamingMode(body.length);
                try (OutputStream o = c.getOutputStream()) {
                    o.write(body);
                }
                int code = c.getResponseCode();
                InputStream resp = code >= 400 ? c.getErrorStream() : c.getInputStream();
                byte[] data = resp == null ? new byte[0] : readAll(resp, 1 << 20);
                c.disconnect();
                respond(out, code, data);
            } catch (Exception e) {
                String why = e instanceof java.net.UnknownHostException ? "this phone can't reach Cloudflare (no Internet?)"
                        : e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage();
                proxyError = why;
                String json = "{\"success\":false,\"errors\":[{\"code\":502,\"message\":" + quote(why) + "}]}";
                respond(out, 502, json.getBytes(StandardCharsets.UTF_8));
            }
        } catch (Exception ignored) {
        }
    }

    private static String quote(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (char ch : s.toCharArray()) {
            if (ch == '"' || ch == '\\') b.append('\\').append(ch);
            else if (ch < 0x20) b.append(' ');
            else b.append(ch);
        }
        return b.append('"').toString();
    }
}
