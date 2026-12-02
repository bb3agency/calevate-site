/**
 * HOW A LEAD IS NAMED ON SCREEN — the words for its source, its stage's provenance and its
 * call count, and which name to show. React-free, so the leads table, the phone list and
 * the lead's own page read a lead the same way and a test drives it without a render.
 */

import { formatIST, formatPhone } from "@/components/ui";
import type { Lead } from "@/lib/api/leads";
import { plainWords, wordsFor } from "@/lib/plainWords";

/** Where a lead came from, in the owner's words (first-call review, F-7). */
const SOURCE_LABELS: Record<Lead["source"], string> = {
  inbound_call: "Incoming call",
  outbound_call: "Outgoing call",
  test_call: "Test call",
  campaign: "Campaign",
  webhook: "Website form",
  manual: "Import",
};

/** An unknown source is shown as it came rather than dropped (`lookup`). */
export function sourceLabel(source: string): string {
  return wordsFor(SOURCE_LABELS, source);
}

/** The name a lead goes by: its name, or its number when nobody has given one. */
export function leadTitle(lead: Pick<Lead, "name" | "phone_e164">): string {
  return lead.name?.trim() || formatPhone(lead.phone_e164);
}

/** "Called 3 times" for a lead that has called more than once; nothing otherwise. */
export function calledTimes(callCount: number): string | null {
  return callCount > 1 ? `Called ${callCount.toLocaleString("en-IN")} times` : null;
}

/**
 * Who put the lead in its stage. The rules after a call never move a stage backwards and
 * never over a person's choice, so an owner needs to see which of the two they are
 * looking at before they trust it.
 */
export function stageSetBy(setBy: Lead["status_set_by"]): string {
  return setBy === "person" ? "Set by your team" : "Set after a call";
}

/**
 * What happens next for a lead: the soonest live call back when there is one, otherwise
 * the next step its last call suggested.
 */
export function leadNextStep(lead: Pick<Lead, "next_callback_at" | "next_step">): string | null {
  if (lead.next_callback_at) return `Call back ${formatIST(lead.next_callback_at)}`;
  return lead.next_step?.trim() || null;
}

/**
 * The columns a lead list shows before anyone chooses: who, what they want, what is next,
 * what the last call came to, and the stage. Business fields and the rest wait in the
 * column chooser. `need` is the core field `calevate_shared.lead_fields.NEED_KEY` names
 * (served as `LeadFieldsOut.need_key`).
 */
export const DEFAULT_LEAD_COLUMNS: readonly string[] = ["name", "need", "next_step", "last_call", "status"];

/** A captured value as words, or `null` when the caller did not say it ("Not said"). */
export function capturedValue(field: { value?: unknown; type?: string }): string | null {
  const { value } = field;
  if (value === null || value === undefined || value === "") return null;
  if (typeof value === "boolean") return value ? "Yes" : "No";
  // A choice stored in its key form ("site_visit") is read as words (L3-11); a choice
  // written as words is shown as written.
  if (field.type === "enum" && typeof value === "string" && /^[a-z0-9]+(_[a-z0-9]+)+$/.test(value)) {
    return plainWords(value);
  }
  if (Array.isArray(value)) return value.length ? value.map(String).join(", ") : null;
  if (typeof value === "object") return objectWords(value as Record<string, unknown>);
  return String(value);
}

/** A detail captured as several parts ("Date: 4 Dec · Time: 5 pm"), never as JSON. */
function objectWords(value: Record<string, unknown>): string | null {
  const parts = Object.entries(value)
    .filter(([, part]) => part !== null && part !== undefined && part !== "")
    .map(([key, part]) => `${plainWords(key)}: ${capturedValue({ value: part }) ?? ""}`);
  return parts.length ? parts.join(" · ") : null;
}

/**
 * What the caller asked for in a choice detail when none of its choices fitted (D-889), in
 * quotes because they are the caller's words, not a choice; `null` when there is none.
 */
export function unlistedWords(field: { value?: unknown; unlisted?: string | null }): string | null {
  if (capturedValue(field) !== null || !field.unlisted) return null;
  return `“${field.unlisted}”`;
}

/**
 * Whether a detail with no value belongs under "Not mentioned": one the call's job asks
 * for (its "What it notes", D-1028) that nobody gave. The core details (name, what they
 * want, a call-back time, another number, notes) are noted when the person happens to say
 * them; no script asks for them, so on a call that never came to them their absence is not
 * a gap (23 Nov 2026 call review).
 */
export function expectedButUnsaid(field: { core: boolean; current: boolean }, said: string | null): boolean {
  return field.current && !field.core && said === null;
}

/** The note beside an unlisted answer. */
export const UNLISTED_NOTE = "Not one of the choices";
