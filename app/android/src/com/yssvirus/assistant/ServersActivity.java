package com.yssvirus.assistant;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Pick the AI PC: saved servers, "Scan my network" (finds YSSVirus Assistant on this Wi-Fi), or an address.
 * Opens straight into the last server unless it was asked to show the list (EXTRA_PICK).
 */
public class ServersActivity extends Activity {
    static final String EXTRA_PICK = "pick";
    private static final int GREEN = Color.parseColor("#a3e635");

    private Servers servers;
    private LinearLayout savedBox, foundBox;
    private TextView scanStatus;
    private ProgressBar scanBar;
    private Button scanBtn;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final Map<String, Servers.Server> found = new LinkedHashMap<>();
    private boolean scanning;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        servers = new Servers(this);
        boolean pick = getIntent().getBooleanExtra(EXTRA_PICK, false);
        String cur = servers.current();
        if (!pick && !cur.isEmpty() && servers.find(cur) != null) {
            open(cur);
            return;
        }
        build();
        if (servers.list().isEmpty()) scan();
    }

    private int dp(int v) { return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics()); }

    private TextView text(String s, int sp, boolean bold) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        if (bold) t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setPadding(0, dp(6), 0, dp(6));
        return t;
    }

    private void build() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(20), dp(24), dp(20), dp(24));

        TextView title = text("YSSVirus Assistant", 24, true);
        title.setTextColor(GREEN);
        root.addView(title);
        root.addView(text("Choose the PC that runs your AI. The phone needs to be on the same network (Wi-Fi) as that PC.", 15, false));

        root.addView(text("Your servers", 17, true));
        savedBox = new LinearLayout(this);
        savedBox.setOrientation(LinearLayout.VERTICAL);
        root.addView(savedBox);

        root.addView(text("Find on this network", 17, true));
        LinearLayout scanRow = new LinearLayout(this);
        scanRow.setGravity(Gravity.CENTER_VERTICAL);
        scanBtn = new Button(this);
        scanBtn.setText("Scan my network");
        scanBtn.setOnClickListener(v -> scan());
        scanRow.addView(scanBtn);
        scanBar = new ProgressBar(this);
        scanBar.setIndeterminate(true);
        scanBar.setVisibility(View.GONE);
        scanRow.addView(scanBar, new LinearLayout.LayoutParams(dp(28), dp(28)));
        root.addView(scanRow);
        scanStatus = text("", 14, false);
        root.addView(scanStatus);
        foundBox = new LinearLayout(this);
        foundBox.setOrientation(LinearLayout.VERTICAL);
        root.addView(foundBox);

        root.addView(text("Add by address", 17, true));
        LinearLayout addRow = new LinearLayout(this);
        addRow.setGravity(Gravity.CENTER_VERTICAL);
        EditText addr = new EditText(this);
        addr.setHint("192.168.1.20 or 192.168.1.20:8080");
        addr.setSingleLine(true);
        addr.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        addr.setImeOptions(EditorInfo.IME_ACTION_GO);
        addRow.addView(addr, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
        Button add = new Button(this);
        add.setText("Connect");
        Runnable go = () -> addTyped(addr.getText().toString());
        add.setOnClickListener(v -> go.run());
        addr.setOnEditorActionListener((v, id, e) -> { go.run(); return true; });
        addRow.addView(add);
        root.addView(addRow);

        ScrollView sv = new ScrollView(this);
        sv.addView(root);
        setContentView(sv);
        drawSaved();
    }

    private void drawSaved() {
        savedBox.removeAllViews();
        List<Servers.Server> list = servers.list();
        if (list.isEmpty()) {
            savedBox.addView(text("None yet. Scan your network or type the PC's address.", 14, false));
            return;
        }
        String cur = servers.current();
        for (Servers.Server s : list) {
            LinearLayout row = new LinearLayout(this);
            row.setGravity(Gravity.CENTER_VERTICAL);
            Button use = new Button(this);
            use.setAllCaps(false);
            use.setText((s.url.equals(cur) ? "● " : "") + s.label());
            use.setOnClickListener(v -> open(s.url));
            row.addView(use, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
            Button rm = new Button(this);
            rm.setText("Remove");
            rm.setOnClickListener(v -> new AlertDialog.Builder(this)
                .setTitle("Remove " + s.host() + "?")
                .setMessage("Only removes it from this list. Nothing changes on that PC.")
                .setPositiveButton("Remove", (d, w) -> { servers.remove(s.url); drawSaved(); })
                .setNegativeButton("Cancel", null).show());
            row.addView(rm);
            savedBox.addView(row);
        }
    }

    private void drawFound() {
        foundBox.removeAllViews();
        for (Servers.Server s : found.values()) {
            Button b = new Button(this);
            b.setAllCaps(false);
            b.setText("Use " + s.label());
            b.setOnClickListener(v -> { servers.add(s); open(s.url); });
            foundBox.addView(b);
        }
    }

    private void scan() {
        if (scanning) return;
        scanning = true;
        found.clear();
        drawFound();
        scanBtn.setEnabled(false);
        scanBar.setVisibility(View.VISIBLE);
        scanStatus.setText("Looking for YSSVirus Assistant on this network (port " + Servers.DEFAULT_PORT + ")…");
        new Thread(() -> {
            if (Servers.localHosts(this).isEmpty()) {
                ui.post(() -> done("This phone isn't on a Wi-Fi network right now. Connect to the same Wi-Fi as the AI PC."));
                return;
            }
            Servers.scan(this, Servers.DEFAULT_PORT, s -> ui.post(() -> { found.put(s.url, s); drawFound(); }));
            ui.post(() -> done(found.isEmpty()
                ? "Nothing found. Is the AI PC on, with sharing turned on (Settings → Server & sharing)? You can also type its address below."
                : "Found " + found.size() + ". Tap one to use it."));
        }, "scan").start();
    }

    private void done(String msg) {
        scanning = false;
        scanBtn.setEnabled(true);
        scanBar.setVisibility(View.GONE);
        scanStatus.setText(msg);
    }

    private void addTyped(String typed) {
        String url = Servers.normalize(typed);
        if (url == null) { scanStatus.setText("That doesn't look like an address. Example: 192.168.1.20"); return; }
        scanStatus.setText("Checking " + url + "…");
        new Thread(() -> {
            String name = Servers.probe(url, 3000);
            ui.post(() -> {
                if (name == null) {
                    new AlertDialog.Builder(this)
                        .setTitle("No answer from " + url)
                        .setMessage("YSSVirus Assistant didn't answer there. Check the address, that the PC is on and that sharing is on. Save it anyway?")
                        .setPositiveButton("Save anyway", (d, w) -> { servers.add(new Servers.Server(url, "")); open(url); })
                        .setNegativeButton("Cancel", null).show();
                    scanStatus.setText("");
                } else {
                    servers.add(new Servers.Server(url, name));
                    open(url);
                }
            });
        }, "probe").start();
    }

    private void open(String url) {
        servers.use(url);
        startActivity(new Intent(this, MainActivity.class).setFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP));
        finish();
    }
}
