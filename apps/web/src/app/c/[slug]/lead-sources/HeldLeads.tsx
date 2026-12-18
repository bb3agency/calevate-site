"use client";

import { PhoneOutgoing } from "lucide-react";

import { ActionButton, type FeedbackStatus } from "@/components/arc/feedback";
import { ActionRow, ActionRows } from "@/components/console/actionRow";
import { AgentMark } from "@/components/console/agentMark";
import { Section } from "@/components/console/section";
import { ProblemNotice, Skeleton, formatIST } from "@/components/ui";
import type { HeldLeads as HeldLeadsData } from "@/lib/api/leadCalling";

import { sourceLabel } from "./sourceKinds";

/**
 * Leads that arrived after hours on a "Hold them for me" plan (D-716). "Call now" books the
 * call for now (or the plan's next opening); the compliance check runs when it is placed.
 * "Don't call" takes the lead off this list and keeps it in Leads.
 */
export function HeldLeads({
  held,
  holding,
  canWrite,
  statusOf,
  actionError,
  onRelease,
  onDrop,
}: {
  held: { data?: HeldLeadsData; isLoading: boolean; error: unknown; refetch: () => unknown };
  holding: boolean;
  canWrite: boolean;
  /** One row's state for one of its two actions, from the screen's `useActionFeedback`. */
  statusOf: (id: string, action: "release" | "drop") => FeedbackStatus;
  actionError: unknown;
  onRelease: (id: string) => void;
  onDrop: (id: string) => void;
}) {
  const items = held.data?.items ?? [];
  // A failed read still shows: leads held before the plan changed would otherwise vanish.
  if (!holding && !held.error && items.length === 0) return null;
  return (
    <Section panel title="Waiting for you" info="Leads held after hours. Nobody is called until you choose.">
      <div className="space-y-3">
        {held.isLoading ? (
          <Skeleton rows={2} />
        ) : held.error ? (
          <ProblemNotice what="The leads waiting for you did not load." error={held.error} onRetry={() => void held.refetch()} />
        ) : items.length === 0 ? (
          <p className="text-body text-ink-muted">No leads waiting.</p>
        ) : (
          <ActionRows>
            {items.map((item) => (
              <ActionRow
                key={item.id}
                lead={<AgentMark id={item.agent_id} name={item.agent_name} size="lg" />}
                title={item.lead_name ?? "No name given"}
                detail={
                  <>
                    {sourceLabel(item.source)} · <span className="text-warn">arrived {formatIST(item.held_at)}</span>
                    {item.agent_name ? ` · ${item.agent_name} will call` : ""}
                  </>
                }
                action={
                  <>
                    {/* Bordered, not filled: one per row, and the page's filled button is Add source. */}
                    <ActionButton
                      variant="secondary-sm"
                      status={statusOf(item.id, "release")}
                      successLabel="Booked"
                      disabled={!canWrite || statusOf(item.id, "drop") === "pending"}
                      onClick={() => onRelease(item.id)}
                    >
                      <PhoneOutgoing aria-hidden className="h-3.5 w-3.5 text-brand-strong" />
                      Call now
                    </ActionButton>
                    <ActionButton
                      variant="secondary-sm"
                      status={statusOf(item.id, "drop")}
                      disabled={!canWrite || statusOf(item.id, "release") === "pending"}
                      onClick={() => onDrop(item.id)}
                    >
                      Don&apos;t call
                    </ActionButton>
                  </>
                }
              />
            ))}
          </ActionRows>
        )}
        {actionError != null && <ProblemNotice error={actionError} />}
      </div>
    </Section>
  );
}
