package com.yssvirus.assistant;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.ConnectivityManager;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.URL;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/** Saved AI PCs, the one in use, and finding YSSVirus Assistant servers on the local network. */
final class Servers {
    static final int DEFAULT_PORT = 8080;

    static final class Server {
        final String url;   // http://192.168.1.20:8080
        final String name;  // what the server calls itself, or what the person typed
        Server(String url, String name) { this.url = url; this.name = name; }
        String label() { return name == null || name.isEmpty() ? host() : name + " · " + host(); }
        String host() { return url.replaceFirst("^https?://", ""); }
    }

    private final SharedPreferences prefs;

    Servers(Context c) { prefs = c.getSharedPreferences("servers", Context.MODE_PRIVATE); }

    List<Server> list() {
        List<Server> out = new ArrayList<>();
        try {
            JSONArray a = new JSONArray(prefs.getString("list", "[]"));
            for (int i = 0; i < a.length(); i++) {
                JSONObject o = a.getJSONObject(i);
                out.add(new Server(o.getString("url"), o.optString("name", "")));
            }
        } catch (Exception ignored) { }
        return out;
    }

    void save(List<Server> list) {
        JSONArray a = new JSONArray();
        try {
            for (Server s : list) a.put(new JSONObject().put("url", s.url).put("name", s.name));
        } catch (Exception ignored) { }
        prefs.edit().putString("list", a.toString()).apply();
    }

    void add(Server s) {
        List<Server> l = list();
        for (int i = 0; i < l.size(); i++) if (l.get(i).url.equals(s.url)) { l.set(i, s); save(l); return; }
        l.add(s);
        save(l);
    }

    void remove(String url) {
        List<Server> l = list();
        for (int i = l.size() - 1; i >= 0; i--) if (l.get(i).url.equals(url)) l.remove(i);
        save(l);
        if (url.equals(current())) prefs.edit().remove("current").apply();
    }

    String current() { return prefs.getString("current", ""); }
    void use(String url) { prefs.edit().putString("current", url).apply(); }

    Server find(String url) {
        for (Server s : list()) if (s.url.equals(url)) return s;
        return null;
    }

    /** "192.168.1.20", "192.168.1.20:8080" or "http://..." -> "http://192.168.1.20:8080". Null when unusable. */
    static String normalize(String typed) {
        String t = typed == null ? "" : typed.trim();
        if (t.isEmpty()) return null;
        if (!t.matches("(?i)^https?://.*")) t = "http://" + t;
        try {
            URL u = new URL(t);
            if (u.getHost() == null || u.getHost().isEmpty()) return null;
            int port = u.getPort() > 0 ? u.getPort() : (u.getProtocol().equalsIgnoreCase("https") ? 443 : DEFAULT_PORT);
            String host = u.getHost().contains(":") ? "[" + u.getHost() + "]" : u.getHost();
            return u.getProtocol().toLowerCase() + "://" + host + ":" + port;
        } catch (Exception e) {
            return null;
        }
    }

    /** The server's name if `url` answers like a YSSVirus Assistant gateway (/api/status), else null. */
    static String probe(String url, int timeoutMs) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(url + "/api/status").openConnection();
            c.setConnectTimeout(timeoutMs);
            c.setReadTimeout(timeoutMs * 3);
            c.setInstanceFollowRedirects(false);
            if (c.getResponseCode() != 200) return null;
            InputStream in = c.getInputStream();
            ByteArrayOutputStream b = new ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            int n;
            while ((n = in.read(buf)) > 0 && b.size() < 65536) b.write(buf, 0, n);
            JSONObject o = new JSONObject(b.toString("UTF-8"));
            // before sign-in the gateway answers only name, version, host and auth (no engine details)
            JSONObject auth = o.optJSONObject("auth");
            if (auth == null || !auth.has("mode") || !o.has("version")) return null;
            return o.optString("name", "AI PC");
        } catch (Exception e) {
            return null;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    interface Found { void found(Server s); }

    /** Tries every address of this phone's own network (up to a /24) on `port`. Blocks; call off the UI thread. */
    static void scan(Context ctx, int port, Found cb) {
        List<String> hosts = localHosts(ctx);
        ExecutorService pool = Executors.newFixedThreadPool(48);
        for (String h : hosts) {
            pool.execute(() -> {
                String url = "http://" + h + ":" + port;
                String name = probe(url, 700);
                if (name != null) cb.found(new Server(url, name));
            });
        }
        pool.shutdown();
        try { pool.awaitTermination(30, TimeUnit.SECONDS); } catch (InterruptedException ignored) { }
    }

    /** Every other address in this phone's IPv4 network (capped at 254 addresses around it). */
    static List<String> localHosts(Context ctx) {
        List<String> out = new ArrayList<>();
        ConnectivityManager cm = (ConnectivityManager) ctx.getSystemService(Context.CONNECTIVITY_SERVICE);
        Network n = cm == null ? null : cm.getActiveNetwork();
        LinkProperties lp = n == null ? null : cm.getLinkProperties(n);
        if (lp == null) return out;
        for (LinkAddress la : lp.getLinkAddresses()) {
            if (!(la.getAddress() instanceof Inet4Address)) continue;
            byte[] a = la.getAddress().getAddress();
            int me = ((a[0] & 255) << 24) | ((a[1] & 255) << 16) | ((a[2] & 255) << 8) | (a[3] & 255);
            int prefix = Math.max(la.getPrefixLength(), 24); // never more than 254 addresses
            int mask = prefix == 0 ? 0 : -1 << (32 - prefix);
            int net = me & mask;
            int size = 1 << (32 - prefix);
            for (int i = 1; i < size - 1; i++) {
                int ip = net | i;
                if (ip == me) continue;
                out.add(((ip >>> 24) & 255) + "." + ((ip >>> 16) & 255) + "." + ((ip >>> 8) & 255) + "." + (ip & 255));
            }
            break;
        }
        Collections.shuffle(out); // spread the load; order doesn't matter
        return out;
    }
}
