package com.handova.android;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.provider.DocumentsContract;
import android.provider.MediaStore;
import android.webkit.MimeTypeMap;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

/** Downloads files and folders from a sender into Downloads or a folder the user picked. One download runs at a time; more wait in a queue. */
final class Downloader {
    private Downloader() {}

    static class Pick {
        final String path;
        final boolean dir;

        Pick(String path, boolean dir) {
            this.path = path;
            this.dir = dir;
        }
    }

    /** What the UI shows. All fields are written by the worker thread and read by the UI. */
    static class State {
        volatile boolean active, cancelled, ok, paused;
        volatile int queued;
        volatile String title = "Idle", stats = " ", detail = " ", sender = "";
        volatile float frac;
    }

    static final State S = new State();
    static volatile Runnable listener;
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    static volatile Uri lastDestUri;

    private static void changed() {
        Runnable r = listener;
        if (r != null) MAIN.post(r);
    }

    /** A download waiting its turn. Everything it needs is captured when it is queued. */
    static class Job {
        final long id;
        final Store.Sender sender;
        final List<Pick> picks;
        final boolean everything;
        final Uri tree;
        final String label;

        Job(long id, Store.Sender sender, List<Pick> picks, boolean everything, Uri tree) {
            this.id = id;
            this.sender = sender;
            this.picks = picks;
            this.everything = everything;
            this.tree = tree;
            String first = picks.isEmpty() ? "" : picks.get(0).path;
            int k = first.lastIndexOf('/');
            String name = k < 0 ? first : first.substring(k + 1);
            if (everything) label = "Everything";
            else if (picks.size() == 1) label = name.isEmpty() ? "Everything" : name;
            else label = name + " + " + (picks.size() - 1) + " more";
        }
    }

    private static final ArrayList<Job> QUEUE = new ArrayList<>();
    private static long nextId = 1;

    /** Cancels the running download. The next queued one then starts by itself. */
    static void cancel() {
        S.cancelled = true;
        S.paused = false;
    }

    static void pause() {
        if (S.active && !S.cancelled) {
            S.paused = true;
            changed();
        }
    }

    static void resume() {
        S.paused = false;
        changed();
    }

    /** Waiting downloads, oldest first (a copy that is safe to read on the UI thread). */
    static List<Job> queued() {
        synchronized (S) {
            return new ArrayList<>(QUEUE);
        }
    }

    /** Cancels one waiting download. */
    static void removeQueued(long id) {
        synchronized (S) {
            for (int i = 0; i < QUEUE.size(); i++) {
                if (QUEUE.get(i).id == id) {
                    QUEUE.remove(i);
                    break;
                }
            }
            S.queued = QUEUE.size();
        }
        changed();
    }

    static void clearQueue() {
        synchronized (S) {
            QUEUE.clear();
            S.queued = 0;
        }
        changed();
    }

    /** Starts the download now, or queues it behind the one that is running. Returns true when it started immediately. */
    static boolean start(final Context ctx, final Store.Sender sender, final List<Pick> picks, final boolean everything, final Uri tree) {
        final Context app = ctx.getApplicationContext();
        Job started = null;
        synchronized (S) {
            Job job = new Job(nextId++, sender, new ArrayList<>(picks), everything, tree);
            if (S.active) {
                QUEUE.add(job);
                S.queued = QUEUE.size();
            } else {
                begin(job);
                started = job;
            }
        }
        if (started == null) {
            changed();
            return false;
        }
        try {
            app.startForegroundService(new Intent(app, DownloadService.class));
        } catch (Exception ignored) {
        }
        changed();
        launch(app, started);
        return true;
    }

    /** Marks the state as running this job. Caller holds the lock on S. */
    private static void begin(Job j) {
        S.active = true;
        S.cancelled = false;
        S.paused = false;
        S.ok = false;
        S.frac = 0;
        S.title = "Checking the files on the sender…";
        S.stats = " ";
        S.detail = " ";
        S.sender = j.sender.name;
        S.queued = QUEUE.size();
    }

    private static void launch(final Context app, final Job j) {
        new Thread(() -> run(app, j.sender, j.picks, j.everything, j.tree), "fb-download").start();
    }

    // ------------------------------------------------------------------ destination writers
    private static class Child {
        Uri uri;
        long size;
        boolean dir;
    }

    private static class Dest {
        final Context ctx;
        final ContentResolver cr;
        final Uri tree;
        final Map<String, Uri> dirs = new HashMap<>();
        final Map<Uri, Map<String, Child>> listings = new HashMap<>();
        Uri root;

