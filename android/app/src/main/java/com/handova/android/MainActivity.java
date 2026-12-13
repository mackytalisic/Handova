package com.handova.android;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.google.zxing.integration.android.IntentIntegrator;
import com.google.zxing.integration.android.IntentResult;

import java.util.function.Consumer;

/** App shell: header, the three screens (Send, Receive, History) and a bottom navigation bar. */
public class MainActivity extends Activity {
    static final int REQ_FILES = 11, REQ_FOLDER = 12, REQ_DEST = 13, REQ_NOTIFY = 14, REQ_PHOTO = 15;
    static final int PAGE_SEND = 0, PAGE_RECEIVE = 1, PAGE_HISTORY = 2;

    private LinearLayout root, header, nav;
    private SwipePager content;
    private final View[] navItems = new View[3];
    private final ImageView[] navIcons = new ImageView[3];
    private final TextView[] navLabels = new TextView[3];
    private final View[] navPills = new View[3];
    private TextView badge;
    private SendPage send;
    private ReceivePage receive;
    private HistoryPage history;
    private int page = -1;
    private Consumer<String> scanCallback;
    private Runnable afterPermission;
    private final Handler ticker = new Handler(Looper.getMainLooper());
    private final Runnable tick = new Runnable() {
        @Override public void run() {
            updateBadge();
            ticker.postDelayed(this, 1000);
        }
    };

