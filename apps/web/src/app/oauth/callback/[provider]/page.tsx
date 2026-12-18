"use client";

/**
 * `/oauth/callback/<provider>` — where Google, Zoho and HubSpot send a client back after
 * they agree to connect their account (D-700). These are the redirect addresses registered
 * with each provider (OPERATIONS gates A-1..A-3).
 *
 * It holds no session and calls no API. It notes the code, the `state` and Zoho's
 * `accounts-server` next to the record the Integrations screen left when it opened the
 * consent page (`integrations/oauthReturn.ts`), takes them out of the address bar, and then
 * either closes itself (it was the popup: the screen that opened it finishes the connection
 * from storage) or sends this tab back to the Integrations screen, which finishes it. The
 * server checks the `state`. Whether it is the popup comes from that record, not from
 * `window.opener`, which Google's Cross-Origin-Opener-Policy has already cut.
 */

import Link from "next/link";
import { useEffect, useState } from "react";

import { Providers } from "@/app/providers";
import { AuthCard, AuthHeading, AuthPageFrame } from "@/components/authPage";
import { PRIMARY_BUTTON, Skeleton } from "@/components/ui";
import { clientConsoleUrl } from "@/lib/consoleOrigin";

import { noteOAuthReturn, oauthStartedFrom } from "../../../c/[slug]/integrations/oauthReturn";

export default function OAuthCallbackPage({ params }: { params: Promise<{ provider: string }> }) {
  const [problem, setProblem] = useState<string | null>(null);
  // Set when this popup could not close itself (a browser may refuse): say so, and offer
  // the way back, rather than loading the console inside the small window.
  const [leftOpen, setLeftOpen] = useState<string | null>(null);
  const [inPopup, setInPopup] = useState(false);
  // The Integrations screen that started this connection, when this browser knows it.
  const [restart, setRestart] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void params.then(({ provider }) => {
      if (cancelled) return;
      const url = new URL(window.location.href);
      const code = url.searchParams.get("code") ?? "";
      const state = url.searchParams.get("state") ?? "";
      const accountsServer = url.searchParams.get("accounts-server");
      const refused = url.searchParams.get("error");
      // The code is single-use and short-lived; it still leaves the address bar at once.
      window.history.replaceState(null, "", url.pathname);
      setInPopup(Boolean(window.opener));
      setRestart(oauthStartedFrom());
      if (refused || !code || !state) {
        setProblem("Cancelled before it finished.");
        return;
      }
      const route = noteOAuthReturn(provider, { code, state, accountsServer });
      if (!route) {
        setProblem("This link expired or came from another browser.");
        return;
      }
      if (!route.popup) {
        window.location.replace(route.back);
        return;
      }
      window.close();
      setLeftOpen(route.back);
    });
    return () => {
      cancelled = true;
    };
  }, [params]);

  return (
    <Providers>
      <AuthPageFrame realmLabel="Client console">
        {/* The same card and heading as the sign-in return beside it: on the public doors'
            moving ground, text without a card behind it runs over the pattern. */}
        <AuthCard>
          {problem ? (
            <div className="space-y-4">
              {/* The sentence names where to start again and the one button goes exactly
                  there. A popup is closed (its opener still shows Integrations); a full-page
                  return goes to the Integrations screen that started it, or, when this
                  browser has no record of one, through the `/c` junction. */}
              <AuthHeading
                title="Not connected"
                lead={`${problem} ${
                  inPopup
                    ? "Close this window and start again on Integrations."
                    : restart
                      ? "Start again from Integrations."
                      : "Start again from your console."
                }`}
              />
              {inPopup ? (
                <button
                  type="button"
                  onClick={() => window.close()}
                  className={`${PRIMARY_BUTTON} w-full justify-center`}
                >
                  Close this window
                </button>
              ) : restart ? (
                <Link href={restart} className={`${PRIMARY_BUTTON} w-full justify-center`}>
                  Open Integrations
                </Link>
              ) : (
                <Link href={clientConsoleUrl("/c")} className={`${PRIMARY_BUTTON} w-full justify-center`}>
                  Open your console
                </Link>
              )}
            </div>
          ) : leftOpen ? (
            <div className="space-y-4">
              <AuthHeading title="Connected" lead="You can close this window." />
              <Link href={leftOpen} className={`${PRIMARY_BUTTON} w-full justify-center`}>
                Back to Integrations
              </Link>
            </div>
          ) : (
            <div className="space-y-4">
              <AuthHeading title="Connecting your account" />
              <Skeleton rows={2} label="Finishing the connection…" />
            </div>
          )}
        </AuthCard>
      </AuthPageFrame>
    </Providers>
  );
}
