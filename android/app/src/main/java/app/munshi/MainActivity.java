package app.munshi;

import android.Manifest;
import android.app.Activity;
import android.annotation.SuppressLint;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.text.InputType;
import android.text.format.DateUtils;
import android.view.Gravity;
import android.view.Menu;
import android.view.MenuItem;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.IOException;
import java.security.GeneralSecurityException;

/**
 * Two screens: linking this phone to your Munshi server, then Munshi itself (your server's pages
 * in a locked-down WebView that can only show your server).
 */
public final class MainActivity extends Activity {
    private static final int ASK_SMS = 7;
    private static final int MENU_SYNC = 1;
    private static final int MENU_STATUS = 2;
    private static final int MENU_SMS = 3;
    private static final int MENU_UNLINK = 4;

    private WebView web;
    private Store store;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        store = new Store(this);
        show();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null && !store.isLinked()) show(); // unlinked from the computer meanwhile
    }

    private void show() {
        if (store.isLinked()) {
            showMunshi();
        } else {
            showLink();
        }
        invalidateOptionsMenu();
    }

    // ---------------------------------------------------------------- linking

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private void showLink() {
        if (web != null) {
            web.destroy();
            web = null;
        }
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(24), dp(32), dp(24), dp(24));

        TextView title = new TextView(this);
        title.setText(R.string.app_name);
        title.setTextSize(30);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        box.addView(title);

        TextView intro = new TextView(this);
        intro.setText("Link this phone to Munshi on your computer.\n\n"
                + "1. Install Tailscale on this phone and sign in with the same account as the computer.\n"
                + "2. On the computer, open Munshi → Settings → Phone app → Link a phone.\n"
                + "3. Type the server address and the code shown there.\n\n"
                + "Only bank alert SMS are sent, to your computer only. OTPs and personal messages never leave this phone.");
        intro.setTextSize(15);
        intro.setPadding(0, dp(12), 0, dp(20));
        box.addView(intro);

        EditText server = field("Server address (https://…ts.net)", InputType.TYPE_TEXT_VARIATION_URI);
        EditText code = field("Code (ABCD-EFGH)", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS);
        EditText name = field("Name for this phone", InputType.TYPE_CLASS_TEXT);
        name.setText(Build.MODEL);
        box.addView(server);
        box.addView(code);
        box.addView(name);

        TextView status = new TextView(this);
        status.setPadding(0, dp(12), 0, 0);
        Button link = new Button(this);
        link.setText("Link this phone");
        link.setOnClickListener(v -> {
            String url = Api.normaliseServer(server.getText().toString());
            String c = code.getText().toString().trim();
            String n = name.getText().toString().trim();
            if (url == null) {
                status.setText("Enter the https address shown in Munshi's Settings.");
                return;
            }
            if (c.replace("-", "").length() != 8 || n.isEmpty()) {
                status.setText("Enter the 8-character code and a name for this phone.");
                return;
            }
            link.setEnabled(false);
            status.setText("Linking…");
            new Thread(() -> {
                String error = null;
                try {
                    Api.Linked linked = Api.claim(url, c, n.length() > 64 ? n.substring(0, 64) : n);
                    store.link(url, linked.token, linked.sinceMillis);
                } catch (Api.HttpError e) {
                    error = e.status == 403 ? "That code is wrong or has expired. Make a new one." : "Server said " + e.status + ".";
                } catch (IOException e) {
                    error = "Can't reach the server. Is Tailscale on, and the computer awake?";
                } catch (GeneralSecurityException e) {
                    error = "This phone's secure storage isn't available.";
                }
                String failed = error;
                runOnUiThread(() -> {
                    if (isFinishing() || isDestroyed()) return; // the user left while linking
                    if (failed != null) {
                        status.setText(failed);
                        link.setEnabled(true);
                        return;
                    }
                    SyncJob.schedulePeriodic(this);
                    askForSms();
                    show();
                });
            }, "munshi-link").start();
        });
        box.addView(link);
        box.addView(status);

        ScrollView scroll = new ScrollView(this);
        scroll.addView(box);
        setContentView(scroll);
    }

    private EditText field(String hint, int type) {
        EditText e = new EditText(this);
        e.setHint(hint);
        e.setInputType(type);
        e.setSingleLine(true);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(8);
        e.setLayoutParams(lp);
        return e;
    }

    private void askForSms() {
        if (!Sync.canReadSms(this)) {
            requestPermissions(new String[] {Manifest.permission.READ_SMS, Manifest.permission.RECEIVE_SMS}, ASK_SMS);
        } else {
            SyncJob.runSoon(this);
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(requestCode, permissions, results);
        if (requestCode == ASK_SMS && results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
            SyncJob.runSoon(this);
        }
    }

    // ---------------------------------------------------------------- Munshi

    // JavaScript is required: Munshi's pages are a JavaScript app, and the WebView only ever loads
    // your own server over HTTPS (other links open in the browser). No JS bridge is exposed.
    @SuppressLint("SetJavaScriptEnabled")
    private void showMunshi() {
        String server = store.server();
        if (server == null) {
            showLink();
            return;
        }
        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true); // Munshi's pages are a JavaScript app (your own server)
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setSupportMultipleWindows(false);
        s.setSafeBrowsingEnabled(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri u = request.getUrl();
                // Same scheme, host AND port: another port on the same host is another service.
                if (Api.sameOrigin(server, u.toString())) {
                    return false;
                }
                // Anything else (help links, downloads elsewhere) opens in the browser.
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, u));
                } catch (android.content.ActivityNotFoundException ignored) {
                    // nothing can open it
                }
                return true;
            }
        });
        web.setDownloadListener((url, userAgent, disposition, mime, length) -> {
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
            } catch (android.content.ActivityNotFoundException ignored) {
                // nothing can open it
            }
        });
        web.loadUrl(server + "/");
        setContentView(web);
        if (!Sync.canReadSms(this)) askForSms();
        else SyncJob.runSoon(this);
    }

    @SuppressWarnings("deprecation") // still delivered with targetSdk 35 (no predictive back opt-in)
    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }

    // ---------------------------------------------------------------- menu

    @Override
    public boolean onCreateOptionsMenu(Menu menu) {
        if (!store.isLinked()) return false;
        menu.add(0, MENU_SYNC, 0, "Send bank SMS now");
        menu.add(0, MENU_STATUS, 1, "SMS status");
        if (!Sync.canReadSms(this)) menu.add(0, MENU_SMS, 2, "Allow SMS access");
        menu.add(0, MENU_UNLINK, 3, "Unlink this phone");
        return true;
    }

    @Override
    public boolean onOptionsItemSelected(MenuItem item) {
        switch (item.getItemId()) {
            case MENU_SYNC:
                new Thread(() -> {
                    Sync.Result r = Sync.run(getApplicationContext());
                    runOnUiThread(() -> {
                        if (r == Sync.Result.UNLINKED) show();
                        else showStatus();
                    });
                }, "munshi-sync-now").start();
                return true;
            case MENU_STATUS:
                showStatus();
                return true;
            case MENU_SMS:
                askForSms();
                return true;
            case MENU_UNLINK:
                new AlertDialog.Builder(this)
                        .setTitle("Unlink this phone?")
                        .setMessage("It stops sending SMS and forgets the server. Waiting messages are deleted from the phone.")
                        .setPositiveButton("Unlink", (d, w) -> {
                            SyncJob.cancelAll(this);
                            store.unlink();
                            CookieManager.getInstance().removeAllCookies(null);
                            show();
                        })
                        .setNegativeButton("Cancel", null)
                        .show();
                return true;
            default:
                return super.onOptionsItemSelected(item);
        }
    }

    private void showStatus() {
        int waiting = store.queue().size();
        long last = store.lastUpload();
        String error = store.lastError();
        StringBuilder sb = new StringBuilder();
        sb.append("SMS access: ").append(Sync.canReadSms(this) ? "on" : "off").append('\n');
        sb.append("Waiting to send: ").append(waiting).append('\n');
        sb.append("Sent so far: ").append(store.totalSent()).append('\n');
        sb.append("Last sent: ").append(last == 0 ? "never"
                : DateUtils.getRelativeTimeSpanString(last, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS)).append('\n');
        if (error != null) sb.append("\nProblem: ").append(error);
        TextView body = new TextView(this);
        body.setText(sb);
        body.setPadding(dp(24), dp(16), dp(24), 0);
        body.setGravity(Gravity.START);
        new AlertDialog.Builder(this).setTitle("SMS status").setView(body).setPositiveButton("OK", null).show();
    }
}
