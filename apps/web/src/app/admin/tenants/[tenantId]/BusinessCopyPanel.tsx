"use client";

import { useAdminAccess } from "@/app/admin/access";
import { Why } from "@/components/why";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Section } from "@/components/console/section";
import { SettingRow, SettingRows } from "@/components/console/settingRow";
import {
  FIELD_INLINE,
  NoticeBox,
  ProblemNotice,
  Skeleton,
  formatINRExact,
  formatIST,
} from "@/components/ui";
import {
  useAdminBusinessCopy,
  useAdminRefreshBusinessCopy,
  useAdminSetCapability,
  type AdminBusinessCopy,
  type Capabilities,
  type Capability,
} from "@/lib/api/businessCopy";
import { lookup } from "@/lib/lookup";

import { FoldedPanel } from "./FoldedPanel";

const TRIGGER: Record<string, string> = {
  signup: "account created",
  refresh: "the owner asked",
  scheduled: "scheduled check",
  operator: "an operator asked",
  first_run: "first setup",
  changed: "details changed",
};

/**
 * The client's AI-written examples (D-827), for an operator: when they were last written,
 * what that cost and who paid, why the last run wrote nothing if it did not, and a refresh
 * at our cost (`ops:manage`, audited), as "Suggest again" is for the business type.
 */
export function BusinessCopyPanel({ tenantId }: { tenantId: string }) {
  const copy = useAdminBusinessCopy(tenantId);
  const refresh = useAdminRefreshBusinessCopy(tenantId);
  const refreshFeedback = useActionFeedback(refresh, { errorDisplay: "inline" });
  const access = useAdminAccess("ops:manage", "write a client's examples again");
  const tenantWrite = useAdminAccess("admin:tenants", "correct what this business does");
  const setCapability = useAdminSetCapability(tenantId);
  const capabilityFeedback = useActionFeedback(setCapability, { errorDisplay: "inline" });

  if (copy.isError)
    return (
      <Section panel headingLevel={3} title="Business examples">
        <ProblemNotice error={copy.error} onRetry={() => void copy.refetch()} />
      </Section>
    );
  if (!copy.data)
    return (
      <Section panel headingLevel={3} title="Business examples">
        <Skeleton rows={2} label="Loading the business examples" />
      </Section>
    );
  const data = copy.data;
  const learning = !data.refreshing && !profileJudged(data);
  return (
    <FoldedPanel
      title="Business examples"
      subtitle={
        data.stop_reason
          ? "The last try wrote nothing."
          : "What the AI worked out about this business, and what we set by hand."
      }
      // Nothing is judged yet, so there is something here for us to press.
      defaultOpen={learning}
    >
      {/* Every account is re-judged once when the copy prompt changes; until then no
          capability is judged, and the rows below would be six unexplained blanks. */}
      {learning && (
        <NoticeBox
          tone="info"
          role="status"
          title="Still learning what this business does"
          action={
            access.allowed ? (
              <ActionButton variant="text" status={refreshFeedback.status} onClick={() => refreshFeedback.run()}>
                Retry
              </ActionButton>
            ) : undefined
          }
        >
          {learningLine(data)}
          <Why className="mt-1">Until then, screens use neutral wording.</Why>
        </NoticeBox>
      )}
      <SettingRows>
        <SettingRow
          label="Written"
          value={writtenLine(data)}
          action={
            access.allowed ? (
              <ActionButton
                variant="secondary-sm"
                status={refreshFeedback.status}
                pendingLabel="Asking…"
                successLabel="Asked"
                disabled={data.refreshing}
                onClick={() => refreshFeedback.run()}
              >
                {data.refreshing ? "Writing…" : "Write again at our cost"}
              </ActionButton>
            ) : null
          }
        />
        <SettingRow label="Cost" value={costLine(data)} />
        {lastRunLine(data) ? <SettingRow label="Last try" value={lastRunLine(data)} /> : null}
        {problems(data).length > 0 ? (
          <SettingRow
            label={data.stop_reason ? "What failed" : "Left out"}
            value={
              <>
                <ul className="list-disc space-y-1 pl-5">
                  {problems(data).map((problem) => (
                    <li key={problem}>{problem}</li>
                  ))}
                </ul>
                {!data.stop_reason && hasUnknown(data) ? (
                  <Why className="mt-1">
                    The owner&apos;s details do not say. Set each one below, or ask the owner to add it to their
                    business details.
                  </Why>
                ) : null}
              </>
            }
          />
        ) : null}
        <SettingRow label="Calls its callers" value={data.caller_noun ?? NOT_CHECKED} />
        {CAPABILITY_ROWS.map(([key, label]) => (
          <SettingRow
            key={key}
            label={label}
            value={
              <>
                {capabilityLine(data.capabilities?.[key], Boolean(data.generated_at))}
                <CapabilityReason reason={data.capabilities?.[key]?.reason} />
              </>
            }
            hint={lookup(data.capability_overrides ?? {}, key) !== undefined ? "Set by us" : undefined}
            action={
              tenantWrite.allowed ? (
                <CapabilityChoice
                  label={label}
                  chosen={lookup(data.capability_overrides ?? {}, key)}
                  pending={setCapability.isPending}
                  onChoose={(applies) => capabilityFeedback.run({ key, applies })}
                />
              ) : null
            }
          />
        ))}
      </SettingRows>
      <ProblemNotice error={refresh.error} />
      <ProblemNotice error={setCapability.error} />
    </FoldedPanel>
  );
}

