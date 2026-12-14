import { CircleAlert } from "lucide-react";

import { ResultChip } from "@/components/console/resultChip";
import type { Lead } from "@/lib/api/leads";
import { lastCallResult } from "@/lib/resultTone";

/**
 * How a person's last call ended, in one chip. "Needs you" is a request and not a result, so it is
 * amber words with an icon here as in the call log.
 */
export function LastCallChip({ lead }: { lead: Pick<Lead, "last_call_outcome" | "last_call_business_outcome_label"> }) {
  const result = lastCallResult({
    outcome_tag: lead.last_call_outcome ?? null,
    business_outcome_label: lead.last_call_business_outcome_label,
  });
  if (!result) return null;
  if (lead.last_call_outcome === "needs_you") {
    return (
      <span className="inline-flex items-center gap-1 whitespace-nowrap text-meta font-semibold text-warn">
        <CircleAlert aria-hidden className="h-3.5 w-3.5 shrink-0" />
        {result.words}
      </span>
    );
  }
  return (
    <ResultChip family={result.family} className="whitespace-normal!">
      {result.words}
    </ResultChip>
  );
}
