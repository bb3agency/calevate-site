"use client";

import Link from "next/link";

import { configHref } from "@/app/admin/ops/config/configSections";
import { SECONDARY_BUTTON_SM } from "@/components/ui";
import type { HealerActionTarget, HealerIncident } from "@/lib/api/opsHealer";
import { viewAsHref } from "@/lib/api/session";

/** What an action is about: the client, agent and line or campaign it opens. */
type About = Partial<Pick<HealerIncident, "client" | "agent_id" | "place">>;

/**
 * Where the one main button goes (`healer/board.Action`), or null where what it opens is not
 * known. `view` says it opens the client's console, through the view-as start page.
 */
export function actionHref(action: HealerActionTarget, about: About): { href: string; view: boolean } | null {
  const admin = (href: string) => ({ href, view: false });
  const slug = about.client?.slug;
  const view = (path: string) => (slug ? { href: viewAsHref(slug, path), view: true } : null);
  switch (action.kind) {
    case "open_script":
      return about.place
        ? view(`/${about.place.kind === "campaign" ? "campaigns" : "inbound"}/${about.place.id}`)
        : null;
    case "open_agent":
      return about.agent_id ? view(`/agents/${about.agent_id}`) : null;
    case "open_client_ai":
      return view("/ai-assist");
    case "open_mistakes":
      return admin(`/admin/ops/call-mistakes${action.target ? `#${action.target}` : ""}`);
    case "open_jobs":
      return admin("/admin/ops#stuck");
    case "open_engine":
      return admin(`/admin/ops/engine${action.target ? `/${action.target}` : ""}`);
    case "open_voices":
      return admin("/admin/ops/voices");
    case "open_credential":
      return admin(configHref("credentials", action.target ? { credential: action.target } : undefined));
    case "open_setting":
      return admin(configHref("healer", action.target ? { setting: action.target } : undefined));
    case "close":
      return null;
  }
}

export function ActionLink({ action, about }: { action: HealerActionTarget; about: About }) {
  const to = actionHref(action, about);
  if (!to) return null;
  // The view-as start page hands over to the client console, so it is a whole page load.
  return to.view ? (
    <a href={to.href} className={SECONDARY_BUTTON_SM}>
      {action.label}
    </a>
  ) : (
    <Link href={to.href} className={SECONDARY_BUTTON_SM}>
      {action.label}
    </Link>
  );
}
