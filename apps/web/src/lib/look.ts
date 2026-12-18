"use client";

import { usePathname } from "next/navigation";

/**
 * WHICH LOOK A ROUTE WEARS (D-1129). The WHYB look is opt-in per route, so screens convert one
 * at a time; a route that is not listed renders exactly as it did before.
 *
 * The answer is a function of the path alone. `LookMarker` puts it in the document and
 * `look.css` reads it from there; components whose MARKUP differs call `useLook`.
 */
export type Look = "whyb";

export type LookRoute = {
  /** `/c/<any>/calls` is written with a `*` for the slug: one `*` stands for one path segment. Covers the pages under it too. */
  path: string;
  /** This page only, not the pages under it. */
  exact?: boolean;
};

/** Screens converted so far. Add a line here when a screen is finished (HOW-TO-CONVERT.md). */
const CONVERTED: readonly LookRoute[] = [
  { path: "/c", exact: true },
  { path: "/c/*", exact: true },
  { path: "/c/*/agents", exact: true },
  { path: "/c/*/agents/*", exact: true },
  { path: "/c/*/ai-assist" },
  { path: "/c/*/assistant" },
  { path: "/c/*/knowledge" },
  { path: "/c/*/attention" },
  { path: "/c/*/callbacks" },
  { path: "/c/*/calls" },
  { path: "/c/*/follow-ups" },
  { path: "/c/*/inbound" },
  { path: "/c/*/make-a-call" },
  { path: "/c/*/leads" },
  { path: "/c/*/lead-sources" },
  { path: "/c/*/phone-number" },
  { path: "/c/*/agents/first" },
  { path: "/c/*/go-live" },
  { path: "/c/*/help" },
  { path: "/c/*/improve" },
  { path: "/c/*/performance" },
  { path: "/c/*/quality" },
  { path: "/c/*/breach-playbook" },
  { path: "/c/*/settings/call-notices" },
  { path: "/c/*/settings/models" },
  { path: "/c/*/settings/line-protection" },
  { path: "/c/*/settings/team" },
  { path: "/c/*/messaging-consent" },
  { path: "/c/*/caller-notice" },
  { path: "/c/*/do-not-call" },
  { path: "/c/*/data-rights" },
  { path: "/c/*/agreements" },
  { path: "/c/*/settings/alerts" },
  { path: "/c/*/settings/business" },
  { path: "/c/*/integrations" },
  { path: "/c/*/verify-business" },
  { path: "/c/*/billing" },
  { path: "/c/*/settings/lead-details" },
  { path: "/admin/tenants/*/agents", exact: true },
  { path: "/admin/tenants/*/activity" },
  { path: "/admin/tenants/*/readiness" },
  { path: "/admin", exact: true },
  { path: "/admin/new" },
  { path: "/admin/view-as" },
  { path: "/admin/tenants/*", exact: true },
  { path: "/admin/tenants/*/members" },
  { path: "/admin/tenants/*/dnd-scrub" },
  { path: "/admin/tenants/*/profile" },
  { path: "/admin/tenants/*/feature-flags" },
  { path: "/admin/tenants/*/lifecycle" },
  { path: "/admin/tenants/*/closure" },
  { path: "/admin/tenants/*/invoice" },
  { path: "/admin/tenants/*/spend" },
  { path: "/admin/tenants/*/commercials" },
  { path: "/admin/tenants/*/credits" },
  { path: "/admin/tenants/*/lead-details" },
  { path: "/admin/tenants/*/call-handling" },
  { path: "/admin/tenants/*/llm-model" },
  { path: "/admin/tenants/*/numbers" },
  { path: "/admin/tenants/*/kyc" },
  { path: "/admin/ops/kit" },
  { path: "/admin/health" },
  { path: "/admin/holds" },
  { path: "/admin/kyc-reviews" },
  { path: "/", exact: true },
  { path: "/pricing" },
  { path: "/roi" },
  { path: "/solutions" },
  { path: "/industries" },
  { path: "/why-whyb-voice" },
  { path: "/security" },
  { path: "/resources" },
  { path: "/partners" },
  { path: "/trust" },
  { path: "/at-a-glance" },
  { path: "/developers" },
  { path: "/telugu" },
  { path: "/business-types" },
  { path: "/jobs" },
  { path: "/compare" },
  { path: "/status" },
  { path: "/legal" },
  { path: "/signup" },
  { path: "/auth" },
  { path: "/invite" },
  { path: "/oauth" },
  { path: "/admin/ops/reply-speed" },
  { path: "/admin/call-complaints" },
  { path: "/admin/calling-numbers" },
  { path: "/admin/announcements" },
  { path: "/admin/ops/alerts" },
  { path: "/admin/ops/pip-quality" },
  { path: "/admin/ops/voice-comparison" },
  { path: "/admin/ops/whatsapp" },
  { path: "/admin/ops/call-words" },
  { path: "/admin/ops/call-lines" },
  { path: "/admin/ops/call-mistakes" },
  { path: "/admin/ops/reply-times" },
  { path: "/admin/qa-sampling", exact: true },
  { path: "/admin/qa-sampling/*" },
  { path: "/admin/spend" },
  { path: "/admin/operators" },
  { path: "/admin/ops/dnc" },
  { path: "/admin/ops/maintenance" },
  { path: "/admin/ops/healer" },
  { path: "/admin/payments" },
  { path: "/admin/ops/spoken-style" },
  { path: "/admin/assistant" },
  { path: "/admin/new-numbers" },
  { path: "/admin/ops/config" },
  { path: "/admin/ops/engine" },
  { path: "/admin/ops/voices" },
  { path: "/admin/ops", exact: true },
];

/** Never converted (founder, 14 Dec 2026: campaigns stay exactly as they are). Wins over any entry above. */
const LEFT_ALONE: readonly LookRoute[] = [{ path: "/c/*/campaigns" }, { path: "/admin/tenants/*/campaigns" }];

/** The kit on one page (`app/look-kit`), which answers 404 outside development. */
const DEVELOPMENT_ONLY: readonly LookRoute[] = process.env.NODE_ENV === "development" ? [{ path: "/look-kit" }] : [];

const segments = (path: string) => path.split("/").filter(Boolean);

// Segment by segment, never `includes("/campaigns")`: `/jobs/campaigns` is a public page, and an
// account may be called "campaigns".
function covers(route: LookRoute, path: string[]): boolean {
  const want = segments(route.path);
  if (route.exact ? want.length !== path.length : want.length > path.length) return false;
  return want.every((part, i) => part === "*" || part === path[i]);
}

/** Exported for tests: the rule, against any list. */
export function lookIn(routes: readonly LookRoute[], pathname: string | null | undefined): Look | undefined {
  const path = segments(pathname ?? "");
  if (LEFT_ALONE.some((route) => covers(route, path))) return undefined;
  return routes.some((route) => covers(route, path)) ? "whyb" : undefined;
}

export function lookFor(pathname: string | null | undefined): Look | undefined {
  return lookIn([...CONVERTED, ...DEVELOPMENT_ONLY], pathname);
}

export function useLook(): Look | undefined {
  return lookFor(usePathname());
}
