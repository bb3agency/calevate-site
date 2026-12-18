"use client";

/**
 * The marketing header's right-hand side, which used to offer "Sign in" to people who
 * already were.
 *
 * A visitor holding a live session was shown the same two calls to action as a stranger —
 * "Sign in" and "Create a workspace" — so the one thing they wanted, their console, was
 * the one thing the page did not link to, and the most prominent button invited them to
 * make a SECOND workspace. Nothing was broken; it was just addressed to the wrong person.
 *
 * WHY A CLIENT COMPONENT INSIDE A SERVER PAGE. `app/page.tsx` is a server component and
 * the session cookie is `HttpOnly`, so neither the server render nor any script can read
 * it — the only way to know is to ask the API. That is a round trip, and it must not
 * block the marketing page's first paint, so this island renders the signed-OUT state
 * immediately and swaps once the answer lands. See `_settled` for why it never flickers
 * the other way.
 *
 * THE CLIENT REALM ONLY, and that is a boundary rather than an omission. This header
 * belongs to `app.whybvoice.com` and its "Sign in" already pointed at the client door;
 * probing the admin realm from here would be the realm bleed CLAUDE.md forbids, and it
 * would put an operator's session state on a public marketing page. An operator visiting
 * this page sees the signed-out header, which is correct — they have no client session,
 * and the door it offers is not theirs.
 *
 * NOT A SESSION RESTORE. The header needs a yes or no, and most visitors here have no
 * session, so it asks `readClientSignedIn`, which answers a stranger 200 rather than the
 * 401 a restore gets (and the browser prints as an error on every load). It touches none
 * of the realm's restore state, so it cannot convince the console or the sign-in page of
 * anything either.
 */

import { AppHostLink } from "@/components/marketing/appHostLink";
import { ArrowRight, LayoutDashboard } from "lucide-react";
import Link from "next/link";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import {
  CLIENT_ACCOUNT_PATH,
  CLIENT_CONSOLE_PATH,
  CLIENT_SIGN_IN_PATH,
  readClientSignedIn,
} from "@/lib/authn/clientAuthn";
import { clientConsoleUrl } from "@/lib/consoleOrigin";

// Absolute for the same reason as the console link: this header renders on the apex, and
// the API credentials the apex for `/v1/auth/` and `/v1/public/` only, so the account
// page's `/v1/me` read is refused there and the page could only show an error.
const ACCOUNT_HREF = clientConsoleUrl(CLIENT_ACCOUNT_PATH);

// TIGHTER BELOW `sm`, because this nav shares one row with the logo and the menu button at
// 320px. The secondary link is not in that row at all below `sm` (see `LINK_FROM_SM`).
const LINK_FROM_SM =
  "hidden sm:inline-flex items-center touch:min-h-11 rounded-md px-3 py-1.5 text-sm font-medium whitespace-nowrap text-ink-muted hover:bg-black/5 dark:hover:bg-white/5";
const PRIMARY =
  "inline-flex items-center gap-1.5 touch:min-h-11 rounded-md bg-action px-2.5 py-1.5 text-xs font-semibold whitespace-nowrap text-on-action hover:bg-action-hover sm:px-3 sm:text-sm";

export interface MarketingAccountNavProps {
  /**
   * Where the header's call to action goes, and what it says.
   *
   * IT IS NO LONGER THE SIGNUP DOOR, and the prop is generic for that reason rather than
   * out of taste. The founder's decision of 5 Sep 2026 makes the header CTA deliberately
   * low-commitment — it sends a cold visitor into the page rather than at an account
   * form, and the signup call to action lives in the hero and at the foot where the
   * reader has been given a reason for it. `components/marketing/siteHeader.tsx` owns
   * both values; this component owns only the row they sit in.
   */
  readonly ctaHref: string;
  readonly ctaLabel: string;
}

const SignedIn = createContext(false);

/**
 * Asks once whether the visitor is signed in and tells both readers: the header row and the
 * menu's account item. Two hooks would be two restore round trips on a marketing page.
 */
export function MarketingAccountProvider({ children }: { children: ReactNode }) {
  const [signedIn, setSignedIn] = useState(false);
  useEffect(() => {
    const abandoned = new AbortController();
    readClientSignedIn(abandoned.signal).then(
      (yes) => {
        if (!abandoned.signal.aborted) setSignedIn(yes);
      },
      // SIGNED IN ONLY WHEN THE SERVER SAID SO. A failed or pending answer keeps the
      // signed-out header: a marketing page that hid its sign-in link because a request
      // failed would strand somebody whose session had in fact expired, on the one page
      // that can send them to fix it.
      () => undefined,
    );
    return () => abandoned.abort();
  }, []);
  return <SignedIn.Provider value={signedIn}>{children}</SignedIn.Provider>;
}

