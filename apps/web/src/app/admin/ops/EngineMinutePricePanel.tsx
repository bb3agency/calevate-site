"use client";

import { PanelFrame } from "@/app/admin/ops/PanelFrame";
import { useEffect, useRef, useState } from "react";
import { CheckCircle2, Lock } from "lucide-react";

import { WithheldPanel, forbiddenReason, isForbidden } from "@/app/admin/withheld";
import { WriteFailure } from "@/app/admin/writeFailure";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { useFormValidation } from "@/components/formValidation";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  NoticeBox,
  ProblemNotice,
  Skeleton,
  formatIST,
  formatRupeeRateExact,
} from "@/components/ui";
import {
  useAttestCost,
  useAttestEngineMinutePrice,
  useEngineMinutePrices,
  type CostAttestation,
  type EngineMinutePrice,
  type EngineMinutePrices,
} from "@/lib/api/engineMinutePricing";
import { providerLabel } from "@/lib/api/llmModels";
import { stepPhrase } from "@/lib/billingStep";
import { lookup } from "@/lib/lookup";
import { withoutPadding } from "@/lib/numberDisplay";

type Access = { allowed: boolean; reason: string | null };

/** Rupees per minute: positive, at most six decimals. The server re-checks. */
const RUPEES_PER_MIN = "^(?:0*[1-9]\\d{0,5}(?:\\.\\d{1,6})?|0*\\.\\d{0,5}[1-9]\\d{0,5})$";

const KEY_LABELS: Record<string, string> = {
  platform: "Platform minute (telephony included)",
  standard: "Voice band: standard",
  premium: "Voice band: premium",
  studio: "Voice band: studio",
  carrier: "Carrier fee only (a call that ended before the agent spoke)",
  byok_voice: "Our voice, their model (Studio)",
  byok_llm_voice: "Our voice and our model (Studio on our model)",
};

/** The same keys on an engine that runs on our own keys, where each is one rung's minute. */
const OWN_KEY_LABELS: Record<string, string> = {
  studio: "Clear minute, Sarvam's voice included",
  byok_llm_voice: "Studio minute, without Cartesia's characters",
  carrier: "Phone line only (while a person has taken the call over)",
};

function rateLabel(row: EngineMinutePrice): string {
  const own = row.published_parts.length > 0 ? lookup(OWN_KEY_LABELS, row.rate_key) : undefined;
  return own ?? lookup(KEY_LABELS, row.rate_key) ?? row.rate_key;
}

/** The rows of each engine, the one in use first. */
export function byEngine(
  rows: readonly EngineMinutePrice[],
  inUse: string,
): { engine: string; rows: EngineMinutePrice[] }[] {
  const engines = [...new Set(rows.map((row) => row.engine))].sort(
    (a, b) => Number(b === inUse) - Number(a === inUse),
  );
  return engines.map((engine) => ({ engine, rows: rows.filter((row) => row.engine === engine) }));
}

/**
 * What a client is sold on this rate, from the server's `sold_as` (D-681). The platform
 * minute is never sold on its own, but it has to be recorded: it opens the platform at all.
 */
export function saleNote(row: EngineMinutePrice): string {
  if (row.sold_as) return `Sold to clients as ${row.sold_as}.`;
  if (row.rate_key === "platform") return "Not sold on its own — needed before any voice is offered.";
  return "Not sold to clients — recorded for cost only.";
}

/**
 * The wallet top-up fee the meter adds, from the server's attested figure (D-840), or the
 * plain statement that none is attested — never a number typed here.
 */
export function feeSentence(costs: EngineMinutePrices["costs"]): string {
  const fee = costs.find((cost) => cost.subject === "thinnest_topup_fee");
  return fee?.value ? `${fee.value}%` : "no fee recorded, so every minute is metered unpriced";
}

/**
 * "Calls are billed in 30-second steps.", from the step the meter bills each rate in
 * (`billed_in_seconds`), never a typed number (G8-3). The carrier-only fee has its own
 * block and is left out; null when the call rates disagree, so no one step is claimed.
 */
export function stepSentence(rows: readonly EngineMinutePrice[]): string | null {
  const steps = new Set(rows.filter((row) => row.rate_key !== "carrier").map((row) => row.billed_in_seconds));
  if (steps.size !== 1) return null;
  const [step] = steps;
  return `Calls are billed ${stepPhrase(step ?? null)}.`;
}

/** The all-in figure beside a posted rate: what a billed minute is metered at. */
export function allInNote(row: EngineMinutePrice): string | null {
  if (!row.inr_per_min_with_fee) return null;
  if (!row.topup_fee_percent || row.topup_fee_percent === "0") return null;
  return `${formatRupeeRateExact(withoutPadding(row.inr_per_min_with_fee))} with the ${row.topup_fee_percent}% top-up fee`;
}

