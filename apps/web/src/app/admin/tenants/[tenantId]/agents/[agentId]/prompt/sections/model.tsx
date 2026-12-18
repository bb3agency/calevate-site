"use client";

import Link from "next/link";

import { Panel } from "@/components/console/panel";

/**
 * WHICH LANGUAGE MODEL THIS AGENT RUNS ON, apart from its voice (founder, 11 Oct 2026).
 *
 * Every engine runs WHYB Voice's own models, chosen for the whole account rather than one agent;
 * the account's model page says what it answers with.
 */
export function ModelPanel({ tenantId }: { tenantId: string }) {
  return (
    <Panel className="space-y-4">
      <p className="max-w-prose text-body text-ink-muted">
        The model that writes what this agent says. A change applies from its next call.
      </p>
      <p className="text-body text-ink-muted">
        Set for the whole account, not per agent.{" "}
        <Link
          href={`/admin/tenants/${tenantId}/llm-model`}
          className="font-semibold underline underline-offset-2 hover:text-ink"
        >
          See what it answers with
        </Link>
      </p>
    </Panel>
  );
}
