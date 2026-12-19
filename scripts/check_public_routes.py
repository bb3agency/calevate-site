"""Guardrail: the UNAUTHENTICATED surface is enumerated, not inherited (D-173).

`core/rbac.assert_policy_registry_complete` is the strongest check in this repo: at boot,
on the live route table, every route must DECLARE a permission and actually ENFORCE it.
It has one blind spot, and it is structural — it starts by skipping everything under
`PUBLIC_PREFIXES`:

    if any(route.path.startswith(prefix) for prefix in PUBLIC_PREFIXES):
        continue

A prefix is default-OPEN for everything that lands under it later. `/v1/auth/` holds one
route today; the first-party auth module — designed, and landing in a parallel slice — adds
login, refresh, logout, password reset, OTP request and verify, and invite setup, and every
one of them would be exempt from the registry the moment it is mounted, with nothing
anywhere that noticed.
That is not a hypothetical failure mode: it is the shape the reference repository this
check was written from ended up in, where `AUTH_ADMIN_EXEMPT_ROUTES` grew to twelve
hand-commented entries that nothing ever re-read
(`docs/evidence/raghava-platform-teardown.md` §2).

So this check turns the prefix into an ENUMERATION. Five questions, all against the live
app rather than against a list of what we remember:

1. **Every exempt route is declared** in `UNAUTHENTICATED_ROUTES`, by method and path,
   with a reason. A new route under a public prefix fails CI until somebody writes down
   why the world may call it. That is the whole point: the cost of opening a route moves
   from zero to one reviewed line.
2. **Every declaration matches a live exempt route.** The registry may only shrink. An
   entry that outlives its route is worse than useless — it is a standing permission
   waiting for a path to be reused.
3. **Every `PUBLIC_PREFIXES` entry covers at least one live route.** A prefix that matches
   nothing is a false statement about the surface, and it is a trap: it exempts, silently,
   whatever is mounted under it next.
4. **Every MUTATING exempt route names the credential it checks instead**, and that
   credential is verified to be present in the module that defines the handler. Every one
   of ours has one — an HMAC, a Svix signature, a per-source shared secret, or a verified
   token with no membership yet — and this is the clause that makes the registry a claim
   rather than a comment. It is the same move `check_redaction_exposure` makes when it
   verifies its own allowlist's promises against the live app.
5. **No exempt route also declares `x-whyb-permission`.** The declaration would be
   pure decoration — the registry never reads it — and it reads as protection in the
   OpenAPI schema, the generated TypeScript client and any review that greps for
   `permission_meta`. Either the route is public and the label goes, or it is not and the
   route moves out of the prefix.

WHAT THIS DELIBERATELY DOES NOT DO
----------------------------------
* **It does not re-check the guarded routes.** `assert_policy_registry_complete` owns
  that and runs at boot on every process; a second implementation of the same rule is the
  defect CLAUDE.md's "one way per problem" names. This is its complement, and the two
  partition the route table between them with no overlap.
* **It does not judge whether a credential is STRONG.** Whether the Svix verification is
  constant-time, whether the ingest secret is long enough, whether Razorpay's HMAC covers
  the right bytes — those are questions for the module's own tests
  (`tests/api_security_test.py`, `tests/ingest_*`), and a static check that pretended to
  answer them would be answering from a name.
* **`apps/voice-runtime` is not in scope.** Its whole surface is unauthenticated-by-design
  webhooks under hard rule 3, verified by source-IP allowlist and execution-id dedupe; it
  is a separate app with a separate boundary, and `check_wiring` is what watches it.

Run: `uv run python -m scripts.check_public_routes`
"""

from __future__ import annotations

import ast
import inspect
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - import cost is paid only when the check runs
    from fastapi import FastAPI
    from fastapi.routing import APIRoute

_MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_MIN_REASON = 40


@dataclass(frozen=True, slots=True)
class PublicRoute:
    """One route the world may call, and what stands in for a session.

    `credential` names a symbol that must appear in the handler's own module. It is not a
    signature of the check — it is the promise this row makes, checked. `None` means the
    route is genuinely open, which is only tolerable for a GET that discloses nothing.
    """

    why: str
    credential: str | None = None


