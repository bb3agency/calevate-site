"use client";

import Link from "next/link";
import { useId, useState } from "react";
import { CheckCircle2 } from "lucide-react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Section, TEXT_ACTION_SM } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { useEnterClass } from "@/components/live/arrivals";
import {
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatISTDate,
  type NoticeTone,
} from "@/components/ui";
import {
  AGENT_SPEECH_EARLIER_LINE,
  AGENT_SPEECH_FIXED_LINE,
  AGENT_SPEECH_LINE,
  AGENT_SPEECH_STATES,
  FIXED_SPEECH_STATES,
  FOUND_IN_SCRIPT,
  WITH_OUR_TEAM_STATES,
  callsLine,
  clientStateLine,
  useAgentMistakes,
  useUndoMistakeFix,
  type AgentMistake,
  type MistakeState,
} from "@/lib/api/callMistakes";
import { useClientRealm } from "@/lib/api/session";

const STATE_TONES: Record<MistakeState, NoticeTone> = {
  back: "warn",
  fixing: "neutral",
  fixed: "ok",
  earlier: "neutral",
  script_fixing: "neutral",
  script_proposed: "warn",
  no_job: "neutral",
  script_live: "ok",
  script_fixed: "ok",
  script_rolled_back: "warn",
  script_undone: "neutral",
  with_team: "neutral",
  agent_pending: "neutral",
  agent_fixing: "neutral",
  agent_watching: "ok",
  agent_fixed: "ok",
  agent_rolled_back: "warn",
};

/**
 * MISTAKES ON REAL CALLS (D-949): what this agent got wrong on live calls, most urgent
 * first (the server's order: came back, waiting for review, being fixed, fixed). Where a line
 * of a script is the cause, Pip rewrites it in the script of the Inbound line or campaign the
 * call was on, at once (D-1038); "Review it" opens a draft from before that. A call on neither
 * has no script to fix, and the row says so. The other actions are hearing the last call it
 * happened on and undoing a fix made in the agent's own script before D-1005. What a good receptionist does instead sits behind
 * a tap, so the closed list is a label, a count and a state.
 *
 * Only the owner's own show as rows, at most `shown` (D-1091): how the agent speaks is ours
 * to fix, so those are one line, and every row is behind "Show all".
 */
export function CallMistakes({
  agentId,
  headingLevel = 2,
  className,
}: {
  agentId: string;
  headingLevel?: 2 | 3;
  className?: string;
}) {
  const { session } = useClientRealm();
  const mistakes = useAgentMistakes(session, agentId);
  const title = "Mistakes on real calls";
  const enter = useEnterClass(mistakes.data ? mistakes.data.items.map((m) => m.kind) : null);
  const [all, setAll] = useState(false);
  const listId = useId();

  if (mistakes.isLoading) {
    return (
      <Section panel title={title} headingLevel={headingLevel} className={className}>
        <Skeleton rows={2} label="Loading the mistakes on real calls" />
      </Section>
    );
  }
  if (mistakes.error || !mistakes.data) {
    return (
      <Section panel title={title} headingLevel={headingLevel} className={className}>
        <ProblemNotice
          error={mistakes.error ?? new Error("The mistakes on real calls did not load.")}
          onRetry={() => void mistakes.refetch()}
        />
      </Section>
    );
  }

  const { items, window_days, shown } = mistakes.data;
  // The owner's own (a fix in their script) as rows, at most `shown`; how the agent speaks,
  // which our team fixes, as one line. Every row, in the server's order, behind "Show all".
  const own = items.filter((m) => !AGENT_SPEECH_STATES.has(m.state));
  const speech = items.filter((m) => AGENT_SPEECH_STATES.has(m.state));
  // What only earlier calls showed is nobody's work today, so it never says our team is on it.
  const speechNow = speech.filter((m) => m.state !== "earlier");
  const speechLine =
    speechNow.length === 0
      ? AGENT_SPEECH_EARLIER_LINE
      : speechNow.every((m) => FIXED_SPEECH_STATES.has(m.state))
        ? AGENT_SPEECH_FIXED_LINE
        : AGENT_SPEECH_LINE;
  const visible = all ? items : own.slice(0, Math.max(1, shown));
  const more = all || items.length > visible.length;
  return (
    <Section panel title={title} headingLevel={headingLevel} className={className}>
      {items.length === 0 ? (
        <p className="flex items-center gap-2 text-body text-ink-muted">
          <CheckCircle2 aria-hidden className="h-4 w-4 shrink-0 text-brand-strong" />
          <span>No mistakes found on real calls in the last {window_days} days.</span>
        </p>
      ) : (
        <>
          {visible.length > 0 ? (
            <ul id={listId} className="divide-y divide-line" aria-label={title}>
              {visible.map((mistake) => (
                <MistakeRow
                  key={mistake.kind}
                  agentId={agentId}
                  mistake={mistake}
                  windowDays={window_days}
                  enterClass={enter(mistake.kind)}
                  rowHeading={headingLevel === 3 ? "h4" : "h3"}
                />
              ))}
            </ul>
          ) : null}
          <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
            {speech.length > 0 ? (
              <p className="text-meta text-ink-muted">{speechLine}</p>
            ) : null}
            {more ? (
              <button
                type="button"
                className={`${TEXT_ACTION_SM} -mx-2 ml-auto`}
                aria-expanded={all}
                aria-controls={visible.length > 0 ? listId : undefined}
                onClick={() => setAll((current) => !current)}
              >
                {all ? "Show fewer" : `Show all ${items.length}`}
              </button>
            ) : null}
          </div>
        </>
      )}
    </Section>
  );
}

