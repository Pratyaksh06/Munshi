package app.munshi;

import android.Manifest;
import android.content.ContentResolver;
import android.content.Context;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.net.Uri;
import android.provider.Telephony;

import java.io.IOException;
import java.security.GeneralSecurityException;
import java.util.ArrayList;
import java.util.List;

/**
 * One round of work: read new bank SMS from the inbox, then send what's waiting.
 *
 * <p>The inbox is the only source (also when a new SMS arrives): its timestamps are stable, so a
 * message read twice is recognised as the same message here and on the server.
 */
final class Sync {
    private static final int BATCH = 200;
    // Re-read a little before the last scan, in case the SMS app stored a message late.
    private static final long OVERLAP_MS = 10L * 60 * 1000;

    enum Result { DONE, RETRY, UNLINKED }

    private Sync() {}

    static boolean canReadSms(Context ctx) {
        return ctx.checkSelfPermission(Manifest.permission.READ_SMS) == PackageManager.PERMISSION_GRANTED;
    }

    static Result run(Context ctx) {
        synchronized (Sync.class) {
            Store store = new Store(ctx);
            if (!store.isLinked()) return Result.DONE;
            try {
                if (canReadSms(ctx)) collect(ctx, store);
                return upload(store);
            } catch (GeneralSecurityException e) {
                store.recordError("Phone storage key unavailable: link this phone again.");
                return Result.DONE;
            } catch (IOException e) {
                store.recordError("Couldn't save waiting messages: " + e.getMessage());
                return Result.RETRY;
            } catch (SecurityException e) {
                store.recordError("SMS permission was turned off.");
                return Result.DONE;
            }
        }
    }

    private static void collect(Context ctx, Store store) throws IOException, GeneralSecurityException {
        long from = Math.max(0, store.scanFrom() - OVERLAP_MS);
        long newest = store.scanFrom();
        List<Store.Message> found = new ArrayList<>();
        ContentResolver resolver = ctx.getContentResolver();
        Uri inbox = Telephony.Sms.Inbox.CONTENT_URI;
        String[] columns = {Telephony.Sms.ADDRESS, Telephony.Sms.BODY, Telephony.Sms.DATE};
        try (Cursor c = resolver.query(inbox, columns, Telephony.Sms.DATE + " >= ?",
                new String[] {Long.toString(from)}, Telephony.Sms.DATE + " ASC")) {
            if (c == null) return;
            while (c.moveToNext()) {
                String sender = c.getString(0);
                String body = c.getString(1);
                long date = c.getLong(2);
                newest = Math.max(newest, date);
                if (SmsFilter.shouldSend(sender, body)) {
                    found.add(new Store.Message(sender.trim().toUpperCase(java.util.Locale.ROOT), body, date));
                }
            }
        }
        if (!found.isEmpty()) store.enqueue(found);
        store.setScanFrom(newest);
    }

    private static Result upload(Store store) throws IOException, GeneralSecurityException {
        String server = store.server();
        String token = store.token();
        if (server == null || token == null) return Result.DONE;
        while (true) {
            List<Store.Message> waiting = store.queue();
            if (waiting.isEmpty()) return Result.DONE;
            List<Store.Message> batch = new ArrayList<>(waiting.subList(0, Math.min(BATCH, waiting.size())));
            try {
                int stored = Api.upload(server, token, batch);
                store.dequeue(batch);
                store.recordUpload(stored);
            } catch (Api.HttpError e) {
                if (e.status == 401) {
                    store.unlink();
                    return Result.UNLINKED;
                }
                store.recordError("Server said " + e.status + ".");
                return e.status >= 500 ? Result.RETRY : Result.DONE;
            } catch (IOException e) {
                store.recordError("Server not reachable (is the computer on and Tailscale connected?)");
                return Result.RETRY;
            }
        }
    }
}
