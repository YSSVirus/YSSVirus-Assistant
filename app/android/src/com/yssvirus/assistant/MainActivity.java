package com.yssvirus.assistant;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.ContentValues;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.MediaStore;
import android.util.Base64;
import android.view.View;
import android.webkit.JavascriptInterface;
import android.webkit.MimeTypeMap;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import java.io.OutputStream;
import java.util.Locale;

/**
 * Shows the chosen AI PC's own web app, full screen. The page reaches the phone through `window.YSSAndroid`
 * (web/js/native.js), but only while it is showing that server: any other page gets no bridge calls through.
 * The WebView is deliberately never paused, so an answer keeps streaming while the app is in the background
 * (AnswerService keeps the process awake meanwhile).
 */
public class MainActivity extends Activity {
    static final String EXTRA_CHAT = "chat";
    private static final int REQ_FILE = 1, REQ_NOTIF = 2, REQ_MIC = 3;

    static volatile boolean visible;

    private WebView web;
    private Servers servers;
    private String server;                 // http://host:port of the chosen AI PC
    private volatile String pageOrigin = ""; // origin of the page on screen now
    private ValueCallback<Uri[]> fileCb;
    private boolean errorShown;
    private Voice voice;                    // recording + reading aloud for web/js/voice.js
    private Boolean micAfterGrant;          // hands-free flag of a recording waiting for the permission
    private boolean streamAfterGrant;       // ...and whether it streams

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        Notes.channels(this);
        servers = new Servers(this);
        server = servers.current();
        if (server.isEmpty()) { pickServer(); return; }

        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#0d0e10"));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false); // answers read by the AI PC's natural voice play without a tap
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setUserAgentString(s.getUserAgentString() + " YSSVirusAssistantApp/0.2.6");
        web.addJavascriptInterface(new Bridge(), "YSSAndroid");
        web.setWebViewClient(new Client());
        web.setWebChromeClient(new Chrome());
        setContentView(web);

