/**
 * THE ONE RESULT COLOUR MAP (D-1129; docs/design/redesign-whyb/map/calls.md section A).
 *
 * Five families, the same on every screen: won green, interested blue, call back amber, lost
 * red, everything else grey. The WORD is always printed beside the colour, because several
 * results share one ("Answered", "Hung up early" and "Handed to your team" are all grey).
 *
 * Keyed on what the server sends, never on a label: a business names its own stages and
 * outcomes, so "Installed" and "Admission done" are both the `hot` stage. No React here, so a
 * server component, a chart and a test read the same table.
 */
import { callOutcome, outcomeWords, type OutcomeKind } from "@/lib/callReview";
import { lookup } from "@/lib/lookup";

export type ResultFamily = "won" | "interested" | "callback" | "lost" | "other";

export const RESULT_FAMILIES: readonly ResultFamily[] = ["won", "interested", "callback", "lost", "other"];

/** A bar's or legend mark's fill, as a CSS colour (`look.css`, `globals.css` `--result-*`). */
export const RESULT_FILL: Record<ResultFamily, string> = {
  won: "var(--result-won)",
  interested: "var(--result-interested)",
  callback: "var(--result-callback)",
  lost: "var(--result-lost)",
  other: "var(--result-other)",
};

export const OUTCOME_FAMILY: Record<OutcomeKind, ResultFamily> = {
  hot: "won",
  interested: "interested",
  call_back: "callback",
  said_no: "lost",
  not_connected: "lost",
  transferred: "other",
  hung_up_early: "other",
  neutral: "other",
};

/** How a call ended: the same words the call log prints, with their family. */
export function callResult(call: Parameters<typeof callOutcome>[0]): { words: string; family: ResultFamily } {
  const { words, kind } = callOutcome(call);
  return { words, family: OUTCOME_FAMILY[kind] };
}

const STAGE_FAMILY: Record<string, ResultFamily> = {
  new: "other",
  contacted: "other",
  interested: "interested",
  hot: "won",
  won: "won",
  lost: "lost",
};

/**
 * A lead's stage. `mark` is what tells two stages of one family apart: a new lead is a hollow
 * chip (nobody has worked it), a won one carries a tick beside the other green, "goal reached".
 */
export function stageResult(stage: string): { family: ResultFamily; mark?: "hollow" | "done" } {
  const family = lookup(STAGE_FAMILY, stage) ?? "other";
  if (stage === "new") return { family, mark: "hollow" };
  if (stage === "won") return { family, mark: "done" };
  return { family };
}

/** A 6px mark in a stage's colour, for a filter that lists the stages beside their counts. */
export function stageDot(stage: string): string {
  if (stage === "new") return "border border-ink-faint bg-transparent";
  return {
    won: "bg-(--result-won)",
    interested: "bg-(--result-interested)",
    callback: "bg-(--result-callback)",
    lost: "bg-(--result-lost)",
    other: "bg-ink-faint",
  }[stageResult(stage).family];
}

/**
 * How a person's last call ended, from the two fields a lead carries of it. Only a fact about the
 * call has a colour here: the lead brings the name of the business's own outcome but not what that
 * outcome does to a lead, and a colour is never read off a name.
 */
export function lastCallResult(call: Parameters<typeof outcomeWords>[0]): { words: string; family: ResultFamily } | null {
  const words = outcomeWords(call);
  if (!words) return null;
  if (call.outcome_tag === "missed") return { words, family: "lost" };
  if (call.outcome_tag === "call_back_booked") return { words, family: "callback" };
  return { words, family: "other" };
}

/** What Pip read in a call (`InsightsCard`). */
const INSIGHT_FAMILY: Record<string, ResultFamily> = {
  converted: "won",
  promise_to_pay: "won",
  interested: "interested",
  callback: "callback",
  not_interested: "lost",
  do_not_call: "lost",
  no_decision: "other",
  wrong_person: "other",
};
export function insightFamily(value: string): ResultFamily {
  return lookup(INSIGHT_FAMILY, value) ?? "other";
}

/** A booked call back's status. `dialing` is a call in progress, not a result: draw it live. */
const CALLBACK_FAMILY: Record<string, ResultFamily> = {
  scheduled: "callback",
  completed: "other",
  cancelled: "other",
  refused: "lost",
  missed: "lost",
  failed: "lost",
};
export function callbackFamily(status: string): ResultFamily {
  return lookup(CALLBACK_FAMILY, status) ?? "other";
}

/** Why a caller on a line is still owed a call (`LineCallersScreen`). */
const OWED_FAMILY: Record<string, ResultFamily> = {
  not_answered: "lost",
  asked: "callback",
  hung_up_early: "other",
  message: "other",
};
export function owedFamily(reason: string): ResultFamily {
  return lookup(OWED_FAMILY, reason) ?? "other";
}
