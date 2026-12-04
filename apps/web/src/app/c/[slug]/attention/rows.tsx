"use client";

import Link from "next/link";
import { ChevronRight } from "lucide-react";

import { SECONDARY_BUTTON_SM, formatIST } from "@/components/ui";
import type { AttentionItem, AttentionKind } from "@/lib/api/attention";
import { useStageLabel } from "@/lib/api/leadStages";
import { lookup } from "@/lib/lookup";
import { plainWords } from "@/lib/plainWords";

/**
 * Per-kind label, dot, action and urgency. Plain words, not system nouns ("Call blocked",
 * not `lead_blocked`). `Record<AttentionKind, …>` over the GENERATED union, so a new kind
 * on the server is a type error here rather than an unlabelled row nobody notices.
 *
 * `action` names what the row's link lets the owner do on the page the server points it
 * at (`crm/attention.py` sets each kind's `href`). `rank` orders the list: calls nobody
 * answers come first, things that already happened safely (a number we did not ring) last.
 */
export const KIND_COPY: Record<AttentionKind, { label: string; dot: string; action: string; rank: number }> = {
  inbound_stopped: { label: "Calls not being answered", dot: "bg-danger", action: "Add credits", rank: 0 },
  credit_low: { label: "Credit low", dot: "bg-warn", action: "Add credits", rank: 1 },
  action_broken: { label: "Action needs a connection", dot: "bg-danger", action: "Reconnect", rank: 2 },
  // The `hot` stage is the platform's key; owners read the business's own name for it
  // (`kindLabel`) and, in the title, its own outcome (`crm/attention.goal_title`).
  lead_hot: { label: "Goal reached", dot: "bg-brand", action: "Open the lead", rank: 3 },
  // L3-03: a call that ended asking the business to act, not yet marked handled.
  call_needs_you: { label: "Needs you", dot: "bg-warn", action: "Open the call", rank: 3 },
  call_failed: { label: "Call failed", dot: "bg-danger", action: "Open the call", rank: 4 },
  delivery_failed: { label: "Delivery failed", dot: "bg-danger", action: "Check the connection", rank: 5 },
  campaign_stalled: { label: "Campaign stalled", dot: "bg-warn", action: "Open campaigns", rank: 6 },
  lead_blocked: { label: "Call blocked", dot: "bg-warn", action: "Open leads", rank: 7 },
  kb_rejected: { label: "Upload not accepted", dot: "bg-ink-faint", action: "Open knowledge", rank: 8 },
  // D-746: a forwarded number that normally brings calls has had none for three days.
  forwarded_line_quiet: { label: "No calls on your number", dot: "bg-warn", action: "Test forwarding", rank: 1 },
  // D-900: agents set to remember callers wait on the owner accepting the updated statement.
  caller_memory_paused: { label: "Caller memory paused", dot: "bg-warn", action: "Accept the statement", rank: 2 },
  // D-943: a customer's data request near or past its 90-day deadline.
  rights_request_due: { label: "Customer data request due", dot: "bg-warn", action: "Answer it", rank: 2 },
};

/** Where one cause of a kind has a fix of its own, the words its button says. */
const RULE_ACTION: Record<string, string> = {
  number_not_on_carrier: "Get a number",
  number_missing: "Get a number",
  a2p_declaration_missing: "Confirm the number",
  a2p_number_undeclared: "Confirm the number",
};

/** Most urgent first, newest first within one kind. An unknown kind sorts after the known ones. */
export function byUrgency(items: AttentionItem[]): AttentionItem[] {
  const rank = (item: AttentionItem) => lookup(KIND_COPY, item.kind)?.rank ?? Object.keys(KIND_COPY).length;
  return [...items].sort(
    (a, b) => rank(a) - rank(b) || Date.parse(b.occurred_at) - Date.parse(a.occurred_at),
  );
}

/**
 * One item. The whole row is the link to the fix (UX-DOCTRINE §4, one target per row),
 * and the action it leads to is named in words on the right; a row with no `href` is not
 * a link and names no action. The title is the server's own sentence, and a kind this
 * build has never heard of still gets its row, with the raw kind in place of a label.
 */
/** A kind's label, the goal stage by the business's own name. */
export function kindLabel(kind: AttentionKind, stageLabel: (stage: string) => string): string {
  return kind === "lead_hot" ? stageLabel("hot") : KIND_COPY[kind].label;
}

export function Row({ item, to }: { item: AttentionItem; to: string | null }) {
  const stageLabel = useStageLabel();
  const copy = lookup(KIND_COPY, item.kind);
  const body = (
    <>
      <span className="inline-flex items-center gap-1.5 text-meta text-ink-muted">
        <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${copy?.dot ?? "bg-ink-faint"}`} />
        {copy ? kindLabel(item.kind, stageLabel) : plainWords(item.kind)}
        <span aria-hidden>·</span>
        <span className="whitespace-nowrap font-semibold text-ink">{formatIST(item.occurred_at)}</span>
      </span>
      {/* `break-words`: the title can carry an E.164 number, which has no space to wrap at. */}
      <span className="mt-0.5 block min-w-0 break-words text-body font-medium text-ink">{item.title}</span>
      <span className="mt-0.5 block text-meta text-ink-muted">{item.detail}</span>
    </>
  );
  return (
    <li className="relative flex flex-col gap-2 py-3.5 transition-colors duration-(--duration-fast) has-[a:hover]:bg-ink/[0.03] sm:flex-row sm:items-center sm:gap-6">
      <div className="min-w-0 flex-1">
        {to ? (
          <Link
            href={to}
            className="block rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand after:absolute after:inset-0"
          >
            {body}
          </Link>
        ) : (
          body
        )}
      </div>
      {/* Drawn as a button, so the fix reads as something to press; the row's link covers
          it (one target per row), so it is not a second control. */}
      {to && copy && (
        <span className={`${SECONDARY_BUTTON_SM} pointer-events-none self-start sm:self-center`}>
          {lookup(RULE_ACTION, item.rule ?? "") ?? copy.action}
          <ChevronRight aria-hidden className="h-3.5 w-3.5" />
        </span>
      )}
    </li>
  );
}
