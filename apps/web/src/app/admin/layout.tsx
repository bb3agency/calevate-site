"use client";

import { BuildStamp } from "@/components/UpdateWatcher";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useId, useRef, useState, type RefObject } from "react";
import { ChevronRight, Lock, Menu, ShieldCheck } from "lucide-react";

import { adminAccess, useAdminMe } from "@/app/admin/access";
import { ADMIN_NAV as NAV, type NavItem } from "@/app/admin/adminNav";
import { AdminCommandPalette } from "@/app/admin/AdminCommandPalette";
import { useNavFolds } from "@/app/admin/navFolds";
import { Providers } from "@/app/providers";
import { ToastProvider } from "@/components/arc/toast";
import { NavDrawer } from "@/components/navDrawer";
import {
  SIDEBAR_FOOTER_CLASS,
  SIDEBAR_IDENTITY_ROW_CLASS,
  SIDEBAR_ROW_CLASS,
  SidebarBrand,
  SidebarCollapsibleBlock,
  SidebarGroupBody,
  SidebarGroupHeading,
  SidebarLabel,
  sidebarFadeClass,
  sidebarNavClass,
  sidebarPanelClass,
  useSidebarCollapse,
} from "@/components/sidebarCollapse";
import { PageTopFrame } from "@/components/console/pageTop";
import { LookMarker } from "@/components/lookMarker";
import { AdminCopilotDock } from "@/components/admin/adminCopilotDock";
import { OfflineBanner } from "@/components/offline";
import { ADMIN_REALM_IDENTITY_CLASS } from "@/components/realmChrome";
import {
  MAIN_CONTENT_ID,
  NoticeBox,
  SHELL_MAIN_CLASS,
  SHELL_RAIL_CLASS,
  SkipLink,
} from "@/components/ui";
import { Why } from "@/components/why";
import { useHeldTenants, useTenant } from "@/lib/api/admin";
import { callLinesPagePath, useOpenCallLineRequests } from "@/lib/api/callLines";
import { useKycReviewQueue } from "@/lib/api/kycReview";
import { NotificationCenter } from "@/components/arc/notification-center";
import { ApiProblem } from "@/lib/api/client";
import { useLook } from "@/lib/look";
import { currentNavItem } from "@/lib/nav";
import { AdminIdleTimeoutModal } from "@/components/authn/adminIdleTimeoutModal";
import { SidebarSignOut } from "@/components/authn/sidebarSignOut";
import { StepUpPrompt } from "@/components/authn/stepUpPrompt";
import { AdminLiveUpdates } from "@/components/admin/adminLiveUpdates";
import { ViewAsGrantsOwner } from "@/components/admin/viewAsGrantsOwner";
import { adminAuthn, ADMIN_SIGN_IN_PATH } from "@/lib/authn/adminAuthn";
import {
  AdminSessionGate,
  AdminSessionProvider,
  useAdminSessionRow,
} from "@/lib/authn/adminSession";

/**
 * Admin realm shell — `admin.whybvoice.com`.
 *
 * A SEPARATE route group from `/c/[slug]` on purpose (TRD §11): different realm,
 * different `__Host-` session cookie, different navigation. ("Different Clerk
 * application" until D-177; the boundary is ours to keep now.) Nothing here imports the client
 * realm's session helpers — no `ClientRealmProvider`, no `useClientRealm`, no
 * `devSession` — so an admin token and a client token cannot be confused by a shared
 * code path. The one thing the two shells share is the design language, which is in
 * `globals.css` and `components/ui.tsx` and carries no session at all.
 *
 * It is built to feel like the client shell's SIBLING rather than its copy: the same
 * grouped sidebar, the same 72px sticky header, the same one-list-drives-the-title rule.
 * Three things are deliberately different, and each is a safety property rather than a
 * decoration:
 *
 * 1. **The medallion is `brand-strong`, not `brand`, and it is a shield.** An operator
 *    with cross-client reach must never be one glance away from believing they are
 *    inside a client's own dashboard — the same instinct behind D-22's impersonation
 *    banner, applied to the console they start from.
 * 2. **A persistent cross-client marker sits in the header**, at every route, saying
 *    what this session can see. The client shell's header carries the client's own
 *    notification bell; this one carries the fact that nothing here is one client.
 * 3. **There is no identity block naming a person.** See `IdentityFooter`.
 *
 * The previous shell was `min-h-full` inside a `body` that `globals.css` gives
 * `overflow: hidden` — so a long admin table could not be scrolled to the bottom at all.
 * The `fixed inset-0` shell the client realm already uses is what makes the main panel
 * own its own scrolling, which is why the migration is a fix and not only a repaint.
 */

