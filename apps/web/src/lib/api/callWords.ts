/**
 * Ops > How agents speak, Advanced (G-C2): the founder edits the words the call checks listen for.
 *
 *   GET /v1/ops/call-words        every word list, what is in force and what ships
 *   GET /v1/ops/call-words/{key}  one list and its history
 *   PUT /v1/ops/call-words/{key}  save it, or put the shipped list back (step-up)
 *
 * A save reaches every check within a minute, so it carries the `X-Confirm-Action` string
 * the server names in each entry's `confirmation`.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { adminSession, confirmedAdminRequest } from "./admin";
import { apiRequest } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type CallWordsList = Schemas["CallWordsOut"];
export type CallWord = Schemas["CallWordOut"];
export type CallWordDetail = Schemas["CallWordDetailOut"];
export type CallWordValue = CallWord["value"];

export const CALL_WORDS_PATH = "/v1/ops/call-words";

/** Not org-scoped: the lists belong to the platform. */
export const callWordsKeys = {
  all: ["admin", "ops", "call-words"] as const,
  entry: (key: string) => ["admin", "ops", "call-words", key] as const,
};

export function useCallWords(enabled = true) {
  return useQuery({
    queryKey: callWordsKeys.all,
    queryFn: () => apiRequest<CallWordsList>(adminSession(), CALL_WORDS_PATH),
    enabled,
  });
}

export function useCallWord(key: string | null, enabled = true) {
  return useQuery({
    queryKey: callWordsKeys.entry(key ?? ""),
    queryFn: () =>
      apiRequest<CallWordDetail>(adminSession(), `${CALL_WORDS_PATH}/${encodeURIComponent(key ?? "")}`),
    enabled: enabled && key !== null,
  });
}

export interface CallWordChange {
  key: string;
  /** The whole list in its shipped shape; null puts the shipped list back. */
  value: CallWordValue | null;
  note: string;
  /** The server's own `confirmation`, echoed back. */
  confirmation: string;
}

export function useChangeCallWord() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ key, value, note, confirmation }: CallWordChange) =>
      confirmedAdminRequest<CallWordDetail>(
        `${CALL_WORDS_PATH}/${encodeURIComponent(key)}`,
        {
          method: "PUT",
          body: { value, note: note.trim() ? note.trim() : null },
          confirmAction: confirmation,
        },
        "Changing the words the call checks listen for.",
      ),
    onSuccess: (detail) => {
      client.setQueryData(callWordsKeys.entry(detail.key), detail);
      void client.invalidateQueries({ queryKey: callWordsKeys.all, exact: true });
    },
  });
}

/**
 * The entry as the editor's one text box holds it: a pattern as it is, a list one word per
 * line, a table as JSON. `textToValue` is its inverse for the entry's shape.
 */
export function valueToText(shape: CallWord["shape"], value: CallWordValue): string {
  if (shape === "pattern") return typeof value === "string" ? value : "";
  if (shape === "list") return Array.isArray(value) ? value.join("\n") : "";
  return JSON.stringify(value, null, 2);
}

export type ParsedValue = { ok: true; value: CallWordValue } | { ok: false; reason: string };

export function textToValue(shape: CallWord["shape"], text: string): ParsedValue {
  if (shape === "pattern") return { ok: true, value: text.trim() };
  if (shape === "list") {
    // A blank line inside a list keeps its place (some lists are read by position); blank
    // lines at the end are only the editor's.
    const lines = text.split("\n").map((line) => line.trim());
    while (lines.length > 0 && lines[lines.length - 1] === "") lines.pop();
    return { ok: true, value: lines };
  }
  try {
    const parsed: unknown = JSON.parse(text);
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { ok: false, reason: "A table is written as { \"language\": … }." };
    }
    return { ok: true, value: Object.fromEntries(Object.entries(parsed)) };
  } catch {
    return { ok: false, reason: "This is not valid JSON. Check the quotes, commas and brackets." };
  }
}

/** Which part of the product reads a group of lists, in the founder's words. */
export const GROUP_LABELS: Readonly<Record<string, string>> = {
  turn_checks: "Mistakes on real calls",
  detection: "Questions to answer",
  call_language: "Language of a call summary",
  offline_extractor: "Reading details without the AI model",
  optout: "Do not call me again",
  opening_notices: "AI and recording notices",
  script_lint: "Script checks",
  script_shape: "Order and endings of a script",
  script_writer: "Writing a script",
  step_writer: "Writing one step",
  spoken_guard: "How a line is spoken",
  owner_words: "Reading what an owner asks for",
  owner_plan: "Reading an owner's steps",
  owner_plan_text: "Reading how an owner writes the steps",
  routing: "Where an answer is looked for",
  fix_guard: "What an automatic fix may never do",
  lead_fields: "Lead details every account has",
  field_suggestions: "Suggested lead details",
  moments: "Key moments of a call",
  step_truth: "Claims that a step was done",
  structured_text: "Reading a business's documents",
  compiled_facts: "Finding a fact",
  first_run_questions: "Setup on the first visit",
  call_rules: "Rules the agent keeps on a call",
  call_script: "Orders about how to end a reply",
  call_scorecard: "Scores of practice calls",
  campaign_script_ask: "Names of a campaign's steps",
  review_words: "Questions as detail names",
  script_builder: "Details every script already asks",
  script_plan: "Planning a script",
  script_structure: "Prices in a script",
  turn_taking: "When the caller has finished",
  carrier_routes: "When a hand-over call has ended",
  owner_plan_shapes: "Check-in calls and set-up steps",
  draft_checks: "Suggested lead details and outcomes",
  business_outcomes_draft: "Suggested outcomes",
  extraction: "Reading details from a call",
  reading_truth: "Claims in a call summary",
  insight_check: "Numbers in the weekly summary",
  redaction: "Numbers read aloud",
  query_terms: "Searching a business's knowledge",
  said_choice: "Choices a caller says",
  call_purpose: "Promotional words",
  business_copy: "Companies clients never read about",
  copilot_owner_words: "Companies Pip never names",
  teach_questions: "Setup questions",
  test_conversations: "Practice runs",
};