        // Always a fresh load, never WebView.restoreState: a restored page reuses its old copy of the app's files, so
        // after an update on the AI PC the phone kept running the old app. Only the chat that was open is kept.
        String was = b == null ? null : b.getString("url");
        if (was != null && server.equals(originOf(was))) web.loadUrl(was);
        else web.loadUrl(server + "/" + hashFor(getIntent().getStringExtra(EXTRA_CHAT)));
        askNotificationsOnce();
    }

    @Override
    protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        String chat = i.getStringExtra(EXTRA_CHAT);
        if (web != null && chat != null && !chat.isEmpty() && safeId(chat))
            web.evaluateJavascript("location.hash = '#/c/" + chat + "'", null);
    }

    @Override
    protected void onResume() {
        super.onResume();
        visible = true;
        Notes.clearPing(this);
        // the page is never paused (answers keep going), so it can't tell it was in the background: tell it, so it
        // checks for an update of the app on the AI PC at once and reloads if there is one (web/js/main.js)
        if (web != null && onServer()) web.evaluateJavascript("window.__yssResume && window.__yssResume()", null);
    }
    @Override protected void onPause() { visible = false; super.onPause(); } // the WebView keeps running on purpose
    @Override
    protected void onSaveInstanceState(Bundle b) {
        super.onSaveInstanceState(b);
        if (web != null && web.getUrl() != null) b.putString("url", web.getUrl());
    }

    @Override
    protected void onDestroy() {
        AnswerService.stop(this);
        if (voice != null) { voice.close(); voice = null; }
        if (web != null) { web.destroy(); web = null; }
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) web.goBack();
        else moveTaskToBack(true); // keep the app (and any answer) alive
    }

    private static boolean safeId(String id) { return id.matches("[A-Za-z0-9_-]{1,80}"); }
    private static String hashFor(String chat) { return chat != null && safeId(chat) ? "#/c/" + chat : ""; }

    private static String originOf(String url) {
        try {
            Uri u = Uri.parse(url);
            if (u.getScheme() == null || u.getHost() == null) return "";
            int port = u.getPort() > 0 ? u.getPort() : ("https".equals(u.getScheme()) ? 443 : 80);
            String host = u.getHost().contains(":") ? "[" + u.getHost() + "]" : u.getHost();
            return u.getScheme() + "://" + host + ":" + port;
        } catch (Exception e) {
            return "";
        }
    }

    private boolean onServer() { return server.equals(pageOrigin); }

    private void pickServer() {
        startActivity(new Intent(this, ServersActivity.class).putExtra(ServersActivity.EXTRA_PICK, true));
        finish();
    }

    private void askNotificationsOnce() {
        if (Build.VERSION.SDK_INT < 33) return;
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == 0) return;
        if (getPreferences(MODE_PRIVATE).getBoolean("asked_notif", false)) return;
        getPreferences(MODE_PRIVATE).edit().putBoolean("asked_notif", true).apply();
        requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIF);
    }

    // ---------------------------------------------------------------- voice

    private Voice voice() {
        if (voice == null) {
            voice = new Voice(this, new Voice.Sink() {
                @Override public void audio(String b64) { toPage("onNativeAudio('" + b64 + "')"); }
                @Override public void pcm(String b64) { toPage("onNativePcm('" + b64 + "')"); }
                @Override public void ended() { toPage("onNativeEnd()"); }
                @Override public void error(String msg) { toPage("onNativeError(" + org.json.JSONObject.quote(msg) + ")"); }
                @Override public void spoken() { toPage("onSpeakDone()"); }
            });
        }
        return voice;
    }

    /** Calls window.__yssVoice.<call> in the page, on the UI thread, only while the page is the chosen server. */
    private void toPage(String call) {
        runOnUiThread(() -> {
            if (web != null && onServer()) web.evaluateJavascript("window.__yssVoice && window.__yssVoice." + call, null);
        });
    }

    private void startRecording(boolean handsFree, boolean stream) {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != 0) {
            micAfterGrant = handsFree;
            streamAfterGrant = stream;
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_MIC);
            return;
        }
        voice().start(handsFree, stream);
    }

    @Override
    public void onRequestPermissionsResult(int req, String[] perms, int[] res) {
        if (req == REQ_MIC) {
            Boolean hf = micAfterGrant;
            micAfterGrant = null;
            if (res.length > 0 && res[0] == 0 && hf != null) voice().start(hf, streamAfterGrant);
            else voice().cancel();
            if (res.length == 0 || res[0] != 0)
                toPage("onNativeError(" + org.json.JSONObject.quote("The app needs the microphone to hear you. Allow it in Android settings > Apps > YSSLabs > Permissions.") + ")");
            return;
        }
        super.onRequestPermissionsResult(req, perms, res);
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        if (req == REQ_FILE && fileCb != null) {
            fileCb.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(res, data));
            fileCb = null;
            return;
        }
        super.onActivityResult(req, res, data);
    }

    /** What the page may ask of the phone. Every call is ignored unless the page is the chosen server. */
    private final class Bridge {
        @JavascriptInterface
        public void answerStarted(String chatId, String title) {
            if (!onServer()) return;
            AnswerService.start(MainActivity.this, chatId, title);
        }

        @JavascriptInterface
        public void needsInput(String chatId, String title, String what) {
            if (!onServer() || visible) return;
            Notes.ping(MainActivity.this, chatId, "Waiting for you", (what.isEmpty() ? "The assistant needs your OK" : what)
                + (title.isEmpty() ? "" : " · " + title));
        }

        @JavascriptInterface
        public void answerEnded(String chatId, String title, String kind, String seconds) {
            if (!onServer()) return;
            AnswerService.stop(MainActivity.this);
            if (visible || "stopped".equals(kind)) return;
            String took = took(seconds);
            if ("error".equals(kind)) Notes.ping(MainActivity.this, chatId, "Answer stopped with an error", took + (title.isEmpty() ? "" : " · " + title));
            else Notes.ping(MainActivity.this, chatId, "Answer ready", (title.isEmpty() ? "Tap to read it" : title) + " · " + took);
        }

        /** 0.2.6+: save a file from an answer (web/js/ui.js download) in the phone's Downloads. "ok", or what went wrong. */
        @JavascriptInterface
        public String saveFile(String name, String base64, String mime) {
            if (!onServer()) return "This page may not save files.";
            if (Build.VERSION.SDK_INT < 29) return "Saving files needs Android 10 or newer.";
            Uri at = null;
            try {
                byte[] data = Base64.decode(base64, Base64.DEFAULT);
                String clean = name.replaceAll("[\\\\/:*?\"<>|\\p{Cntrl}]", "_");
                ContentValues v = new ContentValues();
                v.put(MediaStore.MediaColumns.DISPLAY_NAME, clean.isEmpty() ? "file" : clean);
                // the kind follows from the name: Android adds another ending when the two don't fit together
                String ending = clean.substring(clean.lastIndexOf('.') + 1).toLowerCase(Locale.ROOT);
                String kind = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ending);
                v.put(MediaStore.MediaColumns.MIME_TYPE, kind == null ? "application/octet-stream" : kind);
                v.put(MediaStore.MediaColumns.IS_PENDING, 1);
                at = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
                if (at == null) return "The phone wouldn't make the file.";
                try (OutputStream out = getContentResolver().openOutputStream(at)) { out.write(data); }
                v.clear();
                v.put(MediaStore.MediaColumns.IS_PENDING, 0);
                getContentResolver().update(at, v, null, null);
                return "ok";
            } catch (Exception e) {
                if (at != null) try { getContentResolver().delete(at, null, null); } catch (Exception ignored) { /* nothing was saved */ }
                return "The phone couldn't save the file: " + e.getMessage();
            }
        }

        /** Voice (web/js/voice.js): record until recordStop (or silence, when hands-free), then hand the WAV to the page. */
        @JavascriptInterface
        public void recordStart(String handsFree) {
            if (!onServer()) return;
            runOnUiThread(() -> startRecording("1".equals(handsFree), false));
        }

        /** Voice, 0.2.2+: stream the sound to the page (onNativePcm) until recordStop; no time limit. */
        @JavascriptInterface
        public void recordStream() {
            if (!onServer()) return;
            runOnUiThread(() -> startRecording(false, true));
        }

        @JavascriptInterface
        public void recordStop() { if (onServer() && voice != null) voice.stop(); }

        @JavascriptInterface
        public void recordCancel() { if (voice != null) voice.cancel(); }

        @JavascriptInterface
        public void speak(String text, String rate) {
            if (!onServer() || text == null || text.isEmpty()) return;
            float r;
            try { r = Float.parseFloat(rate); } catch (Exception e) { r = 1f; }
            voice().speak(text.length() > 20000 ? text.substring(0, 20000) : text, r);
        }

        @JavascriptInterface
        public void stopSpeaking() { if (voice != null) voice.stopSpeaking(); }

        @JavascriptInterface
        public String serverLabel() {
            if (!onServer()) return "";
            Servers.Server s = servers.find(server);
            return s == null ? server : s.label();
        }

        @JavascriptInterface
        public String notificationsAllowed() { return onServer() && Notes.allowed(MainActivity.this) ? "true" : "false"; }

        @JavascriptInterface
        public void openServers() {
            if (!onServer()) return;
            runOnUiThread(MainActivity.this::pickServer);
        }

        @JavascriptInterface
        public void askNotifications() {
            if (!onServer()) return;
            runOnUiThread(() -> {
                // Android lets an app ask twice; after that only the app's notification settings can turn them on
                if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != 0
                    && shouldShowRequestPermissionRationale(Manifest.permission.POST_NOTIFICATIONS)) {
                    requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIF);
                } else {
                    startActivity(new Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                        .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, getPackageName()));
                }
            });
        }
    }

    private static String took(String seconds) {
        int s;
        try { s = Integer.parseInt(seconds); } catch (Exception e) { s = 0; }
        return s >= 60 ? (s / 60) + " min " + (s % 60) + " s" : s + " s";
    }

    private final class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
            Uri u = r.getUrl();
            if (server.equals(originOf(u.toString()))) return false;
            // anything else (links in answers, docs) opens in the phone's browser, never inside the app
            if ("http".equals(u.getScheme()) || "https".equals(u.getScheme())) {
                try { startActivity(new Intent(Intent.ACTION_VIEW, u)); } catch (Exception ignored) { }
            }
            return true;
        }

        @Override
        public void onPageStarted(WebView v, String url, android.graphics.Bitmap icon) { pageOrigin = originOf(url); errorShown = false; }

        @Override
        public void doUpdateVisitedHistory(WebView v, String url, boolean reload) { pageOrigin = originOf(url); }

        @Override
        public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
            if (!r.isForMainFrame() || errorShown) return;
            errorShown = true;
            new AlertDialog.Builder(MainActivity.this)
                .setTitle("Can't reach the AI PC")
                .setMessage(server.replaceFirst("^https?://", "") + " didn't answer (" + e.getDescription() + ").\n\n"
                    + "Is the phone on the same Wi-Fi as the PC, and is the PC on with sharing turned on?")
                .setPositiveButton("Try again", (d, w) -> { errorShown = false; web.reload(); })
                .setNegativeButton("Switch server", (d, w) -> pickServer())
                .setCancelable(false)
                .show();
        }
    }

    private final class Chrome extends WebChromeClient {
        @Override
        public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams p) {
            if (fileCb != null) fileCb.onReceiveValue(null);
            fileCb = cb;
            try {
                startActivityForResult(p.createIntent(), REQ_FILE);
            } catch (Exception e) {
                fileCb = null;
                return false;
            }
            return true;
        }
    }
}
