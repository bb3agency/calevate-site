"use client";

/**
 * STAGE NAMES — the business's own words for each lead stage (`/v1/lead-stages`).
 *
 * The stages are the platform's (new … won, lost) because every count, filter and alert rule
 * reads them; what the owner and their staff READ is the business's. An app that calls its
 * users reads its goal stage as "App installed", a property business as "Site visit booked".
 * Names its own outcomes and campaign goals already use are offered with one tap; nothing is
 * renamed until the owner saves. Built like "Always captured" (`LeadDetailsView.CoreFields`):
 * read-only list, Rename, one form, one save.
 */

import { useState } from "react";
import { Pencil } from "lucide-react";
import type { UseMutationResult, UseQueryResult } from "@tanstack/react-query";

import { ActionButton } from "@/components/arc/feedback";
import { Section, TEXT_ACTION } from "@/components/console/section";
import { FIELD, FilterChip, ProblemNotice, SECONDARY_BUTTON, StageDot } from "@/components/ui";
import type { LeadStages, StageKey, StageSuggestions } from "@/lib/api/leadStages";

/** `crm.lead_definition.STAGE_LABEL_MAX_CHARS`. */
export const STAGE_LABEL_MAX = 30;

/** What each stage means, the same for every business. */
const STAGE_MEANING: Readonly<Record<StageKey, string>> = {
  new: "Not reached yet",
  contacted: "Spoke, nothing more yet",
  interested: "Showed interest",
  hot: "A call reached your goal",
  won: "Your team closed it",
  lost: "Your team let it go",
};

export function StageNamesView({
  data,
  suggestions,
  canWrite,
  save,
}: {
  data: LeadStages;
  suggestions: UseQueryResult<StageSuggestions>;
  canWrite: boolean;
  save: UseMutationResult<LeadStages, Error, Partial<Record<StageKey, string>>>;
}) {
  const [names, setNames] = useState<Record<string, string> | null>(null);
  const editing = names !== null;
  const offered = Object.fromEntries((suggestions.data?.suggestions ?? []).map((s) => [s.key, s.names]));
  const start = () => {
    save.reset();
    setNames(Object.fromEntries(data.stages.map((s) => [s.key, s.named ? s.label : ""])));
  };
  const submit = () => {
    if (!names) return;
    // A name left as the platform's, or cleared, is sent blank: the platform's name again.
    const labels = Object.fromEntries(
      data.stages.map((s) => {
        const typed = (names[s.key] ?? "").trim();
        return [s.key, typed === s.default_label ? "" : typed];
      }),
    ) as Partial<Record<StageKey, string>>;
    save.mutate(labels, { onSuccess: () => setNames(null) });
  };
  return (
    <Section
      panel
      title="Stage names"
      description="What your team reads for each stage."
      info="Only the name changes. Counts, filters and alerts stay the same."
      action={
        canWrite && !editing ? (
          <button type="button" className={TEXT_ACTION} onClick={start}>
            <Pencil aria-hidden className="h-3.5 w-3.5" />
            Rename stages
          </button>
        ) : undefined
      }
    >
      {editing ? (
        <form
          noValidate
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
        >
          <ul className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,14rem),1fr))] gap-x-8 gap-y-4">
            {data.stages.map((stage) => (
              <li key={stage.key} className="min-w-0">
                <label className="block">
                  <span className="block text-meta text-ink-muted">{STAGE_MEANING[stage.key]}</span>
                  <input
                    value={names[stage.key] ?? ""}
                    maxLength={STAGE_LABEL_MAX}
                    placeholder={stage.default_label}
                    onChange={(event) => setNames({ ...names, [stage.key]: event.target.value })}
                    className={FIELD}
                  />
                </label>
                {(offered[stage.key] ?? []).length > 0 && (
                  <div role="group" aria-label={`Names for ${stage.default_label}`} className="mt-2 flex flex-wrap gap-2">
                    {(offered[stage.key] ?? []).map((name) => (
                      <FilterChip
                        key={name}
                        label={name}
                        active={(names[stage.key] ?? "").trim() === name}
                        onClick={() => setNames({ ...names, [stage.key]: name })}
                      />
                    ))}
                  </div>
                )}
              </li>
            ))}
          </ul>
          {save.error ? <ProblemNotice error={save.error} /> : null}
          <div className="flex flex-wrap items-center gap-3">
            <ActionButton type="submit" status={save.isPending ? "pending" : "idle"} pendingLabel="Saving…">
              Save names
            </ActionButton>
            <button type="button" className={SECONDARY_BUTTON} onClick={() => setNames(null)}>
              Cancel
            </button>
            <span className="text-meta text-ink-muted">Leave one empty to use the usual name.</span>
          </div>
        </form>
      ) : (
        <ul className="grid grid-cols-[repeat(auto-fit,minmax(11rem,1fr))] gap-x-8 gap-y-3">
          {data.stages.map((stage) => (
            <li key={stage.key} className="flex min-w-0 items-start gap-2">
              <span className="mt-2 flex">
                <StageDot stage={stage.key} />
              </span>
              <span className="min-w-0">
                <span className="block text-body font-medium text-ink">{stage.label}</span>
                <span className="block text-meta text-ink-muted">{STAGE_MEANING[stage.key]}</span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}
