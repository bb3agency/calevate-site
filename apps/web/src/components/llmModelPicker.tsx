"use client";

/**
 * THE MODEL PICKER: the client's tiers as option cards, with what each ADDS to the bill against
 * it. `modelTierSetting` draws it for an agent and for the whole account. It names a tier, never
 * a model or the company behind it (D-679).
 *
 * The price is on the row because changing model changes what every call costs. It is the plan's
 * own `llm_model_surcharge` (D-455), never what the model costs WHYB Voice, which would show an
 * account our margin on it. A surcharge of zero reads "No extra charge", and the comparison with
 * the tier in force is exact or absent (`lib/llmRates.ts`), never a float (hard rule 7).
 *
 * A row the server would refuse is shown and disabled with its reason (`ModelChoice.unavailable`).
 *
 * Radio inputs rather than a `<select>`, which cannot hold prices: arrow keys move between them,
 * the group is named by its `<legend>`, and each option's accessible name includes its price.
 *
 * Following a default is a row with `value: null`: it follows the level above, including after
 * that changes, while a tier below it pins that tier.
 */

import { CheckCircle2 } from "lucide-react";

import { CHOICE_CARD, CHOICE_OFF, CHOICE_ON } from "@/components/console/choiceCard";
import { StatusPill } from "@/components/console/statusPill";
import { formatINR } from "@/components/ui";
import { compareRates, rateDifference } from "@/lib/llmRates";

/** One row of the picker. */
export interface ModelChoice {
  /**
   * What `onChange` reports and what the API is sent — `null` is the INHERIT row.
   *
   * `null` is a value here, not an absence: on the organisation screen it means "use
   * whatever WHYB Voice runs by default, including after we change it", and on the agent
   * screen it means "follow my organisation". Both are real choices a client makes.
   */
  value: string | null;
  label: string;
  /** The second line: what the tier is, or what following the level above resolves to. */
  detail: string;
  /**
   * WHAT CHOOSING THIS ROW ADDS TO THE CLIENT'S BILL, per minute, as the server's digits.
   *
   * `"0"` is a real answer and means "no extra charge" — the state every plan is in until
   * a founder sets `plans.llm_model_surcharge`. `null` is "we cannot say", which is a
   * different thing and renders as `—`: a model withdrawn from the catalogue, or a build
   * whose API does not carry the field.
   *
   * Not our cost to run the model, which belongs on the operator's console.
   */
  surcharge: string | null;
  /** A short badge: "WHYB Voice's default", "your organisation default". */
  badge?: string;
  /**
   * Is this the model in force right now — the one every other row is compared against?
   *
   * It gets "the model running now" instead of a comparison, because "same price" is what a
   * row would otherwise say about itself, and a reader who sees it on two rows cannot
   * tell which of the two they are on.
   */
  baseline?: boolean;
  /**
   * Why this row cannot be picked, in the server's words for a client, or `null`/absent when it
   * can. Shown and disabled rather than left out, because a missing row tells a reader nothing.
   */
  unavailable?: string | null;
}

/**
 * How this option's price compares with the one in force, as a sentence or as nothing.
 *
 * Nothing — not "same price" — whenever either side is missing or unparseable. Two models
 * costing the same is a claim, and a screen that makes it from an absent figure is the
 * §52 defect applied to money.
 */
function priceComparison(surcharge: string | null, baseline: string | null): string | null {
  const order = compareRates(surcharge, baseline);
  if (order === "unknown") return null;
  // Two rows that both cost nothing extra need no comparison: the row already says "No
  // extra charge", and "same price" under it is a second way of saying nothing happened.
  if (order === "same") return compareRates(surcharge, "0") === "same" ? null : "same price";
  const difference = rateDifference(surcharge, baseline);
  if (difference === null) return null;
  return `${formatINR(difference)} ${order === "dearer" ? "more" : "less"} a minute`;
}

/**
 * The row's own money line: the surcharge, or the words for not having one.
 *
 * "No extra charge" rather than "₹0.00 / min" for a zero, because a client asking what a
 * model costs them is asking a yes/no question first and a rupee question second — and a
 * column of "₹0.00 / min" on every row reads as a price list nobody has filled in. `—`
 * stays for `null`, which is the different claim that we cannot say (see `surcharge`).
 */
function surchargeLabel(surcharge: string | null): string {
  if (surcharge === null) return "—";
  return compareRates(surcharge, "0") === "same"
    ? "No extra charge"
    : `+${formatINR(surcharge)} / min`;
}

