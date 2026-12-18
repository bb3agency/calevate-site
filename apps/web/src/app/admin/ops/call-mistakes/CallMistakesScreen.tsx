"use client";

import { useEffect, useState } from "react";

import { useAdminAccess } from "@/app/admin/access";
import { WriteFailure } from "@/app/admin/writeFailure";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Field } from "@/components/arc/field";
import { AgentMark } from "@/components/console/agentMark";
import { DataTable, type DataColumn } from "@/components/console/dataTable";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { Section, TEXT_ACTION } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { ModalDialog } from "@/components/modalDialog";
import {
  FIELD,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatCount,
  formatIST,
  type NoticeTone,
} from "@/components/ui";
import {
  FIX_ENDED_WORDS,
  FIX_FOUND_BY_WORDS,
  FIX_NOTE_MAX,
  FIX_STATE_WORDS,
  FLEET_FIXES_LIMIT,
  useFleetFixes,
  useMarkMistakeFixed,
  usePlatformMistakes,
  type FleetFix,
  type PlatformMistakeState,
  type PlatformMistake,
} from "@/lib/api/callMistakes";
import { viewAsHref } from "@/lib/api/session";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { noFill } from "@/lib/copilot/types";
import { lookup } from "@/lib/lookup";

import { FixLogFold } from "./FixLogFold";
import { SpeechFixes } from "./SpeechFixes";

const STATE_LABELS: Record<PlatformMistakeState, string> = {
  back: "Back after the fix",
  fixing: "Not fixed yet",
  fixed: "Fixed",
};

const STATE_TONES: Record<PlatformMistakeState, NoticeTone> = {
  back: "stop",
  fixing: "warn",
  fixed: "ok",
};

/**
 * Ops > Call mistakes (D-949): what agents got wrong on real calls across every account,
 * by kind. Each kind is a platform rule we fix, never the client; "Mark fixed" records that
 * the rule changed, with a note, and from then on a call showing the kind counts as it
 * coming back. The server orders the rows (back, not fixed, fixed) and works out the state.
 */