function MistakeRow({
  agentId,
  mistake,
  windowDays,
  enterClass,
  rowHeading: RowHeading,
}: {
  agentId: string;
  mistake: AgentMistake;
  windowDays: number;
  enterClass: string;
  rowHeading: "h3" | "h4";
}) {
  const { session, href } = useClientRealm();
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const undo = useUndoMistakeFix(session, agentId);
  // The failure is shown beside the row (ProblemNotice below), so it is not toasted too.
  const undoFeedback = useActionFeedback(undo, { errorDisplay: "inline" });

  return (
    <li className={`py-3 first:pt-0 ${enterClass}`}>
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="min-w-0 grow basis-52">
          <RowHeading className="text-body font-semibold text-ink [overflow-wrap:anywhere]">
            {mistake.label}
          </RowHeading>
          <p className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-meta text-ink-muted">
            <span className="tabular-nums">
              {mistake.found_in_script ? FOUND_IN_SCRIPT : callsLine(mistake.calls, windowDays)}
            </span>
            {/* What our team is still fixing is said once under the list, not beside each row. */}
            {WITH_OUR_TEAM_STATES.has(mistake.state) ? null : (
              <StatusPill tone={STATE_TONES[mistake.state]} wrap>
                {clientStateLine(
                  mistake.state,
                  formatISTDate(mistake.fixed_at),
                  mistake.clean_calls,
                  mistake.fix_waiting,
                )}
              </StatusPill>
            )}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {mistake.state === "script_proposed" && mistake.fix_waiting && mistake.fix_holder ? (
            <Link
              href={href(
                mistake.fix_holder.kind === "inbound_line"
                  ? `/c/${session.orgSlug}/inbound/${mistake.fix_holder.id}`
                  : `/c/${session.orgSlug}/campaigns/${mistake.fix_holder.id}`,
              )}
              aria-label={`Review our fix on ${mistake.fix_holder.name}: ${mistake.label}`}
              className={SECONDARY_BUTTON_SM}
            >
              Review it
            </Link>
          ) : null}
          {mistake.can_undo ? (
            <ActionButton
              variant="secondary-sm"
              aria-label={`Undo our fix: ${mistake.label}`}
              status={undoFeedback.status}
              pendingLabel="Undoing…"
              successLabel="Undone"
              onClick={() => undoFeedback.run(mistake.kind)}
            >
              Undo
            </ActionButton>
          ) : null}
          {mistake.last_call_id ? (
            <Link
              href={href(`/c/${session.orgSlug}/calls/${mistake.last_call_id}`)}
              className={SECONDARY_BUTTON_SM}
            >
              Hear the last one
            </Link>
          ) : null}
        </div>
      </div>
      {undo.error ? (
        <div className="mt-2">
          <ProblemNotice error={undo.error} />
        </div>
      ) : null}
      <button
        type="button"
        className={`${TEXT_ACTION_SM} -mx-2 mt-1`}
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((current) => !current)}
      >
        {open ? "Hide what it should do" : "What it should do"}
      </button>
      <p id={panelId} hidden={!open} className="mt-1 text-meta text-ink">
        {mistake.instead}
      </p>
    </li>
  );
}
