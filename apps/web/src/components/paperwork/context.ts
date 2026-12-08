"use client";

import { createContext, useContext } from "react";

import { ApiProblem } from "@/lib/api/client";
import { lookup } from "@/lib/lookup";

/**
 * Which paperwork a refusal asks for, read from the refusal itself.
 *
 * The rule names are the server's (`legal/service.AGREEMENTS_RULE`,
 * `compliance/outbound_pledge`, `compliance/autodialer`) and stable; a refusal arrives in one
 * of three shapes, all handled here so no screen parses one itself:
 *
 * - a problem whose code is the rule (publishing, a refused dial);
 * - `campaign_launch_blocked`, which lists each rule under `fields[].rule`;
 * - an answer `{status: "blocked", blocked_rule}` (a test call, a one-off call), since the
 *   dial gate's refusal of a call is an answer, not an error.
 */
export type PaperworkKind = "agreements" | "pledge" | "numbers";

const KIND_OF_RULE: Readonly<Record<string, PaperworkKind>> = {
  agreements_not_accepted: "agreements",
  outbound_pledge_missing: "pledge",
  outbound_pledge_outdated: "pledge",
  a2p_declaration_missing: "numbers",
  a2p_number_undeclared: "numbers",
};

/** The order the dialog asks them in, which is the order the dial gate asks them. */
const ORDER: readonly PaperworkKind[] = ["pledge", "agreements", "numbers"];

function rulesOf(source: unknown): string[] {
  if (typeof source === "string") return [source];
  if (source instanceof ApiProblem) {
    if (source.code === "campaign_launch_blocked") return (source.fields ?? []).map((f) => f.rule);
    return [source.code];
  }
  if (source !== null && typeof source === "object") {
    const answer = source as { status?: unknown; blocked_rule?: unknown };
    if (answer.status === "blocked" && typeof answer.blocked_rule === "string") return [answer.blocked_rule];
  }
  return [];
}

/** The paperwork a refusal asks for, in the dialog's order; empty for any other refusal. */
export function paperworkKinds(source: unknown): PaperworkKind[] {
  const found = new Set(rulesOf(source).map((rule) => lookup(KIND_OF_RULE, rule)));
  return ORDER.filter((kind) => found.has(kind));
}

/**
 * Offer the paperwork a refusal asks for, in place. `retry` runs the refused action again once
 * it is accepted. True when the refusal was one the dialog handles (it is then open), so the
 * caller says nothing more about it.
 */
export type PaperworkOffer = (source: unknown, retry?: () => void) => boolean;

export const PaperworkContext = createContext<PaperworkOffer | null>(null);

const NOT_OFFERED: PaperworkOffer = () => false;

/** The client realm's offer; outside it (the admin console) nothing is offered. */
export function usePaperwork(): PaperworkOffer {
  return useContext(PaperworkContext) ?? NOT_OFFERED;
}
