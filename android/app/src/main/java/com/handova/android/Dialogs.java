package com.handova.android;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Typeface;
import android.view.Gravity;
import android.view.View;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.function.Consumer;

/** Bottom sheets shared by the Send and Receive screens. */
final class Dialogs {
    private Dialogs() {}

    static void copy(Context c, String label, String text) {
        ClipboardManager cm = (ClipboardManager) c.getSystemService(Context.CLIPBOARD_SERVICE);
        if (cm != null) cm.setPrimaryClip(ClipData.newPlainText(label, text));
        Ui.toast(c, "Copied");
    }

    /** A selectable pill used for options. */
    static TextView chip(Context c, String label, boolean selected, View.OnClickListener l) {
        TextView t = Ui.text(c, label, 13, selected ? 0xffffffff : Ui.TEXT, true);
        t.setGravity(Gravity.CENTER);
        t.setPadding(Ui.dp(c, 14), Ui.dp(c, 9), Ui.dp(c, 14), Ui.dp(c, 9));
        t.setBackground(Ui.ripple(c, selected ? Ui.ACCENT : Ui.CARD2, 18, selected ? Ui.ACCENT : Ui.LINE));
        t.setClickable(true);
        t.setOnClickListener(l);
        return t;
    }

    // ------------------------------------------------------------------ PIN generator
    static void pinGenerator(final MainActivity a, final Consumer<String> use) {
        final Ui.Sheet s = Ui.sheet(a, "PIN generator", "Make a random PIN for this share. Anyone with the address and PIN can download its files.");
        final int[] lens = {4, 6, 8, 10, 12};
        final String[] modes = {"Numbers", "Letters & numbers", "Easy to read"};
        final int[] len = {Store.pinLength(a)}, mode = {Store.pinMode(a)};
        final String[] pin = {""};

        final TextView shown = Ui.text(a, "", 30, Ui.TEXT, true);
        shown.setTypeface(Typeface.create(Typeface.MONOSPACE, Typeface.BOLD));
        shown.setGravity(Gravity.CENTER);
        shown.setLetterSpacing(0.14f);
        shown.setPadding(Ui.dp(a, 12), Ui.dp(a, 22), Ui.dp(a, 12), Ui.dp(a, 22));
        shown.setBackground(Ui.shape(a, Ui.CARD2, 14, Ui.LINE));
        final TextView strength = Ui.text(a, "", 12, Ui.MUTED, false);
        strength.setGravity(Gravity.CENTER);

        final LinearLayout lenRow = Ui.horizontal(a), modeRow = Ui.horizontal(a);
        final Runnable[] rebuild = new Runnable[1];
        final Runnable regen = () -> {
            pin[0] = Store.randomPin(len[0], mode[0]);
            shown.setText(pin[0]);
            int set = mode[0] == 0 ? 10 : mode[0] == 1 ? 62 : 32;
            double bits = len[0] * Math.log(set) / Math.log(2);
            String word = bits < 20 ? "Weak" : bits < 33 ? "Fair" : bits < 45 ? "Good" : "Strong";
            strength.setText(word + " · " + len[0] + " characters");
            strength.setTextColor(bits < 20 ? Ui.BAD : bits < 33 ? Ui.WARN : Ui.OK);
        };
        rebuild[0] = () -> {
            lenRow.removeAllViews();
            for (int i = 0; i < lens.length; i++) {
                final int v = lens[i];
                lenRow.addView(chip(a, Integer.toString(v), v == len[0], x -> {
                    len[0] = v;
                    rebuild[0].run();
                    regen.run();
                }), Ui.margins(Ui.lp(-2, -2), a, 0, 0, 8, 0));
            }
            modeRow.removeAllViews();
            for (int i = 0; i < modes.length; i++) {
                final int v = i;
                modeRow.addView(chip(a, modes[i], v == mode[0], x -> {
                    mode[0] = v;
                    rebuild[0].run();
                    regen.run();
                }), Ui.margins(Ui.lp(-2, -2), a, 0, 0, 8, 0));
            }
        };
        rebuild[0].run();
        regen.run();

        s.add(shown);
        s.add(strength, Ui.margins(Ui.lp(-1, -2), a, 0, 10, 0, 16));
        s.add(Ui.label(a, "Length"));
        HorizontalScrollView h1 = new HorizontalScrollView(a);
        h1.setHorizontalScrollBarEnabled(false);
        h1.addView(lenRow);
        s.add(h1, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 14));
        s.add(Ui.label(a, "Characters"));
        HorizontalScrollView h2 = new HorizontalScrollView(a);
        h2.setHorizontalScrollBarEnabled(false);
        h2.addView(modeRow);
        s.add(h2, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 18));

        LinearLayout row = Ui.horizontal(a);
        row.addView(Ui.button(a, "New PIN", R.drawable.ic_dice, Ui.GHOST, v -> regen.run()), Ui.weight(1));
        row.addView(Ui.button(a, "Copy", R.drawable.ic_copy, Ui.GHOST, v -> copy(a, "PIN", pin[0])), Ui.margins(Ui.weight(1), a, 10, 0, 0, 0));
        s.add(row);
        s.add(Ui.button(a, "Use this PIN", R.drawable.ic_check, Ui.PRIMARY, v -> {
            Store.setPinOptions(a, len[0], mode[0]);
            s.dismiss();
            use.accept(pin[0]);
        }), Ui.margins(Ui.lp(-1, -2), a, 0, 10, 0, 0));
        s.show();
    }

    // ------------------------------------------------------------------ add / edit sender
    static void senderForm(final MainActivity a, final Store.Sender existing, final Consumer<Store.Sender> save) {
        senderForm(a, existing, existing != null, save);
    }

    /** `initial` pre-fills the fields; `editing` only changes the wording (Save changes / Add sender). */
    static void senderForm(final MainActivity a, final Store.Sender existing, final boolean editing, final Consumer<Store.Sender> save) {
        final Ui.Sheet s = Ui.sheet(a, editing ? "Edit sender" : "Add sender",
                "Scan the QR code on the sender, find it nearby, or type its details.");
        LinearLayout quick = Ui.horizontal(a);
        s.add(quick, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 14));

        s.add(Ui.label(a, "Address  (ip:port or https:// link)"));
        final EditText addr = Ui.field(a, "192.168.1.20:" + Store.DEFAULT_PORT, existing != null ? existing.address() : "");
        addr.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_VARIATION_URI);
        s.add(addr, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 12));
        s.add(Ui.label(a, "PIN"));
        final EditText pin = Ui.field(a, "PIN shown on the sender", existing != null ? existing.pin : "");
        final String initialPin = existing != null ? existing.pin : "";
        s.add(Ui.secretField(a, pin, false), Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 12));
        s.add(Ui.label(a, "Name  (optional)"));
        final EditText name = Ui.field(a, "e.g. Office PC", existing != null && !existing.name.equals(existing.host) ? existing.name : "");
        s.add(name, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 16));

        quick.addView(Ui.button(a, "Scan QR", R.drawable.ic_scan, Ui.GHOST, v -> a.scan(text -> {
            Store.Sender d = Net.parsePayload(text);
            if (d == null) {
                Ui.toast(a, "That QR code is not a PasSend share");
                return;
            }
            s.dismiss();
            save.accept(d);
        })), Ui.weight(1));
        quick.addView(Ui.button(a, "Photo", R.drawable.ic_qr, Ui.GHOST, v -> a.pickQrPhoto(text -> {
            Store.Sender d = Net.parsePayload(text);
            if (d == null) {
                Ui.toast(a, "That QR code is not a PasSend share");
                return;
            }
            s.dismiss();
            save.accept(d);
        })), Ui.margins(Ui.weight(1), a, 10, 0, 0, 0));
        quick.addView(Ui.button(a, "Nearby", R.drawable.ic_nearby, Ui.GHOST, v -> nearby(a, (ip, port, n) -> {
            addr.setText(ip + ":" + port);
            if (name.getText().toString().trim().isEmpty()) name.setText(n);
            pin.requestFocus();
        })), Ui.margins(Ui.weight(1), a, 10, 0, 0, 0));

        s.add(Ui.button(a, editing ? "Save changes" : "Add sender", editing ? R.drawable.ic_check : R.drawable.ic_add, Ui.PRIMARY, v -> {
            String ad = addr.getText().toString().trim(), pn = pin.getText().toString().trim();
            Store.Sender d = ad.isEmpty() ? null : pn.isEmpty() ? (ad.contains("pin=") ? Net.parsePayload(ad) : null) : Net.parsePayload(ad + " " + pn);
            // A PIN the person typed or changed here wins over a (possibly old) ?pin= inside a pasted link.
            if (d != null && !pn.isEmpty() && !pn.equals(initialPin)) d.pin = pn;
            if (d != null && d.pin.isEmpty()) d = null;
            if (d != null && d.key.isEmpty() && existing != null && existing.same(d)) d.key = existing.key;   // keep the E2E key when only the name/PIN is edited
            if (d == null) {
                Ui.toast(a, "Address and PIN are required");
                return;
            }
            String nm = name.getText().toString().trim();
            if (!nm.isEmpty()) d.name = nm;
            s.dismiss();
            save.accept(d);
        }));
        s.show();
    }

    interface Picked {
        void pick(String ip, int port, String name);
    }

    static void nearby(final MainActivity a, final Picked picked) {
        final Ui.Sheet s = Ui.sheet(a, "Nearby senders", "Looking for PasSend senders on your Wi-Fi, hotspot and LAN.");
        final TextView status = Ui.text(a, "Scanning…", 13, Ui.MUTED, false);
        final Ui.BarView bar = Ui.bar(a);
        final LinearLayout results = Ui.vertical(a);
        final boolean[] stop = {false};
        s.dialog.setOnDismissListener(d -> stop[0] = true);
        s.add(status);
        s.add(bar, Ui.margins(Ui.lp(-1, Ui.dp(a, 6)), a, 0, 10, 0, 12));
        s.add(results);
        s.show();
        new Thread(() -> {
            final List<Net.Found> found = Net.nearby(() -> stop[0], (done, total) -> a.runOnUiThread(() -> bar.set(total == 0 ? 1f : (float) done / total)));
            a.runOnUiThread(() -> {
                if (stop[0]) return;
                bar.set(1f);
                status.setText(found.isEmpty() ? "No senders found. Make sure sharing is on and both devices share a network."
                        : found.size() + " sender(s) found. Tap one to use it.");
                for (final Net.Found f : found) {
                    LinearLayout row = Ui.horizontal(a);
                    row.setPadding(Ui.dp(a, 14), Ui.dp(a, 12), Ui.dp(a, 14), Ui.dp(a, 12));
                    row.setBackground(Ui.ripple(a, Ui.CARD2, 12, Ui.LINE));
                    LinearLayout col = Ui.vertical(a);
                    col.addView(Ui.oneLine(a, f.name, 15, Ui.TEXT, true));
                    col.addView(Ui.oneLine(a, f.ip + ":" + f.port + "  ·  " + Net.kindLabel(f.kind), 12, Ui.MUTED, false),
                            Ui.margins(Ui.lp(-2, -2), a, 0, 4, 0, 0));
                    row.addView(col, Ui.weight(1));
                    row.addView(Ui.image(a, R.drawable.ic_chevron, Ui.MUTED, 20));
                    row.setOnClickListener(v -> {
                        s.dismiss();
                        picked.pick(f.ip, f.port, f.name.contains(" · ") ? f.name.substring(f.name.indexOf(" · ") + 3) : f.name);
                    });
                    results.addView(row, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 8));
                }
            });
        }, "fb-nearby").start();
    }

    // ------------------------------------------------------------------ QR of a running share
    static void showQr(MainActivity a, String host, int port, String pin, String name) {
        Ui.Sheet s = Ui.sheet(a, name + " · QR", "On the other device open PasSend ▸ Receive ▸ Add sender ▸ Scan QR.");
        try {
            int px = Ui.dp(a, 240);
            Bitmap bmp = Net.qr(Net.payload(host, port, pin, name), px);
            ImageView img = new ImageView(a);
            img.setImageBitmap(bmp);
            img.setBackground(Ui.shape(a, 0xffffffff, 16, 0));
            img.setPadding(Ui.dp(a, 12), Ui.dp(a, 12), Ui.dp(a, 12), Ui.dp(a, 12));
            LinearLayout.LayoutParams p = Ui.lp(px + Ui.dp(a, 24), px + Ui.dp(a, 24));
            p.gravity = Gravity.CENTER_HORIZONTAL;
            s.add(img, p);
        } catch (Exception e) {
            s.add(Ui.text(a, "Could not create the QR code: " + e.getMessage(), 13, Ui.BAD, false));
        }
        TextView t = Ui.text(a, host + ":" + port + "\nPIN  " + pin, 15, Ui.TEXT, true);
        t.setGravity(Gravity.CENTER);
        t.setLineSpacing(0, 1.25f);
        s.add(t, Ui.margins(Ui.lp(-1, -2), a, 0, 16, 0, 16));
        s.add(Ui.button(a, "Copy address and PIN", R.drawable.ic_copy, Ui.GHOST, v -> copy(a, "PasSend", host + ":" + port + " " + pin)));
        s.show();
    }

    /** QR of a public https link: the same link plus the PIN, which the Windows app and this app both read. */
    static void showLinkQr(MainActivity a, String url, String pin, String name) {
        Ui.Sheet s = Ui.sheet(a, name + " · public link", "On the other device open PasSend ▸ Receive ▸ Add sender ▸ Scan QR (or Photo).");
        try {
            int px = Ui.dp(a, 240);
            ImageView img = new ImageView(a);
            img.setImageBitmap(Net.qr(Net.linkPayload(url, pin, name), px));
            img.setBackground(Ui.shape(a, 0xffffffff, 16, 0));
            img.setPadding(Ui.dp(a, 12), Ui.dp(a, 12), Ui.dp(a, 12), Ui.dp(a, 12));
            LinearLayout.LayoutParams p = Ui.lp(px + Ui.dp(a, 24), px + Ui.dp(a, 24));
            p.gravity = Gravity.CENTER_HORIZONTAL;
            s.add(img, p);
        } catch (Exception e) {
            s.add(Ui.text(a, "Could not create the QR code: " + e.getMessage(), 13, Ui.BAD, false));
        }
        TextView t = Ui.text(a, url.replaceAll("#.*$", "") + "\nPIN  " + pin, 14, Ui.TEXT, true);
        t.setGravity(Gravity.CENTER);
        t.setLineSpacing(0, 1.25f);
        s.add(t, Ui.margins(Ui.lp(-1, -2), a, 0, 16, 0, 16));
        s.add(Ui.button(a, "Copy link and PIN", R.drawable.ic_copy, Ui.GHOST, v -> copy(a, "PasSend", url + " " + pin)));
        s.show();
    }

    // ------------------------------------------------------------------ pick which address of this phone to share on
    static void addressPicker(final MainActivity a, final String currentIp, final Consumer<String[]> chosen) {
        final Ui.Sheet s = Ui.sheet(a, "Your address", "Other devices connect to the address you pick. Use the Wi-Fi one for devices on the same router.");
        final LinearLayout list = Ui.vertical(a);
        s.add(list);
        final Runnable[] fill = new Runnable[1];
        fill[0] = () -> {
            list.removeAllViews();
            ArrayList<Net.Addr> addrs = Net.localAddrs();
            if (addrs.isEmpty()) {
                list.addView(Ui.text(a, "No network found. Connect to Wi-Fi or turn on the hotspot, then refresh.", 13, Ui.MUTED, false),
                        Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 10));
            }
            for (final Net.Addr d : addrs) {
                boolean sel = d.ip.equals(currentIp);
                LinearLayout row = Ui.horizontal(a);
                row.setPadding(Ui.dp(a, 14), Ui.dp(a, 12), Ui.dp(a, 14), Ui.dp(a, 12));
                row.setBackground(Ui.ripple(a, sel ? Ui.SEL : Ui.CARD2, 12, sel ? Ui.ACCENT : Ui.LINE));
                row.addView(Ui.image(a, R.drawable.ic_wifi, sel ? Ui.ACCENT : Ui.MUTED, 20));
                LinearLayout col = Ui.vertical(a);
                col.addView(Ui.oneLine(a, d.ip, 15, Ui.TEXT, true));
                col.addView(Ui.oneLine(a, d.label, 12, Ui.MUTED, false), Ui.margins(Ui.lp(-2, -2), a, 0, 4, 0, 0));
                row.addView(col, Ui.margins(Ui.weight(1), a, 12, 0, 0, 0));
                if (sel) row.addView(Ui.image(a, R.drawable.ic_check, Ui.ACCENT, 20));
                row.setOnClickListener(v -> {
                    s.dismiss();
                    chosen.accept(new String[]{d.ip, "  " + d.label});
                });
                list.addView(row, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 8));
            }
        };
        fill[0].run();
        LinearLayout row = Ui.horizontal(a);
        row.addView(Ui.button(a, "Refresh", R.drawable.ic_refresh, Ui.GHOST, v -> fill[0].run()), Ui.weight(1));
        s.add(row, Ui.margins(Ui.lp(-1, -2), a, 0, 6, 0, 0));
        s.show();
    }

    /** Pick one or more of this phone's addresses to share on (like the PC's share options). */
    static void addressMulti(final MainActivity a, String title, final String actionLabel, final java.util.List<String> pre,
                             boolean preLink, final java.util.function.BiConsumer<ArrayList<Net.Addr>, Boolean> done) {
        final Ui.Sheet s = Ui.sheet(a, title, "Tick every address devices should be able to use. Wi-Fi is for the same router, Hotspot for devices joined to this phone.");
        final LinearLayout list = Ui.vertical(a);
        s.add(list);
        final java.util.LinkedHashSet<String> picked = new java.util.LinkedHashSet<>(pre);
        final boolean[] link = {preLink};
        final ArrayList<Net.Addr> addrs = Net.localAddrs();
        if (addrs.isEmpty()) {
            list.addView(Ui.text(a, "No network found. Connect to Wi-Fi or turn on the hotspot first.", 13, Ui.MUTED, false),
                    Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 10));
        }
        boolean any = false;
        for (Net.Addr d : addrs) if (picked.contains(d.ip)) any = true;
        if (!any && !addrs.isEmpty()) picked.add(addrs.get(0).ip);
        final Runnable[] fill = new Runnable[1];
        fill[0] = () -> {
            list.removeAllViews();
            for (final Net.Addr d : addrs) {
                final boolean sel = picked.contains(d.ip);
                LinearLayout row = Ui.horizontal(a);
                row.setPadding(Ui.dp(a, 14), Ui.dp(a, 12), Ui.dp(a, 14), Ui.dp(a, 12));
                row.setBackground(Ui.ripple(a, sel ? Ui.SEL : Ui.CARD2, 12, sel ? Ui.ACCENT : Ui.LINE));
                row.addView(Ui.image(a, R.drawable.ic_wifi, sel ? Ui.ACCENT : Ui.MUTED, 20));
                LinearLayout col = Ui.vertical(a);
                col.addView(Ui.oneLine(a, d.ip, 15, Ui.TEXT, true));
                col.addView(Ui.oneLine(a, d.label, 12, Ui.MUTED, false), Ui.margins(Ui.lp(-2, -2), a, 0, 4, 0, 0));
                row.addView(col, Ui.margins(Ui.weight(1), a, 12, 0, 0, 0));
                if (sel) row.addView(Ui.image(a, R.drawable.ic_check, Ui.ACCENT, 20));
                row.setOnClickListener(v -> {
                    if (picked.contains(d.ip)) picked.remove(d.ip);
                    else picked.add(d.ip);
                    fill[0].run();
                });
                list.addView(row, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 8));
            }
            // Public link (Cloudflare) is just another thing to tick.
            LinearLayout lr = Ui.horizontal(a);
            lr.setPadding(Ui.dp(a, 14), Ui.dp(a, 12), Ui.dp(a, 14), Ui.dp(a, 12));
            lr.setBackground(Ui.ripple(a, link[0] ? Ui.SEL : Ui.CARD2, 12, link[0] ? Ui.ACCENT : Ui.LINE));
            lr.addView(Ui.image(a, R.drawable.ic_share, link[0] ? Ui.ACCENT : Ui.MUTED, 20));
            LinearLayout lc = Ui.vertical(a);
            lc.addView(Ui.oneLine(a, "Public link (Cloudflare)", 15, Ui.TEXT, true));
            lc.addView(Ui.oneLine(a, "Free https link from any network · uses Internet data", 12, Ui.MUTED, false), Ui.margins(Ui.lp(-2, -2), a, 0, 4, 0, 0));
            lr.addView(lc, Ui.margins(Ui.weight(1), a, 12, 0, 0, 0));
            if (link[0]) lr.addView(Ui.image(a, R.drawable.ic_check, Ui.ACCENT, 20));
            lr.setOnClickListener(v -> {
                if (!link[0]) {
                    String why = Tunnel.unavailableReason(a);
                    if (why != null) {
                        Ui.info(a, "Public link not available", why);
                        return;
                    }
                }
                link[0] = !link[0];
                fill[0].run();
            });
            list.addView(lr, Ui.margins(Ui.lp(-1, -2), a, 0, 0, 0, 8));
        };
        fill[0].run();
        s.add(Ui.button(a, actionLabel, R.drawable.ic_check, Ui.PRIMARY, v -> {
            ArrayList<Net.Addr> out = new ArrayList<>();
            for (Net.Addr d : addrs) if (picked.contains(d.ip)) out.add(d);
            if (out.isEmpty() && !link[0]) {
                Ui.toast(a, "Tick an address or the public link");
                return;
            }
            s.dismiss();
            done.accept(out, link[0]);
        }), Ui.margins(Ui.lp(-1, -2), a, 0, 6, 0, 0));
        s.show();
    }

    static void networkGuide(MainActivity a) {
        Ui.info(a, "How devices connect",
                "Same Wi-Fi or router: pick the Wi-Fi address and share. Nothing leaves your network, so no mobile data is used.\n\n"
                        + "Phone hotspot: turn on the hotspot, connect the other device to it, then pick the Hotspot address.\n\n"
                        + "Different networks: switch on “Public link” for this share to get a free https link that works from anywhere, or use Tailscale / a VPN on both devices.\n\n"
                        + "Keep PasSend allowed to run in the background so shares stay alive with the screen off.");
    }
}
