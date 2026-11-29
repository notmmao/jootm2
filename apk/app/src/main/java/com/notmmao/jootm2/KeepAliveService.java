package com.notmmao.jootm2;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;

/**
 * 后台保活服务（2026-11-29）
 *
 * 问题：切后台后 WebView 渲染进程被 Android 冻结（Android 12+ Cached App
 * Optimization / Doze），WebSocket 协议层连浏览器原生 pong 都停发；服务端
 * net.py 的 WS_IDLE_TIMEOUT=45s 到点踢线，前端 onClose 自动回登录界面。
 *
 * 手段：
 *  1. 前台服务（startForeground + 常驻低优先级通知）：把进程提升到前台优先级，
 *     系统不会再把它当缓存进程冻结/回收；
 *  2. PARTIAL_WAKE_LOCK：屏幕关闭时 CPU 不进深度睡眠，WS 协议栈能继续回 pong。
 *
 * 代价：通知栏常驻一条提示（Android 强制要求，不可隐藏）；WakeLock 会带来额外
 * 耗电——对挂机类游戏是预期取舍。退出游戏（MainActivity.onDestroy）时释放。
 */
public class KeepAliveService extends Service {
    private static final String CHANNEL_ID = "jootm2_keepalive";
    private static final int NOTI_ID = 1001;

    private PowerManager.WakeLock wakeLock;

    @Override
    public void onCreate() {
        super.onCreate();
        createChannel();
        startForeground(NOTI_ID, buildNotification());
        acquireWakeLock();
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationManager nm =
                    (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null && nm.getNotificationChannel(CHANNEL_ID) == null) {
                NotificationChannel ch = new NotificationChannel(
                        CHANNEL_ID, "游戏保活", NotificationManager.IMPORTANCE_LOW);
                ch.setDescription("保持游戏网络连接，切后台不掉线");
                nm.createNotificationChannel(ch);
            }
        }
    }

    private Notification buildNotification() {
        int icon = getResources().getIdentifier("ic_launcher", "mipmap", getPackageName());
        if (icon == 0) icon = android.R.drawable.sym_def_app_icon;

        Intent open = new Intent(this, MainActivity.class);
        open.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) flags |= PendingIntent.FLAG_IMMUTABLE;
        PendingIntent pi = PendingIntent.getActivity(this, 0, open, flags);

        Notification.Builder b = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);
        return b.setSmallIcon(icon)
                .setContentTitle("传奇2")
                .setContentText("保持游戏连接 · 点此返回")
                .setContentIntent(pi)
                .setOngoing(true)
                .setCategory(Notification.CATEGORY_SERVICE)
                .build();
    }

    private void acquireWakeLock() {
        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        if (pm == null) return;
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "jootm2:keepalive");
        wakeLock.setReferenceCounted(false);
        try {
            wakeLock.acquire();
        } catch (RuntimeException e) {
            wakeLock = null;   // 极端情况下系统拒绝，保活通知仍在，不影响主流程
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        return START_STICKY;   // 被系统回收后自动重建
    }

    @Override
    public void onDestroy() {
        if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
