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
  ProblemNotice,
  Skeleton,
  formatIST,
  formatISTDate,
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

/** Each rate key as one rung's minute: every engine runs on our own keys. */
const KEY_LABELS: Record<string, string> = {
  studio: "Clear minute, Sarvam's voice included",
  byok_llm_voice: "Studio minute, without Cartesia's characters",
  carrier: "Phone line only (while a person has taken the call over)",
};

function rateLabel(row: EngineMinutePrice): string {
  return lookup(KEY_LABELS, row.rate_key) ?? row.rate_key;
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

/** What a client is sold on this rate, from the server's `sold_as` (D-681). */
export function saleNote(row: EngineMinutePrice): string {
  if (row.sold_as) return `Sold to clients as ${row.sold_as}.`;
  return "Not sold to clients — recorded for cost only.";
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

/** How a cost input reads beside its label: "2.36%", "₹349.00 a month", "$0.012 a minute",
 * "₹3.00 per 1,000 characters", or not recorded. */
export function costValue(cost: CostAttestation): string {
  if (!cost.value) return "Not recorded";
  if (cost.unit === "percent") return `${cost.value}%`;
  if (cost.unit === "usd_per_min") return `$${cost.value} a minute`;
  if (cost.unit === "inr_per_kchar") {
    return `${formatRupeeRateExact(withoutPadding(cost.value))} per 1,000 characters`;
  }
  return `${formatRupeeRateExact(withoutPadding(cost.value))} a month`;
}

function rowId(row: EngineMinutePrice): string {
  return `${row.engine}:${row.rate_key}`;
}

/**
 * The per-minute rates of each engine (D-678).
 *
 * A minute is metered only at a rate an operator read off their own invoice (hard rule 7);
 * each rung's rate opens that rung's voices. Each recording is a new dated row — a correction
 * is a new recording, never an edit.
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
          "Your admin role cannot see platform prices."
        }
        subject="Per-minute rates for each voice platform."
      />
    );
  }

  const rows = prices.data
    ? prices.data.prices.filter((row) => engine === undefined || row.engine === engine)
    : null;
  const inUse = prices.data?.engine_in_use ?? "";
  const groups = rows ? byEngine(rows, inUse) : [];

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
                  {editing.hosting_apart ? "Leave Pipecat Cloud out. " : ""}
                  {editing.published_total_inr
                    ? `The published parts add up to ${formatRupeeRateExact(withoutPadding(editing.published_total_inr))}. Type what your invoices say.`
                    : "What your invoices say one minute costs."}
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
          What a minute costs us on each engine. Record them before you switch.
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


        {groups.map((group) => (
          <section key={group.engine} aria-label={providerLabel(group.engine)} className="space-y-2">
            {engine === undefined && (
              <h3 className="text-body font-semibold text-ink">
                {providerLabel(group.engine)}
                {group.engine === inUse ? " · in use" : ""}
              </h3>
            )}
            <p className="text-meta text-ink-muted">{stepSentence(group.rows)}</p>
            <ul className="divide-y divide-line">
            {group.rows.map((row) => (
              <li key={rowId(row)} className="py-2.5 text-body">
                <div className="flex flex-col items-start gap-3 sm:flex-row">
                <div className="min-w-0 flex-1">
                  <p className="font-medium text-ink">{rateLabel(row)}</p>
                  <p className="text-meta text-ink-muted">{saleNote(row)}</p>
                  {row.inr_per_min ? (
                    <p className="text-meta text-ink-muted">
                      {formatRupeeRateExact(withoutPadding(row.inr_per_min))} per minute posted
                      {" · "}
                      {row.source_note ?? "—"}
                      {row.attested_at ? ` · recorded ${formatIST(row.attested_at)}` : ""}
                    </p>
                  ) : (
                    <p className="text-meta font-medium text-warn">
                      {row.sold_as ? "Not recorded, so not sold" : "Not recorded"}
                    </p>
                  )}
                  {row.includes_hosting ? (
                    <p className="text-meta font-medium text-warn">
                      Still holds Pipecat Cloud&apos;s minute. Record it again without.
                    </p>
                  ) : (
                    row.hosting_apart && (
                      <p className="text-meta text-ink-muted">
                        Without hosting: Pipecat Cloud&apos;s minute is added to calls that run there.
                      </p>
                    )
                  )}
                  <PublishedParts row={row} readOn={prices.data?.parts_read_on ?? ""} />
                  {row.rate_key === "carrier" && row.engine === "pipecat" && (
                    <ListPrice reading={prices.data?.carrier_list_price ?? null} kind="minute" />
                  )}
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

        {prices.data && engine === undefined && (
          <CostInputs costs={prices.data.costs} access={access} listPrice={prices.data.carrier_list_price ?? null} />
        )}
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

type CarrierListPrice = NonNullable<EngineMinutePrices["carrier_list_price"]>;

/**
 * Plivo's own published price beside the figure you recorded, as last read. A check, never a
 * cost: minutes and rent are metered only at what is recorded here. Plivo's answer names no
 * currency, so it is shown as stated, in the currency set in Platform configuration if any.
 */
function ListPrice({ reading, kind }: { reading: CarrierListPrice | null; kind: "minute" | "rent" }) {
  if (!reading) return null;
  const figures =
    kind === "minute"
      ? [
          reading.outbound_per_min && `${reading.outbound_per_min} a minute out`,
          reading.inbound_per_min && `${reading.inbound_per_min} a minute in`,
        ].filter(Boolean)
      : [reading.number_month && `${reading.number_month} a month`].filter(Boolean);
  if (figures.length === 0) return null;
  return (
    <p className="text-meta text-ink-muted">
      Plivo&apos;s list price: {figures.join(", ")}
      {reading.currency ? ` (${reading.currency})` : " (currency not known)"}, read {formatIST(reading.read_at)}.
    </p>
  );
}

/** Rupees a month, or a percentage below 100 with up to four decimals. The server re-checks. */
const PERCENT = "^(?:\\d{1,2}(?:\\.\\d{1,4})?)$";
/** Dollars a minute, with up to six decimals. */
const DOLLARS_PER_MIN = "^(?:\\d{1,3}(?:\\.\\d{1,6})?)$";

function unitWords(unit: CostAttestation["unit"]): { label: string; hint: string; pattern: string } {
  if (unit === "percent") {
    return { label: "Percent", hint: "Enter a percentage, like 2.36.", pattern: PERCENT };
  }
  if (unit === "usd_per_min") {
    return { label: "Dollars a minute", hint: "Enter dollars a minute, like 0.012.", pattern: DOLLARS_PER_MIN };
  }
  if (unit === "inr_per_kchar") {
    return {
      label: "Rupees per 1,000 characters",
      hint: "Enter rupees per 1,000 characters, like 3.00.",
      pattern: RUPEES_PER_MIN,
    };
  }
  return { label: "Rupees a month", hint: "Enter rupees a month, like 349.00.", pattern: RUPEES_PER_MIN };
}

/**
 * The fees and the number rent beside the minute (D-840): the gateway fee on a client's
 * top-up is counted in the rate card's cost floor; the rent prices each number rented.
 * Until one is recorded, what depends on it is metered unpriced or left out of the floor.
 */
function CostInputs({
  costs,
  access,
  listPrice,
}: {
  costs: CostAttestation[];
  access: Access;
  listPrice: CarrierListPrice | null;
}) {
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
      <ul className="divide-y divide-line">
        {costs.map((cost) => (
          <li key={cost.subject} className="flex flex-col items-start gap-3 py-2.5 text-body sm:flex-row">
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
              {cost.subject === "carrier_number_month" && <ListPrice reading={listPrice} kind="rent" />}
              {cost.published && cost.published_read_on ? (
                <p className="text-meta text-ink-muted">
                  Published price: {formatRupeeRateExact(cost.published)} before GST, read {formatISTDate(cost.published_read_on)}.{" "}
                  {cost.published_source ? (
                    <a className="underline" href={cost.published_source} target="_blank" rel="noreferrer">
                      Their page
                    </a>
                  ) : null}
                </p>
              ) : null}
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
              <span className={FIELD_LABEL}>{unitWords(editing.unit).label}</span>
              <input
                {...valid.field("cost_value", unitWords(editing.unit).hint)}
                required
                inputMode="decimal"
                pattern={unitWords(editing.unit).pattern}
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