/**
 * The nav entry this path belongs to — the ONE answer the header title and the sidebar
 * highlight both read.
 *
 * They used to be two rules four lines apart: the title by longest prefix and the
 * highlight (with it `aria-current="page"`) by exact match, so on `/admin/tenants/<id>`
 * and its seven children the header read "Clients" while the sidebar lit nothing. The
 * comment on `/admin/ops/dnc` above even relies on the longest-match rule in prose while
 * the highlight beside that title was computed by the other one.
 *
 * The rule itself is `lib/nav.currentNavItem`, not a local copy: Next's route-file typing
 * rejects any export from a `layout.tsx` that is not one of its own conventions
 * (`OmitWithTag` in `.next/types`), so a rule the client shell also needs cannot live
 * here. What stays here is only the fallback label, which is per-shell.
 */
function currentItem(pathname: string): NavItem | undefined {
  return currentNavItem(
    NAV.flatMap((group) => group.items),
    pathname,
  );
}

/**
 * An entry this session cannot use is SHOWN AND DEAD, never hidden — and the choice is
 * the console's existing doctrine rather than a preference.
 *
 * The client realm never hides a control the session may not use: `useWriteAccess` +
 * `RestrictionNote` disable it and print why (`lib/api/hooks.ts`), and `/c/[slug]/usage`
 * — a whole SCREEN a `staff` member may not read — keeps its nav entry and answers with a
 * sentence rather than vanishing from the sidebar. Three things make that the right
 * default here too:
 *
 * 1. **A console whose shape depends on the viewer cannot be talked about.** "Open
 *    Operations and halt outbound" is a sentence one operator says to another during an
 *    incident; an entry that is simply absent reads as a broken build, and the next move
 *    is a support ticket about missing navigation rather than a message to a superadmin.
 * 2. **Hiding buys no security.** The API is the enforcement (`requires()` on every
 *    route), the role table is in the repo, and the permission name is the most useful
 *    part of the refusal — it is what the operator has to ask for.
 * 3. **It is one mechanism, not two.** The controls INSIDE these screens are disabled
 *    with their reason; a nav that hid instead would mean the console answered the same
 *    question two different ways depending on where you asked it.
 *
 * The one case that must not be treated as a refusal is not knowing: see `adminAccess`,
 * where navigation deliberately fails OPEN.
 *
 * ## THE ONE EXCEPTION, AND IT IS ONE ENTRY
 *
 * `hideUnlessAllowed` makes an entry ABSENT rather than dead, and exactly one entry sets
 * it: Platform configuration. The founder asked for it in those terms when they drew the
 * tier boundary ("only super admin has access to ops config panel"), and the doctrine's
 * three reasons are weighed rather than waved past:
 *
 * 1. **"A console whose shape depends on the viewer cannot be talked about"** is the
 *    strongest of the three and it is the one that does not apply here. It has force
 *    where the refused person might be ASKED to open the screen, or has an access request
 *    to make — which is true of Operations ("open Operations and halt outbound") and true
 *    of Admin accounts ("open Admin accounts and add her"). It is not true of this one:
 *    the tier boundary puts this surface with ONE account by product decision, not by a
 *    grant somebody might make tomorrow, so no operator will ever be told to open it and
 *    none of them has anybody to ask. A permanently dead entry with a sentence under it
 *    is not information, it is furniture.
 * 2. **"Hiding buys no security"** — still true, and nothing here is claimed to. The API
 *    refuses every route on the screen, and typing the URL gets a normal admin the screen
 *    with three withheld cards and no requests fired. This is not a control.
 * 3. **"It is one mechanism, not two"** — this is the cost, stated rather than hidden.
 *    The console now answers "may I?" two ways in one list, and the flag exists so the
 *    exception is a declared property of ONE entry that a reviewer can see in the data
 *    rather than a branch somebody has to find in the rendering.
 *
 * WHICH SIDE OF THE UNKNOWN IT FALLS ON IS THE OPPOSITE, AND HAS TO BE. Every other
 * entry stays a live link while the identity read is in flight or after it failed, so an
 * unreadable identity cannot lock an operator out of the console (BACKEND-PATTERNS §6).
 * A hidden entry cannot use that rule: `refused` is false in both of those states, so
 * `!refused` would show this entry to every normal admin for the whole in-flight window
 * and permanently after a failed read — the opposite of what it is for. It renders on
 * `allowed` instead: absent until the server has said yes. The cost is one appearance on
 * first load, and it is bounded to this entry; the incident surface it sits under is
 * still shown unconditionally, so nothing about this decision can keep somebody from the
 * big red switch while `/v1/admin/me` is unwell.
 */
