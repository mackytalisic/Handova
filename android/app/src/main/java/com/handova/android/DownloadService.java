package com.handova.android;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.graphics.drawable.Icon;
import android.os.Build;
import android.os.IBinder;

/** Keeps downloads alive while the app is in the background and shows their progress in the notification shade. */
public class DownloadService extends Service {
    static final String ACTION_CANCEL = "com.handova.android.CANCEL_DOWNLOAD";
    static final String ACTION_PAUSE = "com.handova.android.PAUSE_DOWNLOAD";
    static final int NOTE = 414, DONE_NOTE = 415;
    static final String CHANNEL = "handova_downloads";
    private boolean running;

    @Override public int onStartCommand(Intent i, int flags, int startId) {
        if (i != null && ACTION_CANCEL.equals(i.getAction())) Downloader.cancel();
        else if (i != null && ACTION_PAUSE.equals(i.getAction())) {
            if (Downloader.S.paused) Downloader.resume();
            else Downloader.pause();
        }
        Notification n = note("Preparing download…", 0, true, true);
        if (Build.VERSION.SDK_INT >= 29) startForeground(NOTE, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        else startForeground(NOTE, n);
        if (!running) {
            running = true;
            new Thread(this::loop, "fb-download-note").start();
        }
        return START_NOT_STICKY;
    }

    private void loop() {
        NotificationManager nm = getSystemService(NotificationManager.class);
        try {
            while (Downloader.S.active) {
                int pct = (int) (Downloader.S.frac * 100);
                String text = Downloader.S.stats.trim().isEmpty() ? Downloader.S.title : Downloader.S.stats;
                if (Downloader.S.queued > 0) text += "  ·  " + Downloader.S.queued + " queued";
                nm.notify(NOTE, note(text, pct, false, true));
                Thread.sleep(1000);
            }
        } catch (Exception ignored) {
        }
        stopForeground(STOP_FOREGROUND_REMOVE);
        Notification done = note(Downloader.S.title, 100, false, false);
        nm.notify(DONE_NOTE, done);
        running = false;
        stopSelf();
    }

    private Notification note(String text, int pct, boolean indeterminate, boolean ongoing) {
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(new NotificationChannel(CHANNEL, "PasSend downloads", NotificationManager.IMPORTANCE_LOW));
        }
        PendingIntent open = PendingIntent.getActivity(this, 2, new Intent(this, MainActivity.class)
                .setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        Notification.Builder b = new Notification.Builder(this, CHANNEL)
                .setContentTitle(ongoing ? "PasSend is downloading" : "PasSend")
                .setContentText(text)
                .setSmallIcon(ongoing ? android.R.drawable.stat_sys_download : android.R.drawable.stat_sys_download_done)
                .setContentIntent(open).setOngoing(ongoing).setOnlyAlertOnce(true).setAutoCancel(!ongoing);
        if (ongoing) {
            b.setProgress(100, pct, indeterminate);
            PendingIntent cancel = PendingIntent.getService(this, 3, new Intent(this, DownloadService.class).setAction(ACTION_CANCEL),
                    PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
            PendingIntent pause = PendingIntent.getService(this, 4, new Intent(this, DownloadService.class).setAction(ACTION_PAUSE),
                    PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
            boolean paused = Downloader.S.paused;
            b.addAction(new Notification.Action.Builder(Icon.createWithResource(this,
                    paused ? android.R.drawable.ic_media_play : android.R.drawable.ic_media_pause), paused ? "Resume" : "Pause", pause).build());
            b.addAction(new Notification.Action.Builder(Icon.createWithResource(this, android.R.drawable.ic_menu_close_clear_cancel),
                    "Cancel", cancel).build());
        }
        return b.build();
    }

    @Override public IBinder onBind(Intent i) {
        return null;
    }
}
