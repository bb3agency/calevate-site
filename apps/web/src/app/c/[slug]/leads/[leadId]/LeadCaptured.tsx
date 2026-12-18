"use client";

import { Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { ProblemNotice, Skeleton } from "@/components/ui";
import type { Session } from "@/lib/api/client";
import { useLeadCaptured } from "@/lib/api/leadFields";
import { UNLISTED_NOTE, capturedValue, expectedButUnsaid, unlistedWords } from "@/lib/leadLabels";

/**
 * What the agents captured about this person, under the labels the business uses
 * (`GET /v1/leads/{id}/captured`): the core every business gets first, then this
 * business's own fields, then any older field the agent no longer asks for.
 *
 * The call screen's rule (founder, 11 Oct 2026; L3-10): only the details the person
 * actually gave are rows, because a column of "Not said" reads as a form they refused to
 * fill. The details its jobs still ask for and never got fold into one quiet "Not
 * mentioned" line (`expectedButUnsaid`); a core detail or an older one with no value is not
 * listed at all. The lead's own name fills
 * an empty name field on the server (`crm/captured.with_known_name`).
 *
 * Its own read, so a failure here says so in place and leaves the rest of the lead alone.
 */
export function LeadCaptured({ session, leadId }: { session: Session; leadId: string }) {
  const captured = useLeadCaptured(session, leadId);
  if (captured.isLoading)
    return (
      <Panel>
        <Skeleton rows={2} label="Loading what was captured" />
      </Panel>
    );
  // Asks whether the answer ARRIVED: a paused query (offline) has no error and no data.
  if (captured.error != null || !captured.data) {
    return (
      <Panel>
        <ProblemNotice
          what="What was captured did not load."
          error={captured.error ?? new Error("What was captured did not load.")}
          onRetry={() => void captured.refetch()}
        />
      </Panel>
    );
  }
  const fields = captured.data.fields;
  if (!fields.length) return null;
  const shown = (field: (typeof fields)[number]) => capturedValue(field) ?? unlistedWords(field);
  const given = fields.filter((field) => shown(field) !== null);
  const unmentioned = fields.filter((field) => expectedButUnsaid(field, shown(field)));
  return (
    <Section panel title="What they told you">
      <div className="space-y-3">
        {given.length === 0 ? (
          <p className="text-body text-ink-muted">No details have been given yet.</p>
        ) : (
          // Each row draws the line above it; the first line falls outside the box and is cut.
          <div className="overflow-hidden">
            <dl className="-mt-px grid grid-cols-1 gap-x-8 sm:grid-cols-2">
              {given.map((field) => (
                <div key={field.key} className="flex min-w-0 items-baseline justify-between gap-4 border-t border-line py-2.5">
                  <dt className="text-body text-ink-muted">
                    {field.label}
                    {!field.current && <span className="block text-meta text-ink-faint">No longer asked</span>}
                  </dt>
                  <dd className="min-w-0 break-words text-right text-body font-semibold text-ink">
                    {shown(field)}
                    {unlistedWords(field) && <span className="block text-meta font-normal text-ink-faint">{UNLISTED_NOTE}</span>}
                  </dd>
                </div>
              ))}
            </dl>
          </div>
        )}
        {unmentioned.length > 0 && (
          <ul aria-label="Not mentioned" className="flex flex-wrap items-center gap-1.5 text-meta">
            <li className="text-ink-faint">Not mentioned:</li>
            {unmentioned.map((field) => (
              <li key={field.key} className="rounded-md bg-surface-muted px-2 py-0.5 text-ink-muted">
                {field.label}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Section>
  );
}
