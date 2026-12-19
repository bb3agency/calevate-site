"use client";

/**
 * Mistakes on real calls (D-949, `apps/api/agents/call_mistake_routes.py`): what an agent
 * got wrong on live calls — a line said again, a question re-asked, the wrong language.
 * The state of each comes from the calls after it, never from somebody saying it is fixed.
 *
 *   GET  /v1/agents/{agent_id}/call-mistakes              one agent's, last `window_days` (client)
 *   POST /v1/agents/{agent_id}/call-mistakes/{kind}/undo  put back the script from before our fix (D-985)
 *   GET  /v1/ops/call-mistakes                            the fleet's, by kind (admin)
 *   POST /v1/ops/call-mistakes/{kind}/fixed               a note of what was changed; moves no state (admin)
 *   GET  /v1/ops/call-mistakes/fixes                      every agent's script fixes (admin, D-985)
 *   GET  /v1/ops/call-mistakes/speech-heals               every agent's speech-habit fixes (admin, D-1089)
 *
 * The state, whether Undo is offered and the order come from the server; this module only
 * words them.
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { adminSession } from "./admin";
import { apiRequest, type Session } from "./client";
import { invalidateScript } from "./script";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type AgentMistake = Schemas["AgentMistakeOut"];
export type AgentMistakes = Schemas["AgentMistakesOut"];
export type CallMistake = Schemas["CallMistakeOut"];
export type PlatformMistake = Schemas["PlatformMistakeOut"];
export type PlatformMistakes = Schemas["PlatformMistakesOut"];
export type MistakeFix = Schemas["MistakeFixOut"];
export type MistakeUndo = Schemas["MistakeUndoOut"];
export type FleetFix = Schemas["FleetFixOut"];
export type FleetFixes = Schemas["FleetFixesOut"];
export type FleetSpeechHeal = Schemas["FleetSpeechHealOut"];
export type FleetSpeechHeals = Schemas["FleetSpeechHealsOut"];
export type MistakeState = AgentMistake["state"];
export type PlatformMistakeState = PlatformMistake["state"];

export const PLATFORM_MISTAKES_PATH = "/v1/ops/call-mistakes";
export const FLEET_FIXES_PATH = "/v1/ops/call-mistakes/fixes";
export const FLEET_SPEECH_HEALS_PATH = "/v1/ops/call-mistakes/speech-heals";

/** The owner's Undo of our fix of one mistake in their agent's script (D-985). */
export function mistakeUndoPath(agentId: string, kind: string): string {
  return `${agentMistakesPath(agentId)}/${encodeURIComponent(kind)}/undo`;
}

/** The server's limit on a fix note (`MistakeFixIn.note`). */
export const FIX_NOTE_MAX = 300;

export function agentMistakesPath(agentId: string): string {
  return `/v1/agents/${encodeURIComponent(agentId)}/call-mistakes`;
}

export function mistakeFixedPath(kind: string): string {
  return `${PLATFORM_MISTAKES_PATH}/${encodeURIComponent(kind)}/fixed`;
}

export function agentMistakesKey(slug: string, agentId: string) {
  return ["call-mistakes", slug, agentId] as const;
}

/** Not org-scoped: the board counts every client's calls. */
export const platformMistakesKey = ["admin", "ops", "call-mistakes"] as const;

/** No poll: the counts move when a call is checked after it ends, which the live stream announces. */
export function useAgentMistakes(session: Session, agentId: string): UseQueryResult<AgentMistakes> {
  return useQuery({
    queryKey: agentMistakesKey(session.orgSlug, agentId),
    queryFn: () => apiRequest<AgentMistakes>(session, agentMistakesPath(agentId)),
  });
}

export function usePlatformMistakes(enabled = true): UseQueryResult<PlatformMistakes> {
  return useQuery({
    queryKey: platformMistakesKey,
    queryFn: () => apiRequest<PlatformMistakes>(adminSession(), PLATFORM_MISTAKES_PATH),
    enabled,
  });
}

export function useNoteMistakeChange() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ kind, note }: { kind: string; note: string }) =>
      apiRequest<MistakeFix>(adminSession(), mistakeFixedPath(kind), {
        method: "POST",
        body: { note },
      }),
    onSuccess: () => void client.invalidateQueries({ queryKey: platformMistakesKey }),
  });
}

export const fleetFixesKey = ["admin", "ops", "call-mistakes", "fixes"] as const;

/** How many script fixes the fleet list shows (the server's default page). */
export const FLEET_FIXES_LIMIT = 100;

/** One more than is shown is asked for, so a full list says whether it is the whole. */
export function useFleetFixes(enabled = true): UseQueryResult<FleetFixes & { more: boolean }> {
  return useQuery({
    queryKey: fleetFixesKey,
    queryFn: async () => {
      const page = await apiRequest<FleetFixes>(
        adminSession(),
        `${FLEET_FIXES_PATH}?limit=${FLEET_FIXES_LIMIT + 1}`,
      );
      return {
        ...page,
        items: page.items.slice(0, FLEET_FIXES_LIMIT),
        more: page.items.length > FLEET_FIXES_LIMIT,
      };
    },
    enabled,
  });
}