#: The complete unauthenticated surface of `apps/api`. Adding a row is the reviewable act
#: this check exists to force; nothing may be exempt without one.
UNAUTHENTICATED_ROUTES: dict[str, PublicRoute] = {
    # --- D-703 self-serve accounts and Google sign-in -------------------------------------
    "GET /v1/auth/client/sign-in-options": PublicRoute(
        why=(
            "Two booleans (is Google sign-in on, is signing up open) that the sign-in and "
            "signup pages render from; the same facts the pages themselves reveal."
        )
    ),
    "POST /v1/auth/client/signup/start": PublicRoute(
        why=(
            "Creates an account for a stranger by design. Answers the same for any address, "
            "is held to SIGNUP_BUDGET per address and the auth rate limit per caller, and "
            "only mails the address itself."
        ),
        credential="enforce_same_origin",
    ),
    "POST /v1/auth/client/signup/complete": PublicRoute(
        why=(
            "The emailed six-digit code is the credential: OTP_BUDGET per address plus the "
            "per-challenge attempt ceiling, as for every code in `authn/otp.py`."
        ),
        credential="enforce_same_origin",
    ),
    "POST /v1/auth/client/google/start": PublicRoute(
        why=(
            "Hands back Google's consent URL and sets the browser-binding cookie; nothing "
            "is read or written about any person."
        ),
        credential="enforce_same_origin",
    ),
    "POST /v1/auth/client/google/complete": PublicRoute(
        why=(
            "Google's authorization code, exchanged with our client secret and PKCE "
            "verifier, plus the signed state bound to this browser's cookie, is the "
            "credential (`authn/google.py`)."
        ),
        credential="enforce_same_origin",
    ),
    "GET /healthz": PublicRoute(
        why=(
            "Liveness word and status code only. `core/health` gates every detail behind "
            "`ops:manage` itself, so the open half discloses nothing an attacker can use."
        )
    ),
    "GET /healthz/live": PublicRoute(
        why=(
            "The process-is-up probe the container runtime calls before any credential "
            "store is reachable; requiring auth here makes an outage unrecoverable."
        )
    ),
    "GET /healthz/ready": PublicRoute(
        why=(
            "Readiness for the load balancer, same reasoning as /healthz/live. Detail is "
            "behind `ops:manage`; this answers ready or not-ready and nothing else."
        )
    ),
    "POST /hooks/v1/razorpay": PublicRoute(
        why=(
            "Payment-captured webhook. HMAC over the raw bytes before anything is parsed "
            "and before any row is written, and it fails CLOSED when the secret is unset "
            "— an unverifiable payment feed credits wallets on anyone's say-so."
        ),
        credential="verify_signature",
    ),
    "POST /hooks/v1/ingest/{webhook_id}": PublicRoute(
        why=(
            "Generic lead-source intake (D-23). The webhook id is the routing key and the "
            "per-source shared secret is the credential; an unknown id answers 404 rather "
            "than 401 so a prober cannot enumerate live endpoints."
        ),
        credential="verify_ingest_secret",
    ),
    "POST /hooks/v1/ingest/push/{webhook_id}": PublicRoute(
        why=(
            "Lead pushes from IndiaMART, the property portals and LeadSquared (D-942), "
            "which post to an address and cannot set a header. The per-source secret rides "
            "in the `token` query parameter (or the header) and is checked before the body "
            "is read; an unknown id or a non-push source answers 404."
        ),
        credential="verify_ingest_secret",
    ),
    "GET /hooks/v1/ingest/meta/{webhook_id}": PublicRoute(
        why=(
            "Meta's subscription handshake, which must echo `hub.challenge` verbatim as "
            "plain text. It is a GET that writes nothing and is answered only when the "
            "presented verify token matches the source's current secret."
        ),
        credential="_meta_config",
    ),
    "POST /hooks/v1/ingest/meta/{webhook_id}": PublicRoute(
        why=(
            "Meta Lead Ads delivery. Body is bounded first, then the app-secret signature "
            "is verified over the raw bytes, and only then is anything parsed — an "
            "unauthenticated caller must not decide how much we allocate."
        ),
        credential="verify_signature",
    ),
    "GET /hooks/v1/meta/whatsapp": PublicRoute(
        why=(
            "Meta's subscription handshake for clients' WhatsApp accounts (D-784). It "
            "writes nothing and echoes `hub.challenge` only when the presented verify token "
            "matches the configured one; with none configured it always refuses."
        ),
        credential="handshake_matches",
    ),
    "POST /hooks/v1/meta/whatsapp": PublicRoute(
        why=(
            "Meta's WhatsApp webhooks for every client's account (D-784). Body bounded, "
            "then X-Hub-Signature-256 verified over the raw bytes with WHYB Voice's app "
            "secret before anything is parsed; an unset secret refuses every delivery."
        ),
        credential="verify_signature",
    ),
    "POST /hooks/v1/resend": PublicRoute(
        why=(
            "Resend's bounce, complaint and suppression reports (D-1130). Body bounded, then "
            "the Svix signature verified over the raw bytes with the console's "
            "resend_webhook_secret before anything is parsed; an unset secret refuses every "
            "delivery. It takes no tenant and only queues the event."
        ),
        credential="verify",
    ),
    "POST /hooks/v1/kyc/{provider}": PublicRoute(
        why=(
            "Client identity-verification outcome from a licensed aggregator (D-635). The "
            "signature is verified over the raw bytes before anything is parsed, the "
            "tenant is resolved from the run WHYB Voice opened rather than from the "
            "payload, and a deployment with no provider secret answers 404 — an "
            "unverifiable feed here marks accounts verified on anyone's say-so."
        ),
        credential="available_provider",
    ),
    "POST /v1/auth/signup": PublicRoute(
        why=(
            "Self-serve tenant creation (D-34). Authenticated but membership-LESS by "
            "design: the caller holds a verified realm token and the request is what "
            "creates the organization a permission check would need to exist first."
        ),
        credential="current_identity",
    ),
    "POST /v1/auth/signup/slug-availability": PublicRoute(
        why=(
            "Asked during self-serve signup, before any organization exists to hold a "
            "permission: whether a web address is free. Needs a verified realm token "
            "(an open directory of taken addresses otherwise) and is rate-limited as sign-in."
        ),
        credential="current_identity",
    ),
    # ---- D-170's first-party auth surface. Written per FLOW and mirrored across the
    # two realms deliberately: a reason true for one realm and not the other would mean
    # the realm boundary had been drawn in the wrong place.
    "POST /v1/auth/admin/login": PublicRoute(
        why=(
            "The front door: by definition there is no session yet. The PASSWORD is the "
            "credential, verified by `authenticate_subject` under Argon2id, and an unknown "
            "address costs the same wall-clock time and returns the same body as a wrong one "
            "(D-170), so this route is not an existence oracle. Throttled per subject."
        ),
        credential="sign_in",
    ),
    "POST /v1/auth/client/login": PublicRoute(
        why=(
            "The front door: by definition there is no session yet. The PASSWORD is the "
            "credential, verified by `authenticate_subject` under Argon2id, and an unknown "
            "address costs the same wall-clock time and returns the same body as a wrong one "
            "(D-170), so this route is not an existence oracle. Throttled per subject."
        ),
        credential="sign_in",
    ),
    "POST /v1/auth/admin/login/otp": PublicRoute(
        why=(
            "Second factor. A cookie DOES arrive — the one `login` issued with `mfa_verified_at "
            "IS NULL` — so `verify_session` is the credential, and this is the single route "
            "such a session may reach. Exempt from the registry because there is no permission "
            "to hold until the factor is answered."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/client/login/otp": PublicRoute(
        why=(
            "Second factor. A cookie DOES arrive — the one `login` issued with `mfa_verified_at "
            "IS NULL` — so `verify_session` is the credential, and this is the single route "
            "such a session may reach. Exempt from the registry because there is no permission "
            "to hold until the factor is answered."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/admin/login/otp/resend": PublicRoute(
        why=(
            "Re-sends the code for the half-authenticated session above: same cookie, same "
            "credential, same one-route ceiling. Always 202, so it says nothing about whether a "
            "challenge was outstanding."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/client/login/otp/resend": PublicRoute(
        why=(
            "Re-sends the code for the half-authenticated session above: same cookie, same "
            "credential, same one-route ceiling. Always 202, so it says nothing about whether a "
            "challenge was outstanding."
        ),
        credential="verify_session",
    ),
    "GET /v1/auth/admin/session": PublicRoute(
        why=(
            "Reads back who the cookie says you are. `verify_session` is the credential; with "
            "no cookie it is a 401, so the route discloses nothing to the world. Exempt because "
            "'am I logged in' cannot itself require a permission."
        ),
        credential="verify_session",
    ),
    "GET /v1/auth/client/session": PublicRoute(
        why=(
            "Reads back who the cookie says you are. `verify_session` is the credential; with "
            "no cookie it is a 401, so the route discloses nothing to the world. Exempt because "
            "'am I logged in' cannot itself require a permission."
        ),
        credential="verify_session",
    ),
    "GET /v1/auth/client/session/status": PublicRoute(
        why=(
            "One boolean, signed in or not, for the public site's header. It runs the same "
            "`verify_session` as `/session` but answers 200 either way, so a signed-out visitor "
            "is not a 401 in the console; it names no user, tenant or session. Client realm "
            "only."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/admin/session/refresh": PublicRoute(
        why=(
            "Rotates the session token. The cookie is the credential and the rotation is "
            "single-use, so a replayed refresh fails closed rather than minting a second live "
            "session."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/client/session/refresh": PublicRoute(
        why=(
            "Rotates the session token. The cookie is the credential and the rotation is "
            "single-use, so a replayed refresh fails closed rather than minting a second live "
            "session."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/admin/logout": PublicRoute(
        why=(
            "Revokes the current session. The cookie is the credential; with none it is a 401. "
            "Requiring a permission to log out would strand a session that has lost one."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/client/logout": PublicRoute(
        why=(
            "Revokes the current session. The cookie is the credential; with none it is a 401. "
            "Requiring a permission to log out would strand a session that has lost one."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/admin/logout/all": PublicRoute(
        why=(
            "Revokes every session for the subject — the control a person reaches for when they "
            "believe they are compromised, which is exactly when a permission check is the "
            "wrong obstacle."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/client/logout/all": PublicRoute(
        why=(
            "Revokes every session for the subject — the control a person reaches for when they "
            "believe they are compromised, which is exactly when a permission check is the "
            "wrong obstacle."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/admin/password/change": PublicRoute(
        why=(
            "The signed-in password change (ASVS 5.0 6.2.3 / 7.4.3). It is not open: it "
            "takes the session cookie AND the caller's CURRENT password, and on this realm "
            "a second factor proved inside REAUTH_MAX_AGE as well. It is here rather than "
            "behind a permission because a person changing their own credential holds no "
            "role that is relevant to it — the same reasoning as /logout/all, which is the "
            "control this one completes."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/client/password/change": PublicRoute(
        why=(
            "The signed-in password change (ASVS 5.0 6.2.3 / 7.4.3). It is not open: it "
            "takes the session cookie AND the caller's CURRENT password, which on the "
            "client realm is the only presence evidence there is — no mfa_verified_at is "
            "ever stamped here. It is here rather than behind a permission because a "
            "person changing their own credential holds no role that is relevant to it."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/client/mobile-number": PublicRoute(
        why=(
            "A signed-in person adds, changes or removes the mobile number on their own "
            "login (D-976). It is not open: it takes the client session cookie and names "
            "no account, so it can only change the row of the person whose session sent "
            "it. Here rather than behind a permission for the reason /password/change is, "
            "and an operator's view-as session holds no client cookie to reach it with."
        ),
        credential="_authenticated",
    ),
    "GET /v1/auth/client/accounts": PublicRoute(
        why=(
            "The accounts a signed-in person can open, so `/c` offers a choice to someone "
            "in more than one instead of refusing with `org_required`. It is not open: it "
            "takes the client session cookie, names no account and reads only the caller's "
            "own memberships through `user_session`; an operator's view-as session holds "
            "no client cookie to reach it with."
        ),
        credential="_authenticated",
    ),
    "POST /v1/auth/admin/stay-signed-in": PublicRoute(
        why=(
            "An operator's own 'Stay signed in' switch (D-766). It is not open: it takes an "
            "admin session cookie that has completed the second factor (`_authenticated`), "
            "switching ON also needs a second factor proved inside REAUTH_MAX_AGE, and it "
            "names no account — it can only change the one whose session sent it. Here "
            "rather than behind a permission for the reason /password/change is: a person "
            "changing their own session length holds no role that is relevant to it."
        ),
        credential="_authenticated",
    ),
    "POST /v1/auth/admin/otp/request": PublicRoute(
        why=(
            "Issues a code to an already-authenticated subject for a step-up. The cookie is the "
            "credential; always 202."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/client/otp/request": PublicRoute(
        why=(
            "Issues a code to an already-authenticated subject for a step-up. The cookie is the "
            "credential; always 202."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/admin/otp/verify": PublicRoute(
        why=(
            "Answers the step-up challenge above. Cookie plus code, both required, attempts "
            "capped on the row and in Redis."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/client/otp/verify": PublicRoute(
        why=(
            "Answers the step-up challenge above. Cookie plus code, both required, attempts "
            "capped on the row and in Redis."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/admin/step-up": PublicRoute(
        why=(
            "Step-up re-authentication (C-09, D-178). Mails a `step_up`-purpose code to the "
            "mailbox on file for the caller's OWN subject — there is no address parameter — so "
            "it grants no capability a live admin session does not already have. Always 202."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/admin/step-up/verify": PublicRoute(
        why=(
            "Answers the step-up challenge above and restamps `mfa_verified_at`. Cookie plus "
            "code, both required, attempts capped on the row and in Redis; the rotation carries "
            "`absolute_expires_at` forward so re-proving cannot extend the session."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/client/step-up": PublicRoute(
        why=(
            "The client realm's action code (D-730). Mails a `step_up`-purpose code to the "
            "mailbox on file for the caller's OWN subject — no address parameter — so it "
            "grants nothing a live client session does not already have. Always 202."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/client/step-up/verify": PublicRoute(
        why=(
            "Answers the code above and records a single-use proof for the one action it "
            "names (exports, credentials, outbound endpoints). Cookie plus code, attempts "
            "capped in Redis; it changes no session."
        ),
        credential="verify_session",
    ),
    "POST /v1/auth/admin/password/reset/request": PublicRoute(
        why=(
            "GENUINELY OPEN, and it must be: a person who cannot log in is the entire audience. "
            "It answers 202 with an empty body whatever the address, so it discloses no "
            "account's existence — the defect found in the reference at `check-identifier` and "
            "refused here. Rate limited by address and by caller ip. "
            "`enforce_same_origin` is named "
            "as the credential because it is what actually stands in — it stops a "
            "third-party page posting here — and NOT because it proves anything about "
            "who is asking. Nothing can: that is the route's purpose."
        ),
        credential="enforce_same_origin",
    ),
    "POST /v1/auth/client/password/reset/request": PublicRoute(
        why=(
            "GENUINELY OPEN, and it must be: a person who cannot log in is the entire audience. "
            "It answers 202 with an empty body whatever the address, so it discloses no "
            "account's existence — the defect found in the reference at `check-identifier` and "
            "refused here. Rate limited by address and by caller ip. "
            "`enforce_same_origin` is named "
            "as the credential because it is what actually stands in — it stops a "
            "third-party page posting here — and NOT because it proves anything about "
            "who is asking. Nothing can: that is the route's purpose."
        ),
        credential="enforce_same_origin",
    ),
    "POST /v1/auth/admin/password/reset/confirm": PublicRoute(
        why=(
            "The EMAILED TOKEN is the credential — random bytes, stored only as a hash, single- "
            "use, consumed in the same transaction that changes the password and revokes every "
            "existing session. A deleted or disabled subject is refused with a 422 rather than "
            "raising, which is the reference's `auth.service.ts:996` defect."
        ),
        credential="confirm_password_reset",
    ),
    "POST /v1/auth/client/password/reset/confirm": PublicRoute(
        why=(
            "The EMAILED TOKEN is the credential — random bytes, stored only as a hash, single- "
            "use, consumed in the same transaction that changes the password and revokes every "
            "existing session. A deleted or disabled subject is refused with a 422 rather than "
            "raising, which is the reference's `auth.service.ts:996` defect."
        ),
        credential="confirm_password_reset",
    ),
    "POST /v1/auth/admin/bootstrap/confirm": PublicRoute(
        why=(
            "The first administrator on a bare host, where requiring a session is a chicken and "
            "egg. The emailed bootstrap token is the credential, hashed at rest and single-use, "
            "and the route refuses outright once any operator holds a password (409) so it "
            "cannot become a back door after go-live."
        ),
        credential="confirm_bootstrap",
    ),
    "POST /v1/auth/client/invitations/accept": PublicRoute(
        why=(
            "An invitee has no account until this call succeeds, so there is no session to "
            "require. The invitation token is the credential — hashed at rest, single-use, "
            "consumed in the transaction that creates the membership and sets the password."
        ),
        credential="accept_with_password",
    ),
    "POST /reports/v1/csp": PublicRoute(
        why=(
            "The Content-Security-Policy violation collector (D-541), and the ONE route in "
            "this process with no credential of any kind: a browser's reporting agent holds "
            "nothing of ours and can be given nothing, so there is no signature, no shared "
            "secret, no allowlisted address and no cookie to name here. The credential slot "
            "below is filled by ADMISSION CONTROL and the name says so — a strict content "
            "type checked before the body is read, a 16 KiB bounded stream, its own "
            "rate-limit profile, and a refusal of every report whose `document-uri` is not "
            "one of our own console origins, which is what stops the endpoint being free "
            "log storage for somebody else's website. It writes no row, answers 204 to "
            "everything it accepts and to everything it cannot read, and what it logs has "
            "been stripped to origins and directive names (hard rule 6)."
        ),
        # Not authentication and the symbol is named to admit it. A stranger can put our
        # origin in a JSON body; what this refuses is a report about a page we do not serve.
        credential="require_own_console_origin",
    ),
    "POST /v1/worker/engine-actions/{engine}/{tool}": PublicRoute(
        why=(
            "The in-call tools (opt-out, call-back, call-back cancel, handoff, and the "
            "read-only search of the business's own knowledge) called by the engine running "
            "the call as its agent's custom actions (D-678 phase 2, D-1097). MUTATING. The "
            "credential is a per-vendor-agent secret we mint, hold "
            "sealed on the agent's engine route and send as the action's header; the url "
            "names the agent, the header is compared in constant time, and an unknown "
            "agent, an inactive route and a wrong header are one 401. Writes run under the "
            "route's tenant RLS and act only on a live call the platform itself reports for "
            "that agent whose customer number matches the one the caller gave, so the "
            "number written is never the model's string."
        ),
        credential="verify_agent_secret",
    ),
    "GET /v1/worker/engine-lookups/bolna": PublicRoute(
        why=(
            "The same caller lookup as Bolna asks it (D-1097): a GET with the number, the "
            "agent and the call in the query, and a bearer token. READ-ONLY. The token is "
            "derived from the intake key, is written only into the agents we publish, and is "
            "compared in constant time; a wrong or missing one is a 401 before anything is "
            "read. The answer is the same few short values from that agent's tenant only."
        ),
        credential="verify_lookup_bearer",
    ),
    "POST /v1/worker/engine-actions/{engine}/client/{name}": PublicRoute(
        why=(
            "A CLIENT's own in-call action (D-700: calendar, WhatsApp, payment link, sheet, "
            "CRM, caller lookup, their API) called by the voice platform as its agent's "
            "custom action. MUTATING on the client's own systems. The same credential as "
            "the platform's four actions: the per-vendor-agent secret, compared in constant "
            "time, one 401 for every failure. It acts only "
            "on a live call the platform reports for that agent, the caller's number is the "
            "platform's record of the call, and only an action that is live on that agent "
            "in our database runs, under the route's tenant RLS."
        ),
        credential="verify_agent_secret",
    ),
    "GET /v1/worker/voice": PublicRoute(
        why=(
            "Our own call loop asking whether its secret is the console's (D-1098), so a wrong one "
            "is seen before a call meets it. Reads nothing and answers one word. The same standing "
            "secret as the routes below, with the same 401."
        ),
        credential="verify_loop",
    ),
    "POST /v1/worker/voice/open": PublicRoute(
        why=(
            "Our own call loop (`apps/voice-worker`, D-1097) asking for the session of a call "
            "whose audio has just reached it. MUTATING (it marks the call answered). The "
            "credential is the loop's one standing secret, `VOICE_WORKER_API_TOKEN`, compared in "
            "constant time and refused while unset. It names no tenant: the call is known from a "
            "claim we signed into the stream address, or from the phone company's own record, "
            "and the work runs under that call's tenant RLS. The answer carries this one call's "
            "provider keys and is never stored."
        ),
        credential="verify_loop",
    ),
    "POST /v1/worker/voice/measure": PublicRoute(
        why=(
            "The loop's delay measure asking for a session for a made-up business "
            "(`worker/voice_measure`). Reads and writes no client row. The answer carries our "
            "provider keys, so beside the same standing secret it answers only while an operator "
            "has the console's `voice_worker_measure_keys` on, and is never stored."
        ),
        credential="verify_loop",
    ),
    "POST /v1/worker/voice/server": PublicRoute(
        why=(
            "The call loop's own server saying every five minutes how it stands (D-1140): disk, "
            "processor, memory, its certificate's last day. MUTATING, one Redis key that the next "
            "report replaces. The same standing secret, read before the body. It names no call "
            "and no client."
        ),
        credential="verify_loop",
    ),
    "POST /v1/worker/voice/{engine_call_id}/end": PublicRoute(
        why=(
            "The loop's one report of a finished call (D-1097). MUTATING, once per call: the "
            "first report is kept and a repeat changes nothing. The same standing secret. The "
            "tenant comes from the call id we minted, the report must name the same phone "
            "company call as our row, and it is sealed before it is stored."
        ),
        credential="verify_loop",
    ),
    "POST /v1/worker/voice/{engine_call_id}/so-far": PublicRoute(
        why=(
            "The loop's account of a call that goes on (D-1122), so one that dies leaves it. "
            "MUTATING: it replaces the sealed account of a call still live on our own row, and "
            "nothing once that call is reported or settled. The same standing secret, and the "
            "same match with our row's phone company call as the report."
        ),
        credential="verify_loop",
    ),
    "POST /v1/worker/voice/{engine_call_id}/leaving": PublicRoute(
        why=(
            "The loop saying it is about to end a call (D-1122). MUTATING: it removes the mark "
            "that would have the caller connected to the agent again. The same standing secret. "
            "It reads and answers nothing about the call."
        ),
        credential="verify_loop",
    ),
    "POST /v1/worker/voice/{engine_call_id}/cannot-begin": PublicRoute(
        why=(
            "The loop saying it could not begin a call (D-1144). MUTATING: the caller goes to "
            "their business's phone or one sentence, and to no second stream. The same standing "
            "secret. It reads and answers nothing about the call."
        ),
        credential="verify_loop",
    ),
    "POST /v1/worker/voice/{engine_call_id}/hand-over": PublicRoute(
        why=(
            "The loop asking for a live caller to be put through to a person (D-1097). MUTATING. "
            "The same standing secret. It takes no number: the person rung is whoever the "
            "client's roster has on duty at that minute, and only a call that is live on our own "
            "row is moved."
        ),
        credential="verify_loop",
    ),
    "GET /v1/public/rate-card": PublicRoute(
        why=(
            "The self-serve rate card for the public site (D-545): the live list rate, "
            "the lowest effective rate a pack delivers, and the pack ladder priced at that "
            "rate. GENUINELY OPEN, and it must be: the reader is the marketing site's "
            "server, which holds no session, and the body is five code constants plus one "
            "console setting, identical for everyone — no tenant, no principal, nothing "
            "about the caller is read or returned. The same builder serves the "
            "authenticated `/v1/billing/topups/packs`, so this discloses nothing a "
            "signed-in client could not already see. Reads nothing but a setting, writes "
            "nothing, its own `public_read` rate profile and a 60s public cache."
        )
    ),
    "GET /v1/public/partner-terms": PublicRoute(
        why=(
            "The partner programme's terms for the public /partners page (D-1055): the reward "
            "a partner receives as calling credit, or null while the founder has not set it, "
            "and the smallest first payment that counts. GENUINELY OPEN: the reader is the "
            "marketing site's server, which holds no session, and the body is one console "
            "setting and one code constant, identical for everyone. No tenant, principal or "
            "partner code is read or returned. Writes nothing, its own `public_read` rate "
            "profile and a 60s public cache."
        )
    ),
    "GET /v1/public/business-types": PublicRoute(
        why=(
            "The business types every picker renders, read by signup before its caller has "
            "an organization. GENUINELY OPEN: the body is `whyb_shared/verticals.json` "
            "as shipped (keys, labels, hints and example placeholders), identical for "
            "everyone; no tenant, principal or setting is read. Writes nothing, its own "
            "`public_read` rate profile and a 300s public cache."
        )
    ),
    "GET /v1/public/signup-terms": PublicRoute(
        why=(
            "The agreements and the no-cold-calls pledge the signup form's two ticks accept, "
            "read before its caller has an organization. GENUINELY OPEN: the body is the "
            "published documents' titles and versions (each document is public on /legal), "
            "the acceptance wording and the pledge text, all code constants identical for "
            "everyone; no tenant, principal or setting is read. Writes nothing, `public_read`."
        )
    ),
    "GET /v1/public/status": PublicRoute(
        why=(
            "The public status page at status.whybvoice.com (D-701): whether phone calls, "
            "numbers, the dashboard and the assistant are working, and the incidents an "
            "operator or the outage playbook chose to post. GENUINELY OPEN, because the "
            "reader is anyone whose calls are failing, signed in or not. It returns only "
            "rows marked public, with their authored title, component and times: no "
            "account, agent, alarm code or count of affected clients is read into the "
            "body. Writes nothing, its own `public_read` rate profile and a 30s public cache."
        )
    ),
}


class PublicRouteError(RuntimeError):
    """The check could not be run — a broken premise, not a verdict."""


def build_app() -> FastAPI:
    """The live app, imported the way `check_openapi_fresh` imports it: inside a
    function, so `--help` and an import of this module cost no bootstrap."""
    from apps.api.main import app

    return app


def exempt_routes(app: FastAPI) -> dict[str, APIRoute]:
    """`"METHOD /path"` -> route, for exactly the routes the RBAC registry skips.

    The prefix test is READ FROM `rbac` rather than restated here. Restating it is how the
    two would drift apart, and the direction of that drift is a route this check believes
    is guarded while the registry believes it is public.
    """
    from apps.api.core.rbac import PUBLIC_PREFIXES, iter_api_routes

    found: dict[str, APIRoute] = {}
    for route in iter_api_routes(app):
        if not any(route.path.startswith(prefix) for prefix in PUBLIC_PREFIXES):
            continue
        for method in sorted(route.methods or []):
            found[f"{method} {route.path}"] = route
    return found


def undeclared(exempt: dict[str, APIRoute]) -> list[str]:
    """Question 1. A route the world may call that nobody wrote down."""
    return sorted(
        f"{key} is exempt from the RBAC registry and is in no UNAUTHENTICATED_ROUTES entry"
        for key in exempt
        if key not in UNAUTHENTICATED_ROUTES
    )


def stale_declarations(exempt: dict[str, APIRoute]) -> list[str]:
    """Question 2. A declaration outliving its route."""
    return sorted(
        f"{key} is declared public but is not a live exempt route — delete the entry"
        for key in UNAUTHENTICATED_ROUTES
        if key not in exempt
    )


def empty_prefixes(exempt: dict[str, APIRoute]) -> list[str]:
    """Question 3. A prefix that exempts nothing today and everything tomorrow."""
    from apps.api.core.rbac import PUBLIC_PREFIXES

    covered = {key.split(" ", 1)[1] for key in exempt}
    return sorted(
        f"PUBLIC_PREFIXES entry {prefix!r} matches no live route — it is a standing "
        "exemption for whatever is mounted under it next"
        for prefix in PUBLIC_PREFIXES
        if not any(path.startswith(prefix) for path in covered)
    )


def unbacked_credentials(exempt: dict[str, APIRoute]) -> list[str]:
    """Question 4. The registry's own promise, checked against the handler's module.

    A NAME rather than a call graph on purpose: the question here is "does the module that
    serves this route REFERENCE the verification this row claims", which is decidable and
    fails loudly on a rename. Whether the verification is correct is the module's tests'
    job, and is said so in the docstring above.
    """
    problems: list[str] = []
    for key, declared in sorted(UNAUTHENTICATED_ROUTES.items()):
        route = exempt.get(key)
        if route is None:
            continue  # `stale_declarations` already named it.
        method = key.split(" ", 1)[0]
        if declared.credential is None:
            if method in _MUTATING:
                problems.append(
                    f"{key} mutates and names no credential — an unauthenticated write "
                    "needs something standing in for a session"
                )
            continue
        if declared.credential not in _referenced_names(route):
            problems.append(
                f"{key} claims {declared.credential!r} as its credential, which is not "
                f"referenced by {getattr(route.endpoint, '__module__', '?')}"
            )
    return problems


def _referenced_names(route: APIRoute) -> frozenset[str]:
    """Every name the handler's module actually REFERENCES, off the AST.

    A substring search over the source would be satisfied by a comment or a docstring
    mentioning the verifier — which is exactly the weakness this check was written from
    (`route-discipline-check.js` regexes the route config's source text, so a commented-out
    guard reads as a guard). Names, attributes and imports only; prose does not count.
    """
    module = inspect.getmodule(route.endpoint)
    if module is None:  # pragma: no cover - every handler here is a module-level def
        raise PublicRouteError(f"cannot locate the module serving {route.path}")
    tree = ast.parse(inspect.getsource(module))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add(alias.asname or alias.name)
    return frozenset(names)


def decorated_but_unenforced(exempt: dict[str, APIRoute]) -> list[str]:
    """Question 5. A permission label on a route the registry never reads."""
    return sorted(
        f"{key} declares permission {(route.openapi_extra or {})['x-whyb-permission']!r} "
        "but is under a public prefix, so the registry never checks it — the label reads "
        "as protection in the OpenAPI schema and the generated client"
        for key, route in exempt.items()
        if (route.openapi_extra or {}).get("x-whyb-permission")
    )


def thin_reasons() -> list[str]:
    return sorted(
        f"{key}: reason is {len(entry.why.strip())} characters; {_MIN_REASON} is the floor"
        for key, entry in UNAUTHENTICATED_ROUTES.items()
        if len(entry.why.strip()) < _MIN_REASON
    )


def audit(app: FastAPI) -> list[str]:
    """Every way the unauthenticated surface currently disagrees with its declaration."""
    exempt = exempt_routes(app)
    if not exempt:
        raise PublicRouteError(
            "no exempt routes found. Either PUBLIC_PREFIXES is empty or route discovery "
            "is broken — a clean report from a check that found nothing to check is not a "
            "clean report."
        )
    return [
        *undeclared(exempt),
        *stale_declarations(exempt),
        *empty_prefixes(exempt),
        *unbacked_credentials(exempt),
        *decorated_but_unenforced(exempt),
        *thin_reasons(),
    ]


def main() -> int:
    try:
        problems = audit(build_app())
    except PublicRouteError as exc:
        print(f"FAIL check_public_routes: {exc}", file=sys.stderr)
        return 2

    if problems:
        print(
            "FAIL check_public_routes — the unauthenticated surface is not what we say:",
            file=sys.stderr,
        )
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        print(
            "\n  Either guard the route (`Depends(requires(...))` + `permission_meta(...)`) "
            "or add an UNAUTHENTICATED_ROUTES entry saying why the world may call it and "
            "what it verifies instead.",
            file=sys.stderr,
        )
        return 1

    print(
        f"OK check_public_routes: {len(UNAUTHENTICATED_ROUTES)} unauthenticated routes, "
        "all declared and backed"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
