"use client";

import Link from "next/link";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { StatusPill } from "@/components/console/statusPill";
import { ProgressBar } from "@/components/interior/progress-bar";
import { ProblemNotice, SECONDARY_BUTTON, formatCountOf, formatCount, formatIST } from "@/components/ui";
import {
  usePauseSwitch,
  useRetrySwitch,
  type SwitchEngine,
  type SwitchRun,
} from "@/lib/api/engineSwitch";
import { engineInSentence } from "@/lib/engineLabel";

const STATE: Record<SwitchRun["status"], { label: string; tone: "neutral" | "info" | "warn" | "ok" }> = {
  running: { label: "Moving agents", tone: "info" },
  paused: { label: "Paused", tone: "warn" },
  done: { label: "Finished", tone: "ok" },
  cancelled: { label: "Called off", tone: "neutral" },
};

/**
 * The switch under way or the last one: how many agents have moved, the ones that could not,
 * and the two things a person can do about the whole of it, pause and go back.
 */
export function SwitchProgress({
  run,
  goBack,
  onGoBack,
}: {
  run: SwitchRun;
  /** The engine this switch left, when it is still there to go back to. */
  goBack: SwitchEngine | null;
  onGoBack: (engine: SwitchEngine) => void;
}) {
  const pause = usePauseSwitch();
  const pauseFeedback = useActionFeedback(pause, {
    errorDisplay: "inline",
    successToast: run.status === "paused" ? "Moving agents again" : "Paused",
  });
  const open = run.status === "running" || run.status === "paused";
  // One called off tries nobody again: the switch that replaced it moves every agent.
  const failures = run.status === "cancelled" ? [] : run.failures;
  return (
    <section aria-labelledby="engine-switch-run" className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="engine-switch-run" className="text-heading text-ink">
          {run.from_label} to {engineInSentence(run.to_label)}
        </h2>
        <StatusPill tone={run.status === "done" && failures.length > 0 ? "warn" : STATE[run.status].tone}>
          {STATE[run.status].label}
        </StatusPill>
      </div>

      <div className="max-w-md space-y-2">
        {run.total > 0 ? (
          <ProgressBar
            value={run.moved}
            max={run.total}
            label={`${formatCount(run.moved)} of ${formatCountOf(run.total, "agent")} moved`}
          />
        ) : (
          <p className="text-body text-ink">No agents to move.</p>
        )}
        <p className="text-meta text-ink-muted">
          {run.finished_at
            ? `Ended ${formatIST(run.finished_at)}.`
            : "Each agent keeps working on its old engine until it is moved."}
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {open && (
          <ActionButton
            variant="secondary"
            status={pauseFeedback.status}
            pendingLabel={run.status === "paused" ? "Resuming…" : "Pausing…"}
            onClick={() => pauseFeedback.run(run.status === "running")}
          >
            {run.status === "paused" ? "Resume" : "Pause"}
          </ActionButton>
        )}
        {goBack && run.status !== "cancelled" && (
          <button
            type="button"
            className={SECONDARY_BUTTON}
            disabled={!goBack.ready}
            onClick={() => onGoBack(goBack)}
          >
            Go back to {engineInSentence(goBack.label)}
          </button>
        )}
      </div>
      {goBack && run.status !== "cancelled" && !goBack.ready && (
        <p className="text-meta text-ink-muted">
          {goBack.label} is not ready. What it needs is listed under Other engines.
        </p>
      )}
      {pause.error !== null && <ProblemNotice error={pause.error} />}

      {failures.length > 0 && <NotMoved failures={failures} />}
    </section>
  );
}

function NotMoved({ failures }: { failures: SwitchRun["failures"] }) {
  const retry = useRetrySwitch();
  const feedback = useActionFeedback(retry, {
    errorDisplay: "inline",
    successToast: "Trying again",
    successDescription: "The list updates as each agent is moved.",
  });
  const idle = failures.filter((failure) => !failure.trying).length;
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="text-body font-semibold text-ink">
          {formatCountOf(failures.length, "agent")} not moved, still working on the old engine
        </h3>
        {idle > 1 && (
          <ActionButton
            variant="secondary"
            status={retry.variables === null ? feedback.status : "idle"}
            pendingLabel="Trying…"
            disabled={retry.isPending}
            onClick={() => feedback.run(null)}
          >
            Try all again
          </ActionButton>
        )}
      </div>
      {retry.error !== null && <ProblemNotice error={retry.error} />}
      <ul className="divide-y divide-line">
        {failures.map((failure) => (
          <li
            key={failure.agent_id}
            className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2 py-3 last:pb-0"
          >
            <div className="min-w-0 flex-1 space-y-1">
              <p className="text-body text-ink-muted [overflow-wrap:anywhere]">
                <Link
                  href={`/admin/tenants/${failure.tenant_id}/agents/${failure.agent_id}/prompt`}
                  className="font-semibold text-brand-strong underline-offset-4 hover:underline"
                >
                  {failure.agent ?? "An agent"}
                </Link>
                {failure.client ? `, ${failure.client}` : ""}
              </p>
              <p className="max-w-prose text-meta text-ink-muted [overflow-wrap:anywhere]">
                {failure.detail ?? "It could not be made there. Try again."} {formatIST(failure.at)}
              </p>
            </div>
            <ActionButton
              variant="secondary"
              status={
                failure.trying ? "pending" : retry.variables === failure.agent_id ? feedback.status : "idle"
              }
              pendingLabel="Trying…"
              disabled={retry.isPending || failure.trying}
              aria-label={`Try again: ${failure.agent ?? "this agent"}`}
              onClick={() => feedback.run(failure.agent_id)}
            >
              Try again
            </ActionButton>
          </li>
        ))}
      </ul>
    </div>
  );
}
