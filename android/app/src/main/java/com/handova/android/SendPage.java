package com.handova.android;

import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.provider.DocumentsContract;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** The Send screen: build shares (port + PIN + files) and run them. */
final class SendPage {
    private static final int COLLAPSED_ROWS = 6;

    private final MainActivity a;
    private final ScrollView scroll;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService io = Executors.newFixedThreadPool(2);
    private boolean visible;

    private final ArrayList<Store.Share> shares;
    private int cur;
    private final HashSet<Uri> selected = new HashSet<>();
    private final HashMap<String, String[]> addrChoice = new HashMap<>();   // share id -> {ip, via}
    private final HashMap<String, ArrayList<String>> addrSel = new HashMap<>();   // share id -> every ip ticked for sharing
    private LinearLayout addrRows;
    private String addrSig = "";
    private boolean expanded;
    private boolean starting;
    private String lastShownError = "";

    // views
    private LinearLayout chips, itemsCard, itemRows, connCard, liveCard, devCard, devRows;
    private TextView summary, selectAllBtn, removeBtn, clearBtn, moreBtn, addressText, addressSub, devStats, devEvent;
    private TextView filesBtn, folderBtn, startBtn, stopBtn, runningBanner;
    private EditText nameField, portField, pinField;
    private View addressBox, pinDice, deleteBtn, emptyItems, runningBannerBox, devEmpty;

    private static class Info {
        String text = "Measuring…";
        long bytes;
        boolean missing;
        long at;
        boolean busy;
    }

    private final ConcurrentHashMap<String, Info> infos = new ConcurrentHashMap<>();

    SendPage(MainActivity a) {
        this.a = a;
        shares = Store.shares(a);
        scroll = new ScrollView(a);
        scroll.setFillViewport(false);
        scroll.setVerticalScrollBarEnabled(false);
        scroll.setClipToPadding(false);
        LinearLayout col = Ui.vertical(a);
        col.setPadding(Ui.dp(a, 16), Ui.dp(a, 6), Ui.dp(a, 16), Ui.dp(a, 24));
        scroll.addView(col, new FrameLayout.LayoutParams(-1, -2));
        build(col);
        load();
    }

    View view() {
        return scroll;
    }

    // ------------------------------------------------------------------ layout
    private void build(LinearLayout col) {
        runningBannerBox = Ui.horizontal(a);
        ((LinearLayout) runningBannerBox).setPadding(Ui.dp(a, 14), Ui.dp(a, 10), Ui.dp(a, 8), Ui.dp(a, 10));
        runningBannerBox.setBackground(Ui.shape(a, 0xff10261d, 14, 0xff1d4a37));
        runningBanner = Ui.text(a, "", 13, Ui.OK, true);
        ((LinearLayout) runningBannerBox).addView(Ui.dot(a, Ui.OK, 8), Ui.margins(Ui.lp(Ui.dp(a, 8), Ui.dp(a, 8)), a, 0, 0, 10, 0));
        ((LinearLayout) runningBannerBox).addView(runningBanner, Ui.weight(1));
        ((LinearLayout) runningBannerBox).addView(Ui.button(a, "Stop all", 0, Ui.FLAT, v -> Ui.confirm(a, "Stop all shares?",
                "Any download in progress will be cancelled.", "Stop all", true, () -> ShareService.stopAll(a))));
        runningBannerBox.setVisibility(View.GONE);
        col.addView(runningBannerBox, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 12));