function Sidebar({
  isMobileOpen,
  onClose,
}: {
  isMobileOpen: boolean;
  onClose: () => void;
}) {
  const pathname = usePathname();
  const { isCollapsed, toggle } = useSidebarCollapse();
  // ONE identity read for the whole nav — `adminAccess` is a pure verdict on it, so the
  // number of entries can change without breaking the rules of hooks.
  const me = useAdminMe();
  // The SAME entry the header names — see `currentItem`. Identity comparison rather than
  // a second match: two computations cannot disagree if there is only one.
  const current = currentItem(pathname);
  const folds = useNavFolds();
  const navId = useId();
  const navRef = useRef<HTMLElement>(null);
  useCurrentRowInView(navRef, current?.href);

  const renderItem = (item: NavItem) => {
    const active = item === current;
    const Icon = item.icon;
    const access = adminAccess(me, item.permission, item.action);

    // The hidden entry, decided BEFORE the refusal branch and on the other boolean —
    // `allowed`, not `!refused`. See the doctrine above: an entry that must be absent for
    // everyone but its holder cannot render on a verdict that is false while we are still
    // asking.
    if (item.hideUnlessAllowed && !access.allowed) return null;

    // `refused`, not `!allowed`: while the identity read is in flight, and if it FAILED,
    // every entry stays a live link. Nothing appears or disappears under the pointer, and
    // an unreadable identity cannot lock an operator out of a console whose ops surface is
    // never load-shed for exactly that reason (BACKEND-PATTERNS §6).
    if (access.refused) {
      return (
        <div key={item.href}>
          <span
            aria-disabled="true"
            title={access.reason ?? item.label}
            className={`${SIDEBAR_ROW_CLASS} cursor-not-allowed text-ink-faint`}
          >
            <Icon className="h-4 w-4 shrink-0 text-ink-faint" />
            <SidebarLabel isCollapsed={isCollapsed}>{item.label}</SidebarLabel>
            <Lock
              aria-hidden
              className={`h-3.5 w-3.5 shrink-0 ${sidebarFadeClass(isCollapsed)}`}
            />
          </span>
          {/* Beside the dead entry, not only in a `title` a mouse has to discover: a
              greyed-out label with no sentence is indistinguishable from a broken build.

              Its height depends on how long the sentence is, so this is the one thing in
              the panel that cannot collapse by clipping to a known width — see
              `SidebarCollapsibleBlock`, which is where the grid `1fr -> 0fr` trick
              legitimately belongs. Unmounting it, which is what this was, dropped the
              sentence out of the accessibility tree AND changed the height of the whole
              nav in the frame the panel started sliding. */}
          {access.reason && (
            <SidebarCollapsibleBlock isCollapsed={isCollapsed}>
              <p className="px-4 pb-1 text-meta leading-snug text-ink-faint">
                {access.reason}
              </p>
            </SidebarCollapsibleBlock>
          )}
        </div>
      );
    }

    return (
      <Link
        key={item.href}
        href={item.href}
        onClick={onClose}
        title={isCollapsed ? item.label : undefined}
        aria-current={active ? "page" : undefined}
        // Geometry (padding, the 44px finger target, the clip that keeps a collapsing row
        // from pushing its icon off centre) is `SIDEBAR_ROW_CLASS`, shared with the client
        // shell so the two consoles' rows cannot drift apart or animate differently.
        className={`${SIDEBAR_ROW_CLASS} transition-colors ${
          active
            ? "bg-brand-soft text-brand-strong dark:bg-brand-strong/20 dark:text-brand-bright"
            : "text-ink-muted hover:bg-ink/[0.04] hover:text-ink"
        }`}
      >
        <Icon
          className={`h-4 w-4 shrink-0 ${active ? "text-brand" : "text-ink-faint"}`}
        />
        {/* MOUNTED IN BOTH STATES, faded and clipped rather than removed — see
            `components/sidebarCollapse.tsx`. */}
        <SidebarLabel isCollapsed={isCollapsed}>{item.label}</SidebarLabel>
      </Link>
    );
  };

  return (
    <NavDrawer
      isOpen={isMobileOpen}
      onClose={onClose}
      label="Admin navigation"
      // Width, the width TRANSITION, and the rule that the mobile drawer keeps a base
      // width of its own whatever `isCollapsed` holds — all one expression, shared with
      // the client shell. See `components/sidebarCollapse.tsx`.
      className={sidebarPanelClass(isCollapsed)}
    >
      {/* The realm's name is text, and on the collapsed rail it is faded and clipped
          rather than deleted: an operator on a screen reader must keep "Operator console"
          — the one string that says which of the two consoles they are in, on hostnames
          that 404 each other's tree (D-177/P7.3). The mark is decorative precisely
          because this text is always there to be read. */}
      <SidebarBrand
        isCollapsed={isCollapsed}
        onClose={onClose}
        onToggle={toggle}
        title="WHYB Voice admin"
        subtitle="Operator console"
      />

      <nav ref={navRef} className={sidebarNavClass}>
        {NAV.map((group, index) => {
          const { heading } = group;
          const holdsCurrent = current !== undefined && group.items.includes(current);
          // The current page's group stays open, so its highlight is never folded away. The
          // collapsed rail has no heading to press, so there every group's icons are shown.
          // A group this account may use nothing in starts folded: its entries and their
          // reasons are one press away rather than a column of refusals.
          const allRefused = group.items.every(
            (item) => adminAccess(me, item.permission, item.action).refused,
          );
          const open =
            heading === null ||
            holdsCurrent ||
            isCollapsed ||
            (folds.chosen(heading) ?? !(group.startsFolded || allRefused));
          const bodyId = `${navId}-group-${index}`;
          return (
            <div
              key={heading ?? "main"}
              className={open ? "mb-3" : "mb-1"}
              role={heading ? "group" : undefined}
              aria-label={heading ?? undefined}
            >
              {heading && (
                <SidebarGroupHeading
                  isCollapsed={isCollapsed}
                  toggle={
                    holdsCurrent
                      ? undefined
                      : { open, onToggle: () => folds.set(heading, !open), controls: bodyId }
                  }
                >
                  {heading}
                </SidebarGroupHeading>
              )}
              <SidebarGroupBody id={bodyId} open={open}>
                {group.items.map(renderItem)}
              </SidebarGroupBody>
            </div>
          );
        })}
      </nav>

      <IdentityFooter isCollapsed={isCollapsed} />
    </NavDrawer>
  );
}

