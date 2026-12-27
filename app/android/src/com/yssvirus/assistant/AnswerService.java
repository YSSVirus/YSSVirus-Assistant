package com.yssvirus.assistant;

import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;

/**
 * Runs while an answer is being written: a quiet ongoing notification plus a CPU and Wi-Fi lock, so Android
 * doesn't freeze the app (and the answer) when the screen goes off or another app is opened.
 * Stops itself when the answer ends, or after 3 hours at most.
 */
public class AnswerService extends Service {
    static final String ACTION_START = "start", ACTION_STOP = "stop";
    private static final long MAX_MS = 3 * 60 * 60 * 1000L;

    private PowerManager.WakeLock cpu;
    private WifiManager.WifiLock wifi;

    static void start(Context c, String chatId, String title) {
        Intent i = new Intent(c, AnswerService.class).setAction(ACTION_START)
            .putExtra("chat", chatId).putExtra("title", title);
        try { c.startForegroundService(i); } catch (Exception ignored) { /* not allowed from the background: the answer still runs while visible */ }
    }

    static void stop(Context c) {
        try { c.startService(new Intent(c, AnswerService.class).setAction(ACTION_STOP)); } catch (Exception ignored) { }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent == null || ACTION_STOP.equals(intent.getAction())) {
            release();
            stopForeground(STOP_FOREGROUND_REMOVE);
            stopSelf();
            return START_NOT_STICKY;
        }
        android.app.Notification n = Notes.working(this, intent.getStringExtra("chat"), intent.getStringExtra("title"));
        if (Build.VERSION.SDK_INT >= 34) startForeground(Notes.ID_WORKING, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        else startForeground(Notes.ID_WORKING, n);
        hold();
        return START_NOT_STICKY;
    }

    @SuppressWarnings("deprecation")
    private void hold() {
        if (cpu == null) {
            cpu = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "yss:answer");
            cpu.setReferenceCounted(false);
        }
        cpu.acquire(MAX_MS);
        if (wifi == null) {
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            if (wm != null) {
                int mode = Build.VERSION.SDK_INT >= 29 ? WifiManager.WIFI_MODE_FULL_LOW_LATENCY : WifiManager.WIFI_MODE_FULL_HIGH_PERF;
                wifi = wm.createWifiLock(mode, "yss:answer");
                wifi.setReferenceCounted(false);
            }
        }
        if (wifi != null && !wifi.isHeld()) wifi.acquire();
    }

    private void release() {
        if (cpu != null && cpu.isHeld()) cpu.release();
        if (wifi != null && wifi.isHeld()) wifi.release();
    }

    @Override
    public void onDestroy() { release(); super.onDestroy(); }

    @Override
    public IBinder onBind(Intent intent) { return null; }
}