export function CallMistakesScreen() {
  const access = useAdminAccess("ops:manage", "read and mark the call mistakes");
  const board = usePlatformMistakes(!access.refused);
  const [fixing, setFixing] = useState<PlatformMistake | null>(null);
  const data = board.data;

  useCopilotSurface({
    route: "/admin/ops/call-mistakes",
    title: "Call mistakes",
    realm: "admin",
    fields: [],
    facts: access.refused
      ? [{ key: "board", label: "The board", value: "withheld — this admin account may not read it" }]
      : data
        ? [
            { key: "window_days", label: "Window (days)", value: String(data.window_days) },
            {
              key: "open",
              label: "Kinds not fixed or back after a fix",
              value:
                data.items
                  .filter((row) => row.state !== "fixed")
                  .map((row) => `${row.label} (${STATE_LABELS[row.state]}, ${row.calls_7d} calls in 7 days)`)
                  .join("; ") || "none",
            },
          ]
        : [{ key: "board", label: "The board", value: board.error ? "could not be read" : "still loading" }],
    apply: noFill,
  });

  const notFixed = data?.items.filter((row) => row.state !== "fixed").length ?? 0;
  const cameBack = data?.items.filter((row) => row.state === "back").length ?? 0;

  const columns: DataColumn<PlatformMistake>[] = [
    {
      id: "label",
      header: "Mistake",
      width: "grow",
      // The fix note stands under the mistake it fixed rather than in a column of its own, so
      // ten columns no longer squeeze the name a letter a line.
      cell: (row) => (
        <span className="break-words">
          <span className="font-semibold text-ink">{row.label}</span>
          <span className="block text-meta text-ink-muted">
            {row.rule ? `Fix in: ${row.rule}` : "No platform rule traced yet"}
          </span>
          {row.fix_note ? (
            <span className="mt-1 block text-meta text-ink">
              {row.fix_note}
              {row.fixed_at ? (
                <span className="text-ink-muted">
                  {" · "}
                  {formatIST(row.fixed_at)}
                  {row.fixed_by ? ` · ${row.fixed_by}` : null}
                </span>
              ) : null}
            </span>
          ) : null}
        </span>
      ),
      card: "block",
    },
    {
      id: "state",
      header: "State",
      width: "fit",
      cell: (row) => <StatusPill tone={STATE_TONES[row.state]}>{STATE_LABELS[row.state]}</StatusPill>,
    },
    {
      id: "calls_7d",
      header: "Last 7 days",
      align: "right",
      cell: (row) => formatCount(row.calls_7d),
      sort: { value: (row) => row.calls_7d, kind: "number", first: "desc" },
    },
    {
      id: "calls_30d",
      header: "Last 30 days",
      align: "right",
      cell: (row) => formatCount(row.calls_30d),
      sort: { value: (row) => row.calls_30d, kind: "number", first: "desc" },
    },
    {
      id: "accounts_30d",
      header: "Accounts",
      align: "right",
      cell: (row) => formatCount(row.accounts_30d),
      sort: { value: (row) => row.accounts_30d, kind: "number", first: "desc" },
    },
    {
      id: "since_fix",
      header: "Since fix",
      align: "right",
      cell: (row) => (row.fixed_at ? formatCount(row.calls_since_fix) : "—"),
    },
    {
      id: "last_seen",
      header: "Last seen (IST)",
      width: "fit",
      cell: (row) => formatIST(row.last_seen_at),
      sort: { value: (row) => row.last_seen_at, kind: "time", first: "desc" },
    },

    {
      id: "action",
      header: "Action",
      width: "fit",
      card: "block",
      // The latest call sits over the button rather than in a column of its own: nine
      // columns scrolled sideways at 1440px. The button stays last, so a phone's card ends
      // on it as before.
      cell: (row) => (
        <span className="flex flex-col items-start gap-1">
          {row.last_call_id && row.last_client_slug ? (
            <a
              href={viewAsHref(row.last_client_slug, `/calls/${row.last_call_id}`)}
              className={TEXT_ACTION}
              aria-label={`Open the latest call: ${row.label}`}
            >
              Open the call
            </a>
          ) : null}
          <button
            type="button"
            className={SECONDARY_BUTTON_SM}
            onClick={() => setFixing(row)}
            aria-label={`${row.state === "fixed" ? "Record another fix" : "Mark fixed"}: ${row.label}`}
          >
            {/* A row already Fixed records a further change; "Mark fixed" beside "Fixed" read as a no-op. */}
            {row.state === "fixed" ? "Record another fix" : "Mark fixed"}
          </button>
        </span>
      ),
    },
  ];

  return (
    <PageStack>
      <PageTop
        summaryPending={!access.refused && !data && !board.error}
        summary={
          <>
            {data && notFixed > 0 ? (
              <>
                <b>
                  {notFixed} {notFixed === 1 ? "kind" : "kinds"} of mistake
                </b>{" "}
                {notFixed === 1 ? "is" : "are"} not fixed{cameBack > 0 ? `, ${cameBack} came back after a fix` : ""}.{" "}
              </>
            ) : null}
            What agents got wrong on real calls, across every account.
          </>
        }
      />
      {access.refused ? (
        <RestrictionNote reason={access.reason} />
      ) : board.error ? (
        <Panel>
          <ProblemNotice error={board.error} what="The call mistakes could not be read." onRetry={() => void board.refetch()} />
        </Panel>
      ) : !data ? (
        <Panel>
          <Skeleton rows={5} label="Loading the call mistakes" />
        </Panel>
      ) : (
        <Section
          panel
          title={`Mistakes on real calls, last ${data.window_days} days`}
          info={
            <p>
              Each is a platform rule we fix. Open the latest call, change the rule named under
              the mistake, then mark it fixed; a call showing it again counts as it coming back.
            </p>
          }
        >
          <DataTable
            rows={data.items}
            columns={columns}
            getRowId={(row) => row.kind}
            label="Call mistakes by kind"
            empty="No mistakes found on real calls."
          />
        </Section>
      )}
      {access.refused ? null : <ScriptFixes />}
      {access.refused ? null : <SpeechFixes />}
      {fixing ? <MarkFixedDialog mistake={fixing} onClose={() => setFixing(null)} /> : null}
    </PageStack>
  );
}

function MarkFixedDialog({ mistake, onClose }: { mistake: PlatformMistake; onClose: () => void }) {
  const mark = useMarkMistakeFixed();
  const feedback = useActionFeedback(mark, { errorDisplay: "inline", successToast: "Marked fixed" });
  const [note, setNote] = useState("");
  const [tried, setTried] = useState(false);
  const blank = note.trim() === "";
  // Closed from the outcome, not a per-call `onSuccess`: only `run` raises the toast from
  // its own promise, which still settles after this dialog has unmounted.
  useEffect(() => {
    if (feedback.status === "success") onClose();
  }, [feedback.status, onClose]);

  const submit = () => {
    setTried(true);
    // The form has no submit button inside it, so Enter submits it directly rather than
    // through the busy button below.
    if (blank || mark.isPending) return;
    feedback.run({ kind: mistake.kind, note: note.trim() });
  };

  return (
    <ModalDialog
      title={`Mark fixed: ${mistake.label}`}
      description="Say what you changed. If it shows again, it counts as back."
      onClose={onClose}
      initialFocus="first-tabbable"
      actions={
        <>
          <ActionButton variant="secondary" onClick={onClose} disabled={mark.isPending}>
            Cancel
          </ActionButton>
          <ActionButton status={feedback.status} pendingLabel="Saving…" successLabel="Marked" onClick={submit}>
            Mark fixed
          </ActionButton>
        </>
      }
    >
      <form
        className="mt-4 space-y-3"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <Field
          label="What changed"
          hint={`One line, up to ${FIX_NOTE_MAX} characters.`}
          error={tried && blank ? "Write what changed." : null}
        >
          {(control) => (
            <input
              {...control}
              required
              maxLength={FIX_NOTE_MAX}
              value={note}
              onChange={(event) => setNote(event.target.value)}
              className={FIELD}
            />
          )}
        </Field>
        {mark.error ? <WriteFailure error={mark.error} actionLabel="Mark fixed" /> : null}
      </form>
    </ModalDialog>
  );
}

