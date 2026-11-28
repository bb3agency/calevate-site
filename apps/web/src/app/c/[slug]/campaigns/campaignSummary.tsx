"use client";

import { Pencil } from "lucide-react";

import { TEXT_ACTION } from "@/components/console/section";
import { formatCount, formatIST, formatPhone } from "@/components/ui";
import type { Agent } from "@/lib/api/agents";
import type { CampaignNumber, CampaignProgress, CostEstimate } from "@/lib/api/campaigns";
import { lookup } from "@/lib/lookup";
import { formatINRExact } from "@/lib/numberDisplay";

import { briefValue } from "./BriefFields";
import type { CampaignFormState, ScheduleFormState } from "./campaignForm";
import { CONSENT_SOURCES } from "./choices";
import { placementWords, rulesWords } from "./NewCampaignSteps";
import { windowWords } from "./callingWindow";
import { describeRepeat } from "./scheduleCopy";

/**
 * THE CAMPAIGN AS IT STANDS, worked out once from the form: the review before Create reads
 * it, and its sentences are the ones the steps show beside "Change", so the review can never
 * disagree with what will be created.
 */

export interface SummaryRow {
  label: string;
  value: string;
  /** False while the answer is still missing: drawn faint, never as if chosen. */
  set: boolean;
}

export interface SummaryGroup {
  /** The step that asks these, for the jump back to it. */
  step: number;
  title: string;
  rows: SummaryRow[];
}

export interface SummaryInput {
  form: CampaignFormState;
  schedule: ScheduleFormState;
  agent: Agent | undefined;
  numbers: CampaignNumber[] | undefined;
  /** How many leads the picker matches; undefined while counted or when not picking. */
  leadsMatching: number | undefined;
  /** The pace that will be sent, already held to the account's lines. */
  concurrency: number;
}

const plural = (n: number, one: string, many: string) => `${formatCount(n)} ${n === 1 ? one : many}`;

export function startWords(schedule: ScheduleFormState): string {
  if (schedule.startMode === "later") {
    return schedule.startDate ? `Once, ${schedule.startDate} at ${schedule.startTime} IST` : "Once, at a time not chosen yet";
  }
  if (schedule.startMode === "weekly") {
    return schedule.repeatDays.length > 0
      ? describeRepeat({ days: schedule.repeatDays, at: schedule.repeatTime })
      : "Every week, days not chosen yet";
  }
  return "When you launch it";
}

function peopleWords({ form, leadsMatching }: Pick<SummaryInput, "form" | "leadsMatching">): SummaryRow {
  const ready = form.checked.counts.ready;
  const leads = form.fromLeads ? leadsMatching : undefined;
  if (ready === 0 && !form.fromLeads) return { label: "People", value: "None added yet", set: false };
  const numbers = `${plural(ready, "number", "numbers")} ready`;
  if (!form.fromLeads) return { label: "People", value: numbers, set: true };
  if (leads === undefined) return { label: "People", value: `${numbers}, leads being counted`, set: ready > 0 };
  return { label: "People", value: `${numbers}, plus ${plural(leads, "lead", "leads")}`, set: ready + leads > 0 };
}

export function summarize(input: SummaryInput): SummaryGroup[] {
  const { form, schedule, agent, numbers, concurrency } = input;
  const purpose = briefValue(form.purpose);
  const goal = briefValue(form.goal);
  const source = lookup(Object.fromEntries(CONSENT_SOURCES.map((c) => [c.value, c.label])), form.consentSource);
  return [
    {
      step: 0,
      title: "What it's for",
      rows: [
        { label: "Who calls", value: agent?.name ?? "Not chosen", set: Boolean(agent) },
        { label: "Why you are calling", value: purpose ?? "Not said", set: purpose !== null },
        { label: "A good call ends with", value: goal ?? "Not said", set: goal !== null },
        { label: "How the calls go out", value: placementWords(form, numbers), set: true },
      ],
    },
    {
      step: 1,
      title: "Who to call",
      rows: [
        peopleWords(input),
        { label: "Where the list came from", value: source ?? "Not answered", set: source !== undefined },
      ],
    },
    {
      step: 2,
      title: "When",
      rows: [
        { label: "Starts", value: startWords(schedule), set: true },
        { label: "Calling rules", value: rulesWords(form, concurrency), set: true },
      ],
    },
  ];
}

/**
 * The campaign in one sentence: "Front desk will call 12 people when you launch it." With
 * leads included it says "up to", because a lead already on the list is not added twice.
 */
export function headline({ form, schedule, agent, leadsMatching }: SummaryInput): string {
  const who = agent?.name ?? "Your agent";
  const ready = form.checked.counts.ready;
  const leads = form.fromLeads ? (leadsMatching ?? 0) : 0;
  const total = ready + leads;
  const people = total === 0 ? "nobody yet" : `${form.fromLeads ? "up to " : ""}${plural(total, "person", "people")}`;
  const when =
    schedule.startMode === "review"
      ? "when you launch it"
      : schedule.startMode === "later"
        ? schedule.startDate
          ? `on ${schedule.startDate} at ${schedule.startTime} IST`
          : "at a time you pick"
        : schedule.repeatDays.length > 0
          ? describeRepeat({ days: schedule.repeatDays, at: schedule.repeatTime })
          : "every week";
  return `${who} will call ${people} ${when}.`;
}