export const fleetSpeechHealsKey = ["admin", "ops", "call-mistakes", "speech-heals"] as const;

/** One more than is shown is asked for, as for the script fixes. */
export function useFleetSpeechHeals(
  enabled = true,
): UseQueryResult<FleetSpeechHeals & { more: boolean }> {
  return useQuery({
    queryKey: fleetSpeechHealsKey,
    queryFn: async () => {
      const page = await apiRequest<FleetSpeechHeals>(
        adminSession(),
        `${FLEET_SPEECH_HEALS_PATH}?limit=${FLEET_FIXES_LIMIT + 1}`,
      );
      return {
        ...page,
        items: page.items.slice(0, FLEET_FIXES_LIMIT),
        more: page.items.length > FLEET_FIXES_LIMIT,
      };
    },
    enabled,
  });
}

/**
 * Undo puts the script from before our fix back live as a new version, so the list and every
 * read of the script (the header's main task and Put it live, the Script tab) are read again.
 */
export function useUndoMistakeFix(session: Session, agentId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (kind: string) =>
      apiRequest<MistakeUndo>(session, mistakeUndoPath(agentId, kind), { method: "POST" }),
    onSuccess: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: agentMistakesKey(session.orgSlug, agentId) }),
        invalidateScript(client, session, agentId),
      ]),
  });
}

/**
 * The client's words for each state: we fix these, the client never does. Each says only
 * what is true (D-970). Four are read off the agent's calls: "told" because the account's
 * first call showing a kind alerts our team (`call_mistake_new`) and a kind that comes back
 * alerts it again (`call_mistake_back`); "fixed" once enough calls in a row did not show it;
 * "earlier" where only calls from before the engine in use did, with no provider named. The
 * `script_*` ones are the healer's fix: made by Pip in the script of the line or campaign the
 * call was on (D-1038), a draft from before that for the owner to review (`waiting` while it is
 * still there), or, older still, live, put back or undone in the agent's own script (D-985). The `agent_*` ones
 * are a speech habit fixed in the agent's own call rules (D-1089): waiting for more calls,
 * about to be written, in and watched, held, or taken out because it did not hold.
 */
export function clientStateLine(
  state: MistakeState,
  fixedOn: string | null,
  cleanCalls = 0,
  waiting = true,
): string {
  if (state === "script_proposed" && !waiting) return "You looked at our fix";
  switch (state) {
    case "back":
      return "Gone for a while, then seen again · our team has been told";
    case "fixed":
      return `Not seen in the last ${callsWord(cleanCalls)}`;
    case "earlier":
      return "Seen before we changed how calls run · not seen since";
    case "script_fixing":
      return "Fixing it in your script";
    case "script_proposed":
      return "A fix is ready for you to review";
    case "no_job":
      return "Not on an Inbound line or campaign · no script to fix";
    case "script_live":
      return fixedOn ? `Fixed in your script on ${fixedOn} · watching the next calls` : "Fixed in your script · watching the next calls";
    case "script_fixed":
      return cleanCalls === 0 ? "Fixed in your script" : `Fixed in your script · not seen in ${callsWord(cleanCalls)}`;
    case "script_rolled_back":
      return "Came back · we put your script back";
    case "script_undone":
      return "You put your old script back";
    case "with_team":
      return "Our team is fixing this";
    case "agent_pending":
      return "Fixed in your agent if it happens again";
    case "agent_fixing":
      return "Fixing it in your agent";
    case "agent_watching":
      return fixedOn ? `Fixed on ${fixedOn} · watching calls` : "Fixed · watching calls";
    case "agent_fixed":
      return `Fixed in your agent · not seen in ${callsWord(cleanCalls)}`;
    case "agent_rolled_back":
      return "Came back · we undid our change";
    default:
      return "Not fixed yet · our team has been told";
  }
}

function callsWord(calls: number): string {
  return `${calls} ${calls === 1 ? "call" : "calls"}`;
}

/** The operator's words for a script fix's state and why it stopped (`FleetFixOut`). */
export const FIX_STATE_WORDS: Record<FleetFix["state"], string> = {
  fixing: "Being fixed",
  live: "Live, watching calls",
  fixed: "Fixed in the script",
  rolled_back: "Put back",
  needs_person: "With our team",
  proposed: "Draft for the owner",
};

export const FIX_ENDED_WORDS: Record<string, string> = {
  came_back: "the mistake came back",
  worse: "other mistakes rose",
  owner: "the owner pressed Undo",
  no_script_cause: "no line of the script causes it",
  waited_too_long: "waited too long for a chance",
  attempts_spent: "the fixes did not pass their check",
  script_changed: "the script changed after the fix",
  agent_gone: "the agent is gone",
  no_job: "the call was on no line or campaign",
};

