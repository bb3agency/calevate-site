"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";

import { resetIfSettled } from "@/app/admin/resetIfSettled";
import { useActionFeedback } from "@/components/arc/feedback";
import { RowMenu, type RowMenuItem } from "@/components/arc/menu";
import { ConfirmDialog } from "@/components/confirmDialog";
import { AgentMark } from "@/components/console/agentMark";
import { EmptyState } from "@/components/console/emptyState";
import { FoldPanel } from "@/components/console/foldPanel";
import { Section, TEXT_ACTION_SM } from "@/components/console/section";
import {
  MonoValue,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatCount,
  formatIST,
} from "@/components/ui";
import { Why } from "@/components/why";
import {
  HEALER_LIST_LIMIT,
  useHealerActions,
  useHealerIncidents,
  useResolveIncident,
  useRetryIncident,
  type HealerAction,
  type HealerIncident,
} from "@/lib/api/opsHealer";
import { ASSISTANT_NAME } from "@/lib/copilot/assistantName";
import { openAssistant } from "@/lib/copilot/launcher";
import { lookup } from "@/lib/lookup";

import { ActionLink } from "./actionLink";
import { StatusNotice } from "./StatusNotice";

/** The ledger's steps (`healer/ledger.Step`); a step not listed shows as itself. */
const STEP_WORDS: Record<string, string> = {
  schedule: "Ran its scheduled check",
  act: "Tried a repair",
  verify: "Checked the repair",
  undo: "Undid a change",
  escalate: "Handed it to you",
  protect: "Held the line",
  restore: "Gave the line back",
  notify: "Sent a notice",
  propose: "Suggested a fix to the client",
  decide: "Recorded a decision",
};

const OUTCOME_WORDS: Record<HealerAction["outcome"], string> = {
  ok: "done",
  failed: "failed",
  skipped: "skipped",
  refused: "refused",
  shadow: "dry run, not done",
};

/** One client's problems, agent by agent, in the order the server listed them. */
type AgentGroup = { key: string; id: string | null; name: string | null; items: HealerIncident[] };
type ClientGroup = { key: string; client: HealerIncident["client"]; agents: AgentGroup[] };

export function groupByClient(items: HealerIncident[]): ClientGroup[] {
  const clients = new Map<string, ClientGroup>();
  for (const item of items) {
    const key = item.client?.id ?? item.tenant_id ?? "platform";
    const group = clients.get(key) ?? { key, client: item.client, agents: [] };
    clients.set(key, group);
    const agentKey = item.agent_id ?? "none";
    let agent = group.agents.find((a) => a.key === agentKey);
    if (!agent) {
      agent = { key: agentKey, id: item.agent_id, name: item.agent_name, items: [] };
      group.agents.push(agent);
    }
    agent.items.push(item);
  }
  return [...clients.values()];
}

/** What the "Ask Pip to fix this" item writes in Pip's ask box; the ref is what Pip's healer
 *  tools look the problem up by. */
export function fixPrompt(incident: HealerIncident): string {
  return `Look into the healer problem “${incident.problem}” (ref ${incident.ref}) and fix what you can.`;
}

/**
 * The open problems in three parts: what needs a person now, what waits for something else,
 * and what the healer is still working on. Only the first is open and counted at the top of
 * the page, so a wait never reads as work to do.
 */
