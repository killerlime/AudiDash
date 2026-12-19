package com.sq5garage.companion;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;

/** Offline and process-restart retries. This job never opens Bluetooth. */
public final class LiveUploadService extends JobService {
    private static final int JOB = 83905;
    private volatile LiveSender sender;
    private volatile JobParameters running;

    static void schedule(Context ctx) { schedule(ctx, false); }

    static void schedule(Context ctx, boolean force) {
        Settings settings = new Settings(ctx);
        JobScheduler js = ctx.getSystemService(JobScheduler.class);
        if (js == null) return;
        try (LiveStore q = new LiveStore(ctx)) {
            if (!settings.enabled() || settings.url().isEmpty() || q.pendingCount(settings.url()) == 0) {
                js.cancel(JOB); return;
            }
            JobInfo info = new JobInfo.Builder(JOB, new ComponentName(ctx, LiveUploadService.class))
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                    .setPersisted(true).setBackoffCriteria(30_000L, JobInfo.BACKOFF_POLICY_EXPONENTIAL)
                    .build();
            // Avoid restarting an existing/running job for every live sample.
            if ((force || js.getPendingJob(JOB) == null) && js.schedule(info) == JobScheduler.RESULT_FAILURE)
                settings.liveUploadStatus("Android could not schedule live retry. Open Garage and press Retry.");
        } catch (RuntimeException e) {
            settings.liveUploadStatus("Unable to schedule live retry. Local journal retained.");
        }
    }

    @Override public boolean onStartJob(JobParameters params) {
        final LiveSender worker = new LiveSender(this);
        running = params; sender = worker;
        new Thread(() -> {
            boolean drained = false;
            try (LiveStore q = new LiveStore(this)) {
                q.recoverInterrupted();
                if (!LiveCaptureService.active()) drained = worker.drain(80);
            } catch (Exception ignored) {
                new Settings(this).liveUploadStatus("Live queue recovery/retry paused. Local journal retained.");
            } finally {
                if (running == params) {
                    running = null; sender = null;
                    jobFinished(params, !drained && new Settings(this).enabled());
                }
            }
        }, "garage-live-retry").start();
        return true;
    }

    @Override public boolean onStopJob(JobParameters params) {
        if (running == params) {
            LiveSender active = sender;
            running = null; sender = null;
            if (active != null) active.cancel();
        }
        return new Settings(this).enabled();
    }
}
