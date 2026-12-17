"use client";

import { useState } from "react";

import { EmptyState } from "@/components/console/emptyState";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { Disclosure, NoticeBox, PRIMARY_BUTTON, ProblemNotice, Skeleton } from "@/components/ui";
import { useMaintenanceBoard, type MaintenanceBoard } from "@/lib/api/maintenance";

import { CurrentWindow } from "./CurrentWindow";
import { ScheduleWindowDrawer } from "./windowForms";
import { WindowHistory } from "./WindowHistory";
import { CurrentWindowHeading, STATE_COPY } from "./windowState";

/**
 * Planned maintenance: schedule one window, watch it drain, and end it.
 *
 * The page carries no `<h1>`: the shell prints the nav label.
 */
export default function MaintenancePage() {
  const board = useMaintenanceBoard();
  // A refetch that fails keeps the last `data`; the board is withheld then too, because a
  // stale "no window" invites a second booking over one the operator cannot see.
  const read: MaintenanceBoard | undefined = board.error === null ? board.data : undefined;

  return (
    <PageStack>
      <PageTop
        summaryPending={board.isLoading}
        summary={
          <>
            {read?.current ? <b>{STATE_COPY[read.current.state].what} </b> : null}
            Drain live work, close the client portals for planned work, then reopen them.
          </>
        }
      />

      {board.error !== null && (
        <Panel>
          <ProblemNotice error={board.error} onRetry={() => void board.refetch()} />
        </Panel>
      )}

      {board.isLoading ? (
        <Panel>
          <Skeleton rows={4} label="Loading the maintenance board" />
        </Panel>
      ) : read === undefined ? (
        // TanStack pauses a query while the browser is offline — no data, no error, not
        // loading — and that is no more "no window" than a failure is.
        <Panel>
          <NoticeBox
            tone="warn"
            title="The maintenance board could not be read"
          >
            <p>
              So we cannot say whether a window is open. This is not an empty schedule. Do not
              book one until this reads.
            </p>
          </NoticeBox>
        </Panel>
      ) : read.current !== null ? (
        <CurrentWindow window={read.current} />
      ) : (
        <NoWindow leadHours={read.notice_lead_hours} />
      )}

      {read !== undefined && <WindowHistory history={read.history} />}

      <Panel>
        <Disclosure
          variant="inline"
          title="A window never hangs up a call or deletes anything"
          subtitle="Nor does it cancel a queued job or lock operators out."
        >
          <p className="pb-3 text-body text-ink-muted">
            The deadline bounds how long the PLATFORM waits, not how long other people&apos;s
            work takes. This console, the health checks and the engine&apos;s webhooks are exempt
            from shedding in every mode.
          </p>
        </Disclosure>
      </Panel>
    </PageStack>
  );
}

function NoWindow({ leadHours }: { leadHours: number }) {
  const [scheduling, setScheduling] = useState(false);
  return (
    <Panel as="section" className="space-y-2">
      <CurrentWindowHeading />
      <EmptyState
        className="py-6"
        message={
          <>
            No window is open.
            <span className="mt-1 block text-meta text-ink-muted">
              The platform has one maintenance slot. Scheduling a second while one is open is
              refused.
            </span>
          </>
        }
        action={
          <button type="button" className={PRIMARY_BUTTON} onClick={() => setScheduling(true)}>
            Schedule a window
          </button>
        }
      />
      {scheduling && (
        <ScheduleWindowDrawer leadHours={leadHours} onClose={() => setScheduling(false)} />
      )}
    </Panel>
  );
}
