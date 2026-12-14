"use client";

import { useState } from "react";

import { useAdminAccess } from "@/app/admin/access";
import { resetIfSettled } from "@/app/admin/resetIfSettled";
import { HAIRLINE_LIST, StatusPill } from "@/components/admin/kit";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { ConfirmDialog } from "@/components/confirmDialog";
import { Section } from "@/components/console/section";
import { ProblemNotice, RestrictionNote, type NoticeTone } from "@/components/ui";
import {
  useCheckRetirement,
  useRunRetirement,
  type AgentRetirement,
  type RetirementRun,
} from "@/lib/api/engineRetirement";
import { lookup } from "@/lib/lookup";

/** What a check says would happen, and what a run says did. */
const OUTCOME: Record<
  AgentRetirement["outcome"],
  { planned: string; done: string; tone: NoticeTone }
> = {
  adopted_line: { planned: "Would move to its inbound line", done: "Moved to its inbound line", tone: "ok" },
  adopted_campaign: { planned: "Would move to its campaign", done: "Moved to its campaign", tone: "ok" },
  retired: { planned: "Not in use: would be removed", done: "Not in use: removed", tone: "ok" },
  held: { planned: "Would be left as it is", done: "Left as it is", tone: "warn" },
  waiting: { planned: "Has to wait", done: "Not moved yet", tone: "warn" },
};

/** The job's own reason codes (`agents/engine_retirement.py`); any other refusal prints its code. */
const REASON: Record<string, string> = {
  several_uses:
    "More than one line or campaign uses it. Put one line live, or stop the campaign, then check again.",
  number_without_line: "A number rings it directly. Put the number on a line, then check again.",
  retired_engine_in_use:
    "It belongs to a voice platform we no longer use, and a number or campaign still points at it.",
  ref_changed: "It changed while this ran. Check again.",
};

/** Does this check leave the run anything to do? Held and waiting agents are left alone. */
function movable(run: RetirementRun): boolean {
  return run.agents.some((agent) => agent.outcome !== "held" && agent.outcome !== "waiting");
}

/**
 * Agents still holding a calling set-up of their own (D-1019), checked first and moved only
 * on a confirmation. The hourly job does the same for every client when it is switched on in
 * Platform configuration; this is for one client at a time.
 */
export function EngineRetirementPanel({
  tenantId,
  nameOf,
}: {
  tenantId: string;
  nameOf: (agentId: string) => string;
}) {
  const write = useAdminAccess("admin:tenants", "move this client's agents");
  const check = useCheckRetirement(tenantId);
  const run = useRunRetirement(tenantId);
  const checkFeedback = useActionFeedback(check, { errorDisplay: "inline" });
  const runFeedback = useActionFeedback(run, { errorDisplay: "inline" });
  const [confirming, setConfirming] = useState(false);
  const shown = run.data ?? check.data;

  return (
    <Section
      panel
      headingLevel={3}
      title="Move agents onto their lines and campaigns"
      description="Agents published before lines existed can still take calls through a set-up of their own."
      info="A check changes nothing. Moving keeps the same numbers, and callers hear no gap."
    >
      <div className="space-y-4">
        <RestrictionNote reason={write.reason} />
        <div className="flex flex-wrap gap-2">
          <ActionButton
            variant="secondary"
            status={checkFeedback.status}
            disabled={!write.allowed || run.isPending}
            pendingLabel="Checking…"
            successLabel="Checked"
            onClick={() => {
              resetIfSettled(run);
              checkFeedback.run();
            }}
          >
            Check what would move
          </ActionButton>
          {check.data && !run.data && movable(check.data) && (
            <ActionButton disabled={!write.allowed || check.isPending} onClick={() => setConfirming(true)}>
              Move them
            </ActionButton>
          )}
        </div>
        {check.error && <ProblemNotice error={check.error} />}
        {shown && <Outcomes run={shown} nameOf={nameOf} />}
      </div>
      {confirming && (
        <ConfirmDialog
          title="Move these agents now?"
          confirmLabel="Move them"
          pendingLabel="Moving…"
          status={runFeedback.status}
          error={run.error}
          onCancel={() => {
            setConfirming(false);
            resetIfSettled(run);
          }}
          onConfirm={() => run.mutate(undefined, { onSuccess: () => setConfirming(false) })}
        >
          <p>
            Each line or campaign takes over the set-up its agent was using. A running script
            test ends first and keeps its current script. This cannot be undone.
          </p>
        </ConfirmDialog>
      )}
    </Section>
  );
}

function Outcomes({ run, nameOf }: { run: RetirementRun; nameOf: (agentId: string) => string }) {
  if (run.agents.length === 0) {
    return (
      <p role="status" className="text-body text-ink-muted">
        No agent here has a set-up of its own. There is nothing to move.
      </p>
    );
  }
  return (
    <ul aria-label={run.dry_run ? "What would move" : "What moved"} className={HAIRLINE_LIST}>
      {run.agents.map((agent) => {
        const outcome = OUTCOME[agent.outcome];
        return (
          <li key={agent.agent_id} className="space-y-1 py-3 first:pt-0 last:pb-0">
            <p className="flex flex-wrap items-center gap-2">
              <span className="text-body font-semibold text-ink [overflow-wrap:anywhere]">
                {nameOf(agent.agent_id)}
              </span>
              <StatusPill tone={outcome.tone}>{run.dry_run ? outcome.planned : outcome.done}</StatusPill>
            </p>
            {agent.reason && (
              <p className="text-meta text-ink-muted">
                {lookup(REASON, agent.reason) ?? `It could not be moved (${agent.reason}).`}
              </p>
            )}
            {agent.experiments_concluded.length > 0 && (
              <p className="text-meta text-ink-muted">
                {run.dry_run ? "Its running script test would end first." : "Its running script test was ended."}
              </p>
            )}
          </li>
        );
      })}
    </ul>
  );
}
