"use client";

import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { AgentRoster } from "@/components/console/agentMark";
import { PageTopFrame } from "@/components/console/pageTop";
import { useAgents } from "@/lib/api/agents";
import { useClientRealm } from "@/lib/api/session";
import { useLeadNouns } from "@/lib/businessCapabilities";
import { clientPageTitle } from "@/lib/clientPageTitle";
import { useLook } from "@/lib/look";

/** The page top over every screen of the console, and the account's agents for their marks. */
export function ClientPageTop({ slug, children }: { slug: string; children: ReactNode }) {
  const title = clientPageTitle(slug, usePathname(), useLeadNouns());
  return (
    <PageTopFrame on={useLook() !== undefined} title={title}>
      {children}
    </PageTopFrame>
  );
}

/** The menu's own read of the roster (same query), so it costs no request. */
export function ClientAgentRoster({ children }: { children: ReactNode }) {
  const { session } = useClientRealm();
  const agents = useAgents(session);
  return (
    <AgentRoster ids={agents.data?.map((agent) => agent.id) ?? (agents.isError ? null : undefined)}>
      {children}
    </AgentRoster>
  );
}