    private String appVersion() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (PackageManager.NameNotFoundException e) {
            return "";
        }
    }

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().setStatusBarColor(Ui.BG);
        getWindow().setNavigationBarColor(Ui.BG);
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
        } else {
            getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        }
        buildShell();
        send = new SendPage(this);
        receive = new ReceivePage(this);
        history = new HistoryPage(this);
        content.addView(send.view(), new FrameLayout.LayoutParams(-1, -1));
        content.addView(receive.view(), new FrameLayout.LayoutParams(-1, -1));
        content.addView(history.view(), new FrameLayout.LayoutParams(-1, -1));
        show(PAGE_SEND);
    }

    private void buildShell() {
        root = Ui.vertical(this);
        root.setBackgroundColor(Ui.BG);

        header = Ui.horizontal(this);
        header.setPadding(Ui.dp(this, 20), Ui.dp(this, 12), Ui.dp(this, 16), Ui.dp(this, 8));
        ImageView logo = new ImageView(this);
        logo.setImageResource(R.drawable.ic_pas_send);
        header.addView(logo, Ui.lp(Ui.dp(this, 30), Ui.dp(this, 30)));
        TextView title = Ui.text(this, "PasSend  ·  v" + appVersion(), 20, Ui.TEXT, true);
        header.addView(title, Ui.margins(Ui.weight(1), this, 10, 0, 0, 0));
        badge = Ui.text(this, "", 12, Ui.OK, true);
        badge.setPadding(Ui.dp(this, 12), Ui.dp(this, 7), Ui.dp(this, 12), Ui.dp(this, 7));
        badge.setBackground(Ui.ripple(this, Ui.CARD, 16, Ui.LINE));
        badge.setVisibility(View.GONE);
        header.addView(badge);
        root.addView(header, Ui.lp(-1, -2));

        content = new SwipePager(this, new SwipePager.Host() {
            @Override public int current() {
                return Math.max(page, 0);
            }

            @Override public int count() {
                return 3;
            }

            @Override public View page(int i) {
                return i == PAGE_SEND ? send.view() : i == PAGE_RECEIVE ? receive.view() : history.view();
            }

            @Override public void go(int i) {
                show(i);
            }
        });
        root.addView(content, new LinearLayout.LayoutParams(-1, 0, 1f));

        nav = Ui.horizontal(this);
        nav.setBackgroundColor(Ui.SIDE);
        nav.setPadding(Ui.dp(this, 8), Ui.dp(this, 8), Ui.dp(this, 8), Ui.dp(this, 8));
        String[] names = {"Send", "Receive", "History"};
        int[] icons = {R.drawable.ic_upload, R.drawable.ic_download, R.drawable.ic_history};
        for (int i = 0; i < 3; i++) {
            final int idx = i;
            LinearLayout item = Ui.vertical(this);
            item.setGravity(Gravity.CENTER_HORIZONTAL);
            item.setPadding(0, Ui.dp(this, 4), 0, Ui.dp(this, 4));
            FrameLayout pill = new FrameLayout(this);
            ImageView ic = new ImageView(this);
            ic.setImageResource(icons[i]);
            pill.addView(ic, new FrameLayout.LayoutParams(Ui.dp(this, 22), Ui.dp(this, 22), Gravity.CENTER));
            item.addView(pill, Ui.lp(Ui.dp(this, 60), Ui.dp(this, 30)));
            TextView label = Ui.text(this, names[i], 12, Ui.MUTED, true);
            item.addView(label, Ui.margins(Ui.lp(-2, -2), this, 0, 4, 0, 0));
            item.setBackground(Ui.ripple(this, 0x00000000, 14, 0));
            item.setOnClickListener(v -> show(idx));
            nav.addView(item, new LinearLayout.LayoutParams(0, -2, 1f));
            navItems[i] = item;
            navIcons[i] = ic;
            navLabels[i] = label;
            navPills[i] = pill;
        }
        root.addView(nav, Ui.lp(-1, -2));
        setContentView(root);

        root.setOnApplyWindowInsetsListener((v, insets) -> {
            int top, bottom, left, right;
            boolean keyboard;
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                android.graphics.Insets ime = insets.getInsets(WindowInsets.Type.ime());
                top = bars.top;
                left = bars.left;
                right = bars.right;
                keyboard = ime.bottom > bars.bottom;
                bottom = keyboard ? ime.bottom : bars.bottom;
            } else {
                top = insets.getSystemWindowInsetTop();
                left = insets.getSystemWindowInsetLeft();
                right = insets.getSystemWindowInsetRight();
                bottom = insets.getSystemWindowInsetBottom();
                keyboard = bottom > Ui.dp(this, 180);
            }
            root.setPadding(left, top, right, keyboard ? bottom : 0);
            nav.setVisibility(keyboard ? View.GONE : View.VISIBLE);
            nav.setPadding(Ui.dp(this, 8), Ui.dp(this, 8), Ui.dp(this, 8), Ui.dp(this, 8) + (keyboard ? 0 : bottom));
            return Build.VERSION.SDK_INT >= 30 ? WindowInsets.CONSUMED : insets.consumeSystemWindowInsets();
        });
        root.requestApplyInsets();
    }

    void show(int p) {
        if (p == page) return;
        if (page == PAGE_SEND) send.onHide();
        else if (page == PAGE_RECEIVE) receive.onHide();
        else if (page == PAGE_HISTORY) history.onHide();
        page = p;
        send.view().setTranslationX(0);
        receive.view().setTranslationX(0);
        history.view().setTranslationX(0);
        send.view().setVisibility(p == PAGE_SEND ? View.VISIBLE : View.GONE);
        receive.view().setVisibility(p == PAGE_RECEIVE ? View.VISIBLE : View.GONE);
        history.view().setVisibility(p == PAGE_HISTORY ? View.VISIBLE : View.GONE);
        for (int i = 0; i < 3; i++) {
            boolean on = i == p;
            navIcons[i].setImageTintList(ColorStateList.valueOf(on ? Ui.ACCENT : Ui.MUTED));
            navLabels[i].setTextColor(on ? Ui.TEXT : Ui.MUTED);
            navPills[i].setBackground(on ? Ui.shape(this, Ui.SEL, 15, 0) : null);
        }
        if (p == PAGE_SEND) send.onShow();
        else if (p == PAGE_RECEIVE) receive.onShow();
        else history.onShow();
        updateBadge();
    }

    int page() {
        return page;
    }

    private void updateBadge() {
        int sharing = ShareService.activeCount();
        boolean downloading = Downloader.S.active;
        if (sharing == 0 && !downloading) {
            badge.setVisibility(View.GONE);
            return;
        }
        badge.setVisibility(View.VISIBLE);
        if (downloading) {
            badge.setText("↓ Downloading " + (int) (Downloader.S.frac * 100) + "%");
            badge.setTextColor(0xff7db4ff);
            badge.setOnClickListener(v -> show(PAGE_RECEIVE));
        } else {
            badge.setText("● Sharing " + sharing);
            badge.setTextColor(Ui.OK);
            badge.setOnClickListener(v -> show(PAGE_SEND));
        }
    }

    // ------------------------------------------------------------------ shared helpers for the pages
    void scan(Consumer<String> cb) {
        scanCallback = cb;
        new IntentIntegrator(this).setDesiredBarcodeFormats(IntentIntegrator.QR_CODE).setPrompt("Scan the PasSend share QR")
                .setBeepEnabled(false).setOrientationLocked(true).initiateScan();
    }

    private Consumer<String> photoCallback;

    /** Lets the person pick a picture (photo or screenshot) of a share QR code and reads the code out of it. */
    void pickQrPhoto(Consumer<String> cb) {
        photoCallback = cb;
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT).setType("image/*").addCategory(Intent.CATEGORY_OPENABLE);
        startActivityForResult(i, REQ_PHOTO);
    }

    private void readPhoto(final Uri uri) {
        final Consumer<String> cb = photoCallback;
        photoCallback = null;
        Ui.toast(this, "Reading the QR code…");
        new Thread(() -> {
            String text = null;
            String error = null;
            try {
                text = Net.decodeQr(this, uri);
            } catch (Exception e) {
                error = Net.friendly(e);
            }
            final String t = text, err = error;
            runOnUiThread(() -> {
                if (t != null && cb != null) cb.accept(t);
                else Ui.toast(this, err != null ? err : "No QR code found in that picture");
            });
        }, "fb-qr-photo").start();
    }

    /** Android 13+ asks before showing notifications; shares and downloads work either way, so continue regardless. */
    void withNotifications(Runnable then) {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
            afterPermission = then;
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, REQ_NOTIFY);
        } else {
            then.run();
        }
    }

    @Override public void onRequestPermissionsResult(int code, String[] perms, int[] results) {
        super.onRequestPermissionsResult(code, perms, results);
        if (code == REQ_NOTIFY && afterPermission != null) {
            Runnable r = afterPermission;
            afterPermission = null;
            r.run();
        }
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        IntentResult scan = IntentIntegrator.parseActivityResult(request, result, data);
        if (scan != null) {
            Consumer<String> cb = scanCallback;
            scanCallback = null;
            if (scan.getContents() != null && cb != null) cb.accept(scan.getContents());
            return;
        }
        if (result != RESULT_OK || data == null) return;
        if (request == REQ_PHOTO) {
            if (data.getData() != null) readPhoto(data.getData());
        } else if (request == REQ_FILES) {
            send.onFilesPicked(data);
        } else if (request == REQ_FOLDER) {
            if (data.getData() != null) send.onFolderPicked(data.getData());
        } else if (request == REQ_DEST) {
            Uri u = data.getData();
            if (u != null) {
                int flags = data.getFlags() & (Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
                try {
                    getContentResolver().takePersistableUriPermission(u, flags);
                } catch (Exception ignored) {
                }
                Store.setDestination(this, u);
                receive.onDestinationChanged();
            }
        }
    }

    @Override protected void onStart() {
        super.onStart();
        ticker.post(tick);
        if (page == PAGE_SEND) send.onShow();
        else if (page == PAGE_RECEIVE) receive.onShow();
        else if (page == PAGE_HISTORY) history.onShow();
    }

    @Override protected void onStop() {
        ticker.removeCallbacks(tick);
        if (page == PAGE_SEND) send.onHide();
        else if (page == PAGE_RECEIVE) receive.onHide();
        else if (page == PAGE_HISTORY) history.onHide();
        Store.History.flush();
        super.onStop();
    }

    @Override public void onBackPressed() {
        if (page != PAGE_SEND) show(PAGE_SEND);
        else super.onBackPressed();
    }

    @Override protected void onDestroy() {
        send.destroy();
        receive.destroy();
        super.onDestroy();
    }
}