/**
 * Brings the current page's row into the list when a deep link or the palette lands on one
 * below its edge. Moves the list's own `scrollTop` rather than calling `scrollIntoView`, which
 * would also scroll the page sideways to reach a drawer that is closed. Asked again once a group
 * that had to open for it has finished opening (200ms).
 */
function useCurrentRowInView(nav: RefObject<HTMLElement | null>, href: string | undefined) {
  useEffect(() => {
    const show = () => {
      const list = nav.current;
      const row = list?.querySelector('[aria-current="page"]');
      if (!list || !row) return;
      const box = list.getBoundingClientRect();
      const at = row.getBoundingClientRect();
      const margin = 8;
      if (at.bottom > box.bottom - margin) list.scrollTop += at.bottom - box.bottom + margin;
      else if (at.top < box.top) list.scrollTop -= box.top - at.top + margin;
    };
    show();
    const timer = setTimeout(show, 250);
    return () => clearTimeout(timer);
  }, [nav, href]);
}

/**
 * What this console knows about the session it is running in — the REALM, and now the
 * ROLE the server says it has.
 *
 * The role arrives from `GET /v1/admin/me` (`admin/routes.py`), which is what this block
 * was waiting for: until that route existed, `/v1/me` resolved through `current_any` and
 * reached the admin realm only when `X-Impersonate-Org` was present (`core/auth.py`), so
 * an admin token asking it was refused as a client token and there was no honest way to
 * print anything about the operator at all.
 *
 * Still no NAME, and that is not an omission: the identity document deliberately carries
 * none (`MeOut` carries none either), because a console that displays a plausible identity
 * it did not verify is worse than one that displays none — this is the exact surface where
 * "whose account am I in" must never be a guess. Until the answer lands, the line says the
 * one thing that is true regardless: this session is not inside any single client.
 */
