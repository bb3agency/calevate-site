"use client";

import { Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import type { Agent } from "@/lib/api/agents";

import { AgentIdentity } from "../../AgentIdentity";
import { AgentModel } from "../../AgentModel";

/**
 * The body of a deleted agent's page: read-only, what it was and its model. Its own module
 * so a live agent's page never downloads it.
 */
export function DeletedAgentBody({ agent, slug }: { agent: Agent; slug: string }) {
  return (
    <>
      <Section panel headingLevel={3} title="What it is">
        <AgentIdentity agent={agent} />
      </Section>
      <Panel>
        <AgentModel agent={agent} slug={slug} />
      </Panel>
    </>
  );
}
