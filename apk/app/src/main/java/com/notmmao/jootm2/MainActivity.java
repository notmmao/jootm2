package com.notmmao.jootm2;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

/**
 * 基础 WebView 壳（2026-11-29 简化版）：
 *  - 不做任何本地资源拦截 / 离线缓存（不再有 appassets shim、LocalHttpServer、
 *    OPFS 预加载那一套）。页面与资源全部走线上 https://mir2.notmmao.com；
 *  - UA 保留 Jootm2App 标记，供前端 wsUrl.mjs 识别 APK 客户端（线上页面若已
 *    部署该分支则直连源站 WS，否则走 *.notmmao.com 同域名规则，二者等价）。
 */
public class MainActivity extends Activity {
    private static final String ENTRY_URL = "https://mir2.notmmao.com/";

    private WebView web;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // 后台保活：前台服务 + WakeLock，防止切后台后 WebView 被冻结导致 WS 掉线回登录。
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU
                && checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)
                   != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS}, 1);
        }
        Intent svc = new Intent(this, KeepAliveService.class);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            startForegroundService(svc);
        } else {
            startService(svc);
        }

        web = new WebView(this);
        setContentView(web);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);          // 线上页面的账号 token / 设置持久化
        s.setDatabaseEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        s.setUserAgentString(s.getUserAgentString() + " Jootm2App/1.0");

        web.setWebViewClient(new WebViewClient());
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onPermissionRequest(final android.webkit.PermissionRequest request) {
                runOnUiThread(() -> request.grant(request.getResources()));
            }
        });

        web.loadUrl(ENTRY_URL);
    }

    @Override
    public void onBackPressed() {
        // 游戏内自管导航，不给回退栈
    }

    @Override
    protected void onDestroy() {
        if (web != null) web.destroy();
        super.onDestroy();
    }
}
