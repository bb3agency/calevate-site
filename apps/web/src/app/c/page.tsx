"use client";

/**
 * `/c` — "take me to my console", for everyone who does not know their own slug.
 *
 * WHY THIS ROUTE EXISTS. Every client screen lives under `/c/<slug>`, and the slug is a
 * fact about the ACCOUNT rather than about the person: it arrives on `/v1/me`, which needs
 * a session, which is exactly what somebody who has just signed in has and nothing else.
 * So the sign-in door could not name a destination, and sent people to `/auth/account`
 * instead — a page whose entire content is "you are signed in", an email panel and two
 * sign-out buttons. The reward for signing in was a dead end, and the same dead end the
 * admin realm had until D-441 (`ADMIN_CONSOLE_PATH`); the client half was harder only
 * because `/admin` needs no slug and this does.
 *
 * ONE RESOLVER, THREE CALLERS. The sign-in door, the guest guard that bounces an
 * already-signed-in person off it, and the marketing header's "your console" link all
 * need the same answer, and none of them can compute it. Three copies of a `/v1/me` read
 * plus a redirect would be three places to get the failure states wrong.
 *
 * IT REDIRECTS RATHER THAN RENDERING. `replace`, not `assign`: this page is a junction and
 * has no content of its own, so leaving it in the history means Back from the dashboard
 * lands here and immediately bounces forward again — a Back button that does nothing.
 *
 * WHAT IT DOES NOT DO IS INVENT AN ACCOUNT. A person who belongs to more than one gets
 * `org_required` from `/v1/me`; this then lists their accounts
 * (`GET /v1/auth/client/accounts`) and lets them choose, rather than sending them to
 * whichever account happened to sort first.
 */

import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";

import { Providers } from "@/app/providers";
import { AuthPageFrame } from "@/components/authPage";
import { AuthProblemNotice } from "@/components/authn/fields";
import { Panel } from "@/components/console/panel";
import { StatusPill } from "@/components/console/statusPill";
import { LookMarker } from "@/components/lookMarker";
import { Avatar, ProblemNotice, SECONDARY_BUTTON, Skeleton } from "@/components/ui";
import { useUnscopedMe } from "@/lib/api/hooks";
import { ApiProblem, apiRequest } from "@/lib/api/client";
import { FIRST_RUN_PATH, type FirstRun } from "@/lib/api/firstRun";
import { GO_LIVE_PATH, type GoLive } from "@/lib/api/goLive";
import { clientRealmSession } from "@/lib/authn/realmSessions";
import { CLIENT_SIGN_IN_PATH } from "@/lib/authn/clientAuthn";
import { MY_ACCOUNTS_KEY, listMyAccounts } from "@/lib/authn/myAccounts";
import { ClientSessionGate, ClientSessionProvider } from "@/lib/authn/clientSession";
import { wordsFor } from "@/lib/plainWords";

export default function ClientConsoleJunction() {
  return (
    <Providers>
      <LookMarker />
      <ClientSessionProvider>
        <AuthPageFrame realmLabel="Client console">
          <ClientSessionGate>
            <Resolve />
          </ClientSessionGate>
        </AuthPageFrame>
      </ClientSessionProvider>
    </Providers>
  );
}