export function Problems() {
  const incidents = useHealerIncidents();
  const retry = useRetryIncident();
  const retryFeedback = useActionFeedback(retry, {
    errorTitle: "Could not ask for a fresh check",
    successToast: "Checking again on the next minute's run",
  });
  const resolve = useResolveIncident();
  const resolveFeedback = useActionFeedback(resolve, {
    errorDisplay: "inline",
    successToast: "Marked as handled",
  });
  const [resolving, setResolving] = useState<HealerIncident | null>(null);
  // A success closes the dialog; the toast above says what happened.
  useEffect(() => {
    if (resolveFeedback.status === "success") setResolving(null);
  }, [resolveFeedback.status]);

  const items = incidents.data?.items ?? [];
  const inBucket = (bucket: HealerIncident["bucket"]) => items.filter((i) => i.bucket === bucket);
  const yours = inBucket("needs_person");
  const waiting = inBucket("waiting");
  const working = inBucket("working");
  const groups = (list: HealerIncident[]) => (
    <Groups
      items={list}
      retrying={retry.isPending}
      onRetry={(id) => retryFeedback.run(id)}
      onResolve={setResolving}
    />
  );

  return (
    <>
      <Section panel title="Needs you now">
        {incidents.error != null && (
          <ProblemNotice error={incidents.error} onRetry={() => incidents.refetch()} />
        )}
        {incidents.isLoading ? (
          <Skeleton rows={3} label="Loading problems" />
        ) : !incidents.data ? null : yours.length === 0 ? (
          <EmptyState align="start" message="Nothing needs you now." />
        ) : (
          groups(yours)
        )}
        {incidents.data?.more && (
          <p className="mt-3 text-meta text-ink-muted">
            Showing the {HEALER_LIST_LIMIT} most recent open problems; there are more.
          </p>
        )}
      </Section>
      {waiting.length > 0 && (
        <FoldPanel
          title="Waiting for something else"
          aside={formatCount(waiting.length)}
          info={<p>Each is checked again when what it waits for changes. Nothing is being tried meanwhile.</p>}
          defaultOpen={false}
        >
          {groups(waiting)}
        </FoldPanel>
      )}
      {working.length > 0 && (
        <FoldPanel title={`${ASSISTANT_NAME} is on these`} aside={formatCount(working.length)} defaultOpen={false}>
          {groups(working)}
        </FoldPanel>
      )}
      {resolving && (
        <ConfirmDialog
          title="Mark this as handled?"
          confirmLabel="Mark as handled"
          tone="primary"
          pendingLabel="Marking…"
          status={resolveFeedback.status}
          error={resolve.error}
          onCancel={() => {
            resetIfSettled(resolve);
            setResolving(null);
          }}
          onConfirm={() => resolveFeedback.run(resolving.id)}
        >
          “{resolving.problem}” closes. Any line it is holding is given back and any campaign it paused is
          resumed, so do this only once the cause is fixed.
        </ConfirmDialog>
      )}
    </>
  );
}

