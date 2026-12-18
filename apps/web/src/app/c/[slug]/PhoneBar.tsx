"use client";

/**
 * THE PHONE BAR (W12.5): under 768px, the four things an owner opens on a phone and the
 * rest of the menu, at the bottom where the thumb is (navigation-patterns: a tab bar of
 * three to five destinations). It sits in the shell's column under the scrolling page
 * rather than over it, so it never covers content or Pip's panel, and pads itself by the
 * home-indicator inset (`env(safe-area-inset-bottom)`).
 *
 * Pip opens the same panel as the header's launcher (`openAssistant`); More opens the
 * sidebar drawer, which holds every other screen.
 */

import Link from "next/link";
import { usePathname } from "next/navigation";
import { LayoutDashboard, Menu as MenuIcon, PhoneCall, Users } from "lucide-react";
import type { ComponentType } from "react";

import { PipIcon } from "@/components/illustration/pip";
import { useClientRealm } from "@/lib/api/session";
import { ACCOUNT_TOUR_ATTR, type AccountTourId } from "@/lib/accountTour";
import { useLeadNouns } from "@/lib/businessCapabilities";
import { useLook } from "@/lib/look";
import { ASSISTANT_NAME } from "@/lib/copilot/assistantName";
import { openAssistant } from "@/lib/copilot/launcher";

const TAB =
  "press flex min-h-14 flex-1 flex-col items-center justify-center gap-0.5 px-1 text-[11px] font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-brand";

type Tab = { path: string; label: string; icon: ComponentType<{ className?: string }>; tour?: AccountTourId };

/** Is `pathname` this tab's screen? Home only on the dashboard itself. */
export function phoneTabActive(pathname: string, slug: string, path: string): boolean {
  const target = `/c/${slug}${path}`;
  return path === "" ? pathname === target : pathname === target || pathname.startsWith(`${target}/`);
}

export function PhoneBar({ slug, onMore }: { slug: string; onMore: () => void }) {
  const pathname = usePathname();
  const { href } = useClientRealm();
  const nouns = useLeadNouns();
  const chosen = useLook() ? "text-brand-strong" : "text-ink";
  const tabs: Tab[] = [
    { path: "", label: "Home", icon: LayoutDashboard, tour: "dashboard" },
    { path: "/leads", label: nouns.Leads, icon: Users, tour: "leads" },
    { path: "/calls", label: "Calls", icon: PhoneCall },
  ];
  return (
    <nav
      aria-label="Quick links"
      className="flex shrink-0 border-t border-line bg-surface pb-[env(safe-area-inset-bottom,0px)] md:hidden"
    >
      {tabs.map((tab) => {
        const active = phoneTabActive(pathname, slug, tab.path);
        const Icon = tab.icon;
        return (
          <Link
            key={tab.path}
            href={href(`/c/${slug}${tab.path}`)}
            {...(tab.tour ? { [ACCOUNT_TOUR_ATTR]: tab.tour } : {})}
            className={`${TAB} ${active ? `font-semibold ${chosen}` : "text-ink-muted"}`}
          >
            <Icon aria-hidden className={`h-5 w-5 ${active ? chosen : "text-ink-faint"}`} />
            {tab.label}
            {/* Not `aria-current`: the sidebar's row is the page's one "you are here", and
                two would contradict each other wherever both are in the tree. */}
            {active ? <span className="sr-only"> (this page)</span> : null}
          </Link>
        );
      })}
      <button type="button" onClick={() => openAssistant()} className={`${TAB} text-ink-muted`}>
        <PipIcon className="h-5 w-5" />
        {ASSISTANT_NAME}
      </button>
      <button type="button" onClick={onMore} aria-label="More: open the menu" className={`${TAB} text-ink-muted`}>
        <MenuIcon aria-hidden className="h-5 w-5 text-ink-faint" />
        More
      </button>
    </nav>
  );
}
