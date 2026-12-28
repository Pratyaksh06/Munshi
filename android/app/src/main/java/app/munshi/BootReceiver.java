package app.munshi;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** After a restart, make sure the hourly catch-up is scheduled. */
public final class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (Intent.ACTION_BOOT_COMPLETED.equals(intent.getAction()) && new Store(context).isLinked()) {
            SyncJob.schedulePeriodic(context);
            SyncJob.runSoon(context);
        }
    }
}