/** The AI's reason for a Yes or No, behind a tap. Exported for the test. */
export function CapabilityReason({ reason }: { reason: string | null | undefined }) {
  if (!reason) return null;
  return (
    <>
      {" "}
      <Why inline>{reason}</Why>
    </>
  );
}

/**
 * One capability's correction: the AI's judgement, or Yes / No decided by us (A7-08). Saved
 * at once and audited; a regeneration keeps it, and "AI's judgement" restores the AI's.
 */
function CapabilityChoice({
  label,
  chosen,
  pending,
  onChoose,
}: {
  label: string;
  chosen: boolean | undefined;
  pending: boolean;
  onChoose: (applies: boolean | null) => void;
}) {
  const value = chosen === undefined ? "ai" : chosen ? "yes" : "no";
  return (
    <select
      aria-label={`${label}: who decides`}
      className={FIELD_INLINE}
      value={value}
      disabled={pending}
      onChange={(event) => {
        const next = event.target.value;
        onChoose(next === "ai" ? null : next === "yes");
      }}
    >
      <option value="ai">AI decides</option>
      <option value="yes">Yes</option>
      <option value="no">No</option>
    </select>
  );
}

/** The capability profile (D-827, prompt version 4): what the screens and the agents' plans
 * follow for this client, each correctable by an operator. */
const CAPABILITY_ROWS: readonly (readonly [keyof Capabilities, string])[] = [
  ["takes_bookings", "Takes bookings"],
  ["takes_orders", "Takes orders"],
  ["quotes_prices", "Tells callers prices"],
  ["has_premises", "Callers come to a place"],
  ["sells", "Sells to callers"],
  ["health_business", "Health business"],
];

/** Whether any capability has been judged (by the AI or by us). Exported for the test. */
export function profileJudged(data: AdminBusinessCopy): boolean {
  return CAPABILITY_ROWS.some(([key]) => {
    const judged = data.capabilities?.[key];
    return judged?.applies === true || judged?.applies === false;
  });
}

const NOT_CHECKED = "Not checked yet";

/** Whether a written copy left any capability unknown: the "Why?" under the list says why. */
function hasUnknown(data: AdminBusinessCopy): boolean {
  return (
    Boolean(data.generated_at) &&
    CAPABILITY_ROWS.some(([key]) => {
      const judged = data.capabilities?.[key];
      return judged?.applies === null || judged?.applies === undefined;
    })
  );
}

/**
 * The capability's status in a word; its reason sits behind "Why?" in the row. Exported for
 * the test. `written`: a copy is on file, so a null is the run's own answer (the owner's
 * details do not say), not a run still to come.
 */
export function capabilityLine(judged: Capability | null | undefined, written = false): string {
  // An API older than this screen sends no profile at all: that is "not checked", not a crash.
  if (judged?.applies === null || judged?.applies === undefined) return written ? "Not known yet" : NOT_CHECKED;
  return judged.applies ? "Yes" : "No";
}

/**
 * When the copy in use was written and who asked for THAT run. `last_trigger` is the last
 * run's, which may have written nothing: beside the write time it named an operator's failed
 * refresh as the author of a copy the client paid for. Exported for the test.
 */
export function writtenLine(data: AdminBusinessCopy): string {
  if (data.refreshing) return "Writing now";
  if (!data.generated_at) return "Not yet, standard examples shown";
  const why = lookup(TRIGGER, data.generated_trigger);
  return `${formatIST(data.generated_at)}${why ? ` (${why})` : ""}`;
}

/** The last run that wrote nothing: when, who asked, and what happened. Exported for the test. */
export function lastRunLine(data: AdminBusinessCopy): string | null {
  if (!data.stop_reason) return null;
  const why = lookup(TRIGGER, data.last_trigger);
  const when = data.last_attempt_at ? `${formatIST(data.last_attempt_at)}${why ? ` (${why})` : ""}: ` : "";
  return `${when}${data.stop_message ?? data.stop_reason}`;
}

/** What the last run's checks refused, or what the stored copy left out, in plain words. */
function problems(data: AdminBusinessCopy): readonly string[] {
  return data.last_problems ?? [];
}

/** The banner's sentence: after a refused run, say so rather than "still learning" alone. */
export function learningLine(data: AdminBusinessCopy): string {
  if (data.stop_reason === "answer_unusable") return "Last try did not pass our checks.";
  if (data.stop_reason && data.stop_reason !== "inputs_unchanged") return "Last try did not finish.";
  if (data.generated_at) return "The owner's details do not say yet.";
  return "Not worked out yet.";
}

/** Exported for the test. */
export function costLine(data: AdminBusinessCopy): string {
  if (!data.cost_inr) return "—";
  return `${formatINRExact(data.cost_inr)}, ${data.absorbed ? "paid by us" : "from the client's AI allowance"}${data.model ? ` (${data.model})` : ""}`;
}
