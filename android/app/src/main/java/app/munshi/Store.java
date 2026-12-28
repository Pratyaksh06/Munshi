package app.munshi;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * Everything the app remembers, in app-private storage excluded from backups: the server
 * address, the link token (encrypted with the Keystore), and SMS waiting to be sent (encrypted).
 */
final class Store {
    static final Object LOCK = new Object();
    private static final String PREFS = "munshi";
    private static final String QUEUE_FILE = "queue.enc";
    private static final int MAX_QUEUE = 5000;

    private final Context ctx;
    private final SharedPreferences prefs;

    Store(Context context) {
        ctx = context.getApplicationContext();
        prefs = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    // ---------------------------------------------------------------- link

    boolean isLinked() {
        return server() != null && token() != null;
    }

    String server() {
        return prefs.getString("server", null);
    }

    String token() {
        String sealed = prefs.getString("token", null);
        if (sealed == null) return null;
        try {
            return SecureBox.decrypt(sealed);
        } catch (GeneralSecurityException e) {
            return null; // the Keystore key is gone (e.g. phone reset): link again
        }
    }

    void link(String server, String token, long sinceMillis) throws GeneralSecurityException {
        prefs.edit()
                .putString("server", server)
                .putString("token", SecureBox.encrypt(token))
                .putLong("scan_from", sinceMillis)
                .remove("last_error")
                .apply();
    }

    void unlink() {
        synchronized (LOCK) {
            prefs.edit().clear().apply();
            //noinspection ResultOfMethodCallIgnored
            queueFile().delete();
        }
    }

    // ---------------------------------------------------------------- status

    long scanFrom() {
        return prefs.getLong("scan_from", 0L);
    }

    void setScanFrom(long millis) {
        prefs.edit().putLong("scan_from", millis).apply();
    }

    void recordUpload(int stored) {
        prefs.edit()
                .putLong("last_upload", System.currentTimeMillis())
                .putInt("total_sent", prefs.getInt("total_sent", 0) + stored)
                .remove("last_error")
                .apply();
    }

    void recordError(String error) {
        prefs.edit().putString("last_error", error).apply();
    }

    long lastUpload() {
        return prefs.getLong("last_upload", 0L);
    }

    int totalSent() {
        return prefs.getInt("total_sent", 0);
    }

    String lastError() {
        return prefs.getString("last_error", null);
    }

    // ---------------------------------------------------------------- queue

    static final class Message {
        final String sender;
        final String body;
        final long receivedAt;

        Message(String sender, String body, long receivedAt) {
            this.sender = sender;
            this.body = body;
            this.receivedAt = receivedAt;
        }

        String key() {
            return sender + "|" + receivedAt + "|" + body.hashCode();
        }
    }

    private File queueFile() {
        return new File(ctx.getNoBackupFilesDir(), QUEUE_FILE);
    }

    List<Message> queue() {
        synchronized (LOCK) {
            List<Message> out = new ArrayList<>();
            File f = queueFile();
            if (!f.exists()) return out;
            try (FileInputStream in = new FileInputStream(f)) {
                byte[] bytes = new byte[(int) f.length()];
                int read = 0;
                while (read < bytes.length) {
                    int n = in.read(bytes, read, bytes.length - read);
                    if (n < 0) break;
                    read += n;
                }
                JSONArray arr = new JSONArray(SecureBox.decrypt(new String(bytes, 0, read, StandardCharsets.UTF_8)));
                for (int i = 0; i < arr.length(); i++) {
                    JSONObject o = arr.getJSONObject(i);
                    out.add(new Message(o.getString("s"), o.getString("b"), o.getLong("t")));
                }
            } catch (IOException | JSONException | GeneralSecurityException e) {
                // A damaged queue is dropped; the next inbox scan finds the messages again.
                //noinspection ResultOfMethodCallIgnored
                f.delete();
            }
            return out;
        }
    }

    private void save(List<Message> messages) throws IOException, GeneralSecurityException {
        JSONArray arr = new JSONArray();
        try {
            for (Message m : messages) {
                arr.put(new JSONObject().put("s", m.sender).put("b", m.body).put("t", m.receivedAt));
            }
        } catch (JSONException e) {
            throw new IOException(e);
        }
        File tmp = new File(ctx.getNoBackupFilesDir(), QUEUE_FILE + ".tmp");
        try (FileOutputStream out = new FileOutputStream(tmp)) {
            out.write(SecureBox.encrypt(arr.toString()).getBytes(StandardCharsets.UTF_8));
            out.getFD().sync();
        }
        if (!tmp.renameTo(queueFile())) throw new IOException("could not save the queue");
    }

    /** Add messages not already waiting. Returns how many were new. */
    int enqueue(List<Message> incoming) throws IOException, GeneralSecurityException {
        synchronized (LOCK) {
            List<Message> all = queue();
            Set<String> seen = new HashSet<>();
            for (Message m : all) seen.add(m.key());
            int added = 0;
            for (Message m : incoming) {
                if (seen.add(m.key())) {
                    all.add(m);
                    added++;
                }
            }
            while (all.size() > MAX_QUEUE) all.remove(0);
            if (added > 0) save(all);
            return added;
        }
    }

    /** Remove messages the server has confirmed. */
    void dequeue(List<Message> sent) throws IOException, GeneralSecurityException {
        synchronized (LOCK) {
            Set<String> done = new HashSet<>();
            for (Message m : sent) done.add(m.key());
            List<Message> rest = new ArrayList<>();
            for (Message m : queue()) if (!done.contains(m.key())) rest.add(m);
            save(rest);
        }
    }
}