function IdentityFooter({ isCollapsed }: { isCollapsed: boolean }) {
  // Same query key as the nav's, so this shares that request rather than adding one.
  const me = useAdminMe();
  const role = me.data?.role;

  return (
    <div className={SIDEBAR_FOOTER_CLASS}>
      {/* The realm in the CHROME as well as in the words, and — since the rail across the
          top of the window was removed (9 Sep 2026) — the shell's only realm marker that
          is not a word. `components/realmChrome.tsx`. */}
      <div
        // NAMED, so the shell-distinguishability test keys on the MARKER rather than on
        // whichever utility class sorts first in `ADMIN_REALM_IDENTITY_CLASS` — that was
        // `border`, which every nav link also carries, so the assertion matched a link.
        data-realm-marker="admin"
        className={`${SIDEBAR_IDENTITY_ROW_CLASS} ${ADMIN_REALM_IDENTITY_CLASS}`}
      >
        <span
          aria-hidden
          // The glyph rides the row's own tint rather than a white wash: the row is no
          // longer a dark slab (`ADMIN_REALM_IDENTITY_CLASS`), so `bg-white/15` would be a
          // near-invisible smudge in light mode and `text-white` unreadable on it.
          className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-brand-soft text-brand-strong dark:bg-brand-strong/20 dark:text-brand-bright"
        >
          <ShieldCheck className="h-4 w-4" />
        </span>
        {/* `<span className="block">` rather than `<p>`: `SidebarLabel` is a `<span>`, and
            a `<p>` inside one is invalid markup the parser silently unnests. */}
        <SidebarLabel isCollapsed={isCollapsed}>
          <span className="block truncate text-sm font-semibold">
            Admin console
          </span>
          {/* SHORT ENOUGH TO READ, rather than long and cut. This said `${role} · signed
              in across every client`, which is 42 characters in a label that has ~171px
              (255px panel less the footer's `px-3`, the row's `p-1.5`, the 36px glyph and
              the gap) — so what an operator actually read was "superadmin · signed in
              acros…", a phrase that ends mid-word and conveys nothing after the role. The
              fix is the copy, not a `title`: a tooltip on a sentence nobody can read is a
              workaround, and the cut fact — that this session is not inside any single
              client — is sayable in three words. */}
          <span className="block truncate text-xs text-ink-muted">
            {role ? `${role} · all clients` : "All clients"}
          </span>
        </SidebarLabel>
      </div>
      {/* Directly under the identity it ends, because "who am I" and "stop being them"
          are one question asked twice. NOT gated on the identity read: an operator whose
          `/v1/admin/me` is failing is exactly the one who most needs the way out, and the
          nav above already refuses to hide entries for that reason. */}
      <SidebarSignOut
        authn={adminAuthn}
        signInPath={ADMIN_SIGN_IN_PATH}
        isCollapsed={isCollapsed}
      />
      {!isCollapsed && <BuildStamp className="mt-2 px-2" />}
    </div>
  );
}

/**
 * The header's bell: everything waiting on an operator, one number, one list.
 *
 * Three queues feed it: held accounts (`admin/holds.py`), clients asking for more calls at
 * once (`tenancy/call_line_requests`, one row per client, linking to its control), and
 * identity checks waiting for a reviewer (`compliance/kyc_admin_routes.kyc_review_queue`).
 * All are things nobody opens unprompted, which is why they belong in shell chrome rather
 * than only in the sidebar.
 * Each reuses its screen's query key, so the bell adds no request of its own.
 *
 * "We do not know" is never shown as "none" (§52): a queue whose read failed marks the
 * badge `?` and says so in its row, and the badge counts only queues that answered. The
 * identity queue is not asked at all for an operator without `admin:tenants`, since that
 * request could only be refused.
 */
function AttentionBell() {
  const me = useAdminMe();
  const mayReview = adminAccess(me, "admin:tenants", "open the identity review queue").allowed;
  const held = useHeldTenants();
  const reviews = useKycReviewQueue({ enabled: mayReview });
  const lineRequests = useOpenCallLineRequests();

  const queues: AttentionQueue[] = [
    { label: "Held accounts", href: "/admin/holds", count: held.data?.length, failed: held.error != null },
    {
      label: "Requests for more call lines",
      href: null,
      count: lineRequests.data?.length,
      failed: lineRequests.error != null,
    },
    ...(mayReview
      ? [
          {
            label: "Identity checks to review",
            href: "/admin/kyc-reviews",
            count: reviews.data?.length,
            failed: reviews.error != null,
          },
        ]
      : []),
  ];
  const failed = queues.some((q) => q.failed);
  const allFailed = queues.every((q) => q.failed);
  // A badge is a claim about every queue, so it waits until each one has answered (or
  // failed, which the warn dot says) rather than showing a partial sum as the total.
  const settled = queues.every((q) => q.failed || q.count !== undefined);
  const total = queues.reduce((sum, q) => sum + (q.count ?? 0), 0);
  const answered = queues.some((q) => q.count !== undefined);

  return (
    <NotificationCenter
      heading="Waiting on us"
      label={
        failed
          ? "Waiting on us: some lists did not load"
          : settled && total > 0
            ? `Waiting on us: ${total}`
            : "Waiting on us"
      }
      state={allFailed ? "error" : answered || failed ? "ready" : "loading"}
      errorText="These lists did not load."
      onRetry={() => {
        void held.refetch();
        void lineRequests.refetch();
        if (mayReview) void reviews.refetch();
      }}
      partial={failed && !allFailed}
      count={settled ? total : undefined}
      items={queues.flatMap((queue) =>
        // A client asking for more lines is one row each, whose link opens that client's
        // control at the number asked for: the operator acts from the bell, not a list.
        queue.href === null && lineRequests.data && lineRequests.data.length > 0
          ? lineRequests.data.map((ask) => ({
              id: `call-lines:${ask.tenant_id}`,
              title: `Raise ${ask.name}'s call lines`,
              href: callLinesPagePath(ask.tenant_id),
              tone: "danger" as const,
              meta: `${ask.lines_at_request} → ${ask.wanted_lines ?? "more"}`,
              at: ask.created_at,
            }))
          : [
              {
                id: queue.href ?? queue.label,
                title: queue.label,
                href: queue.href,
                tone: queue.failed ? ("warn" as const) : queue.count ? ("danger" as const) : ("default" as const),
                meta: queue.failed
                  ? "Could not read"
                  : queue.count === undefined
                    ? "…"
                    : queue.count === 0
                      ? "None"
                      : `${queue.count} waiting`,
              },
            ],
      )}
    />
  );
}

