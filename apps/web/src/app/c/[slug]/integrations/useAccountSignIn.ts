"use client";

/**
 * Connecting an account by signing in to it (Google Calendar, Google Sheets, Zoho CRM,
 * HubSpot), from any screen that needs one: the Integrations page, and an agent's Actions
 * when a job needs an account that is not connected yet.
 *
 * One hook so the popup hand-off (`oauthReturn.ts`) has one implementation. The consent
 * page opens in a popup; the provider returns to `/oauth/callback/<provider>`, which writes
 * the result to storage; this hook hears the `storage` event (or finds the result on mount
 * after a full-page redirect) and finishes the connection with this tab's session.
 */

import { useEffect, useState } from "react";

import { useActionFeedback, type FeedbackStatus } from "@/components/arc/feedback";
import { useOAuthComplete, useOAuthConnect, type OAuthKind } from "@/lib/api/actions";
import type { Session } from "@/lib/api/client";

import { beginOAuthReturn, OAUTH_RETURN_KEY, takeOAuthReturn } from "./oauthReturn";

export function useAccountSignIn(session: Session) {
  const connect = useOAuthConnect(session);
  const complete = useOAuthComplete(session);
  // Both failures render as `error` beside the Connect button (every caller shows it), so
  // neither toasts. `connectStatus` belongs on the button for the kind being connected.
  const connectFeedback = useActionFeedback(connect, { errorDisplay: "inline" });
  const completeFeedback = useActionFeedback(complete, { errorDisplay: "inline" });
  // Which connection the sign-in being opened reconnects (undefined: a new one).
  const [openedFor, setOpenedFor] = useState<string | undefined>(undefined);

  useEffect(() => {
    const finish = () => {
      const back = takeOAuthReturn(session.orgSlug);
      if (back) complete.mutate(back);
    };
    finish();
    const onStorage = (e: StorageEvent) => {
      if (e.key === OAUTH_RETURN_KEY) finish();
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
    // `complete` is stable for this component's life; re-running on it would re-read storage.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session.orgSlug]);

  /** Open the sign-in. `replaces` reconnects that connection in place instead of adding one. */
  function signIn(kind: OAuthKind, replaces?: string) {
    setOpenedFor(replaces);
    connect.mutate(kind, {
      onSuccess: (r) => {
        const popup = window.open(r.authorize_url, "whyb-connect", "width=520,height=720");
        beginOAuthReturn(session.orgSlug, kind, popup !== null, replaces);
        // A blocked popup: go there in this tab; the callback page brings the client back.
        if (!popup) window.location.assign(r.authorize_url);
      },
    });
  }

  // The refusal to render, whichever half failed: starting the sign-in or finishing it.
  const error = connect.error ?? complete.error;

  /**
   * The status of the sign-in for `kind`: opening the page, then finishing the connection.
   * Opening the page is not a success to show (the person may still close the popup), so
   * only finishing the connection earns the tick. With `replaces`, the status of that one
   * connection's reconnect; without it, of a new connection of `kind`.
   */
  function statusFor(kind: OAuthKind, replaces?: string): FeedbackStatus {
    const opening = connectFeedback.status;
    if (
      connect.variables === kind &&
      (opening === "pending" || opening === "error") &&
      openedFor === replaces
    ) {
      return opening;
    }
    if (complete.variables?.kind === kind && (complete.variables.replaces ?? undefined) === replaces) {
      return completeFeedback.status;
    }
    return "idle";
  }

  return { signIn, connect, complete, error, statusFor };
}
