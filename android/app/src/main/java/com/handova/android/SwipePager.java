package com.handova.android;

import android.content.Context;
import android.view.MotionEvent;
import android.view.VelocityTracker;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.ViewGroup;
import android.widget.FrameLayout;

/** Holds the app's pages and lets a horizontal swipe move to the next or previous one, following the finger. */
final class SwipePager extends FrameLayout {
    interface Host {
        int current();

        int count();

        View page(int index);

        /** Called once the swipe is finished and the new page should become the shown one. */
        void go(int index);
    }

    private final Host host;
    private final int slop;
    private float downX, downY, lastX;
    private boolean dragging, tracking;
    private int target = -1;
    private VelocityTracker velocity;
    private boolean settling;

    SwipePager(Context c, Host host) {
        super(c);
        this.host = host;
        this.slop = ViewConfiguration.get(c).getScaledTouchSlop();
    }

    /** True when something under the finger (a chip row, a text field) can itself scroll that way. */
    private static boolean childScrolls(View v, float x, float y, int direction) {
        if (v.canScrollHorizontally(direction)) return true;
        if (!(v instanceof ViewGroup)) return false;
        ViewGroup g = (ViewGroup) v;
        for (int i = g.getChildCount() - 1; i >= 0; i--) {
            View ch = g.getChildAt(i);
            if (ch.getVisibility() != VISIBLE) continue;
            float cx = x + g.getScrollX() - ch.getLeft(), cy = y + g.getScrollY() - ch.getTop();
            if (cx >= 0 && cy >= 0 && cx < ch.getWidth() && cy < ch.getHeight() && childScrolls(ch, cx, cy, direction)) return true;
        }
        return false;
    }

    @Override public boolean onInterceptTouchEvent(MotionEvent e) {
        if (settling) return true;
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                downX = lastX = e.getX();
                downY = e.getY();
                tracking = true;
                dragging = false;
                break;
            case MotionEvent.ACTION_MOVE:
                if (!tracking || dragging) break;
                float dx = e.getX() - downX, dy = e.getY() - downY;
                if (Math.abs(dx) > slop * 2 && Math.abs(dx) > Math.abs(dy) * 1.8f) {
                    int t = host.current() + (dx < 0 ? 1 : -1);
                    if (t < 0 || t >= host.count()) break;
                    if (childScrolls(this, downX, downY, dx < 0 ? 1 : -1)) {
                        tracking = false;
                        break;
                    }
                    begin(t);
                    return true;
                }
                break;
            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_CANCEL:
                tracking = false;
                break;
            default:
                break;
        }
        return false;
    }

    private void begin(int t) {
        dragging = true;
        target = t;
        velocity = VelocityTracker.obtain();
        View next = host.page(t);
        next.setVisibility(VISIBLE);
        host.page(host.current()).setLayerType(LAYER_TYPE_HARDWARE, null);   // smooth, GPU-composited swipe
        next.setLayerType(LAYER_TYPE_HARDWARE, null);
        next.setTranslationX(t > host.current() ? getWidth() : -getWidth());
        getParent().requestDisallowInterceptTouchEvent(true);
    }

    @Override public boolean onTouchEvent(MotionEvent e) {
        if (settling) return true;
        if (!dragging) return tracking;
        if (velocity != null) velocity.addMovement(e);
        float dx = e.getX() - downX;
        int w = Math.max(1, getWidth());
        boolean forward = target > host.current();
        dx = forward ? Math.max(-w, Math.min(0, dx)) : Math.max(0, Math.min(w, dx));
        View cur = host.page(host.current()), next = host.page(target);
        cur.setTranslationX(dx);
        next.setTranslationX(dx + (forward ? w : -w));
        if (e.getActionMasked() == MotionEvent.ACTION_UP || e.getActionMasked() == MotionEvent.ACTION_CANCEL) {
            float vx = 0;
            if (velocity != null) {
                velocity.computeCurrentVelocity(1000);
                vx = velocity.getXVelocity();
            }
            boolean commit = e.getActionMasked() == MotionEvent.ACTION_UP
                    && (Math.abs(dx) > w / 4f || (forward ? vx < -900 : vx > 900));
            finish(commit, forward, w);
        }
        return true;
    }

    private void finish(boolean commit, boolean forward, int w) {
        dragging = false;
        tracking = false;
        settling = true;
        if (velocity != null) {
            velocity.recycle();
            velocity = null;
        }
        final int t = target;
        final View cur = host.page(host.current()), next = host.page(t);
        float curEnd = commit ? (forward ? -w : w) : 0;
        float nextEnd = commit ? 0 : (forward ? w : -w);
        cur.animate().translationX(curEnd).setDuration(180).start();
        next.animate().translationX(nextEnd).setDuration(180).withEndAction(() -> {
            cur.setTranslationX(0);
            next.setTranslationX(0);
            cur.setLayerType(LAYER_TYPE_NONE, null);
            next.setLayerType(LAYER_TYPE_NONE, null);
            settling = false;
            if (commit) host.go(t);
            else next.setVisibility(GONE);
        }).start();
    }
}
