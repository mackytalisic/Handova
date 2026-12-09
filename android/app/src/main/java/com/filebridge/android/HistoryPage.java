package com.filebridge.android;

import android.app.DownloadManager;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.provider.DocumentsContract;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.Locale;

/** The History screen: everything sent and received, like the PC History tab. */
final class HistoryPage {
    private final MainActivity a;
    private final LinearLayout root;
    private final ListView list;
    private final TextView[] tabs = new TextView[2];
    private final TextView count;
    private final TextView clear;
    private final View empty;
    private final TextView emptyTitle;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private ArrayList<JSONObject> rows = new ArrayList<>();
    private int kind;            // 0 = sent, 1 = received
    private int seen = -1;
    private boolean visible;
    private final SimpleDateFormat fmt = new SimpleDateFormat("MMM d, HH:mm", Locale.getDefault());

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
            return row(rows.get(i));
        }
    };

    HistoryPage(MainActivity a) {
        this.a = a;
        root = Ui.vertical(a);
        LinearLayout head = Ui.vertical(a);
        head.setPadding(Ui.dp(a, 16), Ui.dp(a, 6), Ui.dp(a, 16), Ui.dp(a, 8));
        head.addView(Ui.text(a, "History", 28, Ui.TEXT, true));
        head.addView(Ui.text(a, "Everything you sent and received, saved on this phone.", 13, Ui.MUTED, false),
                Ui.margins(Ui.lp(-1, -2), a, 0, 6, 0, 14));

        LinearLayout seg = Ui.horizontal(a);
        seg.setBackground(Ui.shape(a, Ui.CARD2, 12, Ui.LINE));
        seg.setPadding(Ui.dp(a, 3), Ui.dp(a, 3), Ui.dp(a, 3), Ui.dp(a, 3));
        String[] names = {"Sent", "Received"};
        for (int i = 0; i < 2; i++) {
            final int idx = i;
            TextView t = Ui.text(a, names[i], 14, Ui.MUTED, true);
            t.setGravity(Gravity.CENTER);
            t.setPadding(0, Ui.dp(a, 10), 0, Ui.dp(a, 10));
            t.setOnClickListener(v -> {
                kind = idx;
                refresh(true);
            });
            seg.addView(t, new LinearLayout.LayoutParams(0, -2, 1f));
            tabs[i] = t;
        }
        head.addView(seg);

        LinearLayout bar = Ui.horizontal(a);
        count = Ui.text(a, "", 12, Ui.MUTED, false);
        bar.addView(count, Ui.weight(1));
        clear = Ui.button(a, "Clear history", R.drawable.ic_delete, Ui.FLAT, v -> clearHistory());
        clear.setMinHeight(Ui.dp(a, 36));
        bar.addView(clear);
        head.addView(bar, Ui.margins(Ui.lp(-1, -2), a, 0, 8, 0, 0));
        root.addView(head);

        FrameLayout body = new FrameLayout(a);
        list = new ListView(a);
        list.setDivider(null);
        list.setSelector(new android.graphics.drawable.ColorDrawable(Color.TRANSPARENT));
        list.setOverScrollMode(View.OVER_SCROLL_NEVER);
        list.setVerticalScrollBarEnabled(false);
        list.setClipToPadding(false);
        list.setPadding(Ui.dp(a, 16), Ui.dp(a, 4), Ui.dp(a, 16), Ui.dp(a, 16));
        list.setAdapter(adapter);
        body.addView(list, new FrameLayout.LayoutParams(-1, -1));
        empty = Ui.emptyState(a, R.drawable.ic_history, "Nothing sent yet", "Files you share from this phone show up here.");
        emptyTitle = (TextView) ((LinearLayout) empty).getChildAt(1);
        FrameLayout.LayoutParams ep = new FrameLayout.LayoutParams(-1, -2, Gravity.CENTER);
        body.addView(empty, ep);
        root.addView(body, new LinearLayout.LayoutParams(-1, 0, 1f));
        refresh(true);
    }

    View view() {
        return root;
    }

    private void styleTabs() {
        for (int i = 0; i < 2; i++) {
            boolean on = i == kind;
            tabs[i].setTextColor(on ? 0xffffffff : Ui.MUTED);
            tabs[i].setBackground(on ? Ui.shape(a, Ui.ACCENT, 10, 0) : null);
        }
    }

    private void refresh(boolean force) {
        int v = Store.History.version();
        if (!force && v == seen) return;
        seen = v;
        rows = Store.History.items(a, kind == 0 ? "sent" : "received");
        styleTabs();
        int n = rows.size();
        count.setText(n + (n == 1 ? " entry" : " entries"));
        Ui.enable(clear, n > 0);
        empty.setVisibility(n == 0 ? View.VISIBLE : View.GONE);
        ((TextView) ((LinearLayout) empty).getChildAt(1)).setText(kind == 0 ? "Nothing sent yet" : "Nothing downloaded yet");
        ((TextView) ((LinearLayout) empty).getChildAt(2)).setText(kind == 0 ? "Files other devices download from this phone show up here."
                : "Files you download from a sender show up here.");
        adapter.notifyDataSetChanged();
    }

    private void clearHistory() {
        final String k = kind == 0 ? "sent" : "received";
        Ui.confirm(a, "Clear the " + k + " history?", "This can't be undone.", "Clear", true, () -> {
            Store.History.clear(a, k);
            refresh(true);
        });
    }

    private View row(final JSONObject e) {
        FrameLayout wrap = new FrameLayout(a);
        wrap.setPadding(0, 0, 0, Ui.dp(a, 8));
        LinearLayout card = Ui.vertical(a);
        card.setPadding(Ui.dp(a, 14), Ui.dp(a, 12), Ui.dp(a, 14), Ui.dp(a, 12));
        card.setBackground(Ui.ripple(a, Ui.CARD, 14, Ui.LINE));

        String status = e.optString("status");
        String label;
        int color;
        switch (status) {
            case "complete": label = "Complete"; color = Ui.OK; break;
            case "interrupted": label = "Interrupted"; color = Ui.WARN; break;
            case "failed": label = "Failed"; color = Ui.BAD; break;
            default: label = "Cancelled"; color = Ui.MUTED; break;
        }
        String when = fmt.format(new Date((long) (e.optDouble("ts") * 1000)));
        String title, line2, line3;
        if (kind == 0) {
            title = e.optString("file");
            String device = e.optString("device", e.optString("ip"));
            String share = e.optString("share");
            line2 = device + (share.isEmpty() ? "" : "  ·  " + share);
            String size = Store.human(e.optLong("bytes"));
            if (status.equals("interrupted") && e.optLong("size") > 0) size += " of " + Store.human(e.optLong("size"));
            line3 = when + "  ·  " + size;
        } else {
            JSONArray items = e.optJSONArray("items");
            StringBuilder b = new StringBuilder();
            if (items != null) {
                for (int i = 0; i < items.length(); i++) {
                    if (i > 0) b.append(", ");
                    b.append(items.optString(i));
                }
            }
            title = b.length() == 0 ? "Download" : b.toString();
            int files = e.optInt("files");
            line2 = "From " + e.optString("src") + "  ·  " + files + (files == 1 ? " file" : " files");
            String dest = e.optString("dest");
            line3 = when + "  ·  " + Store.human(e.optLong("bytes")) + (dest.isEmpty() ? "" : "  ·  " + dest);
        }
        LinearLayout top = Ui.horizontal(a);
        TextView t = Ui.oneLine(a, title, 15, Ui.TEXT, true);
        t.setEllipsize(android.text.TextUtils.TruncateAt.MIDDLE);
        top.addView(t, Ui.weight(1));
        top.addView(Ui.pill(a, label, color), Ui.margins(Ui.lp(-2, -2), a, 10, 0, 0, 0));
        card.addView(top);
        card.addView(Ui.oneLine(a, line2, 13, Ui.MUTED, false), Ui.margins(Ui.lp(-1, -2), a, 0, 7, 0, 0));
        card.addView(Ui.oneLine(a, line3, 12, 0xff6b7486, false), Ui.margins(Ui.lp(-1, -2), a, 0, 5, 0, 0));
        if (kind == 1) card.setOnClickListener(v -> openFolder(e));
        wrap.addView(card, new FrameLayout.LayoutParams(-1, -2));
        return wrap;
    }

    private void openFolder(JSONObject e) {
        try {
            String u = e.optString("dest_uri");
            if (u.isEmpty()) {
                a.startActivity(new Intent(DownloadManager.ACTION_VIEW_DOWNLOADS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            } else {
                Uri tree = Uri.parse(u);
                Uri doc = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree));
                Intent i = new Intent(Intent.ACTION_VIEW).setDataAndType(doc, DocumentsContract.Document.MIME_TYPE_DIR)
                        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
                a.startActivity(i);
            }
        } catch (Exception ex) {
            Ui.toast(a, "Could not open that folder");
        }
    }

    private final Runnable poll = new Runnable() {
        @Override public void run() {
            if (!visible) return;
            refresh(false);
            ui.postDelayed(this, 1500);
        }
    };

    void onShow() {
        visible = true;
        refresh(true);
        ui.removeCallbacks(poll);
        ui.postDelayed(poll, 1500);
    }

    void onHide() {
        visible = false;
        ui.removeCallbacks(poll);
    }
}
