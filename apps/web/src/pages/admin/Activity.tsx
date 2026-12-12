import { useState } from 'react';
import { friendlyApiMessage } from '@/api/client';
import { formatDateTime } from '@/admin/format';
import { useAuditQuery } from '@/admin/queries';
import { EmptyState } from '@/components/EmptyState';
import { ErrorState } from '@/components/ErrorState';
import { PageHeading } from '@/components/PageHeading';
import { Skeleton } from '@/components/Skeleton';
import { WorkerStatusBanner } from '@/components/admin/WorkerStatusBanner';
import { Button } from '@/components/ui/button';
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';

export function Activity() {
  const [failuresOnly, setFailuresOnly] = useState(false);
  const audit = useAuditQuery(failuresOnly);
  const items = audit.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <>
      <title>Activity · InferLab Admin</title>
      <PageHeading
        eyebrow="LOCAL ADMIN"
        title="Activity"
        description="Admin and worker events, newest first. Events are kept for 90 days."
        titleSuffix="InferLab admin"
      />
      <WorkerStatusBanner />

      {audit.isPending ? (
        <Skeleton label="Loading activity" />
      ) : audit.error ? (
        <ErrorState
          onRetry={() => void audit.refetch()}
          title="Unable to load activity"
          description={friendlyApiMessage(audit.error)}
          actionLabel="Retry"
        />
      ) : (
        <section className="admin-card" aria-label="Activity log">
          <div className="filter-bar">
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={failuresOnly}
                onChange={(event) => setFailuresOnly(event.target.checked)}
              />
              Failures only
            </label>
            <Button
              className="ml-auto"
              variant="outline"
              size="sm"
              disabled={audit.isFetching}
              onClick={() => void audit.refetch()}
            >
              Refresh
            </Button>
          </div>
          {items.length ? (
            <div className="table-scroll" role="region" aria-label="Activity table" tabIndex={0}>
              <Table>
                <TableCaption className="sr-only">Recorded admin and worker events</TableCaption>
                <TableHeader>
                  <TableRow>
                    <TableHead>Time</TableHead>
                    <TableHead>Actor</TableHead>
                    <TableHead>Action</TableHead>
                    <TableHead>Outcome</TableHead>
                    <TableHead>Subject</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {items.map((event) => (
                    <TableRow key={event.id}>
                      <TableCell className="whitespace-nowrap text-xs">
                        {formatDateTime(event.recorded_at)}
                      </TableCell>
                      <TableCell>{event.actor}</TableCell>
                      <TableCell>{event.action}</TableCell>
                      <TableCell>
                        {event.outcome}
                        {event.reason_code && (
                          <span className="ml-1 font-mono text-xs">({event.reason_code})</span>
                        )}
                      </TableCell>
                      <TableCell className="font-mono text-xs">{event.subject_id}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          ) : (
            <EmptyState
              title={failuresOnly ? 'No recorded failures' : 'No activity yet'}
              description="Sign-ins, job changes and worker events appear here."
            />
          )}
          {audit.hasNextPage && (
            <div className="table-footer">
              <Button
                variant="outline"
                size="sm"
                disabled={audit.isFetchingNextPage}
                onClick={() => void audit.fetchNextPage()}
              >
                {audit.isFetchingNextPage ? 'Loading…' : 'Load older events'}
              </Button>
            </div>
          )}
        </section>
      )}
    </>
  );
}
