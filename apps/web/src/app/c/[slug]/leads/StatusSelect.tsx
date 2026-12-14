"use client";

import { Check, ChevronDown } from "lucide-react";

import { RESULT_CHIP } from "@/components/console/resultChip";
import type { LeadStatus } from "@/lib/api/leads";
import { stageLabel, type StageLabels } from "@/lib/goalStage";
import { stageResult } from "@/lib/resultTone";

/**
 * ONE spelling of the pipeline stages, shared by the table, the desk and the lead's own
 * page. Fixed enum (D-21): clients cannot add statuses, because analytics and the
 * hot-lead rules key off exactly these values.
 *
 * Lifted out of `leads/page.tsx` when the detail screen gained a stage control
 * (ux-audit client-daily-work LD1) — a third local copy of this list is where the drift
 * starts.
 */
export const STATUSES: LeadStatus[] = ["new", "contacted", "interested", "hot", "won", "lost"];

/**
 * The stage control. The caller supplies the accessible name (each row's names its own
 * lead) and the classes, because the table cell, the desk card and the detail header
 * dress it differently while the options must never differ.
 */
export function StatusSelect({
  value,
  label,
  disabled,
  onChange,
  className,
  labels,
}: {
  value: LeadStatus;
  label: string;
  disabled: boolean;
  onChange: (next: LeadStatus) => void;
  className: string;
  /** The business's own stage names (`useStageLabels`); the platform's without. */
  labels?: StageLabels;
}) {
  return (
    <select
      value={value}
      aria-label={label}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value as LeadStatus)}
      className={className}
    >
      {STATUSES.map((s) => (
        <option key={s} value={s}>
          {stageLabel(s, labels)}
        </option>
      ))}
    </select>
  );
}

/**
 * The stage control drawn as the stage's own chip, so a column of them reads by colour and each is
 * still the native select: keyboard, screen reader and a phone's picker are unchanged. The marks
 * are `ResultChip`'s: hollow for a lead nobody has worked, a tick for one that is won.
 */
export function StageChipSelect(props: Omit<Parameters<typeof StatusSelect>[0], "className">) {
  const { family, mark } = stageResult(props.value);
  return (
    <span className="relative inline-flex max-w-full items-center">
      {mark === "done" ? (
        <Check aria-hidden strokeWidth={2.5} className="pointer-events-none absolute left-2 size-3.5 text-success" />
      ) : null}
      <StatusSelect
        {...props}
        className={`chip max-w-full cursor-pointer appearance-none text-ellipsis ${mark === "done" ? "pl-6.5!" : ""} pr-6! focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand disabled:cursor-not-allowed touch:min-h-11 [&>option]:bg-surface [&>option]:font-normal [&>option]:text-ink ${
          mark === "hollow"
            ? "bg-transparent text-ink-muted shadow-[inset_0_0_0_1px_var(--text-faint)]"
            : RESULT_CHIP[family]
        }`}
      />
      {props.disabled ? null : (
        <ChevronDown
          aria-hidden
          className={`pointer-events-none absolute right-1.5 size-3.5 ${mark === "hollow" ? "text-ink-muted" : RESULT_CHIP[family].split(" ")[1]}`}
        />
      )}
    </span>
  );
}