interface AttentionQueue {
  label: string;
  /** Null for a queue with no page of its own; its rows link to each client instead. */
  href: string | null;
  /** `undefined` until the queue answers. Never coalesced to 0: see `AttentionBell`. */
  count: number | undefined;
  failed: boolean;
}

/** `/admin/tenants/<id>/...` -> `<id>`, or null off a client's pages. */
function tenantIdOf(pathname: string): string | null {
  return /^\/admin\/tenants\/([^/]+)/.exec(pathname)?.[1] ?? null;
}

/**
 * On a client's pages the header is a breadcrumb rather than the page title: the client's
 * name is the `h1`, printed by `tenants/[tenantId]/layout.tsx` beside its status and its
 * section menu, so a second heading here would name the page twice. `useTenant` shares
 * that layout's query key, so the crumb costs no request.
 */
function TenantCrumb({ tenantId }: { tenantId: string }) {
  const tenant = useTenant(tenantId);
  // Under the WHYB look the page's own title is the large one, so this is only the way back.
  const size = useLook() ? "text-body font-semibold" : "text-title";
  return (
    <nav aria-label="Breadcrumb" className={`flex min-w-0 items-center gap-1.5 ${size}`}>
      <Link
        href="/admin"
        className="shrink-0 rounded-sm text-ink-muted hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 touch:min-h-11 touch:inline-flex touch:items-center"
      >
        Clients
      </Link>
      {tenant.data && (
        <>
          <ChevronRight aria-hidden className="hidden h-4 w-4 shrink-0 text-ink-faint sm:block" />
          <span title={tenant.data.name} className="hidden truncate text-ink sm:block">
            {tenant.data.name}
          </span>
        </>
      )}
    </nav>
  );
}

/**
 * The page's own name over it, under the WHYB look. Not on one client's pages: there the client's
 * name is the `h1` and `TenantShell` heads the page under its section menu.
 */
