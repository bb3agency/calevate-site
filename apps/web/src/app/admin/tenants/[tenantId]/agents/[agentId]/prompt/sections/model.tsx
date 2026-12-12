"use client";

import Link from "next/link";

/**
 * WHICH LANGUAGE MODEL THIS AGENT RUNS ON, apart from its voice (founder, 11 Oct 2026).
 *
 * Every engine runs WHYB Voice's own models, chosen for the whole account rather than one agent;
 * the account's model page says what it answers with.
 */
export function ModelPanel({ tenantId }: { tenantId: string }) {
  return (
    <div className="space-y-4">
      <p className="max-w-prose text-body text-ink-muted">
        The model that writes what this agent says. A change applies from its next call.
      </p>
      <p className="text-body text-ink-muted">
        This voice platform runs WHYB Voice&apos;s own models, which are not chosen for one agent.{" "}
        <Link
          href={`/admin/tenants/${tenantId}/llm-model`}
          className="font-medium underline underline-offset-2 hover:text-ink"
        >
          See what it answers with
        </Link>
      </p>
    </div>
  );
}
