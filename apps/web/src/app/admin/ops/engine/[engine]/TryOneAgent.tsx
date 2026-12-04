"use client";

import Link from "next/link";
import { useState } from "react";

import { HAIRLINE_LIST } from "@/components/admin/kit";
import { Combobox } from "@/components/arc/combobox";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { TEXT_ACTION } from "@/components/console/section";
import { ProblemNotice, Skeleton, formatCount } from "@/components/ui";
import { newVoice } from "../SwitchDrawer";
import { useAgentsOnEngine, useMoveOneAgent, type SetupAgent } from "@/lib/api/engineSetup";
import { useSwitchPreview, type SwitchEngine, type SwitchPreview } from "@/lib/api/engineSwitch";
import { engineInSentence } from "@/lib/engineLabel";

/** Agents listed before "Show all". */
const FIRST_SHOWN = 5;

/**
 * The safe way to meet a new engine: one agent goes to it, every other stays, and one press
 * brings it back. Offered only when the engine is ready, since the move is refused before then.
 */
export function TryOneAgent({
  engine,
  inUse,
  moving,
}: {
  engine: SwitchEngine;
  inUse: SwitchEngine;
  /** A switch is moving agents, and would move this one again behind the operator's back. */
  moving: boolean;
}) {
  const here = useAgentsOnEngine(engine.engine);
  return (
    <section className="space-y-4" aria-labelledby="engine-try">
      <div>
        <h2 id="engine-try" className="text-heading text-ink">
          Try it with one agent
        </h2>
        <p className="mt-0.5 max-w-prose text-body text-ink-muted">
          {moving
            ? "Wait for the switch under way to finish."
            : engine.ready
              ? `Its calls run on ${engineInSentence(engine.label)}. Every other agent stays on ${engineInSentence(inUse.label)}. Choose one of ours, not a client's.`
              : "Finish the steps above first."}
        </p>
      </div>
      {here.error !== null && (
        <ProblemNotice error={here.error} onRetry={() => void here.refetch()} />
      )}
      {here.data && here.data.agents.length > 0 && (
        <Trying agents={here.data.agents} more={here.data.more} engine={engine} inUse={inUse} disabled={moving} />
      )}
      {engine.ready && !moving && <ChooseAgent engine={engine} />}
    </section>
  );
}

function Trying({
  agents,
  more,
  engine,
  inUse,
  disabled,
}: {
  agents: readonly SetupAgent[];
  /** There are more than are listed. */
  more: boolean;
  engine: SwitchEngine;
  inUse: SwitchEngine;
  disabled: boolean;
}) {
  const back = useMoveOneAgent(engine.engine);
  const feedback = useActionFeedback(back, {
    errorDisplay: "inline",
    successToast: ({ moved }) =>
      moved ? `Back on ${engineInSentence(inUse.label)}` : "It is not live any more, so nothing moved",
  });
  // Usually one or two; after a switch that left agents behind, it can be every one of them.
  const [all, setAll] = useState(false);
  const shown = all ? agents : agents.slice(0, FIRST_SHOWN);
  return (
    <div className="space-y-3">
      <ul aria-label={`Agents on ${engineInSentence(engine.label)}`} className={HAIRLINE_LIST}>
        {shown.map((agent) => (
          <li
            key={agent.agent_id}
            className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3"
          >
            <div className="min-w-0">
              <p className="text-body font-medium text-ink [overflow-wrap:anywhere]">{agent.agent}</p>
              <p className="text-meta text-ink-muted [overflow-wrap:anywhere]">{agent.client}</p>
            </div>
            <div className="flex flex-wrap items-center gap-4">
              <Link
                href={`/admin/tenants/${agent.tenant_id}/agents/${agent.agent_id}/prompt`}
                className={TEXT_ACTION}
                aria-label={`Open ${agent.agent}`}
              >
                Open
              </Link>
              <ActionButton
                variant="secondary"
                status={
                  back.variables?.agent.agent_id === agent.agent_id ? feedback.status : "idle"
                }
                pendingLabel="Moving…"
                disabled={disabled || back.isPending}
                aria-label={`Move ${agent.agent} back to ${engineInSentence(inUse.label)}`}
                onClick={() => feedback.run({ to: inUse.engine, agent })}
              >
                Move back
              </ActionButton>
            </div>
          </li>
        ))}
      </ul>
      {shown.length < agents.length && (
        <button type="button" className={TEXT_ACTION} onClick={() => setAll(true)}>
          Show all {formatCount(agents.length)}
        </button>
      )}
      {more && all && (
        <p className="text-meta text-ink-muted">The first {formatCount(agents.length)} are listed.</p>
      )}
      <p className="max-w-prose text-meta text-ink-muted">
        Saving or publishing one of these agents keeps it here. Only Move back returns it.
      </p>
      {back.error !== null && <ProblemNotice error={back.error} />}
    </div>
  );
}

function ChooseAgent({ engine }: { engine: SwitchEngine }) {
  const preview = useSwitchPreview(engine.engine);
  const move = useMoveOneAgent(engine.engine);
  const feedback = useActionFeedback(move, {
    errorDisplay: "inline",
    successToast: ({ moved }) =>
      moved ? `Moved to ${engineInSentence(engine.label)}` : "It is not live any more, so nothing moved",
    successDescription: ({ moved }) => (moved ? "Place a test call to hear it." : undefined),
  });
  const [chosen, setChosen] = useState<string | null>(null);
  if (preview.error !== null) {
    return <ProblemNotice error={preview.error} onRetry={() => void preview.refetch()} />;
  }
  if (!preview.data) return <Skeleton rows={1} label="Reading the agents" />;
  if (preview.data.agents.length === 0) {
    return <p className="text-body text-ink-muted">There is no other live agent to move.</p>;
  }
  const agent = preview.data.agents.find((found) => found.agent_id === chosen);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <Combobox
          className="min-w-0 flex-1 basis-64"
          label="Agent"
          placeholder="Type an agent or a client"
          value={chosen}
          onChange={setChosen}
          options={preview.data.agents.map((found) => ({
            value: found.agent_id,
            label: `${found.agent}, ${found.client}`,
            hint: found.blocked === null ? undefined : "cannot move yet",
          }))}
        />
        <ActionButton
          variant="secondary"
          status={feedback.status}
          pendingLabel="Moving…"
          successLabel="Moved"
          disabled={agent === undefined || agent.blocked !== null}
          onClick={() => {
            if (agent) feedback.run({ to: engine.engine, agent });
          }}
        >
          Move this agent
        </ActionButton>
      </div>
      {preview.data.agents.length < preview.data.agents_total && (
        <p className="text-meta text-ink-muted">
          The first {formatCount(preview.data.agents.length)} of{" "}
          {formatCount(preview.data.agents_total)} agents can be chosen.
        </p>
      )}
      {agent && <WhatChanges agent={agent} />}
      {move.error !== null && <ProblemNotice error={move.error} />}
    </div>
  );
}

function WhatChanges({ agent }: { agent: SwitchPreview["agents"][number] }) {
  if (agent.blocked !== null) {
    return (
      <p className="text-body text-warn">
        {agent.blocked}{" "}
        <Link
          href={`/admin/tenants/${agent.tenant_id}/agents/${agent.agent_id}/prompt`}
          className={TEXT_ACTION}
        >
          Open {agent.agent}
        </Link>
      </p>
    );
  }
  if (agent.new_voice === null) return null;
  return (
    <p className="text-body text-ink-muted">
      Its voice becomes {newVoice(agent)}. Its own comes back with it.
    </p>
  );
}