/**
 * The secondary account link ("Sign in", or "Your account" once signed in) as a menu row.
 * Below `sm` the header row holds only the one button, so this is where a phone finds it.
 */
export function MarketingAccountMenuItem({ className }: { className: string }) {
  const signedIn = useContext(SignedIn);
  return signedIn ? (
    <Link href={ACCOUNT_HREF} className={className}>
      Your account
    </Link>
  ) : (
    <Link href={CLIENT_SIGN_IN_PATH} className={className}>
      Sign in
    </Link>
  );
}

export function MarketingAccountNav({ ctaHref, ctaLabel }: MarketingAccountNavProps) {
  const signedIn = useContext(SignedIn);

  // BOTH STATES ARE ALWAYS RENDERED, stacked in one grid cell, so the slot is as wide as
  // the wider of the two from the first paint and the answer landing moves nothing else in
  // the header. The answer then cross-fades the two layers (opacity and visibility, the
  // base duration); reduced motion swaps them instantly. Rendering only the current state
  // reflowed the row when a signed-in visitor's answer arrived, a second change on a page
  // that had already loaded. The server and a no-script visitor get the signed-out layer.
  return (
    // NAMED, because the page now renders four navigation landmarks (this one, the
    // header's section nav, the header's menu and the footer's legal list) and axe's
    // `landmark-unique` rule is about a screen-reader user moving between them by name.
    <nav aria-label="Account" className="grid">
      <AccountLayer shown={!signedIn}>
        {/* Below `sm` the row is the logo, ONE button and the menu; "Sign in" is a menu row
            there (`MarketingAccountMenuItem`). Two account links beside a menu read as three
            doors to a phone visitor. */}
        <Link href={CLIENT_SIGN_IN_PATH} className={LINK_FROM_SM}>
          Sign in
        </Link>
        <AppHostLink href={ctaHref} className={PRIMARY}>
          {ctaLabel}
          <ArrowRight aria-hidden className="h-3.5 w-3.5" />
        </AppHostLink>
      </AccountLayer>
      <AccountLayer shown={signedIn}>
        {/* `/c`, not `/c/<slug>`: this component has a session and no slug, and the junction
            is what turns one into the other. Linking anywhere else would mean a second
            `/v1/me` read here purely to build an href.
            ABSOLUTE, because this nav renders on the APEX, which serves `/c` and refuses
            `/c/<slug>` — so the bare path reached the junction and died at its destination. */}
        {/* "Your console" below `sm`: the slot is as wide as the wider state, so this
            state must be no wider than the signed-out one there, or the shared 320px row
            loses the logo for every visitor. */}
        <Link
          href={clientConsoleUrl(CLIENT_CONSOLE_PATH)}
          className={PRIMARY}
          aria-label="Go to your console"
        >
          <LayoutDashboard aria-hidden className="hidden h-3.5 w-3.5 sm:block" />
          <span className="sm:hidden">Your console</span>
          <span className="hidden sm:inline">Go to your console</span>
        </Link>
        {/* The account screen, reachable but secondary, and a menu row below `sm`. NOT a
            sign-out: this is a marketing page, and putting the one destructive session
            control next to a call to action is how somebody ends a session they meant to
            open. `/auth/account` owns that. */}
        <Link href={ACCOUNT_HREF} className={LINK_FROM_SM}>
          Your account
        </Link>
      </AccountLayer>
    </nav>
  );
}

/**
 * One of the two stacked states. The hidden one is `invisible` (so it keeps its width but
 * is not painted, announced or clicked), `inert` (out of the tab order even before the
 * stylesheet applies) and `aria-hidden`, so the landmark only ever holds one set of links.
 */
function AccountLayer({ shown, children }: { shown: boolean; children: ReactNode }) {
  return (
    <div
      className={`col-start-1 row-start-1 flex items-center gap-2 justify-self-end ease-out motion-safe:transition-[opacity,visibility] motion-safe:duration-(--duration-base) ${
        shown ? "visible opacity-100" : "invisible opacity-0"
      }`}
      {...(shown ? {} : { inert: true, "aria-hidden": true })}
    >
      {children}
    </div>
  );
}