        // share chips
        HorizontalScrollView hs = new HorizontalScrollView(a);
        hs.setHorizontalScrollBarEnabled(false);
        hs.setOverScrollMode(View.OVER_SCROLL_NEVER);
        chips = Ui.horizontal(a);
        hs.addView(chips);
        col.addView(hs, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 12));

        // items
        itemsCard = Ui.card(a);
        LinearLayout head = Ui.horizontal(a);
        head.addView(Ui.text(a, "Items in this share", 16, Ui.TEXT, true));
        summary = Ui.oneLine(a, "", 12, Ui.MUTED, false);
        summary.setGravity(Gravity.END);
        head.addView(summary, Ui.margins(Ui.weight(1), a, 10, 0, 0, 0));
        itemsCard.addView(head);
        LinearLayout add = Ui.horizontal(a);
        filesBtn = Ui.button(a, "Add files", R.drawable.ic_add, Ui.PRIMARY, v -> pickFiles());
        folderBtn = Ui.button(a, "Add folder", R.drawable.ic_folder_open, Ui.GHOST, v -> pickFolder());
        add.addView(filesBtn, Ui.weight(1));
        add.addView(folderBtn, Ui.margins(Ui.weight(1), a, 10, 0, 0, 0));
        itemsCard.addView(add, Ui.margins(Ui.lp(-1, -2), a, 0, 14, 0, 4));

        LinearLayout tools = Ui.horizontal(a);
        selectAllBtn = Ui.button(a, "Select all", R.drawable.ic_select_all, Ui.FLAT, v -> toggleSelectAll());
        removeBtn = Ui.button(a, "Remove", R.drawable.ic_delete, Ui.FLAT, v -> removeSelected());
        clearBtn = Ui.button(a, "Clear", R.drawable.ic_clear_all, Ui.FLAT, v -> clearItems());
        tools.addView(selectAllBtn);
        tools.addView(removeBtn);
        tools.addView(clearBtn);
        itemsCard.addView(tools, Ui.margins(Ui.lp(-1, -2), a, -8, 0, 0, 0));

        itemRows = Ui.vertical(a);
        itemsCard.addView(itemRows, Ui.lp(-1, -2));
        emptyItems = Ui.emptyState(a, R.drawable.ic_upload, "Nothing selected yet", "Add files or a folder to share");
        itemsCard.addView(emptyItems);
        moreBtn = Ui.button(a, "", R.drawable.ic_expand, Ui.FLAT, v -> {
            expanded = !expanded;
            renderItems();
        });
        itemsCard.addView(moreBtn, Ui.margins(Ui.lp(-1, -2), a, 0, 4, 0, 0));
        col.addView(itemsCard, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 12));

        // connection
        connCard = Ui.card(a);
        connCard.addView(Ui.label(a, "Share name"));
        nameField = Ui.field(a, "Share 1", "");
        nameField.setOnFocusChangeListener((v, f) -> {
            if (!f) commit();
        });
        connCard.addView(nameField, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 14));

        LinearLayout addrLabelRow = Ui.horizontal(a);
        addrLabelRow.addView(Ui.label(a, "Your address"), Ui.weight(1));
        addrLabelRow.addView(Ui.iconButton(a, R.drawable.ic_help, Ui.MUTED, v -> Dialogs.networkGuide(a)), Ui.lp(Ui.dp(a, 28), Ui.dp(a, 28)));
        connCard.addView(addrLabelRow);
        LinearLayout addrBox = Ui.horizontal(a);
        addrBox.setPadding(Ui.dp(a, 14), Ui.dp(a, 10), Ui.dp(a, 10), Ui.dp(a, 10));
        addrBox.setBackground(Ui.ripple(a, Ui.CARD2, 12, Ui.LINE));
        LinearLayout addrCol = Ui.vertical(a);
        addressText = Ui.oneLine(a, "Detecting…", 15, Ui.TEXT, true);
        addressSub = Ui.oneLine(a, "", 12, Ui.MUTED, false);
        addrCol.addView(addressText);
        addrCol.addView(addressSub, Ui.margins(Ui.lp(-2, -2), a, 0, 4, 0, 0));
        addrBox.addView(Ui.image(a, R.drawable.ic_wifi, Ui.MUTED, 20), Ui.margins(Ui.lp(Ui.dp(a, 20), Ui.dp(a, 20)), a, 0, 0, 12, 0));
        addrBox.addView(addrCol, Ui.weight(1));
        addrBox.addView(Ui.image(a, R.drawable.ic_chevron, Ui.MUTED, 20));
        addrBox.setOnClickListener(v -> pickAddress());
        addressBox = addrBox;
        connCard.addView(addrBox, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 14));

        LinearLayout pp = Ui.horizontal(a);
        pp.setGravity(Gravity.TOP);
        LinearLayout portCol = Ui.vertical(a);
        portCol.addView(Ui.label(a, "Port"));
        portField = Ui.field(a, "8765", "");
        portField.setInputType(InputType.TYPE_CLASS_NUMBER);
        portField.setOnFocusChangeListener((v, f) -> {
            if (!f) commit();
        });
        portCol.addView(portField);
        pp.addView(portCol, Ui.lp(Ui.dp(a, 104), -2));
        LinearLayout pinCol = Ui.vertical(a);
        pinCol.addView(Ui.label(a, "PIN  (at least 4 characters)"));
        LinearLayout pinRow = Ui.horizontal(a);
        pinField = Ui.field(a, "PIN", "");
        pinField.setOnFocusChangeListener((v, f) -> {
            if (!f) commit();
        });
        pinRow.addView(Ui.secretField(a, pinField, false), Ui.weight(1));
        pinDice = Ui.iconButton(a, R.drawable.ic_dice, Ui.ACCENT, v -> openGenerator());
        pinRow.addView(pinDice, Ui.margins(Ui.lp(Ui.dp(a, 44), Ui.dp(a, 44)), a, 6, 0, 0, 0));
        pinCol.addView(pinRow);
        pp.addView(pinCol, Ui.margins(Ui.weight(1), a, 12, 0, 0, 0));
        connCard.addView(pp, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 16));

        startBtn = Ui.button(a, "Start sharing", R.drawable.ic_play, Ui.PRIMARY, v -> start());
        stopBtn = Ui.button(a, "Stop sharing", R.drawable.ic_stop, Ui.DANGER_KIND, v -> stopCurrent());
        connCard.addView(startBtn, Ui.lp(-1, -2));
        connCard.addView(stopBtn, Ui.lp(-1, -2));
        deleteBtn = Ui.button(a, "Delete this share", R.drawable.ic_delete, Ui.FLAT, v -> deleteShare());
        connCard.addView(deleteBtn, Ui.margins(Ui.lp(-2, -2), a, 0, 8, 0, 0));
        col.addView(connCard, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 12));

        // live info: a small heading, then one card per address and one for the public link
        liveCard = Ui.vertical(a);
        LinearLayout lh = Ui.horizontal(a);
        lh.addView(Ui.dot(a, Ui.OK, 8), Ui.margins(Ui.lp(Ui.dp(a, 8), Ui.dp(a, 8)), a, 0, 0, 10, 0));
        lh.addView(Ui.text(a, "Sharing now", 14, Ui.OK, true));
        liveCard.addView(lh, Ui.margins(Ui.lp(-1, -2), a, 4, 0, 0, 10));
        addrRows = Ui.vertical(a);
        liveCard.addView(addrRows, Ui.lp(-1, -2));
        col.addView(liveCard, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 4));

        // devices
        devCard = Ui.card(a);
        LinearLayout dh = Ui.horizontal(a);
        dh.addView(Ui.text(a, "Connected devices", 16, Ui.TEXT, true));
        devStats = Ui.oneLine(a, "", 12, Ui.MUTED, false);
        devStats.setGravity(Gravity.END);
        dh.addView(devStats, Ui.margins(Ui.weight(1), a, 10, 0, 0, 0));
        devCard.addView(dh);
        devRows = Ui.vertical(a);
        devCard.addView(devRows, Ui.margins(Ui.lp(-1, -2), a, 0, 8, 0, 0));
        devEmpty = Ui.emptyState(a, R.drawable.ic_wifi, "Nobody has connected yet", "Devices appear here when they open this share");
        devCard.addView(devEmpty);
        devEvent = Ui.text(a, " ", 12, Ui.MUTED, false);
        devCard.addView(devEvent, Ui.margins(Ui.lp(-1, -2), a, 0, 8, 0, 0));
        col.addView(devCard, Ui.lp(-1, -2));
    }

    // ------------------------------------------------------------------ share model
    private Store.Share share() {
        return shares.get(cur);
    }

    private void save() {
        Store.saveShares(a, shares);
    }

    private void syncLiveItems(Store.Share s) {
        if (ShareService.isRunning(s.id)) ShareService.update(a, s);
    }

    private ArrayList<Net.Addr> addrCache = new ArrayList<>();
    private long addrCacheAt;

    /** Interface enumeration is slow; doing it every second on the UI thread caused jank, so reuse it for a few seconds. */
    private ArrayList<Net.Addr> cachedAddrs() {
        long now = android.os.SystemClock.elapsedRealtime();
        if (addrCacheAt == 0 || now - addrCacheAt > 5000) {
            addrCache = Net.localAddrs();
            addrCacheAt = now;
        }
        return addrCache;
    }

    private String[] addr() {
        Store.Share s = share();
        String[] c = addrChoice.get(s.id);
        ArrayList<Net.Addr> all = cachedAddrs();
        if (c != null) {
            boolean still = false;
            for (Net.Addr d : all) if (d.ip.equals(c[0])) still = true;
            if (still || ShareService.isRunning(s.id)) return c;
        }
        if (all.isEmpty()) return null;
        c = new String[]{all.get(0).ip, "  " + all.get(0).label};
        addrChoice.put(s.id, c);
        return c;
    }

    /** Copies the name / port / PIN fields into the selected share. Returns an error text, or null. */
    private String commit() {
        Store.Share s = share();
        if (ShareService.isRunning(s.id) || starting) return null;
        String err = null;
        String nm = nameField.getText().toString().trim();
        if (!nm.isEmpty()) s.name = nm;
        String ps = portField.getText().toString().trim();
        try {
            int p = Integer.parseInt(ps);
            if (p < 1 || p > 65535) throw new NumberFormatException();
            for (Store.Share o : shares) {
                if (o != s && o.portNumber() == p) {
                    err = "Port " + p + " is already used by “" + o.name + "”. Every share needs its own port.";
                    break;
                }
            }
            if (err == null) s.port = Integer.toString(p);
        } catch (NumberFormatException e) {
            err = "Enter a port between 1 and 65535.";
        }
        String pin = pinField.getText().toString().trim();
        if (pin.length() < 4) err = err == null ? "PIN must be at least 4 characters." : err;
        else s.pin = pin;
        save();
        renderChips();
        return err;
    }

    private void load() {
        Store.Share s = share();
        nameField.setText(s.name);
        portField.setText(s.port);
        pinField.setText(s.pin);
        selected.clear();
        expanded = false;
        starting = false;
        refreshAll();
    }

    private void newShare() {
        commit();
        HashSet<Integer> used = new HashSet<>();
        for (Store.Share s : shares) used.add(s.portNumber());
        int port = Store.DEFAULT_PORT;
        while (used.contains(port) && port < 65535) port++;
        HashSet<String> names = new HashSet<>();
        for (Store.Share s : shares) names.add(s.name);
        int n = 1;
        while (names.contains("Share " + n)) n++;
        shares.add(new Store.Share(Store.newId(), "Share " + n, Store.randomPin(Store.pinLength(a), Store.pinMode(a)), Integer.toString(port)));
        cur = shares.size() - 1;
        save();
        load();
        scroll.smoothScrollTo(0, 0);
    }

    private void selectShare(int i) {
        if (i == cur) return;
        commit();
        cur = i;
        load();
    }

    private void deleteShare() {
        final Store.Share s = share();
        boolean running = ShareService.isRunning(s.id);
        Ui.confirm(a, "Delete “" + s.name + "”?", running ? "It is running and will be stopped." : "Its file list will be removed from this phone.",
                "Delete", true, () -> {
                    if (ShareService.isRunning(s.id)) ShareService.stop(a, s.id);
                    shares.remove(s);
                    if (shares.isEmpty()) {
                        shares.add(new Store.Share(Store.newId(), "Share 1", Store.randomPin(Store.pinLength(a), Store.pinMode(a)),
                                Integer.toString(Store.DEFAULT_PORT)));
                    }
                    cur = 0;
                    save();
                    load();
                });
    }

    // ------------------------------------------------------------------ items
    private void pickFiles() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        i.setType("*/*");
        i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        i.addCategory(Intent.CATEGORY_OPENABLE);
        a.startActivityForResult(i, MainActivity.REQ_FILES);
    }

    private void pickFolder() {
        a.startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE), MainActivity.REQ_FOLDER);
    }

    void onFilesPicked(Intent data) {
        ArrayList<Uri> uris = new ArrayList<>();
        if (data.getClipData() != null) {
            for (int i = 0; i < data.getClipData().getItemCount(); i++) uris.add(data.getClipData().getItemAt(i).getUri());
        } else if (data.getData() != null) {
            uris.add(data.getData());
        }
        Store.Share s = share();
        int added = 0;
        for (Uri u : uris) {
            try {
                a.getContentResolver().takePersistableUriPermission(u, Intent.FLAG_GRANT_READ_URI_PERMISSION);
            } catch (Exception ignored) {
            }
            if (s.has(u)) continue;
            String name = "file";
            try (Cursor c = a.getContentResolver().query(u, null, null, null, null)) {
                if (c != null && c.moveToFirst()) {
                    int k = c.getColumnIndex("_display_name");
                    if (k >= 0 && c.getString(k) != null) name = c.getString(k);
                }
            } catch (Exception ignored) {
            }
            s.items.add(new Store.Item(u, name, false));
            added++;
        }
        save();
        syncLiveItems(s);
        refreshAll();
        if (added < uris.size()) Ui.toast(a, "Some files were already in this share");
    }

    void onFolderPicked(Uri tree) {
        try {
            a.getContentResolver().takePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION);
        } catch (Exception e) {
            Ui.toast(a, "Could not access that folder");
            return;
        }
        Store.Share s = share();
        if (s.has(tree)) {
            Ui.toast(a, "That folder is already in this share");
            return;
        }
        String name = "Folder";
        try {
            Uri doc = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree));
            try (Cursor c = a.getContentResolver().query(doc, new String[]{DocumentsContract.Document.COLUMN_DISPLAY_NAME}, null, null, null)) {
                if (c != null && c.moveToFirst() && c.getString(0) != null) name = c.getString(0);
            }
        } catch (Exception ignored) {
        }
        s.items.add(new Store.Item(tree, name, true));
        save();
        syncLiveItems(s);
        refreshAll();
    }

    private void toggleSelectAll() {
        Store.Share s = share();
        if (selected.size() == s.items.size()) selected.clear();
        else for (Store.Item i : s.items) selected.add(i.uri);
        renderItems();
    }

    private void removeSelected() {
        Store.Share s = share();
        ArrayList<Store.Item> gone = new ArrayList<>();
        for (Store.Item i : s.items) if (selected.contains(i.uri)) gone.add(i);
        s.items.removeAll(gone);
        for (Store.Item i : gone) infos.remove(i.uri.toString());
        selected.clear();
        save();
        syncLiveItems(s);
        refreshAll();
    }

    private void clearItems() {
        final Store.Share s = share();
        if (s.items.isEmpty()) return;
        Ui.confirm(a, "Clear this share?", "Remove all " + s.items.size() + " item(s) from “" + s.name + "”? The files themselves are not touched.",
                "Clear", true, () -> {
                    s.items.clear();
                    selected.clear();
                    save();
                    syncLiveItems(s);
                    refreshAll();
                });
    }

    private void measure(final Store.Item it) {
        final String key = it.uri.toString();
        Info info = infos.get(key);
        long now = System.currentTimeMillis();
        if (info == null) {
            info = new Info();
            infos.put(key, info);
        } else if (info.busy || now - info.at < 10000) {
            return;
        }
        final Info f = info;
        f.busy = true;
        io.execute(() -> {
            String text;
            long bytes = 0;
            boolean missing = false;
            try {
                if (it.dir) {
                    Uri doc = DocumentsContract.buildDocumentUriUsingTree(it.uri, DocumentsContract.getTreeDocumentId(it.uri));
                    boolean exists;
                    try (Cursor c = a.getContentResolver().query(doc, null, null, null, null)) {
                        exists = c != null && c.moveToFirst();
                    }
                    if (!exists) {
                        missing = true;
                        text = "Missing — it was moved or deleted";
                    } else {
                        long[] t = new long[2];
                        walk(it.uri, DocumentsContract.getTreeDocumentId(it.uri), t, 0);
                        bytes = t[1];
                        text = "Folder · " + t[0] + (t[0] == 1 ? " file · " : " files · ") + Store.human(bytes);
                    }
                } else {
                    try (Cursor c = a.getContentResolver().query(it.uri, null, null, null, null)) {
                        if (c == null || !c.moveToFirst()) {
                            missing = true;
                            text = "Missing — it was moved or deleted";
                        } else {
                            int k = c.getColumnIndex("_size");
                            bytes = k >= 0 && !c.isNull(k) ? c.getLong(k) : 0;
                            text = "File · " + Store.human(bytes);
                        }
                    }
                }
            } catch (Exception e) {
                missing = true;
                text = "Missing — it was moved or deleted";
            }
            f.text = text;
            f.bytes = bytes;
            f.missing = missing;
            f.at = System.currentTimeMillis();
            f.busy = false;
            if (!itemsRenderQueued) {
                itemsRenderQueued = true;
                ui.postDelayed(() -> {
                    itemsRenderQueued = false;
                    if (visible) renderItems();
                }, 150);                          // several items finishing together rebuild the list once
            }
        });
    }

    private void walk(Uri tree, String docId, long[] totals, int depth) {
        if (depth > 40 || totals[0] > 200000) return;
        Uri children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, docId);
        String[] cols = {DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_MIME_TYPE,
                DocumentsContract.Document.COLUMN_SIZE};
        ArrayList<String> dirs = new ArrayList<>();
        try (Cursor c = a.getContentResolver().query(children, cols, null, null, null)) {
            while (c != null && c.moveToNext()) {
                if (DocumentsContract.Document.MIME_TYPE_DIR.equals(c.getString(1))) {
                    dirs.add(c.getString(0));
                } else {
                    totals[0]++;
                    if (!c.isNull(2)) totals[1] += c.getLong(2);
                }
            }
        }
        for (String d : dirs) walk(tree, d, totals, depth + 1);
    }

    private void renderItems() {
        Store.Share s = share();
        boolean running = starting;                 // live shares can still be edited
        itemRows.removeAllViews();
        int n = s.items.size();
        long total = 0;
        int missing = 0;
        for (Store.Item it : s.items) {
            measure(it);
            Info inf = infos.get(it.uri.toString());
            if (inf != null) {
                total += inf.bytes;
                if (inf.missing) missing++;
            }
        }
        summary.setText(n == 0 ? "" : n + (n == 1 ? " item · " : " items · ") + Store.human(total) + (missing > 0 ? " · " + missing + " missing" : ""));
        emptyItems.setVisibility(n == 0 ? View.VISIBLE : View.GONE);
        int shown = expanded ? n : Math.min(n, COLLAPSED_ROWS);
        for (int i = 0; i < shown; i++) itemRows.addView(itemRow(s.items.get(i), running));
        boolean canCollapse = n > COLLAPSED_ROWS;
        moreBtn.setVisibility(canCollapse ? View.VISIBLE : View.GONE);
        if (canCollapse) moreBtn.setText(expanded ? "Show fewer" : "Show all " + n + " items");
        selected.retainAll(uriSet(s));
        boolean hasItems = n > 0;
        selectAllBtn.setVisibility(hasItems ? View.VISIBLE : View.GONE);
        removeBtn.setVisibility(hasItems ? View.VISIBLE : View.GONE);
        clearBtn.setVisibility(hasItems ? View.VISIBLE : View.GONE);
        selectAllBtn.setText(selected.size() == n && n > 0 ? "Select none" : "Select all");
        removeBtn.setText(selected.isEmpty() ? "Remove" : "Remove (" + selected.size() + ")");
        Ui.enable(removeBtn, !running && !selected.isEmpty());
        Ui.enable(clearBtn, !running);
        Ui.enable(filesBtn, !running);
        Ui.enable(folderBtn, !running);
    }

    private static HashSet<Uri> uriSet(Store.Share s) {
        HashSet<Uri> set = new HashSet<>();
        for (Store.Item i : s.items) set.add(i.uri);
        return set;
    }

    private View itemRow(final Store.Item it, boolean running) {
        Info inf = infos.get(it.uri.toString());
        boolean missing = inf != null && inf.missing;
        LinearLayout row = Ui.horizontal(a);
        row.setPadding(Ui.dp(a, 4), Ui.dp(a, 8), Ui.dp(a, 4), Ui.dp(a, 8));
        row.setMinimumHeight(Ui.dp(a, 56));
        row.setBackground(Ui.ripple(a, 0x00000000, 12, 0));
        final android.widget.FrameLayout check = Ui.check(a, selected.contains(it.uri));
        row.addView(check);
        FrameLayout badge = new FrameLayout(a);
        badge.setBackground(Ui.shape(a, Ui.CARD2, 10, 0));
        badge.addView(Ui.image(a, it.dir ? R.drawable.ic_folder : R.drawable.ic_file, missing ? Ui.BAD : (it.dir ? Ui.WARN : 0xff7db4ff), 20),
                new FrameLayout.LayoutParams(Ui.dp(a, 20), Ui.dp(a, 20), Gravity.CENTER));
        row.addView(badge, Ui.margins(Ui.lp(Ui.dp(a, 38), Ui.dp(a, 38)), a, 12, 0, 12, 0));
        LinearLayout col = Ui.vertical(a);
        TextView name = Ui.oneLine(a, it.name, 15, missing ? Ui.BAD : Ui.TEXT, true);
        name.setEllipsize(android.text.TextUtils.TruncateAt.MIDDLE);
        col.addView(name);
        col.addView(Ui.oneLine(a, inf == null ? "Measuring…" : inf.text, 12, missing ? Ui.BAD : Ui.MUTED, false), Ui.margins(Ui.lp(-1, -2), a, 0, 4, 0, 0));
        row.addView(col, Ui.weight(1));
        row.setOnClickListener(v -> {
            if (selected.contains(it.uri)) selected.remove(it.uri);
            else selected.add(it.uri);
            Ui.setCheck(check, selected.contains(it.uri));
            renderItems();
        });
        return row;
    }

    // ------------------------------------------------------------------ chips
    private String chipSig = "";

    private void renderChips() {
        StringBuilder sig = new StringBuilder();
        for (int i = 0; i < shares.size(); i++) {
            Store.Share s = shares.get(i);
            sig.append(s.id).append('|').append(s.name).append('|').append(s.port).append('|')
                    .append(ShareService.isRunning(s.id)).append('|').append(i == cur).append(';');
        }
        if (sig.toString().equals(chipSig) && chips.getChildCount() > 0) return;
        chipSig = sig.toString();
        chips.removeAllViews();
        for (int i = 0; i < shares.size(); i++) {
            final int idx = i;
            Store.Share s = shares.get(i);
            boolean sel = i == cur, run = ShareService.isRunning(s.id);
            LinearLayout chip = Ui.horizontal(a);
            chip.setPadding(Ui.dp(a, 14), Ui.dp(a, 10), Ui.dp(a, 14), Ui.dp(a, 10));
            chip.setBackground(Ui.ripple(a, sel ? Ui.SEL : Ui.CARD, 12, sel ? Ui.ACCENT : Ui.LINE));
            chip.addView(Ui.dot(a, run ? Ui.OK : 0xff4a5363, 8), Ui.margins(Ui.lp(Ui.dp(a, 8), Ui.dp(a, 8)), a, 0, 0, 8, 0));
            String nm = s.name.length() > 14 ? s.name.substring(0, 14) + "…" : s.name;
            chip.addView(Ui.text(a, nm, 13, run ? Ui.OK : (sel ? Ui.TEXT : Ui.MUTED), true));
            chip.addView(Ui.text(a, "  :" + s.port, 12, Ui.MUTED, false));
            chip.setOnClickListener(v -> selectShare(idx));
            chips.addView(chip, Ui.margins(Ui.lp(-2, -2), a, 0, 0, 8, 0));
        }
        TextView add = Ui.button(a, "New share", R.drawable.ic_add, Ui.GHOST, v -> newShare());
        add.setMinHeight(Ui.dp(a, 40));
        chips.addView(add);
    }

    // ------------------------------------------------------------------ run
    private ArrayList<String> selectedIps() {
        ArrayList<String> sel = addrSel.get(share().id);
        if (sel == null) {
            sel = new ArrayList<>();
            String[] c = addr();
            if (c != null) sel.add(c[0]);
        }
        return sel;
    }

    private void pickAddress() {
        if (ShareService.isRunning(share().id) || starting) return;
        addrCacheAt = 0;
        Dialogs.addressMulti(a, "Your addresses", "Use these", selectedIps(), share().publicLink, (list, link) -> applyAddressChoice(list, link));
    }

    private void applyAddressChoice(ArrayList<Net.Addr> list, boolean link) {
        share().publicLink = link;
        save();
        ArrayList<String> ips = new ArrayList<>();
        for (Net.Addr d : list) ips.add(d.ip);
        addrSel.put(share().id, ips);
        if (!list.isEmpty()) addrChoice.put(share().id, new String[]{list.get(0).ip, "  " + list.get(0).label});
        refreshState();
    }

    private void openGenerator() {
        if (ShareService.isRunning(share().id)) return;
        Dialogs.pinGenerator(a, pin -> {
            pinField.setText(pin);
            commit();
        });
    }

    private void start() {
        final Store.Share s = share();
        String err = commit();
        if (err != null) {
            Ui.toast(a, err);
            return;
        }
        if (s.items.isEmpty()) {
            Ui.toast(a, "Add at least one file or folder to this share first");
            return;
        }
        int missing = 0;
        for (Store.Item it : s.items) {
            Info inf = infos.get(it.uri.toString());
            if (inf != null && inf.missing) missing++;
        }
        if (missing == s.items.size()) {
            Ui.toast(a, "None of this share's files or folders exist any more");
            return;
        }
        addrCacheAt = 0;
        if (addr() == null && !s.publicLink) {
            Ui.toast(a, "No network found. Connect to Wi-Fi or turn on the hotspot first");
            return;
        }
        // Ask which addresses to share on (several can be ticked), like the PC does.
        Dialogs.addressMulti(a, "Share on which addresses?", "Start sharing", selectedIps(), s.publicLink, (list, link) -> {
            applyAddressChoice(list, link);
            final ArrayList<String> ips = new ArrayList<>(addrSel.get(s.id));
            final String[] ad = ips.isEmpty() ? new String[]{"", ""} : addrChoice.get(s.id);   // no address = public link only
            starting = true;
            refreshState();
            a.withNotifications(() -> ShareService.start(a, s, ad[0], ad[1], ips));
        });
    }

    private void stopCurrent() {
        final Store.Share s = share();
        Ui.confirm(a, "Stop sharing “" + s.name + "”?", "Any download in progress will be cancelled.", "Stop", true,
                () -> ShareService.stop(a, s.id));
    }

    private void setLink(ShareService.Live l, boolean on) {
        Store.Share s = share();
        if (on) {
            String why = Tunnel.unavailableReason(a);
            if (why != null) {
                Ui.info(a, "Public link not available", why);
                return;
            }
        }
        s.publicLink = on;
        save();
        if (on) {
            ShareService.startLink(a, l.id);
        } else {
            ShareService.stopLink(l.id);
            boolean anyAddr = false;
            for (ShareService.Listener o : l.listeners) if (o.on && !ShareService.LOOPBACK.equals(o.ip)) anyAddr = true;
            if (!anyAddr) ShareService.stop(a, l.id);          // link was the only way in
        }
        refreshState();
    }

    /** The address shown/copied: the share's main one, or the first still listening if that one was stopped. */
    private String mainHost(ShareService.Live l) {
        for (ShareService.Listener x : l.listeners) if (x.on && x.ip.equals(l.host)) return l.host;
        for (ShareService.Listener x : l.listeners) if (x.on && !ShareService.LOOPBACK.equals(x.ip)) return x.ip;
        return l.host;
    }

    // ------------------------------------------------------------------ state refresh
    private void refreshAll() {
        renderChips();
        renderItems();
        refreshState();
    }

    private void refreshState() {
        Store.Share s = share();
        ShareService.Live l = ShareService.LIVE.get(s.id);
        boolean running = l != null;
        if (running) starting = false;
        String err = ShareService.ERRORS.remove(s.id);
        if (err != null) {
            starting = false;
            Ui.info(a, "Could not share “" + s.name + "”", err);
        }
        boolean busy = running || starting;
        nameField.setEnabled(!busy);
        portField.setEnabled(!busy);
        pinField.setEnabled(!busy);
        Ui.enable(pinDice, !busy);
        Ui.enable(addressBox, !busy);
        startBtn.setVisibility(running ? View.GONE : View.VISIBLE);
        stopBtn.setVisibility(running ? View.VISIBLE : View.GONE);
        startBtn.setText(starting ? "Starting…" : "Start sharing");
        Ui.enable(startBtn, !starting);

        String[] c = running ? new String[]{mainHost(l), l.via == null ? "" : l.via} : addr();
        boolean linkOnly = !running && share().publicLink && addrSel.get(s.id) != null && addrSel.get(s.id).isEmpty();
        if (linkOnly) c = new String[]{"Public link only", "  Cloudflare · uses Internet data"};
        addressText.setText(c == null ? "No network found" : c[0]);
        addressSub.setText(c == null ? "Connect to Wi-Fi or turn on the hotspot" : c[1].trim() + (!running && !linkOnly && selectedIps().size() > 1 ? "  ·  +" + (selectedIps().size() - 1) + " more" : "") + (!running && !linkOnly && share().publicLink ? "  ·  + public link" : ""));

        int count = ShareService.activeCount();
        runningBannerBox.setVisibility(count > 1 ? View.VISIBLE : View.GONE);
        runningBanner.setText(count + " shares running");

        liveCard.setVisibility(running ? View.VISIBLE : View.GONE);
        devCard.setVisibility(running ? View.VISIBLE : View.GONE);
        if (running) {
            renderAddresses(l);
            renderDevices(l);
        }
        renderItemsEnabled();
    }

    private void renderItemsEnabled() {
        Store.Share s = share();
        boolean busy = starting;                    // items can be changed while sharing; the share refreshes by itself
        Ui.enable(filesBtn, !busy);
        Ui.enable(folderBtn, !busy);
        Ui.enable(clearBtn, !busy);
        Ui.enable(removeBtn, !busy && !selected.isEmpty());
    }

    private LinearLayout shareCard(boolean on) {
        LinearLayout c = Ui.vertical(a);
        c.setPadding(Ui.dp(a, 16), Ui.dp(a, 14), Ui.dp(a, 12), Ui.dp(a, 14));
        c.setBackground(on ? Ui.shape(a, 0xff10261d, 16, 0xff1d4a37) : Ui.shape(a, Ui.CARD, 16, Ui.LINE));
        return c;
    }

    private TextView smallBtn(String label, int icon, int kind, View.OnClickListener l) {
        TextView b = Ui.button(a, label, icon, kind, l);
        b.setMinHeight(Ui.dp(a, 40));
        return b;
    }

    private void renderAddresses(final ShareService.Live l) {
        ArrayList<Net.Addr> all = cachedAddrs();
        ArrayList<String> ips = new ArrayList<>();
        for (ShareService.Listener x : l.listeners) if (!ShareService.LOOPBACK.equals(x.ip)) ips.add(x.ip);
        for (Net.Addr d : all) if (!ips.contains(d.ip)) ips.add(d.ip);
        final Tunnel tun = l.tunnel;
        StringBuilder sg = new StringBuilder().append(System.identityHashCode(l)).append('#').append(l.port).append('#').append(l.pin)
                .append('#').append(l.e2e).append('#');
        for (String ip : ips) {
            ShareService.Listener x = null;
            for (ShareService.Listener o : l.listeners) if (o.ip.equals(ip)) x = o;
            sg.append(ip).append(x != null && x.on).append(x == null ? "" : x.err).append('|');
        }
        sg.append("link").append(tun == null ? "-" : tun.state() + tun.url() + tun.detail());
        if (sg.toString().equals(addrSig) && addrRows.getChildCount() > 0) return;
        addrSig = sg.toString();
        addrRows.removeAllViews();
        int liveCount = 0;
        for (ShareService.Listener o : l.listeners) if (o.on && !ShareService.LOOPBACK.equals(o.ip)) liveCount++;
        final int liveAddrs = liveCount;
        final boolean linkOn = tun != null && (tun.state() == Tunnel.STARTING || tun.state() == Tunnel.ON);

        for (final String ip : ips) {
            ShareService.Listener x = null;
            for (ShareService.Listener o : l.listeners) if (o.ip.equals(ip)) x = o;
            final boolean on = x != null && x.on;
            String label = "";
            for (Net.Addr d : all) if (d.ip.equals(ip)) label = d.label;
            if (label.trim().isEmpty()) label = "Address";
            LinearLayout card = shareCard(on);
            LinearLayout top = Ui.horizontal(a);
            LinearLayout names = Ui.vertical(a);
            names.addView(Ui.oneLine(a, label.trim(), 13, on ? Ui.OK : Ui.MUTED, true));
            TextView addrText = Ui.oneLine(a, ip + ":" + l.port, 19, on ? Ui.TEXT : Ui.MUTED, true);
            addrText.setTypeface(android.graphics.Typeface.create(android.graphics.Typeface.MONOSPACE, android.graphics.Typeface.BOLD));
            names.addView(addrText, Ui.margins(Ui.lp(-2, -2), a, 0, 4, 0, 0));
            top.addView(names, Ui.weight(1));
            top.addView(smallBtn(on ? "Stop" : "Start", on ? R.drawable.ic_stop : R.drawable.ic_play, on ? Ui.DANGER_KIND : Ui.GHOST, v -> {
                if (!on) {
                    ShareService.setAddress(a, l.id, ip, true);
                    return;
                }
                String msg = liveAddrs <= 1 && linkOn ? "Devices on " + ip + " are disconnected. The share keeps running through the public link."
                        : liveAddrs <= 1 ? "This is the last address, so the whole share stops. Downloads in progress are cancelled."
                        : "Devices connected through " + ip + " are disconnected. The other addresses keep working.";
                Ui.confirm(a, "Stop " + ip + "?", msg, "Stop", true, () -> ShareService.setAddress(a, l.id, ip, false));
            }), Ui.margins(Ui.lp(-2, -2), a, 8, 0, 0, 0));
            card.addView(top);
            if (on) {
                TextView sub = Ui.text(a, "PIN  " + l.pin + "\nIn a browser:  http://" + ip + ":" + l.port + "/", 12, Ui.MUTED, false);
                sub.setLineSpacing(0, 1.2f);
                card.addView(sub, Ui.margins(Ui.lp(-1, -2), a, 0, 10, 0, 12));
                LinearLayout bs = Ui.horizontal(a);
                bs.addView(Ui.button(a, "Copy", R.drawable.ic_copy, Ui.GHOST, v -> Dialogs.copy(a, "PasSend", ip + ":" + l.port + " " + l.pin)), Ui.weight(1));
                bs.addView(Ui.button(a, "QR code", R.drawable.ic_qr, Ui.PRIMARY, v -> Dialogs.showQr(a, ip, l.port, l.pin, l.name)),
                        Ui.margins(Ui.weight(1), a, 10, 0, 0, 0));
                card.addView(bs);
            } else {
                String why = x != null && !x.err.isEmpty() ? "Could not start: " + x.err : "Off";
                card.addView(Ui.text(a, why, 12, x != null && !x.err.isEmpty() ? Ui.BAD : Ui.MUTED, false), Ui.margins(Ui.lp(-1, -2), a, 0, 8, 0, 0));
            }
            addrRows.addView(card, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 10));
        }

        // Public link (Cloudflare): its own card, same layout
        LinearLayout lc = shareCard(linkOn);
        LinearLayout ltop = Ui.horizontal(a);
        LinearLayout lnames = Ui.vertical(a);
        lnames.addView(Ui.oneLine(a, "Public link", 13, linkOn ? Ui.OK : Ui.MUTED, true));
        lnames.addView(Ui.oneLine(a, "Cloudflare · any network", 16, linkOn ? Ui.TEXT : Ui.MUTED, true), Ui.margins(Ui.lp(-2, -2), a, 0, 4, 0, 0));
        ltop.addView(lnames, Ui.weight(1));
        ltop.addView(smallBtn(linkOn ? "Stop" : "Start", linkOn ? R.drawable.ic_stop : R.drawable.ic_play, linkOn ? Ui.DANGER_KIND : Ui.GHOST,
                v -> setLink(l, !linkOn)), Ui.margins(Ui.lp(-2, -2), a, 8, 0, 0, 0));
        lc.addView(ltop);
        final android.widget.Switch e2eSwitch = Ui.toggle(a, "End-to-end encryption", l.e2e && linkOn || (!linkOn && Store.publicE2e(a)),
                (b, on) -> {
                    // Works while sharing: the tunnel (and so the link address) is not restarted. Downloads already running keep
                    // their mode; the next request, and the copied link / QR code, follow the new setting.
                    Store.setPublicE2e(a, on);
                    l.e2e = on;
                    b.post(() -> renderAddresses(l));
                });
        lc.addView(e2eSwitch, Ui.margins(Ui.lp(-1, -2), a, 0, 8, 0, 0));
        if (tun == null) {
            lc.addView(Ui.text(a, "Off", 12, Ui.MUTED, false), Ui.margins(Ui.lp(-1, -2), a, 0, 8, 0, 0));
        } else {
            int st = tun.state();
            final boolean ready = st == Tunnel.ON && !tun.url().isEmpty();
            TextView state = Ui.text(a, st == Tunnel.FAILED ? tun.detail() + "\nTap Start to try again." : tun.detail(), 12,
                    st == Tunnel.ON ? Ui.OK : st == Tunnel.FAILED ? Ui.BAD : Ui.MUTED, false);
            state.setLineSpacing(0, 1.2f);
            lc.addView(state, Ui.margins(Ui.lp(-1, -2), a, 0, 8, 0, 0));
            if (ready) {
                TextView url = Ui.text(a, tun.url(), 14, Ui.TEXT, true);
                url.setTypeface(android.graphics.Typeface.create(android.graphics.Typeface.MONOSPACE, android.graphics.Typeface.BOLD));
                lc.addView(url, Ui.margins(Ui.lp(-1, -2), a, 0, 8, 0, 0));
                TextView sub = Ui.text(a, "PIN  " + l.pin + (l.e2e
                        ? "\nEnd-to-end encrypted: the key travels only inside the copied link and QR code. It can take a few seconds before the link opens on the other device."
                        : "\nNot end-to-end encrypted: files travel over https but can be read by the tunnel provider. It can take a few seconds before the link opens on the other device."), 12, Ui.MUTED, false);
                sub.setLineSpacing(0, 1.2f);
                lc.addView(sub, Ui.margins(Ui.lp(-1, -2), a, 0, 6, 0, 12));
                LinearLayout bs = Ui.horizontal(a);
                bs.addView(Ui.button(a, "Copy link", R.drawable.ic_copy, Ui.GHOST, v -> Dialogs.copy(a, "PasSend", (l.e2e ? E2E.withKey(tun.url(), l.e2eKey) : tun.url()) + " " + l.pin)), Ui.weight(1));
                bs.addView(Ui.button(a, "QR code", R.drawable.ic_qr, Ui.PRIMARY, v -> Dialogs.showLinkQr(a, l.e2e ? E2E.withKey(tun.url(), l.e2eKey) : tun.url(), l.pin, l.name)),
                        Ui.margins(Ui.weight(1), a, 10, 0, 0, 0));
                lc.addView(bs);
            }
        }
        addrRows.addView(lc, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 4));
    }

    private boolean itemsRenderQueued;
    private String devSig = "";

    private void renderDevices(final ShareService.Live l) {
        long now = System.currentTimeMillis();
        ArrayList<ShareService.Client> list = new ArrayList<>(l.clients.values());
        Collections.sort(list, new Comparator<ShareService.Client>() {
            @Override public int compare(ShareService.Client x, ShareService.Client y) {
                return Long.compare(y.last, x.last);
            }
        });
        devStats.setText("↑ " + Store.human((long) l.totalSpeed) + "/s · " + Store.human(l.totalBytes) + " sent · " + l.online() + " online");
        StringBuilder sg = new StringBuilder(devStats.getText()).append(System.identityHashCode(l));
        for (ShareService.Client c : list) {
            sg.append('|').append(c.ip).append(l.blocked.contains(c.ip)).append(c.active.size()).append(c.bytes).append(c.files)
                    .append((long) c.speed).append(c.viaLink).append(c.last / 5000);
            for (ShareService.Active x : c.active.values()) sg.append(x.name).append(x.done * 100 / Math.max(1, x.total));
        }
        if (sg.toString().equals(devSig) && devRows.getChildCount() > 0) return;
        devSig = sg.toString();
        devRows.removeAllViews();
        devEmpty.setVisibility(list.isEmpty() ? View.VISIBLE : View.GONE);
        for (final ShareService.Client c : list) {
            boolean blocked = l.blocked.contains(c.ip);
            ArrayList<ShareService.Active> act = new ArrayList<>(c.active.values());
            String status;
            int color;
            if (blocked) {
                status = "Blocked";
                color = Ui.BAD;
            } else if (!act.isEmpty()) {
                status = "Downloading";
                color = 0xff7db4ff;
            } else if (now - c.last < 30000) {
                status = "Connected";
                color = Ui.OK;
            } else {
                status = "Idle " + Store.eta((now - c.last) / 1000.0);
                color = Ui.MUTED;
            }
            LinearLayout row = Ui.vertical(a);
            row.setPadding(Ui.dp(a, 14), Ui.dp(a, 12), Ui.dp(a, 14), Ui.dp(a, 12));
            row.setBackground(Ui.ripple(a, Ui.CARD2, 12, Ui.LINE));
            LinearLayout top = Ui.horizontal(a);
            top.addView(Ui.oneLine(a, c.viaLink ? c.ip + "  · public link" : c.ip, 15, Ui.TEXT, true), Ui.weight(1));
            top.addView(Ui.pill(a, status, color));
            row.addView(top);
            if (!act.isEmpty()) {
                ShareService.Active first = act.get(0);
                String fn = first.name.substring(first.name.lastIndexOf('/') + 1) + (act.size() > 1 ? "  (+" + (act.size() - 1) + ")" : "");
                row.addView(Ui.oneLine(a, fn, 13, Ui.MUTED, false), Ui.margins(Ui.lp(-1, -2), a, 0, 8, 0, 6));
                Ui.BarView bar = Ui.bar(a);
                bar.set(first.total > 0 ? (float) first.done / first.total : 0f);
                row.addView(bar);
                row.addView(Ui.text(a, (first.total > 0 ? (first.done * 100 / first.total) + "%  ·  " : "") + "↓ " + Store.human((long) c.speed) + "/s",
                        12, Ui.MUTED, false), Ui.margins(Ui.lp(-1, -2), a, 0, 6, 0, 0));
            } else {
                row.addView(Ui.text(a, Store.human(c.bytes) + " sent · " + c.files + (c.files == 1 ? " file" : " files"), 12, Ui.MUTED, false),
                        Ui.margins(Ui.lp(-1, -2), a, 0, 6, 0, 0));
            }
            row.setOnClickListener(v -> deviceMenu(l, c));
            devRows.addView(row, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 8));
        }
        devEvent.setText(l.event);
    }

    private void deviceMenu(final ShareService.Live l, final ShareService.Client c) {
        final boolean blocked = l.blocked.contains(c.ip);
        if (blocked) {
            ShareService.block(l.id, c.ip, false);
            refreshState();
            Ui.toast(a, c.ip + " can connect again");
            return;
        }
        Ui.confirm(a, "Block " + c.ip + "?", "Its downloads from this share stop immediately. Tap the device again to unblock it.", "Block", true, () -> {
            ShareService.block(l.id, c.ip, true);
            refreshState();
        });
    }

    // ------------------------------------------------------------------ lifecycle
    private final Runnable poll = new Runnable() {
        @Override public void run() {
            if (!visible) return;
            refreshState();
            renderChips();
            ui.postDelayed(this, 1000);
        }
    };

    void onShow() {
        visible = true;
        addrCacheAt = 0;
        devSig = "";
        addrSig = "";
        // Do not re-measure every item on each page switch (folder walks are slow); measure() refreshes stale ones itself.
        refreshAll();
        ui.removeCallbacks(poll);
        ui.postDelayed(poll, 1000);
    }

    void onHide() {
        visible = false;
        ui.removeCallbacks(poll);
        Store.Share cs = share();
        boolean changed = !nameField.getText().toString().trim().equals(cs.name) || !portField.getText().toString().trim().equals(cs.port)
                || !pinField.getText().toString().trim().equals(cs.pin);
        if (changed) commit();                    // saving on every page switch caused lag
    }

    void destroy() {
        io.shutdownNow();
    }
}