/** One group of the summary as a definition list; `onEdit` adds the jump back to its step. */
export function SummaryList({ group, onEdit }: { group: SummaryGroup; onEdit?: () => void }) {
  return (
    <div>
      <div className="flex items-center justify-between gap-3">
        <h4 className="text-body font-semibold text-ink">{group.title}</h4>
        {onEdit ? (
          <button
            type="button"
            onClick={onEdit}
            aria-label={`Change ${group.title.toLowerCase()}`}
            className={`${TEXT_ACTION} inline-flex items-center gap-1 touch:min-h-11`}
          >
            <Pencil aria-hidden className="h-3 w-3" />
            Change
          </button>
        ) : null}
      </div>
      <dl className="mt-2 space-y-2.5 sm:space-y-1.5">
        {group.rows.map((row) => (
          <div key={row.label} className="grid grid-cols-1 gap-x-4 sm:grid-cols-[11rem_minmax(0,1fr)]">
            <dt className="text-meta text-ink-muted sm:pt-px">{row.label}</dt>
            <dd className={`min-w-0 break-words text-body ${row.set ? "text-ink" : "text-ink-faint"}`}>{row.value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

const capitalised = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** "2 Dec": a business holiday, a calendar day in India, read the same in any zone. */
export function holidayWords(day: string): string {
  const [y, m, d] = day.split("-").map(Number);
  if (!y || !m || !d) return day;
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-IN", { timeZone: "UTC", day: "numeric", month: "short" });
}

/** "Skips your holidays: 2 Dec, 25 Dec", or null when none are coming. */
export function holidaysWords(days: readonly string[]): string | null {
  return days.length > 0 ? `Skips your holidays: ${days.map(holidayWords).join(", ")}` : null;
}

/** The hours a campaign calls in: its own narrowing, else the platform's. */
export function hoursWords(window: { start: string; end: string } | null | undefined): string {
  return window ? `Between ${window.start} and ${window.end} IST` : `Between ${windowWords(" and ")} IST`;
}

/** Where a receipt line takes the owner: the tab (and section) that changes it. */
export type ReceiptTarget = "agent" | "people" | "settings";

export interface ReceiptLine {
  key: "agent" | "people" | "when" | "at_once" | "tries" | "starts";
  label: string;
  value: string;
  target: ReceiptTarget;
  /** Red only where this line is why Start is refused. */
  problem: boolean;
}

/** The facts a receipt reads, all from the campaign's progress (`GET /v1/campaigns/{id}`). */
export type ReceiptInput = Pick<
  CampaignProgress,
  | "agent_name"
  | "number_e164"
  | "to_call"
  | "left_out"
  | "switched_off"
  | "recently_called_waiting"
  | "calling_hours"
  | "holidays_ahead"
  | "effective_concurrency"
  | "retry_policy"
  | "scheduled_start_at"
  | "recurrence"
>;

/**
 * "BEFORE IT DIALS" (W6.1): what Start will do, one line per fact, each going to the tab that
 * changes it. Worded with the review's own helpers above, so the two never say the same
 * thing two ways.
 */
export function receiptLines(p: ReceiptInput, startRefused: boolean): ReceiptLine[] {
  const toCall = p.to_call ?? 0;
  const skips = [
    (p.left_out ?? 0) > 0 ? `${formatCount(p.left_out)} left out` : null,
    (p.switched_off ?? 0) > 0 ? `${formatCount(p.switched_off)} switched off` : null,
    (p.recently_called_waiting ?? 0) > 0 ? `${formatCount(p.recently_called_waiting)} called lately, later` : null,
  ].filter((s): s is string => s !== null);
  const holidays = holidaysWords(p.holidays_ahead ?? []);
  const tries = p.retry_policy.max_attempts;
  const starts = p.recurrence
    ? capitalised(describeRepeat(p.recurrence))
    : p.scheduled_start_at
      ? `${formatIST(p.scheduled_start_at)} IST`
      : "When you press Start";
  return [
    {
      key: "agent",
      label: "Who calls",
      value: `${p.agent_name}, from ${p.number_e164 ? formatPhone(p.number_e164) : "its own number"}`,
      target: "agent",
      problem: false,
    },
    {
      key: "people",
      label: "People",
      value: `${plural(toCall, "person", "people")} to call${skips.length ? ` · ${skips.join(" · ")}` : ""}`,
      target: "people",
      problem: startRefused && toCall === 0,
    },
    {
      key: "when",
      label: "When",
      value: holidays ? `${hoursWords(p.calling_hours)} · ${holidays}` : hoursWords(p.calling_hours),
      target: "settings",
      problem: false,
    },
    {
      key: "at_once",
      label: "Calls at once",
      value: `Up to ${p.effective_concurrency}`,
      target: "settings",
      problem: false,
    },
    {
      key: "tries",
      label: "Tries per person",
      value: tries === 1 ? "1 try" : `Up to ${tries} tries`,
      target: "settings",
      problem: false,
    },
    { key: "starts", label: "Starts", value: starts, target: "settings", problem: false },
  ];
}

/** The estimate as one line, or the reason there is none. Null when it is not the viewer's to see. */
export function estimateWords(estimate: CostEstimate | undefined): string | null {
  if (!estimate) return null;
  if (estimate.unknown === "no_billing_access") return null;
  if (estimate.low_inr && estimate.high_inr) {
    return `About ${formatINRExact(estimate.low_inr)} to ${formatINRExact(estimate.high_inr)} for this list`;
  }
  switch (estimate.unknown) {
    case "no_people":
      return "Add people to see what it may cost";
    case "too_few_calls":
      return "Cost: not known yet. We need more of your calls to estimate it.";
    case "no_credit":
      return "Cost: not known. Top up to see your rate.";
    default:
      return null;
  }
}