function Resolve() {
  // `useUnscopedMe` (lib/api/hooks.ts) — the same read `/auth/account` makes, from the
  // same place, under its own key. It used to be written out here; the day a second page
  // needed "who am I, without a slug" the read moved rather than being copied.
  const me = useUnscopedMe();
  const slug = me.data?.organization?.slug ?? null;
  // A FIRST-TIME OWNER MEETS THEIR AGENT FIRST (D-855): no agent made any other way, and
  // "Meet your agent" not finished or put aside. Signed-up and invited owners alike. Anyone
  // else goes to the dashboard. A failed read keeps nobody out: it falls through to the
  // dashboard, whose invitation reads the same answer again.
  // Only decided once `/v1/me` has answered: `slug` is null until then, so nothing below
  // runs on a guess.
  const owner =
    me.data !== undefined &&
    me.data.permissions.includes("org:manage") &&
    me.data.impersonating === false;
  const firstRun = useQuery({
    queryKey: ["junction-first-run", slug],
    queryFn: () => apiRequest<FirstRun>(clientRealmSession(slug as string), FIRST_RUN_PATH),
    enabled: Boolean(slug) && owner,
    retry: false,
  });
  const firstRunDecided = !owner || firstRun.isSuccess || firstRun.isError;
  const due = firstRun.data?.due === true;
  // AFTER THE FIRST PAYMENT, THE GO-LIVE GUIDE (D-859), while it is owed and neither finished
  // nor put aside. Asked only once the first run is not due, so a new owner meets their agent
  // first; a failed read falls through to the dashboard, which offers the guide again.
  const goLive = useQuery({
    queryKey: ["junction-go-live", slug],
    queryFn: () => apiRequest<GoLive>(clientRealmSession(slug as string), GO_LIVE_PATH),
    enabled: Boolean(slug) && owner && firstRunDecided && !due,
    retry: false,
  });
  const decided = firstRunDecided && (!owner || due || goLive.isSuccess || goLive.isError);
  const goLiveDue = goLive.data?.due === true;

  useEffect(() => {
    if (!slug || !decided || typeof window === "undefined") return;
    // `replace`: see the module docstring — this junction must not sit in the history.
    window.location.replace(
      due ? `/c/${slug}/agents/first` : goLiveDue ? `/c/${slug}/go-live` : `/c/${slug}`,
    );
  }, [slug, decided, due, goLiveDue]);

  // A signed-in person with no workspace yet (a new self-serve account, D-703) goes to
  // create one rather than reading a refusal.
  const noWorkspace =
    me.error instanceof ApiProblem && me.error.status === 403 && me.error.code === "forbidden";
  useEffect(() => {
    if (noWorkspace) window.location.replace("/signup");
  }, [noWorkspace]);

  const several = me.error instanceof ApiProblem && me.error.code === "org_required";
  if (several) return <ChooseAccount />;

  if (me.error != null && !noWorkspace) {
    return (
      <Panel>
        <div className="space-y-3">
          <h1 className="text-title text-ink">
            We could not open your console
          </h1>
          <AuthProblemNotice error={me.error} />
          <a href={CLIENT_SIGN_IN_PATH} className={SECONDARY_BUTTON}>
            Sign in again
          </a>
        </div>
      </Panel>
    );
  }

  // Both the in-flight read AND the moment after it lands, while `replace` is in flight —
  // BUILD-LOG §52: loading is a skeleton, and a blank screen is not a loading state.
  return (
    <Panel>
      <Skeleton rows={3} label="Opening your console…" />
    </Panel>
  );
}

const ROLE_WORDS: Record<string, string> = { owner: "Owner", staff: "Team member" };

/** More than one account: the person picks. Oldest membership first, as `/v1/me` would. */
function ChooseAccount() {
  const accounts = useQuery({ queryKey: MY_ACCOUNTS_KEY, queryFn: listMyAccounts, retry: false });
  if (accounts.isPending) {
    return (
      <Panel>
        <Skeleton rows={3} label="Finding your accounts…" />
      </Panel>
    );
  }
  if (accounts.isError) {
    return (
      <Panel>
        <div className="space-y-3">
          <h1 className="text-title text-ink">Choose an account</h1>
          <ProblemNotice error={accounts.error} onRetry={() => void accounts.refetch()} />
        </div>
      </Panel>
    );
  }
  return (
    <Panel>
      <div className="space-y-3">
        <h1 className="text-title text-ink">Choose an account</h1>
        <p className="text-body text-ink-muted">Your login opens more than one.</p>
        <ul className="-mx-3 divide-y divide-line">
          {accounts.data.accounts.map((account) => (
            <li key={account.slug}>
              <a
                href={`/c/${account.slug}`}
                className="flex items-center justify-between gap-3 rounded-md px-3 py-3 text-ink hover:bg-ink/[0.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-action"
              >
                <span className="flex min-w-0 items-center gap-3">
                  <Avatar name={account.name} />
                  <span className="min-w-0 text-body font-semibold [overflow-wrap:anywhere]">{account.name}</span>
                </span>
                <StatusPill>{wordsFor(ROLE_WORDS, account.role)}</StatusPill>
              </a>
            </li>
          ))}
        </ul>
        {accounts.data.more ? (
          <p className="text-meta text-ink-muted">Only the first 50 are shown.</p>
        ) : null}
      </div>
    </Panel>
  );
}
