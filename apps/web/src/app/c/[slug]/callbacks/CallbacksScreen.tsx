"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { CalendarClock, CircleAlert, Clock, Pause, PhoneOff, ShieldCheck } from "lucide-react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { SelectionBar } from "@/components/arc/filter-toolbar";
import { CancelCallbackDialog, MoveCallbackDialog } from "@/components/calls/callbackDialogs";
import { DataTable, type DataColumn } from "@/components/console/dataTable";
import { EmptyState } from "@/components/console/emptyState";
import { EmptySketch } from "@/components/console/emptySketch";
import { TEXT_ACTION, TEXT_ACTION_SM } from "@/components/console/section";
import { HowItWorks } from "@/components/console/howItWorks";
import { LiveDot } from "@/components/console/liveCalls";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { AgentName } from "@/components/console/agentMark";
import { ResultChip } from "@/components/console/resultChip";
import { SegmentedControl } from "@/components/interior/segmented-control";
import {
  MonoValue,
  NoticeBox,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatCount,
  formatIST,
  formatPhone,
} from "@/components/ui";
import {
  CALLBACK_LIST_LIMIT,
  useCallbacks,
  useCancelCallback,
  useChangeCallbacks,
  useMoveCallback,
  type CallbacksBulkResult,
  type ScheduledCallback,
} from "@/lib/api/callbacks";
import { useAgents } from "@/lib/api/agents";
import { useWriteAccess } from "@/lib/api/hooks";
import { useClientRealm } from "@/lib/api/session";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { asText } from "@/lib/copilot/types";
import { lookup } from "@/lib/lookup";
import { wordsFor } from "@/lib/plainWords";
import { callbackFamily } from "@/lib/resultTone";
import { windowWords } from "../campaigns/callingWindow";

/**
 * THE CALL-BACKS PROMISED TO CALLERS AND LEADS (D-514, D-893).
 *
 * PRIMARY JOB: see which call-backs are coming, and move or stop one — or many — before
 * it goes out.
 *
 * - Every row says WHY in the API's own `explanation` (the compliance gate's client-facing
 *   sentence for a refusal). This screen prints it and never composes one.
 * - Moving offers only the times the server accepts (9am–9pm India time, `useCallbackWhen`,
 *   the same picker as "Call back later"). Cancelling is a confirmation that states the
 *   consequence. Both close only on success: a failure leaves the dialog and the promise.
 * - Ticked rows change each on its own: one already being placed, ended or refused by a
 *   calling rule stays as it was, and the result says which and why, in the server's words.
 * - Loading, failure and empty are three states. "No call-backs" is said only from rows
 *   the server sent, never under a failed request.
 * - The checks a call-back passes (do-not-call, calling hours, credit) qualify a compliance
 *   control, so they stay visible as chips under the title rather than folding away.
 * - One short line per item (founder, Oct 2026: "buttons, not paragraphs"): the row actions
 *   are real buttons, and the detail sits behind How it works.
 */

/** The heading a row sits under. Our status words never reach the screen; these do. */
const HEADINGS: Record<string, string> = {
  scheduled: "Waiting",
  dialing: "Calling now",
  completed: "Called",
  cancelled: "Cancelled",
  refused: "Not allowed",
  missed: "Ran out of time",
  failed: "Could not be placed",
};

/** How far ahead "soon" reaches: within the hour, the owner can still act before it rings. */
const SOON_MINUTES = 60;

/**
 * When a waiting call-back rings, said only when it matters: within the hour ("In 25 min") or past its time ("Overdue", the warning tone, the call log's word for a
 * late call back). Anything later says nothing beyond the time beside it.
 */
