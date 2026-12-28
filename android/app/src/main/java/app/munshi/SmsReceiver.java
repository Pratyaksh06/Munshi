package app.munshi;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.provider.Telephony;
import android.telephony.SmsMessage;

/**
 * A new SMS arrived. If it's from a bank, schedule a sync: the sync reads it from the inbox
 * (never from here), so every message has one stable timestamp. Only the system can call this
 * receiver (it requires the BROADCAST_SMS permission).
 */
public final class SmsReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (!Telephony.Sms.Intents.SMS_RECEIVED_ACTION.equals(intent.getAction())) return;
        if (!new Store(context).isLinked()) return;
        SmsMessage[] parts = Telephony.Sms.Intents.getMessagesFromIntent(intent);
        if (parts == null) return;
        for (SmsMessage part : parts) {
            if (part != null && SmsFilter.isBankSender(part.getOriginatingAddress(), part.getMessageBody())) {
                SyncJob.runSoon(context);
                return;
            }
        }
    }
}
