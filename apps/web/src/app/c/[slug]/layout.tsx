"use client";

import { use, useState } from "react";

import { Providers } from "@/app/providers";
import { ToastProvider } from "@/components/arc/toast";
import { ClientLiveUpdates } from "@/components/live/LiveUpdates";
import { LookMarker } from "@/components/lookMarker";
import { MaintenanceBanner, MaintenanceGate } from "@/components/maintenance";
import { OfflineBanner } from "@/components/offline";
import { PaperworkProvider } from "@/components/paperwork/PaperworkDialog";
import { PhoneServiceBanner } from "@/components/phoneService";
import { MAIN_CONTENT_ID, SHELL_MAIN_CLASS, SHELL_RAIL_CLASS, SkipLink } from "@/components/ui";
import { ClientRealmProvider } from "@/lib/api/session";

import { ClientAnnouncements } from "./ClientAnnouncements";
import { ClientAgentRoster, ClientPageTop } from "./ClientPageTop";
import { ClientShellFallback } from "./ClientShellFallback";
import { ClientSidebar } from "./ClientSidebar";
import { ClientTopHeader, CreditStrip } from "./ClientTopHeader";
import { PhoneBar } from "./PhoneBar";
import { TrialBanner } from "./TrialBanner";
import { ViewAsBanner } from "./ViewAsBanner";
import { WrongAccountRedirect } from "./WrongAccountRedirect";

/**
 * The client console's app shell.
 *
 * Every route under `/c/<slug>` renders inside it, so the things it gets wrong, it
 * gets wrong twenty times. Two of those are worth naming here because they are easy
 * to reintroduce: the nav is ONE list that both the sidebar and the page title read
 * (a second copy is how a renamed screen keeps its old title in the header), and
 * every destination in it is a route that exists — a nav entry pointing at a 404 is
 * the frontend's version of the half-wired feature `scripts/check_wiring.py` refuses
 * on the backend.
 *
 * The pieces live beside it by subject: the sidebar (`ClientSidebar.tsx`), the top bar
 * with its counters and the assistant (`ClientTopHeader.tsx`) and the operator banner
 * (`ViewAsBanner.tsx`). A layout module may export only Next's conventions, so they
 * cannot live in this file as exports.
 */

export default function ClientRealmLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ slug: string }>;
}) {
  const { slug } = use(params);
  const [isMobileOpen, setIsMobileOpen] = useState(false);

  return (
    <Providers>
      <LookMarker />
      {/* `ToastProvider` app-wide for this realm, so `useToast()` works on any screen the
          shell renders. Its notifications region is `fixed` (bottom-right, top on a phone), renders AFTER the
          shell subtree and is `pointer-events-none` with an empty `aria-live` polite region
          until a toast is fired — so it adds no landmark the a11y sweep flags, no focusable
          element ahead of `SkipLink`, and nothing to the DOM the "you are here" checks read.
          It wraps the shell (rather than sitting inside the scrolling `<main>`) so a toast
          survives navigation between screens and is not clipped by the shell's overflow. */}
      <ToastProvider>
        {/* `data-app-shell` is what `globals.css` scopes its `overflow: hidden` pin to.
            The document scrolls by default; a shell that clips its own content is the only
            thing that needs the document to stop. */}
        <div data-app-shell className="fixed inset-0 flex overflow-hidden bg-app font-sans">
          {/* FIRST focusable thing in the shell, and outside `ClientRealmProvider` on
              purpose: the sidebar is 21 links, and a reader must be able to bypass them
              even while the session is still resolving and the fallback skeleton is what
              is on screen (WCAG 2.4.1, Level A). */}
          <SkipLink />
          <ClientRealmProvider
            slug={slug}
            // The frame (sidebar, top bar, page name) while the session is checked, with the
            // skeleton only where the page goes; its `<main>` carries the skip link's id.
            fallback={<ClientShellFallback slug={slug} />}
          >
            {/* Every feed on every screen refetches when the change stream says it moved
                (D-774). Inside the realm provider, so it uses this tab's session. */}
            <ClientLiveUpdates />
            {/* A refusal for paperwork opens its acceptance in place, on any screen. */}
            <ClientAgentRoster>
            <PaperworkProvider>
            <WrongAccountRedirect slug={slug} />
            <ClientSidebar slug={slug} isMobileOpen={isMobileOpen} onClose={() => setIsMobileOpen(false)} />
            <div className="flex flex-1 flex-col overflow-hidden">
              {/* ABOVE the view-as banner and the header, because it is a statement about
                  the whole window rather than about this screen — and it renders nothing at
                  all while online, so a connected user pays no DOM for it. */}
              <OfflineBanner />
              {/* BELOW the offline strip and above everything else, for the same reason
                  that one is where it is: it is a statement about the whole window rather
                  than about this screen. It renders nothing at all when no window is
                  scheduled, which is every ordinary day. */}
              <MaintenanceBanner />
              {/* While the phone service is not answering, from the platform's own health
                  read; nothing at all otherwise. */}
              <PhoneServiceBanner />
              <ViewAsBanner slug={slug} />
              {/* What we have told every client (or this one): one strip, the most urgent,
                  until it is dismissed or ends. Nothing renders when there is none. */}
              <ClientAnnouncements slug={slug} />
              {/* The trial, only when it needs acting on (its last day, its free minutes
                  nearly gone, or ended unpaid); on an ordinary trial day the chip in the top
                  bar carries it. Renders nothing otherwise. */}
              <TrialBanner />
              <ClientTopHeader slug={slug} onMenuToggle={() => setIsMobileOpen(true)} />
              {/* Phones only: the bar has no room for the credit chip there. */}
              <CreditStrip slug={slug} />
              {/* `tabIndex={-1}` is what makes `SkipLink` actually skip: following a
                  fragment scrolls to the target but only MOVES FOCUS if the target is
                  focusable, so without it the next Tab resumes inside the navigation the
                  reader just asked to leave. */}
              <main
                id={MAIN_CONTENT_ID}
                tabIndex={-1}
                className={SHELL_MAIN_CLASS}
              >
                {/* THE DOOR. Inside the shell, so a locked-out client sees their own
                    console with a message in it rather than a bare error page — and
                    wrapping `children` rather than the layout, so the sidebar, the header
                    and the skip link all survive the window. It renders `children`
                    untouched unless the platform has actually refused us with a
                    maintenance 503. */}
                <div className={SHELL_RAIL_CLASS}>
                  <ClientPageTop slug={slug}>
                    <MaintenanceGate>{children}</MaintenanceGate>
                  </ClientPageTop>
                </div>
              </main>
              {/* Under 768px: Home, Leads, Calls, Pip and the menu (W12.5). */}
              <PhoneBar slug={slug} onMore={() => setIsMobileOpen(true)} />
            </div>
            </PaperworkProvider>
            </ClientAgentRoster>
          </ClientRealmProvider>
        </div>
      </ToastProvider>
    </Providers>
  );
}