export function dueSoon(
  row: Pick<ScheduledCallback, "status" | "held" | "requested_at">,
  now: Date = new Date(),
): { overdue: boolean; words: string } | null {
  if (row.status !== "scheduled" || row.held) return null;
  const due = Date.parse(row.requested_at);
  if (!Number.isFinite(due)) return null;
  const minutes = Math.ceil((due - now.getTime()) / 60_000);
  if (minutes < 0) return { overdue: true, words: "Overdue" };
  if (minutes <= SOON_MINUTES) return { overdue: false, words: minutes <= 1 ? "Any moment" : `In ${minutes} min` };
  return null;
}

/** How often the due marks are re-measured: "In 25 min" counts down by the minute. */
const DUE_TICK_MS = 30_000;

/** The instant the due marks are measured from, moved on every `DUE_TICK_MS`, so a mark
 * counts down and turns into "Overdue" on an open screen instead of keeping the minute the
 * list was fetched. */
function useNow(everyMs: number): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), everyMs);
    return () => window.clearInterval(timer);
  }, [everyMs]);
  return now;
}

function DueMark({ row, now }: { row: ScheduledCallback; now: Date }) {
  const due = dueSoon(row, now);
  if (!due) return null;
  const Icon = due.overdue ? CircleAlert : Clock;
  return (
    <span
      className={`inline-flex items-center gap-1 whitespace-nowrap text-meta font-semibold ${due.overdue ? "text-warn" : "text-ink-muted"}`}
    >
      <Icon aria-hidden className="h-3.5 w-3.5 shrink-0" />
      {due.words}
    </span>
  );
}

/** The checks every call-back passes before it rings: a compliance control, always shown. */
const CHECKS = ["Do-not-call list", "Calling hours", "Your credit"];

/** Peer views of one list (D-655): the live promises, or every one. */
const VIEWS = [
  { value: "open", label: "Upcoming" },
  { value: "all", label: "All" },
];

/** What is being moved: one row from its own button, or the ticked ones. */
type Moving = { ids: string[]; one: ScheduledCallback | null };

/** Where a call-back stands. One being placed is a call on the line, not a result, so it is live. */
function Status({ row }: { row: ScheduledCallback }) {
  if (row.status === "dialing")
    return (
      <span className="inline-flex items-center gap-1.5 whitespace-nowrap font-semibold text-brand-strong">
        <LiveDot />
        {HEADINGS.dialing}
      </span>
    );
  return (
    <ResultChip family={callbackFamily(row.status)} icon={row.held ? <Pause aria-hidden className="size-3 shrink-0" /> : undefined}>
      {row.held ? "On hold" : wordsFor(HEADINGS, row.status)}
    </ResultChip>
  );
}

function plural(n: number, one: string, many: string): string {
  return `${formatCount(n)} ${n === 1 ? one : many}`;
}

