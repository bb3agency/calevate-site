import type { ReactNode } from "react";
import { Check } from "lucide-react";

import type { ResultFamily } from "@/lib/resultTone";

/** Each pair is the tone's ink on its own soft ground, 5.3:1 or better (`tests/lookTokens.test.ts`). */
export const RESULT_CHIP: Record<ResultFamily, string> = {
  won: "bg-success-soft text-success",
  interested: "bg-info-soft text-info",
  callback: "bg-warn-soft text-warn",
  lost: "bg-danger-soft text-danger",
  other: "bg-chip-neutral text-ink-muted",
};

/**
 * WHAT CAME OF A CALL OR A LEAD, in the five result colours (`lib/resultTone.ts`). The word is
 * required: several results share a colour.
 *
 * - `StatusPill` is the other chip: the STATE of a thing (an agent is ready, a number is off).
 * - Not results, so never this: a call on the line now (`LiveDot`), "Needs you" (amber ink with an
 *   icon, no ground), a test call (plain grey word).
 */
export function ResultChip({
  family,
  mark,
  icon,
  children,
  className = "",
}: {
  family: ResultFamily;
  /** `hollow`: nobody has worked this yet. `done`: finished for good, a tick. */
  mark?: "hollow" | "done";
  /** A small glyph that says more than the word does (a pause on a held call back). */
  icon?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      data-result={family}
      className={`chip ${mark === "hollow" ? "bg-transparent text-ink-muted shadow-[inset_0_0_0_1px_var(--text-faint)]" : RESULT_CHIP[family]} ${className}`}
    >
      {mark === "done" ? <Check aria-hidden className="size-3.5 shrink-0" strokeWidth={2.5} /> : icon}
      {children}
    </span>
  );
}
