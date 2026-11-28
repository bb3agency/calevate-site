/**
 * "Show me around" for the whole account (W12.4): four steps, started by the owner from the
 * Help menu, under the agent tour's rules (`agents/[agentId]/tour/tourModel.ts`): never
 * opens by itself, under five steps, never moves to another screen.
 *
 * Each step points at a navigation entry marked `data-tour-account="<id>"`. The sidebar and
 * the phone bar both carry the marks, and the first one that is laid out answers, so on a
 * phone the step points at the phone bar, or is a sheet with nothing ringed when the entry
 * is in the closed menu.
 */

import type { AnyTourStep } from "@/app/c/[slug]/agents/[agentId]/tour/tourModel";

export type AccountTourId = "dashboard" | "agents" | "leads" | "credits";

export const ACCOUNT_TOUR_ATTR = "data-tour-account";

/** The navigation path (under `/c/<slug>`) each step's entry opens. */
export const ACCOUNT_TOUR_PATHS: Readonly<Record<AccountTourId, string>> = {
  dashboard: "",
  agents: "/agents",
  leads: "/leads",
  credits: "/billing",
};

/** The step a navigation entry stands for, by its path under `/c/<slug>`, if any. */
export function accountTourIdOf(path: string): AccountTourId | undefined {
  return (Object.keys(ACCOUNT_TOUR_PATHS) as AccountTourId[]).find((id) => ACCOUNT_TOUR_PATHS[id] === path);
}

function visibleMark(id: AccountTourId) {
  return (doc: Document): HTMLElement | null => {
    const marks = Array.from(doc.querySelectorAll<HTMLElement>(`[${ACCOUNT_TOUR_ATTR}="${id}"]`));
    return (
      marks.find((mark) => {
        const box = mark.getBoundingClientRect();
        return box.width > 0 && box.height > 0;
      }) ?? null
    );
  };
}

export const ACCOUNT_TOUR_STEPS: readonly AnyTourStep[] = [
  { id: "dashboard", title: "How today went", body: "Calls, new leads and credit, at a glance.", target: visibleMark("dashboard") },
  { id: "agents", title: "Who works for you", body: "Each agent's words, voice and calls.", target: visibleMark("agents") },
  { id: "leads", title: "Who to call back", body: "Everyone your agents spoke to, newest first.", target: visibleMark("leads") },
  { id: "credits", title: "Credits", body: "What is left, and where to add more.", target: visibleMark("credits") },
];
