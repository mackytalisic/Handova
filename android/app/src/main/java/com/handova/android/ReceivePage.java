package com.handova.android;

import android.content.Intent;
import android.database.Cursor;
import android.graphics.Color;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.provider.DocumentsContract;
import android.text.Editable;
import android.text.TextUtils;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.TextView;

import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** The Receive screen: saved senders, a live folder tree, search, multi-select and download. */
final class ReceivePage {
    private static final int ROW_PAGE = 600;
    private static final int T_ENTRY = 0, T_LOADING = 1, T_NOTE = 2, T_MORE = 3;

    private static class Row {
        int type;
        String path = "", name = "", text = "";
        boolean dir, open;
        long size;
        int depth;
    }

    private static class Idx {
        final String path;
        final boolean dir;
        final long size;

        Idx(String path, boolean dir, long size) {
            this.path = path;
            this.dir = dir;
            this.size = size;
        }
    }

    private final MainActivity a;
    private final LinearLayout root;
    private final ListView list;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService io = Executors.newCachedThreadPool();
    private boolean visible, firstShow = true;

    // senders
    private ArrayList<Store.Sender> senders;
    private int[] status = new int[0];
    private int cur = -1;
    private int gen, watchGen;

    // tree
    private final HashMap<String, List<Net.Entry>> listings = new HashMap<>();
    private final HashMap<String, String> sigs = new HashMap<>();
    private final HashMap<String, String> errors = new HashMap<>();
    private final HashSet<String> expanded = new HashSet<>(), loading = new HashSet<>();
    private final LinkedHashMap<String, Boolean> selected = new LinkedHashMap<>();
    private final ArrayList<Row> rows = new ArrayList<>();
    private int rowLimit = ROW_PAGE;
    private boolean refreshing, again, indexing, reindex;
    private String lastSync = "";
    private ArrayList<Idx> index;
    private String query = "";
    private Runnable searchJob;

    // views
    private LinearLayout chips, emptySenders, filesBox;
    private TextView connText, routeText, selInfo, selAllBtn, clearSelBtn, destText, dlSel, dlAll, resultLine;
    private View sendersActions, actionsBox, progressBox;
    private View editBtn, refreshBtn, removeBtn;
    private EditText search;
    private android.widget.Switch autoSwitch;
    private TextView progTitle, progStats, progDetail;
    private Ui.BarView progBar;
    private TextView cancelBtn, pauseBtn, clearQueueBtn, minQueueBtn;
    private boolean queueMin;
    private LinearLayout queueBox, queueRows;
    private String queueSig = "";
    private boolean pauseShown;

    private final BaseAdapter adapter = new BaseAdapter() {
        @Override public int getCount() {
            return rows.size();
        }

        @Override public Object getItem(int i) {
            return rows.get(i);
        }

        @Override public long getItemId(int i) {
            return i;
        }

        @Override public View getView(int i, View convert, ViewGroup parent) {
            return rowView(rows.get(i));
        }
    };

    ReceivePage(MainActivity a) {
        this.a = a;
        senders = Store.senders(a);
        status = new int[senders.size()];
        root = Ui.vertical(a);

        list = new ListView(a);
        list.setDivider(null);
        list.setSelector(new android.graphics.drawable.ColorDrawable(Color.TRANSPARENT));
        list.setOverScrollMode(View.OVER_SCROLL_NEVER);
        list.setVerticalScrollBarEnabled(false);
        list.setClipToPadding(false);
        list.setPadding(Ui.dp(a, 16), 0, Ui.dp(a, 16), Ui.dp(a, 12));
        list.setItemsCanFocus(true);
        list.addHeaderView(buildHeader(), null, false);
        list.setAdapter(adapter);
        root.addView(list, new LinearLayout.LayoutParams(-1, 0, 1f));
        root.addView(buildBottomBar(), Ui.lp(-1, -2));
        renderSenders();
        updateDestination();
        updateProgress();
        updateSelection();
    }

    View view() {
        return root;
    }

