package com.yssvirus.assistant;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;

/** The app's notifications: "answer ready" / "needs your OK" (loud) and "working on it" (quiet, ongoing). */
final class Notes {
    static final String CH_ANSWERS = "answers";
    static final String CH_WORKING = "working";
    static final int ID_WORKING = 1;
    private static final int ID_ANSWER = 2;

    static void channels(Context c) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        NotificationChannel a = new NotificationChannel(CH_ANSWERS, "Answers ready", NotificationManager.IMPORTANCE_HIGH);
        a.setDescription("When an answer is ready, or the assistant is waiting for your OK");
        NotificationChannel w = new NotificationChannel(CH_WORKING, "Working on an answer", NotificationManager.IMPORTANCE_LOW);
        w.setDescription("Shown while an answer runs, so it keeps going with the screen off");
        w.setShowBadge(false);
        nm.createNotificationChannel(a);
        nm.createNotificationChannel(w);
    }

    static boolean allowed(Context c) {
        if (Build.VERSION.SDK_INT >= 33
            && c.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return false;
        return c.getSystemService(NotificationManager.class).areNotificationsEnabled();
    }

    /** Tapping opens the app on that chat. */
    static PendingIntent openChat(Context c, String chatId) {
        Intent i = new Intent(c, MainActivity.class)
            .setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP)
            .putExtra(MainActivity.EXTRA_CHAT, chatId == null ? "" : chatId);
        return PendingIntent.getActivity(c, 0, i, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    static Notification working(Context c, String chatId, String title) {
        return new Notification.Builder(c, CH_WORKING)
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle("Working on your answer…")
            .setContentText(title == null || title.isEmpty() ? "YSSVirus Assistant" : title)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(openChat(c, chatId))
            .build();
    }

    static void ping(Context c, String chatId, String title, String body) {
        if (!allowed(c)) return;
        Notification n = new Notification.Builder(c, CH_ANSWERS)
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(new Notification.BigTextStyle().bigText(body))
            .setAutoCancel(true)
            .setCategory(Notification.CATEGORY_MESSAGE)
            .setContentIntent(openChat(c, chatId))
            .build();
        c.getSystemService(NotificationManager.class).notify(ID_ANSWER, n);
    }

    static void clearPing(Context c) { c.getSystemService(NotificationManager.class).cancel(ID_ANSWER); }
}