function Groups({
  items,
  ...row
}: {
  items: HealerIncident[];
  retrying: boolean;
  onRetry: (id: string) => void;
  onResolve: (incident: HealerIncident) => void;
}) {
  return (
    <div className="divide-y divide-line">
      {groupByClient(items).map((group) => (
        <div key={group.key} className="space-y-3 py-4 first:pt-0 last:pb-0">
          <h3 className="text-body font-semibold text-ink [overflow-wrap:anywhere]">
            {group.client ? (
              <Link
                href={`/admin/tenants/${group.client.id}`}
                className="rounded-sm hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
              >
                {group.client.name}
              </Link>
            ) : group.key === "platform" ? (
              "Every client"
            ) : (
              "A client no longer here"
            )}
          </h3>
          {group.agents.map((agent) => (
            <div key={agent.key}>
              {agent.id && (
                <p className="flex min-w-0 items-center gap-2 text-meta font-medium text-ink">
                  <AgentMark id={agent.id} name={agent.name ?? "An agent"} />
                  <span className="min-w-0 [overflow-wrap:anywhere]">
                    {agent.name ?? "An agent no longer here"}
                  </span>
                </p>
              )}
              <ul className={agent.id ? "mt-1 sm:pl-[1.875rem]" : ""}>
                {agent.items.map((incident) => (
                  <ProblemRow key={incident.id} incident={incident} {...row} />
                ))}
              </ul>
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}

function calls(n: number): string {
  return n === 1 ? "1 call" : `${formatCount(n)} calls`;
}

/** Where it was said and how often, as one plain line; null where neither is known. */
function whereAndHowOften(incident: HealerIncident): string | null {
  const { place } = incident;
  const where = place
    ? `${place.kind === "campaign" ? "Campaign" : "Line"} “${place.name}”${place.archived ? " (archived)" : ""}`
    : incident.engine_label;
  const often = incident.calls
    ? `${calls(incident.calls)}, last ${formatIST(incident.last_call_at)}`
    : incident.seen_count > 1
      ? `Seen ${formatCount(incident.seen_count)} times, last ${formatIST(incident.last_seen_at)}`
      : `Found ${formatIST(incident.opened_at)}`;
  return where ? `${where}. ${often}` : often;
}

function ProblemRow({
  incident,
  retrying,
  onRetry,
  onResolve,
}: {
  incident: HealerIncident;
  /** One check is asked for at a time: the rows share one write. */
  retrying: boolean;
  onRetry: (id: string) => void;
  onResolve: (incident: HealerIncident) => void;
}) {
  const [editing, setEditing] = useState<"post" | "remove" | null>(null);
  const { kind, place } = incident;
  const main = mainButton(incident, () => onResolve(incident));
  const more: RowMenuItem[] = [
    {
      id: "pip",
      label: `Ask ${ASSISTANT_NAME} to fix this`,
      onSelect: () => openAssistant({ prompt: fixPrompt(incident) }),
    },
  ];
  if (incident.automatic) {
    more.push({
      id: "retry",
      label: "Check again now",
      onSelect: () => onRetry(incident.id),
      disabled: retrying,
      hint: retrying ? "One at a time" : undefined,
    });
  }
  more.push(
    incident.public
      ? { id: "status", label: "Change what the public reads", onSelect: () => setEditing("post") }
      : { id: "status", label: "Show on the status page", onSelect: () => setEditing("post") },
  );
  if (incident.public) {
    more.push({
      id: "status-off",
      label: "Take it off the status page",
      onSelect: () => setEditing("remove"),
    });
  }
  if (incident.action?.kind !== "close") {
    more.push({
      id: "handled",
      label: "Mark as handled",
      onSelect: () => onResolve(incident),
      separated: true,
    });
  }
  return (
    <li className="flex flex-wrap items-start gap-x-4 gap-y-2 py-3 first:pt-1.5 last:pb-0">
      <div className="min-w-0 flex-1 basis-72 space-y-1 [overflow-wrap:anywhere]">
        <p className="text-body font-semibold text-ink">{incident.problem}</p>
        <p className="text-meta text-ink-muted">{whereAndHowOften(incident)}</p>
        {place && place.script_lines.length > 0 && (
          <ul className="space-y-1 border-l-2 border-line pl-3 text-meta text-ink">
            {place.script_lines.map((line) => (
              <li key={line}>{line}</li>
            ))}
            {place.more_lines > 0 && (
              <li className="text-ink-muted">
                and {place.more_lines} more {place.more_lines === 1 ? "line" : "lines"}
              </li>
            )}
          </ul>
        )}
        <p className="text-body text-ink">{incident.why}</p>
        {incident.finding && (
          <p className="text-meta text-ink">
            <span className="font-medium">{ASSISTANT_NAME} found: </span>
            {incident.finding}
          </p>
        )}
        <StatusNotice incident={incident} editing={editing} onClose={() => setEditing(null)} />
        <Why>
          <p>{kind.meaning}</p>
          <p>{kind.next_step}</p>
          <Steps incidentId={incident.id} />
          <p>
            Found {formatIST(incident.opened_at)}. Ref <MonoValue>{incident.ref}</MonoValue>, code for
            logs <MonoValue>{incident.trigger_code}</MonoValue>
          </p>
        </Why>
      </div>
      <div className="flex shrink-0 items-center gap-1">
        {main}
        <RowMenu label={incident.problem} items={more} />
      </div>
    </li>
  );
}

/** The one thing to press. A link where it opens something, a button where it closes it. */
function mainButton(incident: HealerIncident, onClose: () => void): ReactNode {
  const { action } = incident;
  if (!action) return null;
  if (action.kind === "close") {
    return (
      <button type="button" className={SECONDARY_BUTTON_SM} onClick={onClose}>
        {action.label}
      </button>
    );
  }
  return <ActionLink action={action} about={incident} />;
}

/** Everything the healer did about one problem, read when asked for. */
function Steps({ incidentId }: { incidentId: string }) {
  const [open, setOpen] = useState(false);
  if (!open) {
    return (
      <button type="button" className={`${TEXT_ACTION_SM} -ml-2`} onClick={() => setOpen(true)}>
        Show every step
      </button>
    );
  }
  return <StepList incidentId={incidentId} />;
}

function StepList({ incidentId }: { incidentId: string }) {
  const steps = useHealerActions(incidentId);
  if (steps.error != null) {
    return <ProblemNotice error={steps.error} onRetry={() => steps.refetch()} />;
  }
  if (!steps.data) return <Skeleton rows={2} label="Loading the steps" />;
  if (steps.data.items.length === 0) return <p>No step recorded yet.</p>;
  return (
    <ol className="space-y-1">
      {steps.data.items.map((a) => (
        <li key={a.id} className="[overflow-wrap:anywhere]">
          {formatIST(a.at)}: {lookup(STEP_WORDS, a.step) ?? a.step},{" "}
          <span className={a.outcome === "failed" ? "font-semibold text-danger" : ""}>
            {lookup(OUTCOME_WORDS, a.outcome) ?? a.outcome}
          </span>
          {a.actor_type !== "healer" && " (by a person)"}
          {a.detail && (
            <>
              . <MonoValue className="text-meta">{a.detail}</MonoValue>
            </>
          )}
        </li>
      ))}
      {steps.data.more && <li>Older steps are not listed.</li>}
    </ol>
  );
}