    // ------------------------------------------------------------------ layout
    private View buildHeader() {
        LinearLayout h = Ui.vertical(a);
        // senders card
        LinearLayout card = Ui.card(a);
        LinearLayout top = Ui.horizontal(a);
        top.addView(Ui.text(a, "Senders", 16, Ui.TEXT, true), Ui.weight(1));
        top.addView(Ui.button(a, "Add sender", R.drawable.ic_add, Ui.PRIMARY, v -> addSender()));
        card.addView(top);

        HorizontalScrollView hs = new HorizontalScrollView(a);
        hs.setHorizontalScrollBarEnabled(false);
        hs.setOverScrollMode(View.OVER_SCROLL_NEVER);
        chips = Ui.horizontal(a);
        hs.addView(chips);
        card.addView(hs, Ui.margins(Ui.lp(-1, -2), a, 0, 12, 0, 0));
        emptySenders = (LinearLayout) Ui.emptyState(a, R.drawable.ic_download, "No senders yet", "Add one with its address (or https link) and PIN, or scan its QR code.");
        card.addView(emptySenders);

        LinearLayout acts = Ui.horizontal(a);
        acts.addView(Ui.button(a, "Scan QR", R.drawable.ic_scan, Ui.GHOST, v -> a.scan(this::scanned)), Ui.weight(1));
        acts.addView(Ui.button(a, "Photo", R.drawable.ic_qr, Ui.GHOST, v -> a.pickQrPhoto(this::scanned)), Ui.margins(Ui.weight(1), a, 8, 0, 0, 0));
        acts.addView(Ui.button(a, "Nearby", R.drawable.ic_nearby, Ui.GHOST, v -> nearby()), Ui.margins(Ui.weight(1), a, 8, 0, 0, 0));
        editBtn = Ui.iconButton(a, R.drawable.ic_edit, Ui.TEXT, v -> editSender());
        refreshBtn = Ui.iconButton(a, R.drawable.ic_refresh, Ui.TEXT, v -> {
            if (cur >= 0) connect(cur);
        });
        removeBtn = Ui.iconButton(a, R.drawable.ic_delete, Ui.BAD, v -> removeSender());
        acts.addView(editBtn, Ui.margins(Ui.lp(Ui.dp(a, 44), Ui.dp(a, 44)), a, 6, 0, 0, 0));
        acts.addView(refreshBtn, Ui.lp(Ui.dp(a, 44), Ui.dp(a, 44)));
        acts.addView(removeBtn, Ui.lp(Ui.dp(a, 44), Ui.dp(a, 44)));
        sendersActions = acts;
        card.addView(acts, Ui.margins(Ui.lp(-1, -2), a, 0, 12, 0, 0));
        h.addView(card, Ui.lp(-1, -2));

        // files section header
        filesBox = Ui.vertical(a);
        connText = Ui.text(a, "Select a sender to connect", 13, Ui.MUTED, true);
        connText.setLineSpacing(0, 1.15f);
        filesBox.addView(connText, Ui.margins(Ui.lp(-1, -2), a, 2, 18, 0, 0));
        routeText = Ui.text(a, "", 12, Ui.MUTED, false);
        routeText.setVisibility(View.GONE);
        filesBox.addView(routeText, Ui.margins(Ui.lp(-1, -2), a, 2, 6, 0, 0));
        autoSwitch = Ui.toggle(a, "Auto refresh the file list", Store.autoRefresh(a), (b, on) -> {
            Store.setAutoRefresh(a, on);
            if (on) {
                if (visible) startWatch();
            } else {
                watchGen++;                  // stops the live-update loop; the refresh button still reloads on demand
            }
        });
        filesBox.addView(autoSwitch, Ui.margins(Ui.lp(-1, -2), a, 2, 8, 2, 0));
        search = Ui.field(a, "Search every file on the sender…", "");
        search.setCompoundDrawables(Ui.icon(a, R.drawable.ic_search, Ui.MUTED, 18), null, null, null);
        search.setCompoundDrawablePadding(Ui.dp(a, 10));
        search.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH);
        search.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int st, int c, int af) {
            }

            @Override public void onTextChanged(CharSequence s, int st, int b, int c) {
            }

            @Override public void afterTextChanged(Editable s) {
                onQuery(s.toString());
            }
        });
        filesBox.addView(search, Ui.margins(Ui.lp(-1, -2), a, 0, 12, 0, 8));

        LinearLayout tools = Ui.horizontal(a);
        selInfo = Ui.oneLine(a, "", 12, Ui.MUTED, false);
        tools.addView(selInfo, Ui.weight(1));
        selAllBtn = Ui.button(a, "Select all", 0, Ui.FLAT, v -> selectAllVisible());
        selAllBtn.setMinHeight(Ui.dp(a, 36));
        clearSelBtn = Ui.button(a, "Clear", 0, Ui.FLAT, v -> {
            selected.clear();
            updateSelection();
            adapter.notifyDataSetChanged();
        });
        clearSelBtn.setMinHeight(Ui.dp(a, 36));
        tools.addView(selAllBtn);
        tools.addView(clearSelBtn);
        filesBox.addView(tools, Ui.margins(Ui.lp(-1, -2), a, 2, 0, -8, 4));
        filesBox.setVisibility(View.GONE);
        h.addView(filesBox);
        return h;
    }

    private View buildBottomBar() {
        LinearLayout bar = Ui.vertical(a);
        bar.setBackgroundColor(Ui.SIDE);
        bar.addView(Ui.divider(a));
        FrameLayout holder = new FrameLayout(a);
        holder.setPadding(Ui.dp(a, 16), Ui.dp(a, 12), Ui.dp(a, 16), Ui.dp(a, 12));

        // idle: destination + download buttons
        LinearLayout actions = Ui.vertical(a);
        resultLine = Ui.text(a, "", 13, Ui.MUTED, true);
        resultLine.setLineSpacing(0, 1.15f);
        resultLine.setVisibility(View.GONE);
        actions.addView(resultLine, Ui.margins(Ui.lp(-1, -2), a, 2, 0, 0, 10));
        LinearLayout dest = Ui.horizontal(a);
        dest.setPadding(Ui.dp(a, 12), Ui.dp(a, 10), Ui.dp(a, 12), Ui.dp(a, 10));
        dest.setBackground(Ui.ripple(a, Ui.CARD2, 12, Ui.LINE));
        dest.addView(Ui.image(a, R.drawable.ic_folder_open, Ui.MUTED, 20), Ui.margins(Ui.lp(Ui.dp(a, 20), Ui.dp(a, 20)), a, 0, 0, 10, 0));
        destText = Ui.oneLine(a, "Downloads", 14, Ui.TEXT, true);
        dest.addView(destText, Ui.weight(1));
        dest.addView(Ui.text(a, "Change", 12, Ui.ACCENT, true));
        dest.setOnClickListener(v -> pickDestination());
        actions.addView(dest, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 10));
        LinearLayout btns = Ui.horizontal(a);
        dlAll = Ui.button(a, "Download all", 0, Ui.GHOST, v -> download(true));
        dlSel = Ui.button(a, "Download selected", R.drawable.ic_download, Ui.PRIMARY, v -> download(false));
        btns.addView(dlAll, Ui.lp(-2, -2));
        btns.addView(dlSel, Ui.margins(Ui.weight(1), a, 10, 0, 0, 0));
        actions.addView(btns);
        actionsBox = actions;

        // busy: progress, pause/cancel and the queue
        LinearLayout prog = Ui.vertical(a);
        LinearLayout pt = Ui.horizontal(a);
        pt.setGravity(Gravity.CENTER_VERTICAL);
        progTitle = Ui.oneLine(a, "Idle", 14, Ui.TEXT, true);
        pt.addView(progTitle, Ui.weight(1));
        pauseBtn = Ui.button(a, "Pause", R.drawable.ic_pause, Ui.GHOST, v -> {
            if (Downloader.S.paused) Downloader.resume();
            else Downloader.pause();
        });
        pauseBtn.setMinHeight(Ui.dp(a, 38));
        pt.addView(pauseBtn, Ui.margins(Ui.lp(-2, -2), a, 10, 0, 0, 0));
        cancelBtn = Ui.button(a, "Cancel", R.drawable.ic_stop, Ui.DANGER_KIND, v -> Ui.confirm(a, "Cancel the download?",
                Downloader.S.queued > 0 ? "Files already saved stay on your phone. The next download in the queue starts right away."
                        : "Files already saved stay on your phone.", "Cancel download", true, Downloader::cancel));
        cancelBtn.setMinHeight(Ui.dp(a, 38));
        pt.addView(cancelBtn, Ui.margins(Ui.lp(-2, -2), a, 8, 0, 0, 0));
        prog.addView(pt);
        progBar = Ui.bar(a);
        prog.addView(progBar, Ui.margins(Ui.lp(-1, Ui.dp(a, 6)), a, 0, 12, 0, 10));
        progStats = Ui.text(a, " ", 12, Ui.TEXT, false);
        prog.addView(progStats);
        progDetail = Ui.oneLine(a, " ", 12, Ui.MUTED, false);
        prog.addView(progDetail, Ui.margins(Ui.lp(-1, -2), a, 0, 4, 0, 0));

        // queue panel: waiting downloads, each can be cancelled
        queueBox = Ui.vertical(a);
        queueBox.setPadding(Ui.dp(a, 12), Ui.dp(a, 8), Ui.dp(a, 4), Ui.dp(a, 8));
        queueBox.setBackground(Ui.ripple(a, Ui.CARD2, 12, Ui.LINE));
        LinearLayout qh = Ui.horizontal(a);
        qh.setGravity(Gravity.CENTER_VERTICAL);
        TextView qt = Ui.text(a, "Queue", 13, Ui.TEXT, true);
        qt.setOnClickListener(v -> toggleQueueMin());
        qh.addView(qt, Ui.weight(1));
        minQueueBtn = Ui.button(a, "Minimize", 0, Ui.FLAT, v -> toggleQueueMin());
        minQueueBtn.setMinHeight(Ui.dp(a, 32));
        qh.addView(minQueueBtn, Ui.lp(-2, -2));
        clearQueueBtn = Ui.button(a, "Clear all", 0, Ui.FLAT, v -> Ui.confirm(a, "Clear the queue?",
                "The download that is running keeps going.", "Clear queue", true, Downloader::clearQueue));
        clearQueueBtn.setMinHeight(Ui.dp(a, 32));
        qh.addView(clearQueueBtn, Ui.lp(-2, -2));
        queueBox.addView(qh);
        queueRows = Ui.vertical(a);
        queueBox.addView(queueRows);
        prog.addView(queueBox, Ui.margins(Ui.lp(-1, -2), a, 0, 10, 0, 0));
        queueBox.setVisibility(View.GONE);
        progressBox = prog;
        prog.setVisibility(View.GONE);

        LinearLayout stack = Ui.vertical(a);
        stack.addView(prog, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 12));
        stack.addView(actions);
        holder.addView(stack);
        bar.addView(holder);
        return bar;
    }

    // ------------------------------------------------------------------ senders
    private void saveSenders() {
        Store.saveSenders(a, senders);
    }

    private void renderSenders() {
        chips.removeAllViews();
        boolean none = senders.isEmpty();
        emptySenders.setVisibility(none ? View.VISIBLE : View.GONE);
        sendersActions.setVisibility(View.VISIBLE);
        Ui.enable(editBtn, cur >= 0);
        Ui.enable(refreshBtn, cur >= 0);
        Ui.enable(removeBtn, cur >= 0);
        chips.setVisibility(none ? View.GONE : View.VISIBLE);
        int[] colors = {0xff4a5363, Ui.WARN, Ui.OK, Ui.BAD};
        for (int i = 0; i < senders.size(); i++) {
            final int idx = i;
            Store.Sender s = senders.get(i);
            boolean sel = i == cur;
            LinearLayout chip = Ui.horizontal(a);
            chip.setPadding(Ui.dp(a, 14), Ui.dp(a, 10), Ui.dp(a, 14), Ui.dp(a, 10));
            chip.setBackground(Ui.ripple(a, sel ? Ui.SEL : Ui.CARD2, 12, sel ? Ui.ACCENT : Ui.LINE));
            chip.addView(Ui.dot(a, colors[Math.min(3, status[i])], 8), Ui.margins(Ui.lp(Ui.dp(a, 8), Ui.dp(a, 8)), a, 0, 0, 10, 0));
            LinearLayout col = Ui.vertical(a);
            col.addView(Ui.oneLine(a, s.name, 14, sel ? Ui.TEXT : Ui.MUTED, true));
            col.addView(Ui.oneLine(a, s.address(), 11, Ui.MUTED, false), Ui.margins(Ui.lp(-2, -2), a, 0, 3, 0, 0));
            chip.addView(col, Ui.lp(-2, -2));
            chip.setOnClickListener(v -> connect(idx));
            chips.addView(chip, Ui.margins(Ui.lp(-2, -2), a, 0, 0, 8, 0));
        }
    }

    private void addSender() {
        Dialogs.senderForm(a, null, false, this::added);
    }

    private void scanned(String text) {
        Store.Sender d = Net.parsePayload(text);
        if (d == null) Ui.toast(a, "That QR code is not a PasSend share");
        else added(d);
    }

    private void nearby() {
        Dialogs.nearby(a, (ip, port, name) -> Dialogs.senderForm(a, new Store.Sender(name, ip, Integer.toString(port), ""), false, this::added));
    }

    private void added(Store.Sender s) {
        int idx = -1;
        for (int i = 0; i < senders.size(); i++) if (senders.get(i).same(s)) idx = i;
        if (idx >= 0) {
            if (s.key.isEmpty()) s.key = senders.get(idx).key;
            senders.set(idx, s);
        } else {
            senders.add(s);
            status = java.util.Arrays.copyOf(status, senders.size());
            idx = senders.size() - 1;
        }
        saveSenders();
        connect(idx);
    }

    private void editSender() {
        if (cur < 0) {
            Ui.toast(a, "Select a sender to edit");
            return;
        }
        if (Downloader.S.active) {
            Ui.toast(a, "Finish or cancel the active download first");
            return;
        }
        final int idx = cur;
        Dialogs.senderForm(a, senders.get(idx), true, s -> {
            senders.set(idx, s);
            saveSenders();
            connect(idx);
        });
    }

    private void removeSender() {
        if (cur < 0) return;
        final int idx = cur;
        Ui.confirm(a, "Remove “" + senders.get(idx).name + "”?", "The saved address and PIN are deleted from this phone.", "Remove", true, () -> {
            gen++;
            watchGen++;
            senders.remove(idx);
            status = new int[senders.size()];
            saveSenders();
            cur = -1;
            clearTree();
            setConn("Select a sender to connect", Ui.MUTED);
            filesBox.setVisibility(View.GONE);
            renderSenders();
        });
    }

    // ------------------------------------------------------------------ connect / verify
    private void setConn(String text, int color) {
        connText.setText(text);
        connText.setTextColor(color);
    }

    private void clearTree() {
        listings.clear();
        sigs.clear();
        errors.clear();
        expanded.clear();
        loading.clear();
        selected.clear();
        rows.clear();
        index = null;
        query = "";
        rowLimit = ROW_PAGE;
        if (search != null && search.getText().length() > 0) search.setText("");
        adapter.notifyDataSetChanged();
        updateSelection();
    }

    private void connect(final int idx) {
        if (idx < 0 || idx >= senders.size()) return;
        final Store.Sender s = senders.get(idx);
        gen++;
        watchGen++;
        final int g = gen;
        cur = idx;
        Store.setLastSender(a, idx);
        for (int i = 0; i < status.length; i++) if (i == idx) status[i] = 1;
        filesBox.setVisibility(View.VISIBLE);
        clearTree();
        setConn("Connecting to " + s.address() + " …", Ui.MUTED);
        routeText.setVisibility(View.VISIBLE);
        routeText.setText("Checking network route…");
        routeText.setTextColor(Ui.MUTED);
        renderSenders();
        io.execute(() -> {
            long t0 = System.currentTimeMillis();
            try {
                final List<Net.Entry> root = Net.list(s, "", 8000);
                final long ms = System.currentTimeMillis() - t0;
                ui.post(() -> connected(idx, g, root, ms));
            } catch (final Exception e) {
                ui.post(() -> connectFailed(idx, g, Net.friendly(e)));
            }
        });
        io.execute(() -> {
            final Net.Route r = Net.route(s);
            ui.post(() -> {
                if (g != gen) return;
                routeText.setVisibility(View.VISIBLE);
                routeText.setText(r.text);
                routeText.setTextColor(r.text.contains("no Internet data") ? Ui.OK : Ui.WARN);
            });
        });
    }

    private void connectFailed(int idx, int g, String why) {
        if (idx < status.length) status[idx] = 3;
        renderSenders();
        if (g != gen) return;
        routeText.setVisibility(View.GONE);
        setConn("✖  Could not connect: " + why, Ui.BAD);
    }

    private void connected(int idx, int g, List<Net.Entry> root, long ms) {
        if (idx < status.length) status[idx] = 2;
        renderSenders();
        if (g != gen) return;
        listings.put("", root);
        sigs.put("", sig(root));
        lastSync = "";
        setConn("✔  Connected to " + senders.get(idx).name + "  ·  " + ms + " ms  ·  " + root.size() + " item(s)", Ui.OK);
        rebuild();
        startIndex();
        if (visible) startWatch();
    }

    private static String sig(List<Net.Entry> l) {
        ArrayList<String> p = new ArrayList<>();
        for (Net.Entry e : l) p.add(e.name + "|" + e.dir + "|" + e.size);
        java.util.Collections.sort(p);
        return TextUtils.join("\n", p);
    }

    // ------------------------------------------------------------------ live updates
    private void startWatch() {
        if (!Store.autoRefresh(a)) return;
        if (cur < 0 || status.length <= cur || status[cur] != 2) return;
        watchGen++;
        final int wg = watchGen, g = gen;
        final Store.Sender s = senders.get(cur);
        new Thread(() -> {
            long since = 0;
            String mode = "push", lastEpoch = null;
            long lastVer = -1;
            int fails = 0;
            while (wg == watchGen) {
                try {
                    if (mode.equals("push")) {
                        JSONObject j = Net.changes(s, since, 25);
                        String epoch = j.optString("epoch");
                        long ver = j.optLong("version");
                        boolean recovered = fails > 0;
                        fails = 0;
                        since = ver;
                        boolean changed = lastVer >= 0 && (ver != lastVer || !epoch.equals(lastEpoch));
                        if (wg == watchGen && (recovered || changed)) ui.post(() -> refresh(g, true));
                        lastVer = ver;
                        lastEpoch = epoch;
                    } else {
                        Thread.sleep(6000);
                        if (wg == watchGen) ui.post(() -> refresh(g, false));
                    }
                } catch (Net.HttpErr e) {
                    if (e.code == 404 && mode.equals("push")) {
                        mode = "poll";
                        continue;
                    }
                    fails++;
                    since = 0;
                    if (fails == 3) ui.post(() -> linkLost(g));
                    sleep(Math.min(2000L * fails, 15000L));
                } catch (InterruptedException e) {
                    return;
                } catch (Exception e) {
                    fails++;
                    since = 0;
                    if (fails == 3) ui.post(() -> linkLost(g));
                    sleep(Math.min(2000L * fails, 15000L));
                }
            }
        }, "fb-watch").start();
    }

    private static void sleep(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException ignored) {
        }
    }

    private void linkLost(int g) {
        if (g == gen && cur >= 0) setConn("⚠  Connection to the sender lost — retrying…", Ui.WARN);
    }

    private void refresh(final int g, final boolean push) {
        if (g != gen || cur < 0) return;
        if (refreshing) {
            again = again || push;
            return;
        }
        refreshing = true;
        final Store.Sender s = senders.get(cur);
        final ArrayList<String> dirs = new ArrayList<>();
        dirs.add("");
        if (query.isEmpty()) dirs.addAll(expanded);
        io.execute(() -> {
            final HashMap<String, List<Net.Entry>> res = new HashMap<>();
            boolean bad = false;
            for (String d : dirs) {
                try {
                    res.put(d, Net.list(s, d, 30000));
                } catch (Net.HttpErr e) {
                    if (e.code != 404 && d.isEmpty()) {
                        bad = true;
                        break;
                    }
                } catch (Exception e) {
                    if (d.isEmpty()) {
                        bad = true;
                        break;
                    }
                }
            }
            final boolean failed = bad;
            ui.post(() -> applyRefresh(g, res, failed, push));
        });
    }

    private void applyRefresh(int g, HashMap<String, List<Net.Entry>> res, boolean bad, boolean push) {
        refreshing = false;
        if (g != gen || cur < 0) return;
        if (bad) {
            setConn("⚠  Can't reach the sender — retrying…", Ui.WARN);
            return;
        }
        boolean changed = false;
        for (Map.Entry<String, List<Net.Entry>> e : res.entrySet()) {
            String sg = sig(e.getValue());
            if (!sg.equals(sigs.get(e.getKey()))) {
                changed = true;
                sigs.put(e.getKey(), sg);
            }
            listings.put(e.getKey(), e.getValue());
        }
        // folders that vanished from their parent are dropped
        for (String d : new ArrayList<>(expanded)) {
            if (!exists(d)) {
                expanded.remove(d);
                listings.remove(d);
                sigs.remove(d);
                changed = true;
            }
        }
        for (String p : new ArrayList<>(selected.keySet())) {
            if (!exists(p)) {
                selected.remove(p);
                changed = true;
            }
        }
        if (changed) {
            lastSync = new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date());
            if (query.isEmpty()) rebuild();
            updateSelection();
        }
        if (changed || push) {
            index = null;
            if (!query.isEmpty() || changed) startIndex();
        }
        if (query.isEmpty()) {
            List<Net.Entry> root = listings.get("");
            setConn("✔  Connected to " + senders.get(cur).name + "  ·  " + (root == null ? 0 : root.size()) + " item(s)"
                    + (lastSync.isEmpty() ? "" : "  ·  updated " + lastSync), Ui.OK);
        }
        if (again) {
            again = false;
            refresh(g, true);
        }
    }

    /** False when the parent folder is listed and no longer contains the item. */
    private boolean exists(String path) {
        int k = path.lastIndexOf('/');
        String parent = k < 0 ? "" : path.substring(0, k), name = k < 0 ? path : path.substring(k + 1);
        List<Net.Entry> l = listings.get(parent);
        if (l == null) return true;
        for (Net.Entry e : l) if (e.name.equals(name)) return true;
        return false;
    }

    // ------------------------------------------------------------------ search index
    private void startIndex() {
        if (cur < 0) return;
        if (indexing) {
            reindex = true;
            return;
        }
        indexing = true;
        final int g = gen;
        final Store.Sender s = senders.get(cur);
        io.execute(() -> {
            final ArrayList<Idx> out = new ArrayList<>();
            boolean ok = true;
            try {
                Net.walk(s, "", (path, dir, size) -> out.add(new Idx(path, dir, size)), () -> g != gen, 200000);
            } catch (Exception e) {
                ok = false;
            }
            final boolean good = ok;
            ui.post(() -> {
                indexing = false;
                if (reindex && g == gen) {
                    reindex = false;
                    startIndex();
                    return;
                }
                reindex = false;
                if (g != gen) return;
                if (good) index = out;
                if (!query.isEmpty()) rebuild();
            });
        });
    }

    private void onQuery(final String q) {
        if (searchJob != null) ui.removeCallbacks(searchJob);
        searchJob = () -> {
            query = q.trim().toLowerCase(Locale.ROOT);
            rowLimit = ROW_PAGE;
            if (cur < 0) return;
            if (query.isEmpty()) {
                rebuild();
                refresh(gen, false);
                List<Net.Entry> root = listings.get("");
                setConn("✔  Connected to " + senders.get(cur).name + "  ·  " + (root == null ? 0 : root.size()) + " item(s)", Ui.OK);
            } else {
                if (index == null) {
                    startIndex();
                    setConn("Indexing the sender's files… results appear in a moment", Ui.WARN);
                }
                rebuild();
            }
        };
        ui.postDelayed(searchJob, 250);
    }

    // ------------------------------------------------------------------ tree rows
    private void rebuild() {
        rows.clear();
        if (!query.isEmpty()) {
            if (index == null) {
                Row r = new Row();
                r.type = T_NOTE;
                r.text = "Indexing the sender's files…";
                rows.add(r);
            } else {
                int hits = 0;
                for (Idx i : index) {
                    if (!i.path.toLowerCase(Locale.ROOT).contains(query)) continue;
                    hits++;
                    if (rows.size() < rowLimit) {
                        Row r = new Row();
                        r.type = T_ENTRY;
                        r.path = i.path;
                        r.name = i.path;
                        r.dir = i.dir;
                        r.size = i.size;
                        rows.add(r);
                    }
                }
                if (hits == 0) {
                    Row r = new Row();
                    r.type = T_NOTE;
                    r.text = "No matches";
                    rows.add(r);
                } else if (hits > rows.size()) {
                    addMore(hits - rows.size());
                }
                setConn(hits + " match(es) for “" + query + "”", Ui.TEXT);
            }
        } else {
            addDir("", 0);
            List<Net.Entry> root = listings.get("");
            if (rows.isEmpty() && root != null && root.isEmpty()) {
                Row r = new Row();
                r.type = T_NOTE;
                r.text = "This sender is not sharing anything yet.";
                rows.add(r);
            }
        }
        adapter.notifyDataSetChanged();
        updateSelection();
    }

    private void addMore(int remaining) {
        Row r = new Row();
        r.type = T_MORE;
        r.text = "Show more  (" + remaining + " more)";
        rows.add(r);
    }

    private void addDir(String path, int depth) {
        List<Net.Entry> l = listings.get(path);
        if (l == null) return;
        for (Net.Entry e : l) {
            if (rows.size() >= rowLimit) {
                addMore(-1);
                rows.get(rows.size() - 1).text = "Show more";
                return;
            }
            Row r = new Row();
            r.type = T_ENTRY;
            r.path = Net.join(path, e.name);
            r.name = e.name;
            r.dir = e.dir;
            r.size = e.size;
            r.depth = depth;
            r.open = e.dir && expanded.contains(r.path);
            rows.add(r);
            if (r.open) {
                if (loading.contains(r.path)) {
                    Row lr = new Row();
                    lr.type = T_LOADING;
                    lr.depth = depth + 1;
                    rows.add(lr);
                } else if (errors.containsKey(r.path)) {
                    Row nr = new Row();
                    nr.type = T_NOTE;
                    nr.depth = depth + 1;
                    nr.text = errors.get(r.path);
                    rows.add(nr);
                } else {
                    List<Net.Entry> kids = listings.get(r.path);
                    if (kids != null && kids.isEmpty()) {
                        Row nr = new Row();
                        nr.type = T_NOTE;
                        nr.depth = depth + 1;
                        nr.text = "(empty folder)";
                        rows.add(nr);
                    }
                    addDir(r.path, depth + 1);
                }
            }
        }
    }

    private void toggleOpen(final Row r) {
        if (expanded.contains(r.path)) {
            expanded.remove(r.path);
            rebuild();
            return;
        }
        expanded.add(r.path);
        errors.remove(r.path);
        if (listings.containsKey(r.path)) {
            rebuild();
            return;
        }
        loading.add(r.path);
        rebuild();
        final int g = gen;
        final Store.Sender s = senders.get(cur);
        io.execute(() -> {
            List<Net.Entry> res = null;
            String err = null;
            boolean gone = false;
            try {
                res = Net.list(s, r.path, 30000);
            } catch (Net.HttpErr e) {
                gone = e.code == 404;
                err = gone ? "(this folder was moved or deleted)" : "(failed to list)";
            } catch (Exception e) {
                err = "(failed to list)";
            }
            final List<Net.Entry> fr = res;
            final String fe = err;
            final boolean fg = gone;
            ui.post(() -> {
                if (g != gen) return;
                loading.remove(r.path);
                if (fr != null) {
                    listings.put(r.path, fr);
                    sigs.put(r.path, sig(fr));
                } else {
                    errors.put(r.path, fe);
                    if (fg) refresh(g, true);
                }
                rebuild();
            });
        });
    }

    private void toggleSelect(Row r) {
        if (selected.containsKey(r.path)) selected.remove(r.path);
        else selected.put(r.path, r.dir);
        updateSelection();
        adapter.notifyDataSetChanged();
    }

    private void selectAllVisible() {
        boolean all = true;
        for (Row r : rows) if (r.type == T_ENTRY && !selected.containsKey(r.path)) all = false;
        for (Row r : rows) {
            if (r.type != T_ENTRY) continue;
            if (all) selected.remove(r.path);
            else selected.put(r.path, r.dir);
        }
        updateSelection();
        adapter.notifyDataSetChanged();
    }

    private void updateSelection() {
        int n = selected.size();
        selInfo.setText(n == 0 ? "Tap a folder to open it · tick items to download" : n + " selected");
        selInfo.setTextColor(n == 0 ? Ui.MUTED : Ui.ACCENT);
        clearSelBtn.setVisibility(n == 0 ? View.GONE : View.VISIBLE);
        boolean any = false;
        for (Row r : rows) if (r.type == T_ENTRY) any = true;
        selAllBtn.setVisibility(any ? View.VISIBLE : View.GONE);
        boolean busy = Downloader.S.active;
        dlSel.setText(n == 0 ? (busy ? "Queue selected" : "Download selected")
                : (busy ? "Queue selected (" : "Download selected (") + n + ")");
        dlAll.setText(busy ? "Queue all" : "Download all");
        Ui.enable(dlSel, n > 0);
        Ui.enable(dlAll, true);
    }

    private View rowView(final Row r) {
        LinearLayout row = Ui.horizontal(a);
        int indent = Ui.dp(a, 4 + r.depth * 18);
        if (r.type != T_ENTRY) {
            row.setPadding(indent + Ui.dp(a, 52), Ui.dp(a, 8), Ui.dp(a, 8), Ui.dp(a, 8));
            if (r.type == T_LOADING) {
                row.addView(Ui.text(a, "Loading…", 13, Ui.MUTED, false));
            } else if (r.type == T_NOTE) {
                row.addView(Ui.text(a, r.text, 13, Ui.MUTED, false));
            } else {
                TextView more = Ui.button(a, r.text, R.drawable.ic_expand, Ui.GHOST, v -> {
                    rowLimit += ROW_PAGE;
                    rebuild();
                });
                row.setPadding(0, Ui.dp(a, 6), 0, Ui.dp(a, 6));
                row.addView(more, Ui.lp(-1, -2));
            }
            return row;
        }
        boolean sel = selected.containsKey(r.path);
        row.setPadding(indent, Ui.dp(a, 4), Ui.dp(a, 8), Ui.dp(a, 4));
        row.setMinimumHeight(Ui.dp(a, 54));
        row.setBackground(Ui.ripple(a, sel ? Ui.SEL : 0x00000000, 12, 0));
        FrameLayout hit = new FrameLayout(a);
        FrameLayout check = Ui.check(a, sel);
        hit.addView(check, new FrameLayout.LayoutParams(Ui.dp(a, 24), Ui.dp(a, 24), Gravity.CENTER));
        hit.setOnClickListener(v -> toggleSelect(r));
        row.addView(hit, Ui.lp(Ui.dp(a, 44), Ui.dp(a, 44)));
        FrameLayout badge = new FrameLayout(a);
        badge.setBackground(Ui.shape(a, Ui.CARD2, 10, 0));
        badge.addView(Ui.image(a, r.dir ? R.drawable.ic_folder : R.drawable.ic_file, r.dir ? Ui.WARN : 0xff7db4ff, 20),
                new FrameLayout.LayoutParams(Ui.dp(a, 20), Ui.dp(a, 20), Gravity.CENTER));
        row.addView(badge, Ui.margins(Ui.lp(Ui.dp(a, 36), Ui.dp(a, 36)), a, 2, 0, 12, 0));
        LinearLayout col = Ui.vertical(a);
        TextView name = Ui.oneLine(a, r.name, 15, Ui.TEXT, true);
        name.setEllipsize(!query.isEmpty() ? TextUtils.TruncateAt.START : TextUtils.TruncateAt.MIDDLE);
        col.addView(name);
        String info = r.dir ? "Folder" : Store.human(r.size);
        col.addView(Ui.oneLine(a, info, 12, Ui.MUTED, false), Ui.margins(Ui.lp(-1, -2), a, 0, 3, 0, 0));
        row.addView(col, Ui.weight(1));
        boolean tree = r.dir && query.isEmpty();
        if (tree) row.addView(Ui.image(a, r.open ? R.drawable.ic_expand : R.drawable.ic_chevron, Ui.MUTED, 22));
        row.setOnClickListener(v -> {
            if (tree) toggleOpen(r);
            else toggleSelect(r);
        });
        row.setOnLongClickListener(v -> {
            toggleSelect(r);
            return true;
        });
        return row;
    }

    // ------------------------------------------------------------------ download
    private void pickDestination() {
        final Ui.Sheet s = Ui.sheet(a, "Save downloads to", "Choose where received files are saved on this phone.");
        s.add(option(R.drawable.ic_download, "Downloads folder", "The default Downloads folder on this phone", Store.destination(a) == null, () -> {
            s.dismiss();
            Store.setDestination(a, null);
            updateDestination();
        }), Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 8));
        s.add(option(R.drawable.ic_folder_open, "Choose another folder…", "Pick any folder, including an SD card", Store.destination(a) != null, () -> {
            s.dismiss();
            Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
            i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                    | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION | Intent.FLAG_GRANT_PREFIX_URI_PERMISSION);
            a.startActivityForResult(i, MainActivity.REQ_DEST);
        }));
        s.show();
    }

    private View option(int icon, String title, String sub, boolean selected, final Runnable go) {
        LinearLayout row = Ui.horizontal(a);
        row.setPadding(Ui.dp(a, 14), Ui.dp(a, 12), Ui.dp(a, 14), Ui.dp(a, 12));
        row.setBackground(Ui.ripple(a, selected ? Ui.SEL : Ui.CARD2, 12, selected ? Ui.ACCENT : Ui.LINE));
        row.addView(Ui.image(a, icon, selected ? Ui.ACCENT : Ui.MUTED, 22), Ui.margins(Ui.lp(Ui.dp(a, 22), Ui.dp(a, 22)), a, 0, 0, 14, 0));
        LinearLayout col = Ui.vertical(a);
        col.addView(Ui.text(a, title, 15, Ui.TEXT, true));
        col.addView(Ui.text(a, sub, 12, Ui.MUTED, false), Ui.margins(Ui.lp(-1, -2), a, 0, 4, 0, 0));
        row.addView(col, Ui.weight(1));
        if (selected) row.addView(Ui.image(a, R.drawable.ic_check, Ui.ACCENT, 20));
        row.setOnClickListener(v -> go.run());
        return row;
    }

    void onDestinationChanged() {
        updateDestination();
    }

    private String destKey = "\u0000";
    private String destLabel = "Downloads";

    private void updateDestination() {
        Uri t = Store.destination(a);
        String key = t == null ? "" : t.toString();
        if (key.equals(destKey)) {                // the folder lookup is a slow provider call; only redo it when the folder changed
            destText.setText(destLabel);
            return;
        }
        destKey = key;
        String label = "Downloads";
        if (t != null) {
            label = "Selected folder";
            try {
                Uri doc = DocumentsContract.buildDocumentUriUsingTree(t, DocumentsContract.getTreeDocumentId(t));
                try (Cursor c = a.getContentResolver().query(doc, new String[]{DocumentsContract.Document.COLUMN_DISPLAY_NAME}, null, null, null)) {
                    if (c != null && c.moveToFirst() && c.getString(0) != null) label = c.getString(0);
                }
            } catch (Exception ignored) {
            }
        }
        destLabel = label;
        destText.setText(label);
    }

    private void download(final boolean everything) {
        if (cur < 0 || status[cur] != 2) {
            Ui.toast(a, "Connect to a sender first");
            return;
        }
        final ArrayList<Downloader.Pick> picks = new ArrayList<>();
        if (!everything) {
            for (Map.Entry<String, Boolean> e : selected.entrySet()) picks.add(new Downloader.Pick(e.getKey(), e.getValue()));
            if (picks.isEmpty()) {
                Ui.toast(a, "Select files or folders to download");
                return;
            }
        }
        final Store.Sender s = senders.get(cur);
        a.withNotifications(() -> {
            boolean now = Downloader.start(a, s, picks, everything, Store.destination(a));
            if (!now) Ui.toast(a, "Added to the queue");
            if (!everything) {
                selected.clear();
                adapter.notifyDataSetChanged();
            }
            updateProgress();
        });
    }

    private final Runnable progressListener = this::updateProgress;

    private void updateProgress() {
        Downloader.State st = Downloader.S;
        boolean active = st.active;
        progressBox.setVisibility(active ? View.VISIBLE : View.GONE);
        if (active) {
            progTitle.setText(st.paused ? "Paused · " + st.title : st.title);
            progBar.set(st.frac);
            progStats.setText(st.stats);
            progDetail.setText(st.detail);
            if (st.paused != pauseShown) {
                pauseShown = st.paused;
                pauseBtn.setText(pauseShown ? "Resume" : "Pause");
                pauseBtn.setCompoundDrawables(Ui.icon(a, pauseShown ? R.drawable.ic_play : R.drawable.ic_pause, Ui.TEXT, 18), null, null, null);
            }
            renderQueue();
        } else {
            queueSig = "";
        }
        String t = st.title;
        boolean showResult = !active && !t.equals("Idle") && !t.startsWith("Checking") && !t.startsWith("Downloading");
        resultLine.setVisibility(showResult ? View.VISIBLE : View.GONE);
        if (showResult) {
            resultLine.setText(t);
            resultLine.setTextColor(st.ok ? Ui.OK : (t.startsWith("Cancelled") ? Ui.MUTED : Ui.BAD));
        }
        updateSelection();
    }

    private void toggleQueueMin() {
        queueMin = !queueMin;
        applyQueueMin();
    }

    /** Minimized: only the "Queue (n)" header stays; the rows and Clear all are hidden. */
    private void applyQueueMin() {
        queueRows.setVisibility(queueMin ? View.GONE : View.VISIBLE);
        clearQueueBtn.setVisibility(queueMin ? View.GONE : View.VISIBLE);
        minQueueBtn.setText(queueMin ? "Show" : "Minimize");
    }

    /** Rebuilds the queue panel only when the waiting list changed. */
    private void renderQueue() {
        final List<Downloader.Job> jobs = Downloader.queued();
        StringBuilder sig = new StringBuilder();
        for (Downloader.Job j : jobs) sig.append(j.id).append(',');
        if (sig.toString().equals(queueSig)) return;
        queueSig = sig.toString();
        queueRows.removeAllViews();
        queueBox.setVisibility(jobs.isEmpty() ? View.GONE : View.VISIBLE);
        ((TextView) ((LinearLayout) queueBox.getChildAt(0)).getChildAt(0)).setText("Queue (" + jobs.size() + ")");
        applyQueueMin();
        int shown = Math.min(jobs.size(), 4);
        for (int i = 0; i < shown; i++) {
            final Downloader.Job j = jobs.get(i);
            LinearLayout row = Ui.horizontal(a);
            row.setGravity(Gravity.CENTER_VERTICAL);
            TextView name = Ui.oneLine(a, (i + 1) + ".  " + j.label + "  ·  " + j.sender.name, 13, Ui.MUTED, false);
            row.addView(name, Ui.weight(1));
            row.addView(Ui.iconButton(a, R.drawable.ic_close, Ui.MUTED, v -> Downloader.removeQueued(j.id)), Ui.lp(Ui.dp(a, 40), Ui.dp(a, 40)));
            queueRows.addView(row);
        }
        if (jobs.size() > shown) {
            queueRows.addView(Ui.text(a, "+ " + (jobs.size() - shown) + " more waiting", 12, Ui.MUTED, false),
                    Ui.margins(Ui.lp(-2, -2), a, 0, 2, 0, 6));
        }
    }

    // ------------------------------------------------------------------ lifecycle
    private long lastShowRefresh;

    void onShow() {
        visible = true;
        Downloader.listener = progressListener;
        updateDestination();
        updateProgress();
        if (firstShow) {
            firstShow = false;
            int last = Store.lastSender(a);
            if (last >= 0 && last < senders.size()) connect(last);
        } else if (cur >= 0 && status.length > cur && status[cur] == 2) {
            startWatch();
            long now = android.os.SystemClock.elapsedRealtime();
            if (now - lastShowRefresh > 4000 && Store.autoRefresh(a)) {       // quick tab switching must not re-list the sender each time
                lastShowRefresh = now;
                refresh(gen, true);
            }
        }
    }

    void onHide() {
        visible = false;
        if (Downloader.listener == progressListener) Downloader.listener = null;
        watchGen++;
    }

    void destroy() {
        gen++;
        watchGen++;
        io.shutdownNow();
    }
}
