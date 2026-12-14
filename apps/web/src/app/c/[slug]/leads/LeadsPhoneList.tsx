"use client";

import Link from "next/link";

import { ResultChip } from "@/components/console/resultChip";
import { SwipeActions } from "@/components/arc/swipe-actions";
import { MonoValue, formatIST, formatPhone } from "@/components/ui";
import { useLeadNouns } from "@/lib/businessCapabilities";
import { outcomeWords } from "@/lib/callReview";
import { leadNextStep } from "@/lib/leadLabels";
import { useStageLabel } from "@/lib/api/leadStages";
import { stageResult } from "@/lib/resultTone";

import { LastCallChip } from "./LastCallChip";
import { cellValue } from "./leadsTable";
import type { LeadRowKit } from "./leadRowKit";

/**
 * The leads on a phone (founder, 24 Oct 2026): who and why on the left — name, number and
 * what the last call was about (its headline, else what is next) — and how it ended and
 * when on the right, with the follow-up actions a swipe away (right: call now; left: mark,
 * call back later, WhatsApp). The row fits the screen, so a sideways swipe only ever means
 * the actions. The business's own captured fields follow as one quiet line; the full set
 * is on the lead's own screen. No select box: picking many is the wider table's job.
 */
export function LeadsPhoneList({ kit }: { kit: LeadRowKit }) {
  const { items, columns, rowFailure, hrefFor, readAhead, followUp, targetOf } = kit;
  const captured = columns.filter((column) => column.kind !== "fixed");
  const nouns = useLeadNouns();
  return (
    <ul aria-label={nouns.Leads} className="-mx-(--panel-x,1rem) divide-y divide-line">
      {items.map((lead) => {
        const target = targetOf(lead);
        const { primary, secondary } = followUp.actionsFor(target);
        const reason = lead.last_call_headline ?? leadNextStep(lead);
        // A lead no call has reached yet is described by its stage instead.
        const outcome = lead.last_call_id
          ? outcomeWords({ outcome_tag: lead.last_call_outcome ?? null, business_outcome_label: lead.last_call_business_outcome_label })
          : null;
        const when = formatIST(lead.last_call_at ?? lead.created_at);
        const details = captured
          .map((column) => ({ label: column.label, value: cellValue(lead, column.key) }))
          .filter((detail) => detail.value !== "—")
          .map((detail) => `${detail.label}: ${detail.value}`)
          .join(" · ");
        return (
          <li key={lead.id}>
            <SwipeActions label={target.name} primary={primary} secondary={secondary}>
              <Link
                href={hrefFor(lead)}
                {...readAhead?.(lead.id)}
                className="block min-w-0 px-(--panel-x,1rem) py-3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-brand"
              >
                <span className="flex min-w-0 items-start justify-between gap-3">
                  <span className="min-w-0 flex-1">
                    <span className="block font-semibold text-ink [overflow-wrap:anywhere]">{target.name}</span>
                    {lead.name ? (
                      <MonoValue className="block text-meta tabular-nums text-ink-faint">{formatPhone(lead.phone_e164)}</MonoValue>
                    ) : null}
                    {reason ? <span className="mt-0.5 block line-clamp-2 text-meta text-ink-muted">{reason}</span> : null}
                    {details ? <span title={details} className="block truncate text-meta text-ink-faint">{details}</span> : null}
                  </span>
                  <span className="flex max-w-[46%] shrink-0 flex-col items-end gap-1 text-right">
                    {outcome ? <LastCallChip lead={lead} /> : <StageWord stage={lead.status} />}
                    <span className="text-meta tabular-nums text-ink-faint">{when}</span>
                    {/* The stage as well once a call heads the column, so every row says it. */}
                    {outcome ? <StageWord stage={lead.status} /> : null}
                  </span>
                </span>
              </Link>
              {rowFailure(lead)}
            </SwipeActions>
          </li>
        );
      })}
    </ul>
  );
}

/** A stage in its chip, as the table's stage column draws it. */
function StageWord({ stage }: { stage: string }) {
  const stageLabel = useStageLabel();
  const { family, mark } = stageResult(stage);
  return (
    <ResultChip family={family} mark={mark} className="whitespace-normal!">
      {stageLabel(stage)}
    </ResultChip>
  );
}