/** How a cost input reads beside its label: "2.36%", "₹349.00 a month", or not recorded. */
export function costValue(cost: CostAttestation): string {
  if (!cost.value) return "Not recorded";
  return cost.unit === "percent" ? `${cost.value}%` : `${formatRupeeRateExact(withoutPadding(cost.value))} a month`;
}

function rowId(row: EngineMinutePrice): string {
  return `${row.engine}:${row.rate_key}`;
}

/**
 * The per-minute rates for a voice platform that reports no cost for a call (D-678).
 *
 * A minute on such a platform is metered only at a rate an operator read off their own
 * invoice (hard rule 7). The `platform` rate opens the platform at all; each voice band's
 * rate opens that band's voices. Each recording is a new dated row — a correction is a new
 * recording, never an edit.
 */
export function EngineMinutePricePanel({
  access,
  engine,
}: {
  access: Access;
  /** Only this engine's rates, on its own set-up page; every engine's and the fees without it. */
  engine?: string;
}) {
  const prices = useEngineMinutePrices();
  const attest = useAttestEngineMinutePrice();
  const attestFeedback = useActionFeedback(attest, { errorDisplay: "inline" });
  const valid = useFormValidation();
  const [editing, setEditing] = useState<EngineMinutePrice | null>(null);
  const [amount, setAmount] = useState("");
  const [source, setSource] = useState("");
  const amountBox = useRef<HTMLInputElement>(null);
  useEffect(() => amountBox.current?.focus(), [editing]);

  if (isForbidden(prices.error)) {
    return (
      <WithheldPanel
        title="Per-minute rates"
        reason={
          forbiddenReason(prices.error) ??
          "The API refused this read: your admin account may not see platform prices."
        }
        subject="This panel would show the per-minute rate attested for each voice platform that reports no call cost."
      />
    );
  }

  const rows = prices.data
    ? prices.data.prices.filter((row) => engine === undefined || row.engine === engine)
    : null;
  const fees = prices.data ? feeSentence(prices.data.costs) : null;
  const inUse = prices.data?.engine_in_use ?? "";
  const groups = rows ? byEngine(rows, inUse) : [];
  const platformUnpriced = Boolean(
    rows?.some((row) => row.rate_key === "platform" && row.engine === inUse && !row.billable),
  );

  // Opened under the rate it is for.
  const form = editing && (
          <form
            className="mt-3 space-y-3 border-t border-line pt-3"
            noValidate
            onSubmit={valid.onSubmit(() => {
              if (attest.isPending) return;
              attest.mutate(
                {
                  engine: editing.engine,
                  rateKey: editing.rate_key,
                  inrPerMin: amount.trim(),
                  sourceNote: source.trim(),
                },
                { onSuccess: () => setEditing(null) },
              );
            })}
          >
            <p className="text-body font-medium text-ink">
              {providerLabel(editing.engine)} · {rateLabel(editing)}
            </p>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <label className="block">
                <span className={FIELD_LABEL}>Rupees per billed minute</span>
                <input
                  {...valid.field("inr_per_min", "Enter rupees per minute, like 1.00 or 2.50.")}
                  required
                  inputMode="decimal"
                  pattern={RUPEES_PER_MIN}
                  ref={amountBox}
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  disabled={!access.allowed}
                  className={`${FIELD} font-mono`}
                />
                {valid.error("inr_per_min")}
                <span className={FIELD_HINT}>
                  {editing.published_total_inr
                    ? `The published parts add up to ${formatRupeeRateExact(withoutPadding(editing.published_total_inr))}. Type what your invoices say.`
                    : `The posted rate, before the top-up fee${
                        editing.topup_fee_percent && editing.topup_fee_percent !== "0"
                          ? `; we add ${editing.topup_fee_percent}%`
                          : ""
                      }.`}
                </span>
              </label>
              <label className="block sm:col-span-2">
                <span className={FIELD_LABEL}>Read from</span>
                <input
                  {...valid.field("source_note", "Name the invoice or plan page (at least 3 characters).")}
                  required
                  minLength={3}
                  maxLength={500}
                  value={source}
                  onChange={(e) => setSource(e.target.value)}
                  disabled={!access.allowed}
                  placeholder="e.g. 'Plivo and Sarvam invoices, Dec 2026'"
                  className={FIELD}
                />
                {valid.error("source_note")}
                <span className={FIELD_HINT}>The invoice or plan page, and its date.</span>
              </label>
            </div>
            <div className="flex flex-wrap gap-2">
              <ActionButton
                type="submit"
                disabled={!access.allowed}
                status={attestFeedback.status}
                pendingLabel="Recording…"
                successLabel="Recorded"
              >
                Record the rate
              </ActionButton>
              <ActionButton
                variant="secondary"
                disabled={attest.isPending}
                onClick={() => {
                  setEditing(null);
                  valid.reset();
                }}
              >
                Cancel
              </ActionButton>
            </div>
          </form>
  );

  return (
    <PanelFrame title={engine === undefined ? "Per-minute rates" : null}>
        {engine === undefined && (
        <p className="text-body text-ink-muted">
          What a minute costs us on each engine. Type the figure from a price page or your
          invoice. On ThinnestAI that is its posted rate per billed minute, before its wallet
          top-up fee — we add the fee{fees ? ` (${fees})` : ""}. On the others, add up the parts
          listed under each rate. Record an engine&apos;s rates before you switch to it.
        </p>
        )}

        {prices.isLoading ? (
          <Skeleton rows={3} />
        ) : prices.error || !rows ? (
          <ProblemNotice
            error={prices.error ?? new Error("The per-minute rates did not load.")}
            onRetry={() => prices.refetch()}
          />
        ) : null}

        {platformUnpriced && (
          <NoticeBox
            tone="warn"
            title="No platform rate recorded. No minute on it can be sold"
          >
            <p className="mt-1">
              Until the platform minute is recorded, no agent on that platform is offered and
              any call that runs is metered with no cost and raises an alarm.
            </p>
          </NoticeBox>
        )}

        {groups.map((group) => (
          <section key={group.engine} aria-label={providerLabel(group.engine)} className="space-y-2">
            {engine === undefined && (
              <h3 className="text-body font-semibold text-ink">
                {providerLabel(group.engine)}
                {group.engine === inUse ? " · in use" : ""}
              </h3>
            )}
            <p className="text-meta text-ink-muted">{stepSentence(group.rows)}</p>
            <ul className="divide-y divide-line border-y border-line">
            {group.rows.map((row) => (
              <li key={rowId(row)} className="px-3 py-2.5 text-body">
                <div className="flex flex-col items-start gap-3 sm:flex-row">
                <div className="min-w-0 flex-1">
                  <p className="font-medium text-ink">{rateLabel(row)}</p>
                  <p className="text-meta text-ink-muted">{saleNote(row)}</p>
                  {row.inr_per_min ? (
                    <p className="text-meta text-ink-muted">
                      {formatRupeeRateExact(withoutPadding(row.inr_per_min))} per minute posted
                      {allInNote(row) ? ` · ${allInNote(row)}` : ""} ·{" "}
                      {row.source_note ?? "—"}
                      {row.attested_at ? ` · recorded ${formatIST(row.attested_at)}` : ""}
                    </p>
                  ) : (
                    <p className="text-meta font-medium text-warn">
                      {row.sold_as ? "Not recorded, so not sold" : "Not recorded"}
                    </p>
                  )}
                  <PublishedParts row={row} readOn={prices.data?.parts_read_on ?? ""} />
                </div>
                <ActionButton
                  variant="secondary-sm"
                  disabled={!access.allowed || attest.isPending}
                  title={access.reason ?? undefined}
                  onClick={() => {
                    setEditing(row);
                    setAmount("");
                    setSource("");
                    valid.reset();
                  }}
                >
                  {row.inr_per_min ? "Record a new rate" : "Record a rate"}
                </ActionButton>
                </div>
                {editing && rowId(editing) === rowId(row) && form}
              </li>
            ))}
          </ul>
          </section>
        ))}

        {attest.error && <WriteFailure error={attest.error} actionLabel="Record the rate" />}
        {attest.isSuccess && !editing && (
          <p className="flex items-start gap-2 text-body text-ink-muted">
            <CheckCircle2 aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-brand" />
            <span>Recorded. Minutes from now on are metered at this rate.</span>
          </p>
        )}

        {!access.allowed && access.reason && (
          <p className="flex items-start gap-2 text-meta text-ink-muted">
            <Lock aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            {access.reason}
          </p>
        )}

        {prices.data && engine === undefined && <CostInputs costs={prices.data.costs} access={access} />}
    </PanelFrame>
  );
}

