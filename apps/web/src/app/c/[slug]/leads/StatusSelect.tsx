"use client";

import type { LeadStatus } from "@/lib/api/leads";
import { stageLabel, type StageLabels } from "@/lib/goalStage";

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