/** The operator's words for where a rule against a speech habit stands (`FleetSpeechHealOut`). */
export function speechHealState(heal: FleetSpeechHeal): string {
  if (heal.state === "fixed") return "Held";
  if (heal.state === "rolled_back") return "Taken out";
  return heal.calls_watched === 0 ? "Waiting for calls" : "Watching calls";
}

/** What happened after it was added, in one sentence. */
export function speechHealStory(heal: FleetSpeechHeal): string {
  if (heal.state === "watching") {
    return heal.calls_watched === 0
      ? "No calls since it was added, so there is nothing to judge yet."
      : `${heal.calls_watched} of the ${callsWord(heal.calls_needed)} that decide it.`;
  }
  const after = callsWord(heal.calls_watched);
  if (heal.state === "fixed") return `The habit stopped. Judged on ${after}.`;
  return heal.ended_because === "worse"
    ? `Other mistakes rose, so it was taken out after ${after}.`
    : `The habit did not stop, so it was taken out after ${after}.`;
}

/** Where a mistake no call showed came from: the check of the live script (D-989). */
export const FOUND_IN_SCRIPT = "Found in your script before any call";

/** How the operator's board says what opened a script fix (`FleetFixOut.found_by`). */
export const FIX_FOUND_BY_WORDS: Record<FleetFix["found_by"], string> = {
  call: "Seen on a call",
  script_check: "Found in the script before any call",
};

type CallMistakeFix = CallMistake["fix"];

const CALL_MISTAKE_FIX_WORDS: Record<Exclude<CallMistakeFix, "told">, string> = {
  repaired: "Fixed in your script",
  repairing: "Fixing it in your script",
  in_script: "In your script",
  agent_repaired: "Fixed in your agent",
};

/**
 * What a list says beside a mistake on a call (`CallMistakeOut.fix`): the script it was spoken
 * from repaired of it since, being repaired now, or still causing it. Null for one no line of
 * a script causes (`told`, and an API older than this screen that sends no `fix`): that is how
 * the agent speaks, which the list says once for all of them (`AGENT_SPEECH_LINE`) rather than
 * beside each, because nine rows each ending "our team has been told" read as a broken product.
 */
export function callMistakeFix(fix: CallMistakeFix | undefined): {
  words: string;
  tone: "ok" | "neutral" | "warn";
} | null {
  if (fix === undefined || fix === "told") return null;
  return {
    words: CALL_MISTAKE_FIX_WORDS[fix],
    tone: fix === "repaired" || fix === "agent_repaired" ? "ok" : fix === "in_script" ? "warn" : "neutral",
  };
}

/** Said once under a list of mistakes when any of them is how the agent speaks (D-1091). */
export const AGENT_SPEECH_LINE = "Our team is fixing how the agent speaks.";

/** The same line once every one of them has a fix in (`FIXED_SPEECH_STATES`). */
export const AGENT_SPEECH_FIXED_LINE = "We fixed how the agent speaks.";

/** The line where only calls from before the engine in use showed how it spoke wrongly. */
export const AGENT_SPEECH_EARLIER_LINE = "Seen before we changed how calls run, and not since.";

/** Whether a call's mistake is how the agent speaks: no line of a script causes it. */
export function isAgentSpeech(fix: CallMistakeFix | undefined): boolean {
  return fix === undefined || fix === "told";
}

/**
 * The agent list's states that are ours, not the owner's (D-1091): a platform rule we fix,
 * fixed, or seen again after our fix, and a mistake on a call with no script to fix. The
 * owner's list says them in one line, with the full rows behind "Show all".
 */
export const AGENT_SPEECH_STATES: ReadonlySet<MistakeState> = new Set<MistakeState>([
  "fixing",
  "fixed",
  "back",
  "earlier",
  "with_team",
  "no_job",
  "agent_pending",
  "agent_fixing",
  "agent_watching",
  "agent_fixed",
  "agent_rolled_back",
]);

/** Of those, the ones with a fix in: a platform rule changed, or the agent's own call rules. */
export const FIXED_SPEECH_STATES: ReadonlySet<MistakeState> = new Set<MistakeState>([
  "fixed",
  "agent_watching",
  "agent_fixed",
]);

/** Of those, the ones with nothing to tell the owner beyond `AGENT_SPEECH_LINE`. */
export const WITH_OUR_TEAM_STATES: ReadonlySet<MistakeState> = new Set<MistakeState>([
  "fixing",
  "back",
  "with_team",
  "no_job",
]);

/**
 * What "Fix in script" writes in Pip's ask box for a mistake a line of the call's script still
 * causes. Names the line or campaign and the mistake, never the caller.
 */
export function fixInScriptPrompt(
  script: { kind: "campaign" | "inbound_line"; name: string },
  label: string,
): string {
  const where = script.kind === "campaign" ? "campaign" : "inbound line";
  const what = label.charAt(0).toLowerCase() + label.slice(1);
  return (
    `Fix the script of my ${where} "${script.name}": on a call the agent ${what}. ` +
    "Change the line that causes it."
  );
}

export function callsLine(calls: number, windowDays: number): string {
  return `${calls} ${calls === 1 ? "call" : "calls"} in ${windowDays} days`;
}