export function CallbacksScreen() {
  // `href` keeps the D-22 operator session on the link to the agents screen.
  const { session, href } = useClientRealm();
  const [view, setView] = useState("all");
  const openOnly = view === "open";
  const callbacks = useCallbacks(session, openOnly);
  // The list the menu already holds: a row carries only its agent's id.
  const agents = useAgents(session).data;
  const now = useNow(DUE_TICK_MS);
  const cancel = useCancelCallback(session);
  const move = useMoveCallback(session);
  const change = useChangeCallbacks(session);
  // The refusal is shown inside the dialog; the toast confirms once the dialog has closed.
  const cancelFeedback = useActionFeedback(cancel, {
    errorDisplay: "inline",
    successToast: "Call-back cancelled",
    successDescription: "Nobody will ring them for it.",
  });
  const moveFeedback = useActionFeedback(move, {
    errorDisplay: "inline",
    successToast: (row) => `Moved to ${formatIST(row.requested_at)}`,
  });
  const changeFeedback = useActionFeedback(change, { errorDisplay: "inline" });
  const write = useWriteAccess(session, "leads:dispatch", "move or cancel a call-back");
  const [stopping, setStopping] = useState<ScheduledCallback | null>(null);
  const [moving, setMoving] = useState<Moving | null>(null);
  const [stoppingMany, setStoppingMany] = useState<string[] | null>(null);
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [bulkResult, setBulkResult] = useState<CallbacksBulkResult | null>(null);
  const rows = callbacks.data;
  // Only rows still on screen count as ticked: a refetch can drop one that rang meanwhile.
  const ticked = rows ? rows.filter((row) => selected.has(row.id)).map((row) => row.id) : [];

  /*
   * Declared to the assistant: the Upcoming/All switch is the one control, and the facts
   * are counts by status. No row is declared, because every row is a caller's number
   * (hard rule 6).
   */
  const byStatus = new Map<string, number>();
  if (rows) for (const row of rows) byStatus.set(row.status, (byStatus.get(row.status) ?? 0) + 1);
  useCopilotSurface({
    route: "/c/{slug}/callbacks",
    title: "Call-backs",
    realm: "client",
    saves: "view",
    fields: [
      {
        id: "callbacks-view",
        label: "Which call-backs to show",
        type: "select",
        value: view,
        options: VIEWS,
        help: "Upcoming shows only the ones still waiting to be placed.",
      },
    ],
    facts: [
      {
        key: "state",
        label: "What is on screen",
        value: rows
          ? "the call-backs below have loaded"
          : callbacks.error
            ? "the call-backs failed to load, so none is listed"
            : "still loading",
      },
      ...(rows
        ? [
            { key: "rows", label: "Call-backs listed", value: String(rows.length) },
            {
              key: "by_status",
              label: "How many are in each state",
              value:
                [...byStatus.entries()]
                  .map(([status, count]) => `${lookup(HEADINGS, status) ?? status}: ${count}`)
                  .join(", ") || "none",
            },
            { key: "ticked", label: "Call-backs ticked", value: String(ticked.length) },
          ]
        : []),
      {
        key: "can_cancel",
        label: "Can this person move or cancel one?",
        value: write.allowed ? "yes" : "no",
      },
    ],
    apply: (items) => {
      for (const item of items) {
        if (item.field_id !== "callbacks-view") continue;
        const wanted = asText(item.value);
        if (VIEWS.some((option) => option.value === wanted)) setView(wanted);
      }
    },
  });

  const finishBulk = (result: CallbacksBulkResult) => {
    setBulkResult(result);
    // The selection is spent; leaving it ticked invites a second run.
    setSelected(new Set());
  };

  const columns: DataColumn<ScheduledCallback>[] = [
    {
      id: "who",
      header: "Number",
      cell: (row) => (
        <div className="min-w-0">
          <MonoValue className="whitespace-nowrap tabular-nums text-ink">
            {formatPhone(row.phone_e164)}
          </MonoValue>
          {/* Below `sm` the time column is dropped, so it rides under the number. */}
          <p className="flex flex-wrap items-center gap-x-2 text-meta text-ink-muted sm:hidden">
            {formatIST(row.requested_at)}
            <DueMark row={row} now={now} />
          </p>
          {/* Who it is for, and the call it placed (its latest attempt), when there are. */}
          {row.lead_id || row.last_call_id ? (
            <p className="-mx-2 mt-0.5 flex flex-wrap gap-x-1 text-meta sm:flex-nowrap">
              {row.lead_id ? (
                <Link href={href(`/c/${session.orgSlug}/leads/${row.lead_id}`)} className={`${TEXT_ACTION_SM} whitespace-nowrap`}>
                  Open lead
                </Link>
              ) : null}
              {row.last_call_id ? (
                <Link href={href(`/c/${session.orgSlug}/calls/${row.last_call_id}`)} className={`${TEXT_ACTION_SM} whitespace-nowrap`}>
                  Open call
                </Link>
              ) : null}
            </p>
          ) : null}
        </div>
      ),
    },
    {
      id: "when",
      header: "Asked for",
      sort: { value: (row) => row.requested_at, kind: "time" },
      hideBelow: "sm",
      cell: (row) => (
        <span className="flex flex-col items-start">
          <span className="whitespace-nowrap text-ink">{formatIST(row.requested_at)}</span>
          <DueMark row={row} now={now} />
        </span>
      ),
    },
    {
      id: "agent",
      header: "Agent",
      cell: (row) => {
        const agent = agents?.find((each) => each.id === row.agent_id);
        return agent ? <AgentName id={agent.id} name={agent.name} className="sm:min-w-24" /> : null;
      },
    },
    {
      id: "status",
      header: "Status",
      card: "block",
      width: "grow",
      flash: (row) => row.status,
      cell: (row) => (
        <div className="max-w-prose space-y-1">
          <Status row={row} />
          {row.explanation && <p className="text-meta text-ink-muted">{row.explanation}</p>}
          {/* Not "They said": the note is the agent's summary, a team member's note, or ours
              ("A new enquiry who did not answer the last try"), never the caller's words. */}
          {row.note && <p className="text-meta text-ink-muted">Note: {row.note}</p>}
          {row.follow_up && (
            <p className="text-meta text-ink-muted">
              Booked by the Follow-up{" "}
              <Link
                href={href(`/c/${session.orgSlug}/follow-ups/${row.follow_up.id}`)}
                className="rounded-sm font-semibold text-brand-strong underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
              >
                {row.follow_up.name}
              </Link>
            </p>
          )}
        </div>
      ),
    },
    {
      id: "action",
      header: "Action",
      align: "right",
      card: "block",
      width: "fit",
      cell: (row) =>
        // `dialing` is not stoppable: that phone may be ringing as this renders.
        row.status === "scheduled" && write.allowed ? (
          // Two equal buttons, side by side and full width on a phone (44px targets).
          <div className="grid grid-cols-2 gap-2 max-sm:pt-1 sm:ml-auto sm:flex sm:w-max">
            <ActionButton
              variant="secondary-sm"
              // Not while this call-back is being cancelled: there may be nothing left to move.
              disabled={cancel.isPending && cancel.variables === row.id}
              onClick={() => {
                move.reset();
                setMoving({ ids: [row.id], one: row });
              }}
              className="whitespace-nowrap max-sm:min-h-11"
            >
              <CalendarClock aria-hidden className="h-3.5 w-3.5" />
              Move
            </ActionButton>
            <ActionButton
              variant="secondary-sm"
              status={cancel.isPending && cancel.variables === row.id ? "pending" : "idle"}
              pendingLabel="Cancelling…"
              onClick={() => setStopping(row)}
              className="whitespace-nowrap max-sm:min-h-11"
            >
              <PhoneOff aria-hidden className="h-3.5 w-3.5" />
              Cancel
            </ActionButton>
          </div>
        ) : row.status === "dialing" ? (
          <span className="text-meta text-ink-faint">Too late to stop</span>
        ) : row.settled_at ? (
          <span className="whitespace-nowrap text-meta text-ink-faint">{formatIST(row.settled_at)}</span>
        ) : null,
    },
  ];

  const waiting = (rows ?? []).filter((row) => row.status === "scheduled");
  const overdue = waiting.filter((row) => dueSoon(row, now)?.overdue).length;
  // The read stops at its page size, so a full page is "at least this many".
  const atLeast = rows && rows.length >= CALLBACK_LIST_LIMIT ? "+" : "";

  return (
    <PageStack>
      <PageTop
        summary={
          <>
            Calls your agents promised to make.
            {waiting.length > 0 ? (
              <>
                {" "}
                <b>
                  {plural(waiting.length, "call-back", "call-backs").replace(" ", `${atLeast} `)}
                </b>{" "}
                still to come{overdue > 0 ? <>, {formatCount(overdue)} overdue</> : null}.
              </>
            ) : null}
          </>
        }
      />
      {/* The checks every call-back passes qualify a compliance control, so they stay on the
          page; the rest is behind How it works. */}
      <div className="-mt-2 flex flex-wrap items-start justify-between gap-x-8 gap-y-1">
        <ul aria-label="Checked before each call-back" className="flex min-h-10 flex-wrap items-center gap-1.5 text-meta text-ink-muted">
          <li className="inline-flex items-center gap-1">
            <ShieldCheck aria-hidden className="h-3.5 w-3.5 text-brand-strong" />
            Checked first:
          </li>
          {CHECKS.map((check) => (
            <li key={check} className="rounded-md border border-line bg-surface px-2 py-0.5 text-ink">
              {check}
            </li>
          ))}
        </ul>
        <HowItWorks
          headingLevel={3}
          className="w-full sm:w-72"
          items={[
            "It rings at the time the caller asked for.",
            "Calls a Follow-up books show here too.",
            "If a check stops it, the row says why.",
            `Move it to any time, ${windowWords()}.`,
            "Cancelling does not tell the caller.",
            "Ring them yourself if it matters.",
          ]}
        />
      </div>

      <Panel className="space-y-3 empty:hidden">
        <RestrictionNote reason={write.reason} />
        {bulkResult && <BulkResult result={bulkResult} onDismiss={() => setBulkResult(null)} />}
      </Panel>

      <Panel className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <SegmentedControl label="Which call-backs" options={VIEWS} value={view} onValueChange={setView} />
          {rows && (
            <p className="text-meta text-ink-muted">
              <span className="font-semibold tabular-nums text-ink">
                {formatCount(rows.length)}
                {atLeast}
              </span>{" "}
              {openOnly ? "still to come" : rows.length === 1 ? "call-back" : "call-backs"}
            </p>
          )}
        </div>
        {callbacks.error && (
          <ProblemNotice what="Your call-backs did not load." error={callbacks.error} onRetry={() => callbacks.refetch()} />
        )}
        {callbacks.isLoading ? (
          <Skeleton rows={5} label="Loading your call-backs" />
        ) : !rows ? null : rows.length ? (
          <DataTable
            label={openOnly ? "Call-backs still to come" : "Every call-back"}
            rows={rows}
            columns={columns}
            getRowId={(row) => row.id}
            selection={
              write.allowed
                ? {
                    selected,
                    onChange: setSelected,
                    rowLabel: (row) => `Select the call-back to ${formatPhone(row.phone_e164)}`,
                    allLabel: "Select every call-back listed",
                  }
                : undefined
            }
          />
        ) : (
          <EmptyState
            illustration={<EmptySketch kind="callbacks" />}
            message={openOnly ? "Nobody is waiting for a call." : "No call-backs yet."}
            hint={openOnly ? undefined : "Agents book one when a caller asks."}
            action={
              openOnly ? (
                <button type="button" className={SECONDARY_BUTTON_SM} onClick={() => setView("all")}>
                  Show all
                </button>
              ) : (
                // Call-backs are switched on per agent, under its Remembering callers.
                <Link href={href(`/c/${session.orgSlug}/agents`)} className={SECONDARY_BUTTON_SM}>
                  Turn on in Agents
                </Link>
              )
            }
          />
        )}
      </Panel>

      <SelectionBar count={ticked.length} noun="call-back" onClear={() => setSelected(new Set())}>
        <button
          type="button"
          className={SECONDARY_BUTTON_SM}
          onClick={() => {
            change.reset();
            setMoving({ ids: ticked, one: null });
          }}
        >
          Move
        </button>
        <button
          type="button"
          className={SECONDARY_BUTTON_SM}
          onClick={() => {
            change.reset();
            setStoppingMany(ticked);
          }}
        >
          Cancel them
        </button>
      </SelectionBar>

      {stopping && (
        <CancelCallbackDialog
          status={cancelFeedback.status}
          error={cancel.error}
          onClose={() => {
            cancel.reset();
            setStopping(null);
          }}
          onConfirm={() => cancel.mutate(stopping.id, { onSuccess: () => setStopping(null) })}
        >
          <p>
            <MonoValue className="tabular-nums text-ink">{formatPhone(stopping.phone_e164)}</MonoValue>
            {" · due "}
            <strong className="font-semibold text-ink">{formatIST(stopping.requested_at)}</strong>
          </p>
        </CancelCallbackDialog>
      )}

      {stoppingMany && (
        <CancelCallbackDialog
          title={`Cancel ${plural(stoppingMany.length, "call-back", "call-backs")}?`}
          confirmLabel="Yes, cancel them"
          keepLabel="Keep them"
          status={changeFeedback.status}
          error={change.error}
          onClose={() => {
            change.reset();
            setStoppingMany(null);
          }}
          onConfirm={() =>
            change.mutate(
              { action: "cancel", callback_ids: stoppingMany },
              {
                onSuccess: (result) => {
                  finishBulk(result);
                  setStoppingMany(null);
                },
              },
            )
          }
        >
          <p>Ones already ringing or done stay as they are.</p>
        </CancelCallbackDialog>
      )}

      {moving && (
        <MoveCallbackDialog
          title={moving.one ? undefined : `Move ${plural(moving.ids.length, "call-back", "call-backs")}`}
          confirmLabel={moving.one ? undefined : "Move them"}
          from={moving.one?.requested_at}
          description={
            moving.one ? (
              <>
                <MonoValue className="block tabular-nums font-medium text-ink">
                  {formatPhone(moving.one.phone_e164)}
                </MonoValue>
                Now due {formatIST(moving.one.requested_at)}. Pick a time, {windowWords()}.
              </>
            ) : (
              `Pick a time, ${windowWords()}. Ones already ringing stay.`
            )
          }
          status={moving.one ? moveFeedback.status : changeFeedback.status}
          error={moving.one ? move.error : change.error}
          onClose={() => {
            move.reset();
            change.reset();
            setMoving(null);
          }}
          onMove={(at) => {
            if (moving.one) {
              move.mutate({ callbackId: moving.one.id, at }, { onSuccess: () => setMoving(null) });
              return;
            }
            change.mutate(
              { action: "move", callback_ids: moving.ids, at },
              {
                onSuccess: (result) => {
                  finishBulk(result);
                  setMoving(null);
                },
              },
            );
          }}
        />
      )}
    </PageStack>
  );
}

