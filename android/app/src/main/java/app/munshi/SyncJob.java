package app.munshi;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;

/** Runs {@link Sync} in the background: hourly, and shortly after a new SMS arrives. */
public final class SyncJob extends JobService {
    private static final int PERIODIC = 1;
    private static final int SOON = 2;

    /** The hourly catch-up (survives restarts). */
    static void schedulePeriodic(Context ctx) {
        JobScheduler js = ctx.getSystemService(JobScheduler.class);
        if (js == null) return;
        js.schedule(new JobInfo.Builder(PERIODIC, new ComponentName(ctx, SyncJob.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPersisted(true)
                .setPeriodic(60L * 60 * 1000)
                .build());
    }

    /** A run in about 15 seconds (time for the SMS app to store the message), once online. */
    static void runSoon(Context ctx) {
        JobScheduler js = ctx.getSystemService(JobScheduler.class);
        if (js == null) return;
        js.schedule(new JobInfo.Builder(SOON, new ComponentName(ctx, SyncJob.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setMinimumLatency(15_000)
                .build());
    }

    static void cancelAll(Context ctx) {
        JobScheduler js = ctx.getSystemService(JobScheduler.class);
        if (js != null) js.cancelAll();
    }

    @Override
    public boolean onStartJob(JobParameters params) {
        Thread worker = new Thread(() -> {
            Sync.Result result = Sync.run(getApplicationContext());
            boolean retry = result == Sync.Result.RETRY && params.getJobId() == SOON;
            jobFinished(params, retry);
        }, "munshi-sync");
        worker.start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        return params.getJobId() == SOON; // try again later if stopped mid-way
    }
}