function AdminPageTop({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? "";
  const on = useLook() !== undefined && tenantIdOf(pathname) === null;
  return (
    <PageTopFrame on={on} title={currentItem(pathname)?.label ?? "Clients"}>
      {children}
    </PageTopFrame>
  );
}

function TopHeader({ onMenuToggle }: { onMenuToggle: () => void }) {
  const pathname = usePathname();
  const look = useLook();
  const tenantId = tenantIdOf(pathname);

  return (
    // Same rail as the client shell's header, for the same reason and in the same place —
    // see `SHELL_RAIL_CLASS`. The strip is the window's; its contents are the page's.
    <header className={`sticky top-0 z-header flex ${look ? "h-14" : "h-[72px]"} shrink-0 items-center border-b border-line bg-surface px-4 lg:px-8`}>
      <div
        className={`${SHELL_RAIL_CLASS} flex items-center justify-between gap-3`}
      >
        <div className="flex min-w-0 items-center gap-3">
          <button
            type="button"
            onClick={onMenuToggle}
            aria-label="Open navigation"
            className="press flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-ink-muted hover:bg-ink/[0.04] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 touch:h-11 touch:w-11 lg:hidden dark:hover:bg-white/5"
          >
            <Menu className="h-5 w-5" />
          </button>
          {/* The screens themselves carry no `<h1>`: the title lives here, derived from the
              nav, so it cannot say one thing in the sidebar and another on the page. A
              client's pages are the exception — see `TenantCrumb`. */}
          {tenantId ? (
            <TenantCrumb tenantId={tenantId} />
          ) : look ? null : (
            // Two lines rather than an ellipsis: beside the menu, search and bell a 375px
            // header cut "Platform configuration" to "Platform configur…"; at 320px one word of it
            // is wider than the title gets at the title size, hence the smaller size there.
            <h1 className="line-clamp-2 min-w-0 text-heading leading-tight text-ink sm:text-title">
              {currentItem(pathname)?.label ?? "Clients"}
            </h1>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-2 lg:gap-4">
          <AdminCommandPalette />
          <AttentionBell />
        </div>
      </div>
    </header>
  );
}

/**
 * The console, behind the ADMIN realm's own session (D-177).
 *
 * `AdminSessionProvider` runs the restore-on-mount that `lib/authn/adminSession.tsx`
 * describes: one `GET /v1/auth/admin/session` through the `__Host-` cookie the browser
 * cannot read, single-flighted, with a deadline and a generation counter.
 * `AdminSessionGate` then paints nothing but the gate until that answers `ready` — an
 * ALLOWLIST, so a status somebody adds later cannot fall through to the console.
 *
 * Three things this deliberately does NOT do:
 *
 * 1. **It does not share a line of session logic with the client realm.** The import is
 *    `lib/authn/adminSession`, whose twin `clientSession` it never touches — two modules,
 *    two module-scoped `createRealmAuthn` instances, two caches (CLAUDE.md conventions,
 *    TRD §11). That this file reads like `c/[slug]/layout.tsx` is the shape of the rule,
 *    not a shared helper waiting to be extracted: a `realm` parameter on one provider is
 *    one bad conditional away from presenting an admin credential on a client surface.
 * 2. **It does not wrap the sign-in page.** `/auth/admin/**` lives in `app/(auth)/`, off
 *    this layout's filesystem chain, precisely so this gate cannot redirect a signed-out
 *    operator into a page it would itself gate — an infinite redirect. `AdminGuestOnly`
 *    is that page's own inverse guard, with its own `"guest"` audience.
 * 3. **It changes nothing about a local run.** A `dev:admin:<uuid>` bearer is still what
 *    a local box speaks (`core/auth.py`'s two guards), and the restore call answers from
 *    it exactly as it answers from a cookie — the transport sends both.
 *
 * The provider sits OUTSIDE `Providers` on purpose. Everything below it makes
 * authenticated calls the moment it mounts — `useAdminMe` and `useHeldTenants` fire from
 * the shell itself — and a QueryClient mounted above the auth gate would start those
 * queries for someone on their way to the sign-in page.
 */
/**
 * What an operator sees when the API refuses their session for want of a second factor.
 *
 * ## This is an EXPLANATION, never the gate
 *
 * The gate is `apps/api/core/auth.py::_require_second_factor`, which refuses every
 * admin-realm session whose `mfa_verified_at` is NULL. Nothing in this file makes anything
 * safe: a browser that skipped this component would get `second_factor_required` on every
 * single request instead of a sentence, which is precisely the failure this removes.
 * `tests/admin_mfa_test.py` is where the property lives.
 *
 * ## Why it hangs off the identity read rather than off the session row
 *
 * `useAdminMe()` is the first authenticated call this shell makes, on every route, and it
 * goes through the same verifier as everything else — so the answer it gets IS the
 * deployment's real MFA policy. Reading `mfa_complete` off the restored `SessionOut`
 * instead would render this panel from the BROWSER's copy of a fact the server re-decides
 * per request. The refusal that matters is the server's, so that is the one that speaks.
 *
 * ONE CODE, because the server has one condition. `mfa_claim_missing` went with Clerk
 * (D-177): it existed because a custom JWT template could silently drop the `fva` claim
 * and "unknown" had to fail closed, and a NULL column cannot be ambiguous. `mfa_required`
 * became `second_factor_required`, which is the code the auth router already raised for
 * the identical state.
 *
 * It REPLACES the console rather than sitting above it: every panel underneath would
 * otherwise render its own refusal, and a screen that half-works against an API refusing
 * every call is worse than one honest page.
 */
const MFA_PROBLEM_CODES = ["second_factor_required"] as const;

/**
 * The admin realm's idle bound, warned about rather than sprung.
 *
 * `authn/sessions.REALM_TIMEOUTS` ends an idle operator session server-side, and until
 * D-177 the only screen that warned about it was `/auth/admin` — the one page an operator
 * is not on while they work. Mounting it here is the seam that was missing: the warning
 * belongs where the form somebody is halfway through filling in lives.
 *
 * `enabled` off the session row rather than off the gate's status, so it never runs a
 * countdown for a session that does not exist; the bound off the same row, so "Stay
 * signed in" (D-766) moves the warning from 25 minutes to 11 h 55 min.
 */
function AdminIdleWarning() {
  return <AdminIdleTimeoutModal session={useAdminSessionRow()} />;
}

function AdminMfaGate({ children }: { children: React.ReactNode }) {
  const me = useAdminMe();
  const problem = me.error instanceof ApiProblem ? me.error : null;
  const refused =
    problem !== null &&
    (MFA_PROBLEM_CODES as readonly string[]).includes(problem.code);

  if (!refused || problem === null) return <>{children}</>;

  return (
    <div className="mx-auto max-w-xl p-6">
      <NoticeBox
        tone="stop"
        title="Two-step verification required"
      >
        <p className="mt-1">{problem.message}</p>
        {problem.remediation && <p className="mt-2">{problem.remediation}</p>}
        <Why className="mt-1">
          <p className="text-meta">
            The operator console holds cross-client data and the platform
            controls, so this is required of every admin account. It is not
            something this screen can waive.
          </p>
        </Why>
      </NoticeBox>
    </div>
  );
}

export default function AdminLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const [isMobileOpen, setIsMobileOpen] = useState(false);

  return (
    <AdminSessionProvider>
      {/* Above the gate, so its waiting and refusal screens wear the page's look. */}
      <LookMarker />
      {/* `landmark`: the gate replaces the entire shell, so it owns the document's
          `main` and its heading while it is on screen. See `SessionGate`. */}
      <AdminSessionGate landmark>
        <ViewAsGrantsOwner />
        <Providers>
          <AdminIdleWarning />
          {/* Mounted OUTSIDE `AdminMfaGate` and above every screen, because the refusal it
              answers can arrive from anywhere — including from inside the transport, while
              `lib/api/admin.ts` mints a view-as grant, where no screen is in scope
              (D-210). One subscriber, sixteen gated routes; see
              `lib/authn/stepUpPrompt.ts` for why the ask is an external store. It renders
              nothing until something asks. */}
          <StepUpPrompt />
          <AdminMfaGate>
            {/* Every feed on the console refetches when the change stream says it moved
                (D-774). Inside the MFA gate: a session that has not finished its second
                factor is refused the stream like everything else. */}
            <AdminLiveUpdates />
            {/* `ToastProvider` app-wide for this realm, so `useToast()` works on any admin
                screen the shell renders. Its notifications region is `fixed` (bottom-right, top on a phone),
                renders AFTER the shell subtree and is `pointer-events-none` with an empty
                `aria-live` polite region until a toast fires — so it adds no landmark the
                a11y sweep flags, no focusable element ahead of `SkipLink`, and no DOM the
                "you are here" / identity nav checks read. Inside `AdminMfaGate` (not above
                it) so it wraps only the console, never the MFA refusal notice. */}
            <ToastProvider>
              {/* `data-app-shell` is what `globals.css` scopes its `overflow: hidden` pin
                  to. The document scrolls by default; a shell that clips its own content is
                  the only thing that needs the document to stop. */}
              {/* A ROW, exactly like the client shell's. It was a COLUMN wrapping a row,
                  because `AdminRealmRail` — a slate bar across the top of the whole window,
                  above the sidebar as well as the content — needed a band of its own. The
                  founder removed the rail (9 Sep 2026, `components/realmChrome.tsx`), and a
                  column holding one child is not a shell layout, it is the leftovers of one.
                  The two shells' outermost element is now the same expression. */}
              <div
                data-app-shell
                className="fixed inset-0 flex overflow-hidden bg-app font-sans"
              >
                {/* FIRST focusable thing in the shell — WCAG 2.4.1, Level A. Same component,
                    same target id and same position as the client shell's, because the two
                    shells are siblings and a reader who learns the control in one must find
                    it in the other. */}
                <SkipLink />
                <Sidebar
                  isMobileOpen={isMobileOpen}
                  onClose={() => setIsMobileOpen(false)}
                />
                <div className="flex flex-1 flex-col overflow-hidden">
                  {/* One statement about the whole window, above every screen — the same
                      strip and the same position as the client shell's, because an operator
                      who learns it in one console must find it in the other. Renders
                      nothing while online. */}
                  <OfflineBanner />
                  <TopHeader onMenuToggle={() => setIsMobileOpen(true)} />
                  {/* `tabIndex={-1}`: a fragment target that is not focusable scrolls but
                      does not take focus, which is the classic reason a skip link does
                      nothing on the next Tab. */}
                  <main
                    id={MAIN_CONTENT_ID}
                    tabIndex={-1}
                    className={SHELL_MAIN_CLASS}
                  >
                    <div className={SHELL_RAIL_CLASS}>
                      <AdminPageTop>{children}</AdminPageTop>
                    </div>
                  </main>
                </div>
              </div>
              {/* The screen assistant. OUTSIDE the shell `div` (which is `overflow:
                  hidden`) so its `fixed` launcher and panel are not clipped by it, and
                  inside `Providers` because the ceiling branch reads the AI allowance
                  through React Query. It renders nothing at all until the screen on show
                  declares itself — see `components/copilot/CopilotDock.tsx`. */}
              <AdminCopilotDock />
            </ToastProvider>
          </AdminMfaGate>
        </Providers>
      </AdminSessionGate>
    </AdminSessionProvider>
  );
}
