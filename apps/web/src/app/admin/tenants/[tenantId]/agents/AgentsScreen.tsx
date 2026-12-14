"use client";

import { EmptySketch } from "@/components/console/emptySketch";
import Link from "next/link";
import { Fragment } from "react";
import { ChevronRight } from "lucide-react";

import { EmptyState } from "@/components/console/emptyState";
import { AgentMark, AgentRoster } from "@/components/console/agentMark";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { ProblemNotice, Skeleton } from "@/components/ui";
import { useTenant, useTenantAgents } from "@/lib/api/admin";
import { useAdminLlmDefaults } from "@/lib/api/llmDefaults";
import { languageName } from "@/lib/callReview";
import { lookup } from "@/lib/lookup";

import { StatusPill, sentenceCase } from "@/components/admin/kit";
import { AGENT_STATUS_TONE } from "../statePill";
import { EngineRetirementPanel } from "./EngineRetirementPanel";

const DIRECTION: Record<string, string> = {
  inbound: "Answers calls",
  outbound: "Makes calls",
  both: "Answers and makes calls",
};

/**
 * One client's agents, each a link to its own page (script, voice, call length, A/B test).
 *
 * Primary job: *find the agent to work on.* A row is one link (UX §4, one target per row);
 * there is no create action because agents are built from the client's intake, not here.
 *
 * A failed read and an empty roster are different answers: "this client has no agents" is
 * the more alarming of the two to be wrong about, so it is said only when the server said it.
 */
export function AgentsScreen({ tenantId }: { tenantId: string }) {
  const slug = useTenant(tenantId).data?.slug ?? "";
  const agents = useTenantAgents(slug);
  // The REAL model each agent runs. `/v1/agents` is the client realm's roster and carries
  // only tiers (D-680), so the operator's model column comes from the admin read.
  const models = useAdminLlmDefaults(tenantId);
  const modelOf = (agentId: string): string => {
    if (models.isError) return "model could not be read";
    if (models.data === undefined) return "reading model…";
    const row = models.data.agents.find((entry) => entry.agent_id === agentId);
    return row?.llm_model_effective ?? "model not reported";
  };

  return (
    <AgentRoster ids={agents.error ? null : agents.data?.map((agent) => agent.id)}>
    <PageStack>
      <PageTop
        summary={
          <>
            {agents.data && agents.data.length > 0 ? <StatusCounts statuses={agents.data.map((agent) => agent.status)} /> : null}
            Open an agent to change its script, voice or limits.
          </>
        }
      />
      {agents.error ? (
        <Panel>
          <ProblemNotice error={agents.error} onRetry={() => agents.refetch()} />
        </Panel>
      ) : agents.isLoading || !agents.data ? (
        <Panel>
          <Skeleton rows={3} />
        </Panel>
      ) : agents.data.length === 0 ? (
        <EmptyState
          message="No agents yet. Nothing answers or dials for this client until one is built."
          illustration={
            <EmptySketch kind="actions" />
          }
        />
      ) : (
        <Panel>
        <ul aria-label="Agents" className="@container -my-2 divide-y divide-line">
          {agents.data.map((agent) => (
            <li key={agent.id} className="py-1">
              {/* The hover ground reaches past the words, so names stand on the panel's edge. With
                  room each fact has a column of its own; without, they are one line under the name. */}
              <Link
                href={`/admin/tenants/${tenantId}/agents/${agent.id}/prompt`}
                className="group -mx-3 grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 rounded-md px-3 py-2.5 transition-colors duration-(--duration-fast) hover:bg-ink/[0.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-brand touch:min-h-11 @3xl:grid-cols-[auto_minmax(0,1fr)_minmax(0,1.4fr)_auto] @3xl:gap-x-5"
              >
                <AgentMark id={agent.id} name={agent.name} size="lg" className="self-start @3xl:self-center" />
                <span className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1">
                  <span className="min-w-0 text-body font-semibold text-ink [overflow-wrap:anywhere]">{agent.name}</span>
                  <StatusPill tone={lookup(AGENT_STATUS_TONE, agent.status) ?? "neutral"}>
                    {sentenceCase(agent.status)}
                  </StatusPill>
                </span>
                <span className="col-start-2 row-start-2 mt-0.5 min-w-0 text-meta text-ink-muted @3xl:col-start-3 @3xl:row-start-1 @3xl:mt-0 @3xl:grid @3xl:grid-cols-[1.3fr_0.7fr_0.6fr_1.4fr] @3xl:gap-x-4">
                  <span className="whitespace-nowrap">{lookup(DIRECTION, agent.direction) ?? agent.direction}</span>
                  <Dot />
                  <span className="whitespace-nowrap">{languageName(agent.language_primary) ?? "no language set"}</span>
                  <Dot />
                  <span className="whitespace-nowrap">
                    {agent.inbound_number_count === 1
                      ? "1 number"
                      : `${agent.inbound_number_count} numbers`}
                  </span>
                  <Dot />
                  <span className="[overflow-wrap:anywhere]">{modelOf(agent.id)}</span>
                </span>
                <ChevronRight aria-hidden className="col-start-3 row-span-2 row-start-1 size-4 shrink-0 text-ink-faint group-hover:text-ink @3xl:col-start-4 @3xl:row-span-1" />
              </Link>
            </li>
          ))}
        </ul>
        </Panel>
      )}
      {agents.data !== undefined && (
        <EngineRetirementPanel
          tenantId={tenantId}
          // A removed agent can still hold one, and is on no roster.
          nameOf={(id) => agents.data.find((agent) => agent.id === id)?.name ?? "A removed agent"}
        />
      )}
    </PageStack>
    </AgentRoster>
  );
}

/** Between two facts on one line; gone where each fact stands in its own column. */
function Dot() {
  return <span className="@3xl:hidden"> · </span>;
}

/** "2 live, 1 draft." in the order the list first shows each state. */
function StatusCounts({ statuses }: { statuses: string[] }) {
  return (
    <>
      {[...new Set(statuses)].map((status, index) => (
        <Fragment key={status}>
          {index > 0 ? ", " : ""}
          <b>{statuses.filter((other) => other === status).length}</b> {sentenceCase(status).toLowerCase()}
        </Fragment>
      ))}
      {". "}
    </>
  );
}