/** The server's reason fragment ("it isn't switched on…") as a sentence a client reads. */
function asSentence(reason: string): string {
  const text = reason.trim();
  if (text === "") return text;
  const capital = text.charAt(0).toUpperCase() + text.slice(1);
  return /[.!?]$/.test(capital) ? capital : `${capital}.`;
}

export function ModelPicker({
  name,
  legend,
  hint,
  choices,
  value,
  baselineSurcharge,
  disabled,
  onChange,
}: {
  /** Scopes the radio group, so an agent screen and a settings screen never share one. */
  name: string;
  legend: string;
  hint?: string;
  choices: ModelChoice[];
  value: string | null;
  /**
   * The surcharge everything is compared against — the one the model in force RIGHT NOW
   * carries, not the row the user has selected. Comparing against the selection would
   * make the differences move as the user clicked around, which is the one thing a price
   * column must not do.
   */
  baselineSurcharge: string | null;
  disabled?: boolean;
  onChange: (next: string | null) => void;
}) {
  const row = (choice: ModelChoice) => {
    const checked = choice.value === value;
    const comparison = choice.baseline
      ? null
      : priceComparison(choice.surcharge, baselineSurcharge);
    // `!= null` covers both `null` and an absent property, and nothing else: an
    // empty string would be a reason the server sent and is not a state to swallow.
    const unavailable = choice.unavailable != null;
    return (
      <label
        key={choice.value ?? "__inherit__"}
        // The kit's option card (`console/choiceCard`), so this picker, the voice cards and
        // every other card choice in the console select, focus and refuse the same way. A
        // row that cannot be chosen is dimmed with its reason in muted ink: the same quiet
        // treatment every unavailable option gets, never a coloured warning.
        className={`${CHOICE_CARD} ${checked ? CHOICE_ON : CHOICE_OFF} ${
          disabled || unavailable ? "cursor-not-allowed" : ""
        }`}
      >
        <input
          type="radio"
          name={name}
          className="sr-only"
          checked={checked}
          disabled={disabled || unavailable}
          onChange={() => onChange(choice.value)}
        />
        <span
          className={`flex flex-wrap items-start justify-between gap-x-3 gap-y-1 ${
            unavailable ? "opacity-60" : ""
          }`}
        >
          {/* A 12rem basis, not flex-1's 0: with a zero basis the price never wrapped, and on
              a phone it held half the card while the description ran four words a line. */}
          <span className="min-w-0 flex-[1_1_12rem]">
            <span className="flex flex-wrap items-center gap-2">
              {checked ? (
                <CheckCircle2 aria-hidden className="h-4 w-4 shrink-0 text-brand-strong" />
              ) : (
                <span aria-hidden className="h-4 w-4 shrink-0 rounded-full border border-ink/25" />
              )}
              <span className="text-sm font-semibold text-ink">{choice.label}</span>
              {choice.badge && (
                <span className="text-meta text-ink-muted">
                  {choice.badge}
                </span>
              )}
            </span>
            {choice.detail && (
              <span className="mt-0.5 block pl-6 text-xs text-ink-muted">{choice.detail}</span>
            )}
            {unavailable && (
              <span className="mt-0.5 block pl-6 text-xs text-ink-muted">
                {asSentence(choice.unavailable ?? "")}
              </span>
            )}
          </span>
          {/* WHAT THIS ROW ADDS TO THEIR BILL, as the server's own digits. A row that cannot
              be chosen carries its reason, not a price for something the client cannot buy. */}
          {!unavailable && (
            <span className="shrink-0 pl-6 text-left @md:pl-0 @md:text-right">
              <span className="block text-sm font-semibold tabular-nums text-ink">
                {surchargeLabel(choice.surcharge)}
              </span>
              {choice.baseline ? (
                <StatusPill tone="ok" className="mt-1">
                  the model running now
                </StatusPill>
              ) : comparison !== null ? (
                <span className="mt-0.5 block text-xs text-ink-muted">{comparison}</span>
              ) : null}
            </span>
          )}
        </span>
      </label>
    );
  };

  return (
    <fieldset>
      <legend className="text-body font-medium text-ink">{legend}</legend>
      {hint && <p className="mt-0.5 text-meta text-ink-muted">{hint}</p>}
      <div className="@container mt-3 space-y-2">{choices.map(row)}</div>
    </fieldset>
  );
}