/** What the vendors publish for this minute, part by part, with where each was read. */
function PublishedParts({ row, readOn }: { row: EngineMinutePrice; readOn: string }) {
  if (row.published_parts.length === 0 || !row.published_total_inr) return null;
  return (
    <details className="mt-1.5 text-meta text-ink-muted">
      <summary className="cursor-pointer text-ink">
        Published parts: {formatRupeeRateExact(withoutPadding(row.published_total_inr))} a minute
      </summary>
      <ul className="mt-1.5 space-y-1.5">
        {row.published_parts.map((part) => (
          <li key={part.label}>
            <span className="text-ink">{part.label}</span>: {part.published},{" "}
            {formatRupeeRateExact(withoutPadding(part.inr_per_min))} here.{" "}
            <a className="underline" href={part.source} target="_blank" rel="noreferrer">
              Price page
            </a>
            {part.note ? <span className="block">{part.note}</span> : null}
          </li>
        ))}
      </ul>
      <p className="mt-1.5">Read on {readOn}. Our language model is charged separately.</p>
    </details>
  );
}

/** Rupees a month, or a percentage below 100 with up to four decimals. The server re-checks. */
const PERCENT = "^(?:\\d{1,2}(?:\\.\\d{1,4})?)$";

/**
 * The fees and the number rent beside the minute (D-840). The wallet top-up fee is added to
 * every metered minute and rented number; the gateway fee on a client's top-up is counted in
 * the rate card's cost floor; the rent prices each number rented in the platform's console.
 * Until one is recorded, what depends on it is metered unpriced or left out of the floor.
 */