/** What a change to the ticked rows did, in the server's words for each one left out. */
function BulkResult({ result, onDismiss }: { result: CallbacksBulkResult; onDismiss: () => void }) {
  const moved = result.results.filter((r) => r.status === "moved").length;
  const cancelled = result.results.filter((r) => r.status === "cancelled").length;
  const leftOut = result.results.filter((r) => r.status !== "moved" && r.status !== "cancelled");
  const reasons = new Map<string, number>();
  for (const r of leftOut) {
    const reason = r.reason ?? "It could not be found any more.";
    reasons.set(reason, (reasons.get(reason) ?? 0) + 1);
  }
  const done = [
    moved ? `Moved ${plural(moved, "call-back", "call-backs")}.` : null,
    cancelled ? `Cancelled ${plural(cancelled, "call-back", "call-backs")}.` : null,
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <NoticeBox
      tone={leftOut.length ? "warn" : "ok"}
      role="status"
      title={done || "Nothing was changed."}
      action={
        <button type="button" className={TEXT_ACTION} onClick={onDismiss}>
          Dismiss
        </button>
      }
    >
      {leftOut.length > 0 && (
        <ul className="space-y-0.5 text-meta text-ink-muted [overflow-wrap:anywhere]">
          {[...reasons.entries()].map(([reason, count]) => (
            <li key={reason}>
              {plural(count, "left as it was", "left as they were")}: {reason}
            </li>
          ))}
        </ul>
      )}
    </NoticeBox>
  );
}
