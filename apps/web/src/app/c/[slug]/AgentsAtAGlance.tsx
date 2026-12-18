"use client";

import { ActionRow, ActionRows } from "@/components/console/actionRow";
import { AgentMark } from "@/components/console/agentMark";
import { Section } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { ProblemNotice, Skeleton, formatCount, formatIST } from "@/components/ui";
import type { useAgentStats, useAgents, Agent } from "@/lib/api/agents";
import { DIRECTION_COPY, isDeleted } from "@/lib/agentState";
import { lookup } from "@/lib/lookup";

import { HOME } from "./_ui/copy";
import { liveState } from "./agents/AgentBadge";

/**
 * EACH AGENT, ONE LINE: is it on, what does it do, how much has it done.
 *
 * The state is `liveState`, the words and tone the roster and the agent page show, so an
 * owner can match this row to the agent they open. It is called here rather than through
 * `LiveBadge` because `LiveBadge` reads `/v1/trial` for a switched-off agent, and the
 * dashboard already has the trial in its own read (D-787): passing `onTrial` keeps the page
 * to one paint and still says "On for test calls" on a trial.
 *
 * An agent on the line now says so in place of its state, counted from the live calls the top
 * bar reads (`live`).
 *
 * "Add an agent" is not offered here: the page's top offers it, to the roles that may.
 * The count is the agent's whole history (`/v1/agents/stats` is lifetime by design), so it
 * is labelled "calls so far" rather than passed off as this week's.
 */
export function AgentsAtAGlance({
  agents,
  stats,
  onTrial,
  live,
  href,
}: {
  agents: ReturnType<typeof useAgents>;
  stats: ReturnType<typeof useAgentStats>;
  /** The account is on a free trial, from the dashboard read's `trial`. */
  onTrial: boolean;
  /** Calls in progress per agent id. Empty while they are unread, which claims nothing. */
  live: ReadonlyMap<string, number>;
  href: (path: string) => string;
}) {
  if (agents.isLoading) {
    return (
      <Section panel title={HOME.agentsTitle}>
        <Skeleton rows={2} label="Loading your agents" />
      </Section>
    );
  }
  if (agents.error || !agents.data) {
    return (
      <Section panel title={HOME.agentsTitle}>
        <ProblemNotice
          error={agents.error ?? new Error("Your agents did not load.")}
          onRetry={() => void agents.refetch()}
        />
      </Section>
    );
  }
  const current = agents.data.filter((agent) => !isDeleted(agent));
  // The setup checklist owns the "make your first agent" moment; an empty list here
  // would say the same thing a second time.
  if (current.length === 0) return null;

  return (
    <Section panel title={HOME.agentsTitle}>
      <ActionRows>
        {current.map((agent) => (
          <AgentLine
            key={agent.id}
            agent={agent}
            onTrial={onTrial}
            onCalls={live.get(agent.id) ?? 0}
            stat={stats.data?.find((row) => row.agent_id === agent.id)}
            href={href(`/agents/${agent.id}`)}
          />
        ))}
      </ActionRows>
    </Section>
  );
}

function AgentLine({
  agent,
  onTrial,
  onCalls,
  stat,
  href,
}: {
  agent: Agent;
  onTrial: boolean;
  onCalls: number;
  stat: { calls_total: number; last_call_at: string | null } | undefined;
  href: string;
}) {
  const state = liveState(agent, onTrial);
  const role = lookup(DIRECTION_COPY, agent.direction)?.label ?? agent.direction;
  return (
    <ActionRow
      to={href}
      lead={<AgentMark id={agent.id} name={agent.name} size="lg" />}
      title={agent.name}
      // Beside the name rather than at the row's end: the longest state ("Ready, not taking
      // calls") would leave the name a sliver in the side column.
      status={
        onCalls > 0 ? (
          <StatusPill tone="ok">{HOME.onCalls(onCalls)}</StatusPill>
        ) : (
          <StatusPill tone={state.tone}>{state.label}</StatusPill>
        )
      }
      detail={
        <>
          <span className="block">
            {role}
            {stat ? ` · ${formatCount(stat.calls_total)} calls so far` : ""}
          </span>
          {stat?.last_call_at ? <span className="block">last call {formatIST(stat.last_call_at)}</span> : null}
        </>
      }
    />
  );
}
