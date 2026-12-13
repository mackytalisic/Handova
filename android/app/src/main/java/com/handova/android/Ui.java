package com.handova.android;

import android.app.Activity;
import android.app.Dialog;
import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.graphics.drawable.StateListDrawable;
import android.text.InputType;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

/** Theme colours (shared with the PC app) and small view factories. */
final class Ui {
    private Ui() {}

    static final int BG = 0xff0d0f13, SIDE = 0xff12151b, CARD = 0xff171b22, CARD2 = 0xff1d222b, LINE = 0xff272d38;
    static final int ACCENT = 0xff3b82f6, ACCENT_H = 0xff2f6fdb, SEL = 0xff1f3a6e;
    static final int TEXT = 0xffe7eaf0, MUTED = 0xff8b94a5, OK = 0xff34d399, BAD = 0xfff87171, WARN = 0xfffbbf24;
    static final int DANGER = 0xff7f1d1d;

    static final int PRIMARY = 0, GHOST = 1, DANGER_KIND = 2, FLAT = 3;

    static int dp(Context c, float v) {
        return (int) (v * c.getResources().getDisplayMetrics().density + 0.5f);
    }

    static GradientDrawable shape(Context c, int fill, float radiusDp, int stroke) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(fill);
        g.setCornerRadius(dp(c, radiusDp));
        if (stroke != 0) g.setStroke(Math.max(1, dp(c, 1)), stroke);
        return g;
    }

    static Drawable ripple(Context c, int fill, float radiusDp, int stroke) {
        GradientDrawable mask = new GradientDrawable();
        mask.setColor(0xffffffff);
        mask.setCornerRadius(dp(c, radiusDp));
        return new RippleDrawable(ColorStateList.valueOf(0x33ffffff), shape(c, fill, radiusDp, stroke), mask);
    }

    static Drawable icon(Context c, int res, int tint, int sizeDp) {
        Drawable d = c.getDrawable(res).mutate();
        d.setTint(tint);
        int px = dp(c, sizeDp);
        d.setBounds(0, 0, px, px);
        return d;
    }

    static Typeface medium() {
        return Typeface.create("sans-serif-medium", Typeface.NORMAL);
    }

    static TextView text(Context c, CharSequence s, float sp, int color, boolean strong) {
        TextView t = new TextView(c);
        t.setText(s);
        t.setTextSize(sp);
        t.setTextColor(color);
        if (strong) t.setTypeface(medium());
        t.setIncludeFontPadding(false);
        return t;
    }

    static TextView oneLine(Context c, CharSequence s, float sp, int color, boolean strong) {
        TextView t = text(c, s, sp, color, strong);
        t.setSingleLine(true);
        t.setEllipsize(TextUtils.TruncateAt.END);
        return t;
    }

    static LinearLayout.LayoutParams lp(int w, int h) {
        return new LinearLayout.LayoutParams(w, h);
    }

    static LinearLayout.LayoutParams weight(float w) {
        return new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, w);
    }

    static LinearLayout.LayoutParams margins(LinearLayout.LayoutParams p, Context c, int l, int t, int r, int b) {
        p.setMargins(dp(c, l), dp(c, t), dp(c, r), dp(c, b));
        return p;
    }

    static LinearLayout vertical(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.VERTICAL);
        return l;
    }

    static LinearLayout horizontal(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.HORIZONTAL);
        l.setGravity(Gravity.CENTER_VERTICAL);
        return l;
    }

    static View space(Context c, int wDp, int hDp) {
        return new View(c) {{
            setLayoutParams(new LinearLayout.LayoutParams(dp(c, wDp), dp(c, hDp)));
        }};
    }

    static LinearLayout card(Context c) {
        LinearLayout l = vertical(c);
        l.setBackground(shape(c, CARD, 16, LINE));
        l.setPadding(dp(c, 16), dp(c, 14), dp(c, 16), dp(c, 16));
        return l;
    }

    static View divider(Context c) {
        View v = new View(c);
        v.setBackgroundColor(LINE);
        v.setLayoutParams(new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, Math.max(1, dp(c, 1))));
        return v;
    }

    static View dot(Context c, int color, int sizeDp) {
        View v = new View(c);
        GradientDrawable g = new GradientDrawable();
        g.setShape(GradientDrawable.OVAL);
        g.setColor(color);
        v.setBackground(g);
        v.setLayoutParams(new LinearLayout.LayoutParams(dp(c, sizeDp), dp(c, sizeDp)));
        return v;
    }

    static void setDot(View v, int color) {
        ((GradientDrawable) v.getBackground()).setColor(color);
    }

    static void enable(View v, boolean on) {
        v.setEnabled(on);
        v.setAlpha(on ? 1f : 0.45f);
    }

    /** Pill button with an optional leading icon (pass 0 for none). */
    static TextView button(Context c, String label, int iconRes, int kind, View.OnClickListener l) {
        int fill, press, fg, stroke = 0;
        switch (kind) {
            case PRIMARY: fill = ACCENT; fg = 0xffffffff; break;
            case DANGER_KIND: fill = DANGER; fg = 0xffffffff; break;
            case FLAT: fill = 0x00000000; fg = MUTED; break;
            default: fill = CARD2; fg = TEXT; stroke = LINE; break;
        }
        TextView b = new TextView(c);
        b.setText(label);
        b.setTextSize(14);
        b.setTypeface(medium());
        b.setTextColor(fg);
        b.setGravity(Gravity.CENTER);
        b.setSingleLine(true);
        b.setEllipsize(TextUtils.TruncateAt.END);
        b.setMinHeight(dp(c, 44));
        b.setPadding(dp(c, 14), 0, dp(c, 14), 0);
        b.setBackground(ripple(c, fill, 12, stroke));
        b.setClickable(true);
        b.setFocusable(true);
        if (iconRes != 0) {
            b.setCompoundDrawables(icon(c, iconRes, fg, 18), null, null, null);
            b.setCompoundDrawablePadding(dp(c, label.isEmpty() ? 0 : 8));
        }
        if (l != null) b.setOnClickListener(l);
        return b;
    }

    static void setButtonLabel(TextView b, String label) {
        b.setText(label);
    }

    /** Round icon-only button (40dp touch target). */
    static ImageView iconButton(Context c, int res, int tint, View.OnClickListener l) {
        ImageView v = new ImageView(c);
        v.setImageResource(res);
        v.setImageTintList(ColorStateList.valueOf(tint));
        v.setScaleType(ImageView.ScaleType.CENTER_INSIDE);
        int pad = dp(c, 10);
        v.setPadding(pad, pad, pad, pad);
        v.setBackground(ripple(c, 0x00000000, 20, 0));
        v.setClickable(true);
        v.setFocusable(true);
        if (l != null) v.setOnClickListener(l);
        return v;
    }

    static ImageView image(Context c, int res, int tint, int sizeDp) {
        ImageView v = new ImageView(c);
        v.setImageResource(res);
        v.setImageTintList(ColorStateList.valueOf(tint));
        v.setLayoutParams(new LinearLayout.LayoutParams(dp(c, sizeDp), dp(c, sizeDp)));
        return v;
    }

    static EditText field(Context c, String hint, String value) {
        EditText e = new EditText(c);
        e.setSingleLine(true);
        e.setHint(hint);
        e.setHintTextColor(0xff5d6676);
        e.setTextColor(TEXT);
        e.setTextSize(15);
        e.setText(value == null ? "" : value);
        e.setHighlightColor(0x663b82f6);
        e.setPadding(dp(c, 14), dp(c, 12), dp(c, 14), dp(c, 12));
        e.setMinHeight(dp(c, 48));
        StateListDrawable sl = new StateListDrawable();
        sl.addState(new int[]{-android.R.attr.state_enabled}, shape(c, BG, 12, LINE));
        sl.addState(new int[]{android.R.attr.state_focused}, shape(c, CARD2, 12, ACCENT));
        sl.addState(new int[]{}, shape(c, CARD2, 12, LINE));
        e.setBackground(sl);
        return e;
    }

    static TextView label(Context c, String s) {
        TextView t = text(c, s, 12, MUTED, true);
        t.setPadding(dp(c, 2), 0, 0, dp(c, 6));
        return t;
    }

    static void toast(Context c, String s) {
        Toast.makeText(c, s, Toast.LENGTH_SHORT).show();
    }

    static void passwordMode(EditText e, boolean visible) {
        int sel = e.getSelectionStart();
        e.setInputType(InputType.TYPE_CLASS_TEXT | (visible ? InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
                : InputType.TYPE_TEXT_VARIATION_PASSWORD));
        e.setTypeface(Typeface.MONOSPACE);
        if (sel >= 0) e.setSelection(Math.min(sel, e.length()));
    }

    /** A PIN-style field with a show / hide eye on the right edge. */
    static FrameLayout secretField(Context c, EditText e, boolean startVisible) {
        FrameLayout f = new FrameLayout(c);
        passwordMode(e, startVisible);
        e.setPadding(dp(c, 14), dp(c, 12), dp(c, 48), dp(c, 12));
        f.addView(e, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        final boolean[] shown = {startVisible};
        final ImageView eye = iconButton(c, startVisible ? R.drawable.ic_eye_off : R.drawable.ic_eye, MUTED, null);
        eye.setOnClickListener(v -> {
            shown[0] = !shown[0];
            passwordMode(e, shown[0]);
            eye.setImageResource(shown[0] ? R.drawable.ic_eye_off : R.drawable.ic_eye);
        });
        FrameLayout.LayoutParams p = new FrameLayout.LayoutParams(dp(c, 44), dp(c, 44), Gravity.END | Gravity.CENTER_VERTICAL);
        f.addView(eye, p);
        return f;
    }

    static View emptyState(Context c, int iconRes, String title, String hint) {
        LinearLayout l = vertical(c);
        l.setGravity(Gravity.CENTER_HORIZONTAL);
        l.setPadding(dp(c, 24), dp(c, 28), dp(c, 24), dp(c, 28));
        ImageView i = image(c, iconRes, 0xff3a4252, 44);
        l.addView(i);
        TextView t = text(c, title, 15, TEXT, true);
        t.setGravity(Gravity.CENTER);
        l.addView(t, margins(lp(-2, -2), c, 0, 12, 0, 0));
        if (hint != null && !hint.isEmpty()) {
            TextView h = text(c, hint, 13, MUTED, false);
            h.setGravity(Gravity.CENTER);
            h.setLineSpacing(0, 1.15f);
            l.addView(h, margins(lp(-2, -2), c, 0, 6, 0, 0));
        }
        return l;
    }

    // ------------------------------------------------------------ progress bar
    static class BarView extends View {
        private final Paint track = new Paint(Paint.ANTI_ALIAS_FLAG), fill = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final RectF r = new RectF();
        private float value;

        BarView(Context c) {
            super(c);
            track.setColor(CARD2);
            fill.setColor(ACCENT);
        }

        void set(float v) {
            value = Math.max(0f, Math.min(1f, v));
            invalidate();
        }

        void color(int c) {
            fill.setColor(c);
            invalidate();
        }

        @Override protected void onDraw(Canvas cv) {
            float h = getHeight(), w = getWidth();
            r.set(0, 0, w, h);
            cv.drawRoundRect(r, h / 2, h / 2, track);
            if (value > 0f) {
                r.set(0, 0, Math.max(h, w * value), h);
                cv.drawRoundRect(r, h / 2, h / 2, fill);
            }
        }
    }

    static BarView bar(Context c) {
        BarView b = new BarView(c);
        b.setLayoutParams(new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(c, 6)));
        return b;
    }

    /** Labelled on/off switch row. */
    static android.widget.Switch toggle(Context c, String label, boolean on, android.widget.CompoundButton.OnCheckedChangeListener l) {
        android.widget.Switch sw = new android.widget.Switch(c);
        sw.setText(label);
        sw.setTextSize(13);
        sw.setTextColor(TEXT);
        sw.setTypeface(medium());
        sw.setMinHeight(dp(c, 40));
        sw.setChecked(on);
        if (l != null) sw.setOnCheckedChangeListener(l);
        return sw;
    }

    // ------------------------------------------------------------ bottom sheet
    static class Sheet {
        final Dialog dialog;
        final LinearLayout body;
        private final View root;

        Sheet(Activity a, String title, String subtitle) {
            dialog = new Dialog(a);
            dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);
            LinearLayout box = vertical(a);
            GradientDrawable bg = new GradientDrawable();
            bg.setColor(CARD);
            float r = dp(a, 22);
            bg.setCornerRadii(new float[]{r, r, r, r, 0, 0, 0, 0});
            bg.setStroke(Math.max(1, dp(a, 1)), LINE);
            box.setBackground(bg);
            box.setPadding(dp(a, 20), dp(a, 10), dp(a, 20), dp(a, 22));
            View handle = new View(a);
            handle.setBackground(shape(a, LINE, 3, 0));
            LinearLayout.LayoutParams hp = lp(dp(a, 40), dp(a, 4));
            hp.gravity = Gravity.CENTER_HORIZONTAL;
            hp.bottomMargin = dp(a, 14);
            box.addView(handle, hp);
            if (title != null) box.addView(text(a, title, 19, TEXT, true));
            if (subtitle != null && !subtitle.isEmpty()) {
                TextView s = text(a, subtitle, 13, MUTED, false);
                s.setLineSpacing(0, 1.15f);
                box.addView(s, margins(lp(-1, -2), a, 0, 6, 0, 0));
            }
            ScrollView sv = new ScrollView(a);
            sv.setVerticalScrollBarEnabled(false);
            sv.setOverScrollMode(View.OVER_SCROLL_NEVER);
            body = vertical(a);
            body.setPadding(0, dp(a, 14), 0, 0);
            sv.addView(body, new FrameLayout.LayoutParams(-1, -2));
            box.addView(sv, lp(-1, -2));
            root = box;
            dialog.setContentView(box);
            Window w = dialog.getWindow();
            if (w != null) {
                w.setBackgroundDrawable(new ColorDrawable(0));
                w.setLayout(WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.WRAP_CONTENT);
                w.setGravity(Gravity.BOTTOM);
                w.setDimAmount(0.6f);
                w.addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
                w.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
            }
            dialog.setCanceledOnTouchOutside(true);
        }

        Sheet add(View v) {
            body.addView(v);
            return this;
        }

        Sheet add(View v, LinearLayout.LayoutParams p) {
            body.addView(v, p);
            return this;
        }

        Sheet show() {
            dialog.show();
            root.setTranslationY(dp(root.getContext(), 120));
            root.setAlpha(0f);
            root.animate().translationY(0).alpha(1f).setDuration(200).start();
            return this;
        }

        void dismiss() {
            try {
                dialog.dismiss();
            } catch (Exception ignored) {
            }
        }
    }

    static Sheet sheet(Activity a, String title, String subtitle) {
        return new Sheet(a, title, subtitle);
    }

    static void confirm(Activity a, String title, String message, String yes, boolean danger, Runnable onYes) {
        final Sheet s = sheet(a, title, message);
        LinearLayout row = horizontal(a);
        TextView cancel = button(a, "Cancel", 0, FLAT, v -> s.dismiss());
        TextView ok = button(a, yes, 0, danger ? DANGER_KIND : PRIMARY, v -> {
            s.dismiss();
            onYes.run();
        });
        row.addView(cancel, weight(1));
        row.addView(ok, margins(weight(1), a, 10, 0, 0, 0));
        s.add(row);
        s.show();
    }

    static void info(Activity a, String title, String message) {
        final Sheet s = sheet(a, title, message);
        s.add(button(a, "OK", 0, PRIMARY, v -> s.dismiss()));
        s.show();
    }

    // ------------------------------------------------------------ round check box used in lists
    static FrameLayout check(Context c, boolean on) {
        FrameLayout f = new FrameLayout(c);
        ImageView tick = new ImageView(c);
        tick.setImageResource(R.drawable.ic_check);
        tick.setImageTintList(ColorStateList.valueOf(0xffffffff));
        int pad = dp(c, 3);
        tick.setPadding(pad, pad, pad, pad);
        f.addView(tick, new FrameLayout.LayoutParams(-1, -1));
        f.setLayoutParams(new LinearLayout.LayoutParams(dp(c, 24), dp(c, 24)));
        setCheck(f, on);
        return f;
    }

    static void setCheck(View f, boolean on) {
        Context c = f.getContext();
        f.setBackground(on ? shape(c, ACCENT, 7, ACCENT) : shape(c, 0x00000000, 7, 0xff4a5363));
        ((ViewGroup) f).getChildAt(0).setVisibility(on ? View.VISIBLE : View.INVISIBLE);
    }

    /** Small status pill such as "Downloading" or "Blocked". */
    static TextView pill(Context c, String label, int color) {
        TextView t = text(c, label, 11, color, true);
        t.setPadding(dp(c, 9), dp(c, 4), dp(c, 9), dp(c, 4));
        t.setBackground(shape(c, (color & 0x00ffffff) | 0x26000000, 10, 0));
        return t;
    }
}