        Dest(Context ctx, Uri tree) {
            this.ctx = ctx;
            this.cr = ctx.getContentResolver();
            this.tree = tree;
            if (tree != null) root = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree));
        }

        String label() {
            if (tree == null) return "Downloads";
            try (Cursor c = cr.query(root, new String[]{DocumentsContract.Document.COLUMN_DISPLAY_NAME}, null, null, null)) {
                if (c != null && c.moveToFirst() && c.getString(0) != null) return c.getString(0);
            } catch (Exception ignored) {
            }
            return "Selected folder";
        }

        private Map<String, Child> children(Uri dir) {
            Map<String, Child> m = listings.get(dir);
            if (m != null) return m;
            m = new HashMap<>();
            Uri q = DocumentsContract.buildChildDocumentsUriUsingTree(tree, DocumentsContract.getDocumentId(dir));
            String[] cols = {DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                    DocumentsContract.Document.COLUMN_SIZE, DocumentsContract.Document.COLUMN_MIME_TYPE};
            try (Cursor c = cr.query(q, cols, null, null, null)) {
                while (c != null && c.moveToNext()) {
                    Child ch = new Child();
                    ch.uri = DocumentsContract.buildDocumentUriUsingTree(tree, c.getString(0));
                    ch.size = c.isNull(2) ? -1 : c.getLong(2);
                    ch.dir = DocumentsContract.Document.MIME_TYPE_DIR.equals(c.getString(3));
                    m.put(c.getString(1), ch);
                }
            } catch (Exception ignored) {
            }
            listings.put(dir, m);
            return m;
        }

        synchronized Uri dirUri(String dir) throws IOException {
            if (dir.isEmpty()) return root;
            Uri u = dirs.get(dir);
            if (u != null) return u;
            int k = dir.lastIndexOf('/');
            Uri parent = dirUri(k < 0 ? "" : dir.substring(0, k));
            String name = k < 0 ? dir : dir.substring(k + 1);
            Map<String, Child> kids = children(parent);
            Child ch = kids.get(name);
            if (ch != null && ch.dir) {
                u = ch.uri;
            } else {
                try {
                    u = DocumentsContract.createDocument(cr, parent, DocumentsContract.Document.MIME_TYPE_DIR, name);
                } catch (Exception e) {
                    throw new IOException("Could not create folder " + name);
                }
                if (u == null) throw new IOException("Could not create folder " + name);
                Child n = new Child();
                n.uri = u;
                n.dir = true;
                kids.put(name, n);
            }
            dirs.put(dir, u);
            return u;
        }

        static class Out {
            OutputStream stream;
            Uri uri;
            boolean skipped;
        }

        /** Opens the target file. `skipped` is set when an identical file (same name and size) is already there. */
        Out open(String rel, long size) throws IOException {
            int k = rel.lastIndexOf('/');
            String dir = k < 0 ? "" : rel.substring(0, k), name = k < 0 ? rel : rel.substring(k + 1);
            Out o = new Out();
            if (tree != null) {
                Uri parent = dirUri(dir);
                synchronized (this) {
                    Map<String, Child> kids = children(parent);
                    Child ex = kids.get(name);
                    if (ex != null && !ex.dir) {
                        if (size > 0 && ex.size == size) {
                            o.skipped = true;
                            return o;
                        }
                        o.uri = ex.uri;
                        o.stream = cr.openOutputStream(ex.uri, "wt");
                    } else {
                        Uri u;
                        try {
                            u = DocumentsContract.createDocument(cr, parent, "application/octet-stream", name);
                        } catch (Exception e) {
                            throw new IOException("Could not create " + name);
                        }
                        if (u == null) throw new IOException("Could not create " + name);
                        Child n = new Child();
                        n.uri = u;
                        n.size = size;
                        kids.put(name, n);
                        o.uri = u;
                        o.stream = cr.openOutputStream(u, "w");
                    }
                }
            } else {
                String relPath = "Download/" + (dir.isEmpty() ? "" : dir + "/");
                Uri col = MediaStore.Downloads.EXTERNAL_CONTENT_URI;
                try (Cursor c = cr.query(col, new String[]{MediaStore.Downloads._ID, MediaStore.Downloads.SIZE},
                        MediaStore.Downloads.DISPLAY_NAME + "=? AND " + MediaStore.Downloads.RELATIVE_PATH + "=?",
                        new String[]{name, relPath}, null)) {
                    if (c != null && c.moveToFirst()) {
                        Uri existing = Uri.withAppendedPath(col, Long.toString(c.getLong(0)));
                        if (size > 0 && c.getLong(1) == size) {
                            o.skipped = true;
                            return o;
                        }
                        try {
                            cr.delete(existing, null, null);
                        } catch (Exception ignored) {
                        }
                    }
                } catch (Exception ignored) {
                }
                ContentValues cv = new ContentValues();
                cv.put(MediaStore.Downloads.DISPLAY_NAME, name);
                cv.put(MediaStore.Downloads.MIME_TYPE, mime(name));
                cv.put(MediaStore.Downloads.RELATIVE_PATH, relPath);
                cv.put(MediaStore.Downloads.IS_PENDING, 1);
                Uri u = cr.insert(col, cv);
                if (u == null) throw new IOException("Could not create " + name);
                o.uri = u;
                o.stream = cr.openOutputStream(u);
            }
            if (o.stream == null) throw new IOException("Could not open " + name);
            return o;
        }

        void finish(Out o) {
            if (tree == null && o.uri != null) {
                try {
                    ContentValues cv = new ContentValues();
                    cv.put(MediaStore.Downloads.IS_PENDING, 0);
                    cr.update(o.uri, cv, null, null);
                } catch (Exception ignored) {
                }
            }
        }

        void discard(Out o) {
            if (o.uri == null) return;
            try {
                cr.delete(o.uri, null, null);
            } catch (Exception ignored) {
            }
            if (tree != null) {
                synchronized (this) {
                    for (Map<String, Child> m : listings.values()) {
                        java.util.Iterator<Map.Entry<String, Child>> it = m.entrySet().iterator();
                        while (it.hasNext()) if (it.next().getValue().uri.equals(o.uri)) it.remove();
                    }
                }
            }
        }
    }

    /** Blocks while paused. Returns false when the download was cancelled (so the caller must stop). */
    private static boolean waitIfPaused() {
        while (S.paused && !S.cancelled) {
            try {
                Thread.sleep(200);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return false;
            }
        }
        return !S.cancelled;
    }

    private static String mime(String name) {
        int k = name.lastIndexOf('.');
        if (k > 0 && k < name.length() - 1) {
            String m = MimeTypeMap.getSingleton().getMimeTypeFromExtension(name.substring(k + 1).toLowerCase(Locale.ROOT));
            if (m != null) return m;
        }
        return "application/octet-stream";
    }

    // ------------------------------------------------------------------ the job
    private static void run(final Context ctx, final Store.Sender sender, List<Pick> picks, boolean everything, Uri tree) {
        long t0 = System.currentTimeMillis();
        final LinkedHashMap<String, Long> files = new LinkedHashMap<>();
        final ArrayList<String> missing = new ArrayList<>();
        final AtomicLong done = new AtomicLong();
        final AtomicInteger finished = new AtomicInteger(), failedFiles = new AtomicInteger(), skippedSame = new AtomicInteger();
        final ConcurrentHashMap<String, String> current = new ConcurrentHashMap<>();
        final ArrayList<String> errors = new ArrayList<>();
        long total = 0;
        String status = "failed", message;
        Dest dest = null;
        ExecutorService pool = null;
        ArrayList<String> what = new ArrayList<>();
        try {
            if (everything) {
                picks = new ArrayList<>();
                picks.add(new Pick("", true));
            }
            for (Pick p : picks) if (what.size() < 8) what.add(p.path.isEmpty() ? "(everything)" : p.path);
            final Net.Cancel cancelled = () -> S.cancelled;

            // 1) ask the sender what exists right now: the list on screen may be out of date
            HashMap<String, HashMap<String, Long>> parents = new HashMap<>();
            for (Pick p : picks) {
                if (S.cancelled) throw new InterruptedException();
                if (p.dir) {
                    try {
                        final String base = p.path;
                        Net.walk(sender, base, (path, dir, size) -> {
                            if (!dir) files.put(path, Math.max(0, size));
                        }, cancelled, 500000);
                    } catch (Net.HttpErr e) {
                        if (e.code == 404) missing.add(p.path.isEmpty() ? "(everything)" : p.path);
                        else throw e;
                    }
                } else {
                    int k = p.path.lastIndexOf('/');
                    String parent = k < 0 ? "" : p.path.substring(0, k), name = k < 0 ? p.path : p.path.substring(k + 1);
                    HashMap<String, Long> kids = parents.get(parent);
                    if (kids == null) {
                        kids = new HashMap<>();
                        try {
                            for (Net.Entry e : Net.list(sender, parent, 30000)) if (!e.dir) kids.put(e.name, e.size);
                        } catch (Net.HttpErr e) {
                            if (e.code != 404) throw e;
                        }
                        parents.put(parent, kids);
                    }
                    Long sz = kids.get(name);
                    if (sz != null) files.put(p.path, sz);
                    else missing.add(p.path);
                }
            }
            if (S.cancelled) throw new InterruptedException();
            if (files.isEmpty()) {
                status = "failed";
                message = missing.isEmpty() ? "Nothing to download."
                        : "Those files were moved or deleted on the sender — the list was refreshed.";
                finish(ctx, sender, what, files.size(), 0, 0, t0, "", status, message, false, "");
                return;
            }
            for (long v : files.values()) total += v;
            dest = new Dest(ctx, tree);
            S.title = "Downloading " + files.size() + " file(s)" + (missing.isEmpty() ? "" : "  (" + missing.size() + " skipped: moved or deleted)");
            changed();

            // 2) copy, a few files at a time
            final Dest d = dest;
            pool = Executors.newFixedThreadPool(3);
            final Store.Sender snd = sender;
            for (final Map.Entry<String, Long> f : files.entrySet()) {
                pool.execute(() -> {
                    if (!waitIfPaused()) return;
                    String rel = f.getKey();
                    String shortName = rel.substring(rel.lastIndexOf('/') + 1);
                    current.put(rel, shortName);
                    try {
                        String r = copyOne(snd, d, rel, f.getValue(), done);
                        if (r.equals("missing")) {
                            synchronized (missing) {
                                missing.add(rel);
                            }
                        } else if (r.equals("same")) {
                            done.addAndGet(f.getValue());
                            skippedSame.incrementAndGet();
                        }
                    } catch (Exception e) {
                        if (!S.cancelled) {
                            synchronized (errors) {
                                errors.add(shortName + ": " + Net.friendly(e));
                            }
                            failedFiles.incrementAndGet();
                        }
                    } finally {
                        current.remove(rel);
                        finished.incrementAndGet();
                    }
                });
            }
            pool.shutdown();
            long lastBytes = 0, lastTick = System.currentTimeMillis();
            double speed = 0;
            while (!pool.awaitTermination(400, TimeUnit.MILLISECONDS)) {
                long now = System.currentTimeMillis();
                long b = done.get();
                double inst = (b - lastBytes) * 1000.0 / Math.max(1, now - lastTick);
                speed = speed == 0 ? inst : speed * 0.6 + inst * 0.4;
                lastBytes = b;
                lastTick = now;
                double eta = speed > 1 ? (total - b) / speed : -1;
                float frac = total > 0 ? Math.min(1f, (float) b / total) : 0f;
                S.frac = frac;
                if (S.paused) {
                    speed = 0;
                    S.stats = String.format(Locale.US, "Paused    %.1f%%    %s / %s", frac * 100, Store.human(b), Store.human(total));
                } else {
                    S.stats = String.format(Locale.US, "%.1f%%    %s / %s    ↓ %s/s    ETA %s", frac * 100, Store.human(b), Store.human(total),
                            Store.human((long) speed), Store.eta(eta));
                }
                StringBuilder names = new StringBuilder();
                int n = 0;
                for (String s : current.values()) {
                    if (n++ >= 2) break;
                    if (names.length() > 0) names.append(", ");
                    names.append(s);
                }
                S.detail = finished.get() + " of " + files.size() + " files   ·   " + names;
                changed();
                if (S.cancelled) pool.shutdownNow();
            }
            long bytes = done.get();
            if (S.cancelled) {
                status = "cancelled";
                message = "Cancelled";
            } else if (failedFiles.get() > 0) {
                status = "failed";
                message = "Failed: " + errors.get(0) + (failedFiles.get() > 1 ? "  (+" + (failedFiles.get() - 1) + " more)" : "");
            } else {
                status = "complete";
                bytes = total;
                message = "Done ✔  saved to " + dest.label()
                        + (missing.isEmpty() ? "" : "   (" + missing.size() + " item(s) skipped: moved or deleted on the sender)");
            }
            finish(ctx, sender, what, files.size(), bytes, total, t0, dest.label(), status, message, status.equals("complete"),
                    tree == null ? "" : tree.toString());
        } catch (InterruptedException e) {
            finish(ctx, sender, what, files.size(), done.get(), total, t0, dest == null ? "" : dest.label(), "cancelled", "Cancelled", false,
                    tree == null ? "" : tree.toString());
        } catch (Exception e) {
            boolean c = S.cancelled;
            finish(ctx, sender, what, files.size(), done.get(), total, t0, dest == null ? "" : dest.label(), c ? "cancelled" : "failed",
                    c ? "Cancelled" : "Failed: " + Net.friendly(e), false, tree == null ? "" : tree.toString());
        } finally {
            if (pool != null) pool.shutdownNow();
        }
    }

    /** Downloads one file. Returns "ok", "same" (already there) or "missing" (gone from the sender). */
    private static String copyOne(Store.Sender s, Dest d, String rel, long size, AtomicLong done) throws Exception {
        IOException last = null;
        for (int attempt = 0; attempt < 3; attempt++) {
            if (S.cancelled) return "ok";
            long mine = 0;
            HttpURLConnection c = null;
            Dest.Out out = null;
            boolean finished = false;
            try {
                c = Net.openGet(s, rel, 0);
                int code = c.getResponseCode();
                if (code == 404) return "missing";
                if (code != 200) throw new Net.HttpErr(code, "HTTP " + code);
                long[] enc = E2E.parseHeader(c.getHeaderField(E2E.HEADER_NAME));      // set only on public-link responses
                if (enc != null && s.key.isEmpty()) {
                    throw new IllegalStateException("This public link is end-to-end encrypted, but the key is missing. "
                            + "Add the sender again with the full link (the part after #key=) or its QR code.");
                }
                if (enc == null && !s.key.isEmpty() && s.secure()) {
                    throw new IllegalStateException("The sender did not encrypt this download although the link has a key, so it was refused.");
                }
                long len = enc != null ? (enc[1] >= 0 ? enc[1] : size) : c.getContentLengthLong();     // plaintext size
                out = d.open(rel, len > 0 ? len : size);
                if (out.skipped) {
                    finished = true;
                    return "same";
                }
                try (InputStream in = enc != null ? new E2E.DecryptStream(E2E.decodeKey(s.key), c.getInputStream(), 0) : c.getInputStream();
                     OutputStream os = out.stream) {
                    byte[] buf = new byte[65536];
                    int n;
                    while ((n = in.read(buf)) > 0) {
                        if (!waitIfPaused()) throw new IOException("cancelled");
                        os.write(buf, 0, n);
                        done.addAndGet(n);
                        mine += n;
                    }
                }
                // A file removed on the sender mid-transfer can end the body early: never keep a partial file as complete.
                if (len > 0 && mine != len) throw new IOException("The sender stopped before the file finished");
                d.finish(out);
                finished = true;
                return "ok";
            } catch (Net.HttpErr e) {
                if (e.code == 401 || e.code == 403 || e.code == 429) throw e;
                last = e;
            } catch (IOException e) {
                if (S.cancelled) return "ok";
                last = e;
            } finally {
                if (c != null) c.disconnect();
                if (!finished && out != null) d.discard(out);
                if (!finished) done.addAndGet(-mine);
            }
        }
        throw last == null ? new IOException("download failed") : last;
    }

    private static void finish(Context ctx, Store.Sender sender, ArrayList<String> what, int files, long bytes, long total, long t0,
                               String destLabel, String status, String message, boolean ok, String destUri) {
        try {
            if (files > 0 || !status.equals("failed")) {
                JSONObject e = new JSONObject();
                e.put("src", sender.name).put("host", sender.host).put("items", new JSONArray(what)).put("files", files)
                        .put("bytes", bytes).put("size", total).put("secs", (System.currentTimeMillis() - t0) / 1000.0)
                        .put("dest", destLabel).put("dest_uri", destUri).put("status", status);
                Store.History.add(ctx, "received", e);
            }
        } catch (Exception ignored) {
        }
        Job next;
        synchronized (S) {
            S.title = message;
            S.ok = ok;
            S.frac = ok ? 1f : S.frac;
            S.stats = " ";
            S.detail = " ";
            next = QUEUE.isEmpty() ? null : QUEUE.remove(0);
            if (next != null) begin(next);     // stays active: the notification and the UI never see a gap
            else {
                S.paused = false;
                S.queued = 0;
                S.active = false;
            }
        }
        if (next != null && status.equals("failed")) {
            final String note = sender.name + ": " + message;
            MAIN.post(() -> Ui.toast(ctx, note));
        }
        changed();
        if (next != null) launch(ctx, next);
    }
}
