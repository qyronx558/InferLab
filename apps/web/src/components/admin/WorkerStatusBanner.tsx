import { CircleAlert, CircleCheck, CircleHelp, LoaderCircle, PauseCircle } from 'lucide-react';
import { friendlyApiMessage, type WorkerStatus } from '@/api/client';
import { useWorkerQuery, useWorkerSwitch } from '@/admin/queries';
import { formatDateTime } from '@/admin/format';
import { Button } from '@/components/ui/button';

export function WorkerStatusBanner() {
  const worker = useWorkerQuery();

  if (worker.isPending && !worker.data) {
    return (
      <div className="worker-banner" role="status">
        <LoaderCircle size={18} className="animate-spin" aria-hidden="true" />
        <div>
          <p className="font-medium">Checking worker availability…</p>
          <p>Queued work is not started until the local worker is online.</p>
        </div>
      </div>
    );
  }

  // Even with an earlier answer in cache: an old "online" is not evidence of anything now.
  if (worker.error) {
    return (
      <div className="worker-banner worker-banner-warning" role="status">
        <CircleAlert size={18} aria-hidden="true" />
        <div className="flex-1">
          <p className="font-medium">Worker status unavailable</p>
          <p>{friendlyApiMessage(worker.error)}</p>
        </div>
        <Button variant="outline" size="sm" onClick={() => void worker.refetch()}>
          Retry
        </Button>
      </div>
    );
  }

  if (!worker.data) return null;
  return <Reported status={worker.data} />;
}

function describe(status: WorkerStatus) {
  const seen = formatDateTime(status.last_seen_at);
  const paused =
    status.pause_reason === 'operator'
      ? 'The stop switch is on: no new jobs start until you resume.'
      : 'The engine stop was never confirmed. Stop the engine, then start the worker with --resume.';
  if (status.availability === 'offline') {
    return {
      tone: 'offline',
      Icon: CircleAlert,
      title: status.paused ? 'Worker offline and paused' : 'Worker offline',
      detail: `Last heartbeat ${seen}. ${
        status.paused
          ? paused
          : 'Queued jobs will wait. An interrupted job is recovered when the worker starts again.'
      }`,
    };
  }
  if (status.paused) {
    return {
      tone: 'warning',
      Icon: PauseCircle,
      title: 'Worker paused',
      detail: `${paused} Last heartbeat: ${seen}.`,
    };
  }
  if (status.availability === 'unknown') {
    return {
      tone: 'warning',
      Icon: CircleHelp,
      title: 'Worker has not reported a heartbeat',
      detail: 'Submissions may queue, but no start time is guaranteed until a worker connects.',
    };
  }
  return {
    tone: 'online',
    Icon: CircleCheck,
    title: `Worker online, ${status.mode === 'running' ? 'running a job' : 'idle'}`,
    detail: `Last heartbeat ${seen}${
      status.active_job_id ? ` · Active job ${status.active_job_id}` : ''
    }.`,
  };
}

function Reported({ status }: { status: WorkerStatus }) {
  const workerSwitch = useWorkerSwitch();
  const { tone, Icon, title, detail } = describe(status);
  // Only an operator pause can be cleared here; the API refuses the other kind too.
  const action = !status.paused ? 'pause' : status.pause_reason === 'operator' ? 'resume' : null;

  return (
    <div className={`worker-banner worker-banner-${tone}`}>
      <Icon size={18} aria-hidden="true" />
      <div className="flex-1" role="status">
        <p className="font-medium">{title}</p>
        <p>{detail}</p>
        {workerSwitch.error && <p role="alert">{friendlyApiMessage(workerSwitch.error)}</p>}
      </div>
      {action && (
        <Button
          variant="outline"
          size="sm"
          disabled={workerSwitch.isPending}
          title={action === 'pause' ? 'Cancels the active job and starts no new ones' : undefined}
          onClick={() => workerSwitch.mutate(action)}
        >
          {action === 'pause' ? 'Stop all work' : 'Resume queue'}
        </Button>
      )}
    </div>
  );
}