const FIX_TONES: Record<FleetFix["state"], NoticeTone> = {
  fixing: "neutral",
  live: "ok",
  fixed: "ok",
  rolled_back: "warn",
  needs_person: "stop",
  proposed: "neutral",
};

/**
 * Every agent's script fixes (D-985, D-989): the healer's `call_mistake_fix` playbook fixes a
 * mistake in the agent's own script, puts it live and watches the next calls. In progress
 * first, then newest. The incident and its steps are on Ops > Healer.
 */
function ScriptFixes() {
  const fixes = useFleetFixes();
  const columns: DataColumn<FleetFix>[] = [
    {
      id: "agent",
      header: "Agent",
      card: "block",
      cell: (row) => (
        <span className="flex min-w-0 items-start gap-2">
          <AgentMark id={row.agent_id} name={row.agent_name || "An agent"} className="mt-0.5" />
          <span className="min-w-0 break-words">
            <span className="font-semibold text-ink">{row.agent_name || "An agent"}</span>
            <span className="block text-meta text-ink-muted">{row.client_slug}</span>
          </span>
        </span>
      ),
    },
    {
      id: "kind",
      header: "Mistake",
      card: "block",
      cell: (row) => (
        <span className="[overflow-wrap:anywhere]">
          {row.label}
          <span className="block text-meta text-ink-muted">{FIX_FOUND_BY_WORDS[row.found_by]}</span>
        </span>
      ),
    },
    {
      id: "state",
      header: "State",
      cell: (row) => (
        <span>
          <StatusPill tone={FIX_TONES[row.state]}>{FIX_STATE_WORDS[row.state]}</StatusPill>
          {row.ended_because ? (
            <span className="block text-meta text-ink-muted">
              {lookup(FIX_ENDED_WORDS, row.ended_because) ?? row.ended_because}
            </span>
          ) : null}
        </span>
      ),
    },
    {
      id: "attempts",
      header: "Fixes",
      align: "right",
      cell: (row) => formatCount(row.attempts),
    },
    {
      id: "versions",
      header: "Script versions",
      cell: (row) =>
        row.version_before != null && row.version_after != null
          ? `v${row.version_before} → v${row.version_after}`
          : "—",
    },
    {
      id: "live_at",
      header: "Live since (IST)",
      cell: (row) => (row.live_at ? formatIST(row.live_at) : "—"),
    },
    {
      id: "opened",
      header: "Opened (IST)",
      cell: (row) => formatIST(row.created_at),
      sort: { value: (row) => row.created_at, kind: "time", first: "desc" },
    },
  ];
  const handed = fixes.data?.items.filter((row) => row.state === "needs_person").length ?? 0;
  return (
    <FixLogFold
      title="Script fixes"
      error={fixes.error}
      data={fixes.data}
      owed={handed > 0 ? <StatusPill tone="stop">{formatCount(handed)} handed to us</StatusPill> : null}
      info={
        <p>
          Mistakes the healer fixed in an agent&apos;s own script: put live, watched on the next
          calls, put back when they went worse. A fix handed to us needs a platform rule or a
          hand edit with the owner.
        </p>
      }
    >
      {fixes.error ? (
        <ProblemNotice error={fixes.error} onRetry={() => void fixes.refetch()} />
      ) : !fixes.data ? (
        <Skeleton rows={3} label="Loading the script fixes" />
      ) : (
        <>
          <DataTable
            rows={fixes.data.items}
            columns={columns}
            getRowId={(row) => row.id}
            label="Script fixes by agent"
            className={fixes.data.more ? "" : "-mb-2"}
            empty="No script fixes yet."
          />
          {fixes.data.more && (
            <p className="mt-2 text-meta text-ink-muted">
              Showing {FLEET_FIXES_LIMIT} of the fixes from the last {fixes.data.window_days} days, the ones
              in progress first; there are more.
            </p>
          )}
        </>
      )}
    </FixLogFold>
  );
}
