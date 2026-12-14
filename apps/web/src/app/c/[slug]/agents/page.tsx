"use client";

import Link from "next/link";
import { use } from "react";
import { Plus } from "lucide-react";

import { PRIMARY_BUTTON, ProblemNotice, SECONDARY_BUTTON, Skeleton, formatCount, formatCountOf } from "@/components/ui";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { AskAssistant } from "@/components/copilot/AskAssistant";
import { useAgents, type Agent } from "@/lib/api/agents";
import { useAgentsToday, type AgentToday } from "@/lib/api/analytics";
import { useClientRealm, useClientSession } from "@/lib/api/session";
import { useTrialPanel } from "@/lib/api/trialCalls";
import { agentGroup } from "@/lib/agentState";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { noFill } from "@/lib/copilot/types";

import { HowChangesTakeEffect } from "./LaneGuide";
import { useOpenOnlyAgentSettings } from "./openSettings";
import { Archive, Roster } from "./Roster";
import { TrialLockNotice } from "../TrialLockNotice";
import { StatusPill } from "@/components/console/statusPill";

/**
 * Your agents — which ones are answering calls right now, one row each, and the way to make
 * a new one. Everything about ONE agent lives on its own screen (`./[agentId]`), so this
 * list renders from `GET /v1/agents` alone rather than one `/pending` read per agent.
 *
 * Loading, failure and "you have none" are three exclusive branches; "none" is said only
 * where the server said so, because a failed read is not evidence about an account.
 */
export default function AgentsPage({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = use(params);
  const session = useClientSession();
  const { href } = useClientRealm();
  const agents = useAgents(session);
  const roster = agents.data ?? [];
  useOpenOnlyAgentSettings(agents.data, slug, href);

  /* The counts, not the rows, from the same `agentGroup` predicate the list orders by, so
     the assistant and the screen cannot disagree. The archive is a second request inside
     `<Archive/>` and is deliberately absent. */
  useCopilotSurface({
    route: "/c/{slug}/agents",
    title: "Your agents",
    realm: "client",
    fields: [],
    facts: [
      {
        key: "state",
        label: "What is on screen",
        value: agents.data
          ? "the roster below has loaded"
          : agents.error
            ? "the roster failed to load, so no agent is listed"
            : "still loading",
      },
      ...(agents.data
        ? [
            {
              key: "agents_total",
              label: "Agents on the working roster",
              value: String(roster.length),
            },
            {
              key: "agents_working",
              label:
                "Agents working right now (on the calling system and switched on)",
              value: String(
                roster.filter((agent) => agentGroup(agent) === "active").length,
              ),
            },
            {
              key: "agents_not_working",
              label: "Agents not working (being built, or switched off)",
              value: String(
                roster.filter((agent) => agentGroup(agent) !== "active").length,
              ),
            },
            {
              key: "agent_directions",
              label: "How many answer, call out, or both",
              value: (["inbound", "outbound", "both"] as const)
                .map(
                  (direction) =>
                    `${direction}: ${roster.filter((agent) => agent.direction === direction).length}`,
                )
                .join(", "),
            },
          ]
        : []),
    ],
    apply: noFill,
  });

  const working = roster.filter((agent) => agentGroup(agent) === "active").length;
  // The same read as the rows' lines. On a trial a ready agent is as on as it can be (D-853), so
  // the count says what its row says rather than "0 live".
  const today = useAgentsToday(session);
  const ready = roster.filter((agent) => agent.published && agent.status === "paused").length;
  const trial = useTrialPanel(session, working === 0 && ready > 0);
  const onTest = working === 0 && trial.data?.on_trial === true ? ready : 0;

  // With none yet the list itself offers "Meet your agent", and that is the filled button.
  const noneYet = agents.data?.length === 0;

  return (
    <>
      <PageTop
        status={
          agents.data && roster.length > 0 ? (
            onTest > 0 ? (
              <StatusPill tone="ok">
                {onTest} of {roster.length} on for test calls
              </StatusPill>
            ) : (
              <StatusPill tone={working === 0 ? "warn" : "ok"}>
                {working} of {roster.length} live
              </StatusPill>
            )
          ) : undefined
        }
        summaryPending={agents.isLoading || (roster.length > 0 && today.isLoading)}
        summary={today.data && roster.length > 0 ? <Today roster={roster} rows={today.data.agents} /> : undefined}
        actions={
          <>
            <AskAssistant size="md" prompt="Look over my agents and tell me what to improve first." />
            <Link href={href(`/c/${slug}/agents/new`)} className={noneYet ? SECONDARY_BUTTON : PRIMARY_BUTTON}>
              <Plus aria-hidden className="h-4 w-4" />
              New agent
            </Link>
          </>
        }
      />
      <PageStack>
        <TrialLockNotice lock="agents" />

        {agents.error && (
          <Panel>
            <ProblemNotice error={agents.error} onRetry={() => void agents.refetch()} />
          </Panel>
        )}

        {agents.isLoading ? (
          <Panel>
            <Skeleton rows={4} />
          </Panel>
        ) : agents.data ? (
          <Roster agents={agents.data} slug={slug} />
        ) : null}

        <div className="flex flex-col gap-3 empty:hidden">
          <Archive slug={slug} />

          {/* The precedence rule §2b asks to be STATED, once for the section: it is a property
              of the platform, not of an agent, so it renders only beside a non-empty list. */}
          {agents.data?.length ? <HowChangesTakeEffect session={session} /> : null}
        </div>
      </PageStack>
    </>
  );
}

/** What the agents on this list did today. Deleted agents are not on it, so not in the sum. */
function Today({ roster, rows }: { roster: Agent[]; rows: AgentToday[] }) {
  const mine = rows.filter((row) => roster.some((agent) => agent.id === row.agent_id));
  const calls = mine.reduce((sum, row) => sum + row.calls, 0);
  const interested = mine.reduce((sum, row) => sum + row.interested, 0);
  if (calls === 0) return "No calls yet today.";
  return (
    <>
      <b>{formatCountOf(calls, "call")}</b> today, <b>{formatCount(interested)}</b> interested.
    </>
  );
}