function CostInputs({ costs, access }: { costs: CostAttestation[]; access: Access }) {
  const attest = useAttestCost();
  const attestFeedback = useActionFeedback(attest, {
    errorDisplay: "inline",
    successToast: "Figure recorded",
  });
  const valid = useFormValidation();
  const [editing, setEditing] = useState<CostAttestation | null>(null);
  const [value, setValue] = useState("");
  const [source, setSource] = useState("");

  return (
    <div className="space-y-3 border-t border-line pt-4">
      <p className="text-body font-medium text-ink">Fees and number rent</p>
      <ul className="divide-y divide-line border-y border-line">
        {costs.map((cost) => (
          <li key={cost.subject} className="flex flex-col items-start gap-3 px-3 py-2.5 text-body sm:flex-row">
            <div className="min-w-0 flex-1">
              <p className="font-medium text-ink">{cost.label}</p>
              {cost.value ? (
                <p className="text-meta text-ink-muted">
                  {costValue(cost)} · {cost.source_note ?? "—"}
                  {cost.effective_from ? ` · from ${formatIST(cost.effective_from)}` : ""}
                </p>
              ) : (
                <p className="text-meta font-medium text-warn">Not recorded — left out of costs</p>
              )}
            </div>
            <ActionButton
              variant="secondary-sm"
              disabled={!access.allowed || attest.isPending}
              title={access.reason ?? undefined}
              onClick={() => {
                setEditing(cost);
                setValue("");
                setSource("");
                valid.reset();
              }}
            >
              {cost.value ? "Record a new figure" : "Record a figure"}
            </ActionButton>
          </li>
        ))}
      </ul>

      {attest.error && <WriteFailure error={attest.error} actionLabel="Record the figure" />}

      {editing && (
        <form
          className="space-y-3"
          noValidate
          onSubmit={valid.onSubmit(() => {
            if (attest.isPending) return;
            attest.mutate(
              { subject: editing.subject, value: value.trim(), sourceNote: source.trim() },
              { onSuccess: () => setEditing(null) },
            );
          })}
        >
          <p className="text-body font-medium text-ink">{editing.label}</p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <label className="block">
              <span className={FIELD_LABEL}>
                {editing.unit === "percent" ? "Percent" : "Rupees a month"}
              </span>
              <input
                {...valid.field(
                  "cost_value",
                  editing.unit === "percent"
                    ? "Enter a percentage, like 2.36."
                    : "Enter rupees a month, like 349.00.",
                )}
                required
                inputMode="decimal"
                pattern={editing.unit === "percent" ? PERCENT : RUPEES_PER_MIN}
                value={value}
                onChange={(e) => setValue(e.target.value)}
                disabled={!access.allowed}
                className={`${FIELD} font-mono`}
              />
              {valid.error("cost_value")}
            </label>
            <label className="block sm:col-span-2">
              <span className={FIELD_LABEL}>Read from</span>
              <input
                {...valid.field("cost_source", "Name the invoice or statement (at least 3 characters).")}
                required
                minLength={3}
                maxLength={500}
                value={source}
                onChange={(e) => setSource(e.target.value)}
                disabled={!access.allowed}
                className={FIELD}
              />
              {valid.error("cost_source")}
              <span className={FIELD_HINT}>The invoice or statement, and its date.</span>
            </label>
          </div>
          <div className="flex flex-wrap gap-2">
            <ActionButton
              type="submit"
              disabled={!access.allowed}
              status={attestFeedback.status}
              pendingLabel="Recording…"
              successLabel="Recorded"
            >
              Record the figure
            </ActionButton>
            <ActionButton
              variant="secondary"
              disabled={attest.isPending}
              onClick={() => {
                setEditing(null);
                valid.reset();
              }}
            >
              Cancel
            </ActionButton>
          </div>
        </form>
      )}
    </div>
  );
}
