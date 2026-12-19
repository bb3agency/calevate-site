import { formatCount, formatCountOf, formatISTDate } from "@/components/ui";
import type { PlatformMistake, PlatformMistakeState, PlatformMistakes } from "@/lib/api/callMistakes";
import { engineInSentence } from "@/lib/engineLabel";

/** The states in which callers hear the mistake today. */
export const REACHING: ReadonlySet<PlatformMistakeState> = new Set<PlatformMistakeState>(["reaching", "back"]);

/** How often callers heard it, or why nothing is said of today. */
export function factLine(row: PlatformMistake, checkedCalls: number): string {
  switch (row.state) {
    case "reaching":
    case "back":
      return [
        `Heard on ${formatCount(row.calls)} of ${formatCountOf(checkedCalls, "call")}`,
        // Under a hundred calls the rate would only be the same fraction made to look exact.
        checkedCalls >= 100 ? `${row.per_100_calls} in 100` : null,
        formatCountOf(row.accounts, "client"),
        `last on ${formatISTDate(row.last_seen_at)}`,
      ]
        .filter(Boolean)
        .join(" · ");
    case "stopped":
      return `Stopped ${formatCountOf(row.stopped, "time")} before the caller heard it`;
    case "quiet":
      return row.last_seen_at
        ? `Not heard since ${formatISTDate(row.last_seen_at)}, over ${formatCountOf(row.clean_calls, "call")}`
        : `Not heard on any of ${formatCountOf(row.clean_calls, "call")}`;
    case "no_calls":
      return `Heard on ${formatCountOf(row.earlier_calls, "earlier call")}, last on ${formatISTDate(row.earlier_example?.started_at)}`;
    case "never_seen":
      return "Never heard on any call";
  }
}

/** Who fixes a mistake callers hear, and what is being done about it. */
export function workLine(row: PlatformMistake): string {
  const stopped =
    row.stopped > 0 ? `Stopped ${formatCountOf(row.stopped, "more time", "more times")} before callers heard it. ` : "";
  const ours = row.item_opened_at ? `With our team since ${formatISTDate(row.item_opened_at)}. ` : "";
  return `${stopped}${ours}${doing(row)}`;
}

function doing(row: PlatformMistake): string {
  if (row.fixed_in === "platform") return "We fix it in our call rules.";
  if (row.fixed_in === "agent") {
    const kept = row.agent_rules - row.agent_rules_out;
    if (row.agent_rules === 0) return "The healer adds a rule to the agent if it shows on more of its calls.";
    return kept === 0
      ? "The healer's rule did not help and was taken out, so we fix it in our call rules."
      : `The healer added ${formatCountOf(kept, "rule")} to agents' call rules, and callers still hear it.`;
  }
  if (row.drafts_waiting > 0) {
    return `${formatCountOf(row.drafts_waiting, "script fix waits", "script fixes wait")} for the owner to keep or discard.`;
  }
  return row.drafts > 0
    ? `Pip drafted ${formatCountOf(row.drafts, "script fix", "script fixes")}, and callers still hear it.`
    : "The healer looks for the script line that causes it and drafts a fix for the owner.";
}

/** The page's one sentence: what is true today, and why nothing is claimed where nothing can be. */
export function boardSummary(board: PlatformMistakes): { strong: string; rest: string } {
  const engine = engineInSentence(board.engine_label);
  const reaching = board.items.filter((row) => REACHING.has(row.state)).length;
  if (board.checked_calls === 0) {
    return {
      strong: `No calls on ${engine} yet`,
      rest: board.last_call_at
        ? `, so there is nothing to judge. The last checked call was on ${formatISTDate(board.last_call_at)}.`
        : ", so there is nothing to judge.",
    };
  }
  const calls = `${formatCountOf(board.checked_calls, "call")} on ${engine} in ${board.window_days} days`;
  if (reaching > 0) {
    return {
      strong: `${formatCountOf(reaching, "kind")} of mistake still ${reaching === 1 ? "reaches" : "reach"} callers`,
      rest: `, from ${calls}.`,
    };
  }
  const few = board.checked_calls < board.enough_calls;
  return {
    strong: "No mistake reaches callers",
    rest: few
      ? ` so far, from ${calls}. It takes ${formatCountOf(board.enough_calls, "call")} to say one is gone.`
      : `, from ${calls}.`,
  };
}
