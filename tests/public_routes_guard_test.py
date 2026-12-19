"""The public-route guardrail, proved against the states it exists to catch (D-173).

`scripts/check_public_routes.py` claims that the unauthenticated surface of `apps/api` is
enumerated rather than inherited from a path prefix, and that every mutating entry names a
credential the handler's module actually contains. A check making those claims while blind
to a violation would be the worst possible outcome here: it would put a green tick beside
a route that the RBAC boot assertion skips and that nobody declared — which is to say, an
open endpoint that two guardrails agree is somebody else's problem.

Three kinds of test, the shape the newer guardrails established:

- **wiring** — pointed at the REAL app, so a check that has drifted from what `rbac`
  actually skips fails here. Including the partition test: guarded and public must cover
  the route table between them, with nothing in both and nothing in neither.
- **detection** — one minimal mutation that IS the violation, applied to the real app or
  the real registry, asserted to be named.
- **calibration** — the shape that is legitimately exempt and legitimately mutating (a
  signed webhook), pinned so the credential clause cannot be quietly relaxed into always
  passing.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace

import pytest
from apps.api.core import rbac
from apps.api.main import app
from fastapi import APIRouter
from scripts import check_public_routes as guard


@pytest.fixture
def exempt() -> dict[str, object]:
    return guard.exempt_routes(app)


@pytest.fixture
def extra_public_route() -> Iterator[str]:
    """Mount one route under a live public prefix, then take it away again.

    The REAL app rather than a fixture app: the violation this guards is "somebody adds a
    route to the auth module", and the only faithful rehearsal of that is adding one to
    the app the process serves. Restored in a `finally` so no later test sees it.
    """
    before = list(app.router.routes)
    router = APIRouter()

    @router.post("/v1/auth/negative-control")
    async def _negative_control() -> dict[str, str]:  # pragma: no cover - never called
        return {"ok": "never"}

    app.include_router(router)
    app.openapi_schema = None
    try:
        yield "POST /v1/auth/negative-control"
    finally:
        app.router.routes = before
        app.openapi_schema = None


# --- wiring -------------------------------------------------------------------


class TestWiring:
    def test_the_public_and_guarded_sets_partition_the_route_table(
        self, exempt: dict[str, object]
    ) -> None:
        """Between this check and `assert_policy_registry_complete` every route is judged
        exactly once. A route in both would be judged twice by rules that can disagree; a
        route in neither is the hole both checks exist to close."""
        every = {
            f"{method} {route.path}"
            for route in rbac.iter_api_routes(app)
            for method in sorted(route.methods or [])
        }
        guarded = {
            key
            for key in every
            if not any(key.split(" ", 1)[1].startswith(p) for p in rbac.PUBLIC_PREFIXES)
        }
        assert guarded & set(exempt) == set()
        assert guarded | set(exempt) == every
        assert set(exempt) == set(guard.UNAUTHENTICATED_ROUTES)

    def test_the_surface_is_small_enough_to_read(self, exempt: dict[str, object]) -> None:
        """Not a rule, a tripwire. This registry is meant to be short enough that a human
        reads the whole thing in a review; if it doubles, that is the conversation, not a
        silent edit. Raising the bound is deliberate and shows up in a diff.

        RAISED 20 -> 36 when D-170's first-party auth landed. The jump is 24 routes in one
        change and it is not drift: twelve flows, mirrored across the admin and client
        realms, every one of which is unauthenticated by definition because it is how a
        person BECOMES authenticated. The realm mirroring is why this bound now moves in
        twos — a flow that existed for one realm and not the other would mean the boundary
        had been drawn in the wrong place. 36 leaves room for the frontend slice to add
        nothing and for one more pair; a third pair is the conversation this tripwire is
        for.

        RAISED 36 -> 37 by D-541, and by ONE rather than by a pair because this addition is
        not a realm flow: `POST /reports/v1/csp` is the browser's own reporting agent
        telling us the Content-Security-Policy refused something, and there is one policy
        across both consoles. It is also the only entry in the registry with no credential
        at all — every other row names a signature, a secret, an allowlisted address or a
        cookie — so it is the row to re-read first if this bound is ever raised again.

        RAISED 37 -> 38 by D-545, again by ONE and again not a realm flow: `GET
        /v1/public/rate-card` is the marketing site's server reading the self-serve rate
        card so `/pricing` can lead with "from ₹X/min" and the ROI calculator can run at
        the live list rate instead of a typed copy of it. It is the SECOND row with no
        credential, and the first that is a plain read rather than a report: its body is
        five code constants and one console setting, identical for everyone, served by
        the same builder as the authenticated `/packs` read. A third credential-less row
        is the conversation this tripwire is for.

        RAISED 38 -> 40 by the self-service password change, and this one IS a realm pair,
        which is what the bound was written to expect: `POST /v1/auth/{admin,client}/
        password/change`. Both carry `verify_session`, so neither is credential-less --
        they sit here for the reason `/logout/all` does, one row above them, and the two
        controls are halves of one answer. A person who believes they are compromised must
        be able to end every other session AND rotate the credential those sessions were
        opened with; a permission check is the wrong obstacle in front of either, because
        changing your own password is not a role you hold. The pair moves the count by two
        and the surface by nothing a reader has to newly understand.

        RAISED by `POST /hooks/v1/kyc/{provider}` (D-635). It is a VENDOR callback like
        `/hooks/v1/razorpay`, not a first-party worker route: the credential is an HMAC over
        the raw body rather than a Bearer token we issued, and the caller is a licensed KYC
        aggregator.

        WHAT IT WRITES IS THE UNCOMFORTABLE PART, and it is stated plainly rather than
        argued away: a delivery this route accepts marks a client VERIFIED, which is the
        gate on buying a number and on dialling at all. A forged one would hand an
        unverified business a phone number. That is the whole reason
        `kyc_webhook_bad_signature` exists and the reason its refusal may never be softened
        to make a vendor's deliveries land.

        WHAT KEEPS IT INSIDE THE PROPERTY THIS TRIPWIRE PROTECTS: **it takes no tenant id.**
        The run is resolved from `(provider, provider_ref)` — a pair WE wrote before the
        client could reach the provider — and the tenant is read off that row, never off the
        body, so even a leaked signing secret cannot name an account to verify; it can only
        report on a run that already exists. The signature is checked over the raw bytes
        BEFORE anything is parsed. The write is idempotent (a unique `(provider,
        provider_ref)` and a CAS out of `created`), so a redelivery changes nothing and a
        replay cannot flip a verified account to failed. A deployment with no provider
        configured answers 404 rather than confirming the endpoint exists. And it is bounded
        by `webhook_verification` in `core/ratelimit.RULES` rather than by nginx alone.

        A SECOND vendor-callback route, or any change that let this one take the tenant from
        the payload, is the conversation this paragraph is for.

        RAISED 49 -> 50 by `POST /v1/worker/engine-actions/{engine}/{tool}` (D-682): the
        in-call tools on a hosted voice platform, which calls our API as a custom action.
        One route for all four tools rather than four. The credential is a per-agent secret
        we generate and seal, compared in constant time before the body is read; an unknown
        agent, an inactive route and a wrong secret all get the same 401. It writes opt-outs
        and call-backs through the same functions every other path uses.

        RAISED by D-700, the client's OWN in-call actions:
        `POST /v1/worker/engine-actions/{engine}/client/{name}` (the hosted platform's
        custom action, the same per-agent secret, workspace check and live-call check as
        the route above). It takes no tenant id and no phone number: the caller's number is
        the platform's or our record of the call, and only an action live on that agent in
        our database runs, under the tenant's RLS. It ends in the one executor
        (`actions/in_call.run_in_call_action`).

        RAISED 52 -> 58. One is `GET /v1/public/status` (D-701), the public status page: a
        credential-less read, like the rate card, of incidents an operator chose to publish,
        with nothing about any one client in it. The other five are D-703's self-serve
        client account and Google sign-in (`/v1/auth/client/sign-in-options`,
        `signup/start`, `signup/complete`, `google/start`, `google/complete`), which are how
        a person becomes authenticated and so cannot require it. They are client realm only
        by decision (operators stay on email and a second factor), so they do not pair.
        Each is behind the same-origin check and its own throttle; the two Google halves are
        bound by a `__Host-` cookie, PKCE and a signed state.

        RAISED 58 -> 59 for `POST /v1/worker/engine-lookups/{engine}` (D-716): the voice
        platform's caller lookup, authenticated by its v2 signature under a secret it
        minted per agent, read-only.

        RAISED 59 -> 61 for the client realm's action code (D-730),
        `POST /v1/auth/client/step-up` and `/step-up/verify`: the twins of the admin realm's
        pair, exempt from the RBAC registry for the same reason (they prove a session is
        still its owner rather than grant a permission). Each needs the caller's own live
        session and grants it nothing it did not already have.

        LOWERED 61 -> 50 by D-763, which removed the Bearer-token `/v1/worker/*` routes of
        our former own call loop. The three `/v1/worker/*` routes left are the hosted voice
        platform's in-call actions and caller lookup, each authenticated per agent.

        RAISED 50 -> 51 for `POST /v1/auth/admin/stay-signed-in` (D-766): an operator's own
        session-length switch. It needs a second-factor-complete admin session and changes
        only the account whose session sent it, so it grants no permission to gate.

        RAISED 51 -> 53 for `GET` and `POST /hooks/v1/meta/whatsapp` (D-784), the second
        vendor-callback route the D-635 paragraph asks to be a conversation. GET is Meta's
        subscription handshake, answered only when the verify token matches. POST is
        checked against `X-Hub-Signature-256` over the raw bytes before parsing, takes no
        tenant id (the worker resolves the account from the WABA id we recorded at connection,
        under that account's own RLS GUC), and only queues the event.

        RAISED 53 -> 54 for `POST /hooks/v1/ingest/push/{webhook_id}` (D-942), the lead
        push from IndiaMART, the property portals and LeadSquared. It is the twin of
        `POST /hooks/v1/ingest/{webhook_id}` for senders that post to a URL and cannot add a
        header: the same per-source secret, read from the `token` query parameter (or the
        header), compared in constant time by the same `verify_ingest_secret` before the
        body is read. It takes no tenant id (the source row names the account) and refuses
        a source that is not a push source.

        RAISED 54 -> 55 for `POST /v1/auth/client/mobile-number` (D-976): a client user's
        own mobile number. It needs the client session cookie and changes only the row of
        the person whose session sent it, so like /password/change it has no permission to
        gate, and an operator's view-as session holds no client cookie to reach it.

        RAISED 55 -> 56 for `GET /v1/public/business-types`, a third credential-less read
        beside the rate card and the status page: signup renders the business-type list
        before its caller has an organization. Its body is `whyb_shared/verticals.json`
        as shipped, identical for everyone, and nothing about the caller is read.

        RAISED 56 -> 57 for `POST /v1/auth/signup/slug-availability` (wave A, W1): signup says
        a web address is taken before the form is sent. It needs the signed-in identity of the
        person signing up (`current_identity`), answers only taken or free for one slug, and
        is rate limited like signup itself.

        RAISED 57 -> 58 for `GET /v1/auth/client/accounts`: the accounts a signed-in person
        can open, so `/c` lets someone in two accounts choose instead of showing a refusal.
        Session cookie only, the caller's own memberships only (`user_session`), rate
        limited by the `/v1/auth/**` rule.

        RAISED 58 -> 59 for `GET /v1/public/partner-terms` (wave C, W11.4, D-1055): the public
        partner page states the reward, or that it is being finalised, before anyone signs
        in. Its body is one console setting and one constant, identical for everyone.

        RAISED 59 -> 62 for the three `/v1/worker/voice` routes our own call loop calls
        (D-1097): open a call, report it, put its caller through. None has a person behind it;
        each checks the loop's standing secret in constant time (`voice_service.verify_loop`)
        before reading anything, takes no tenant or agent from the request, and acts only on a
        call our own signed claim or id names.

        RAISED 62 -> 63 for `GET /v1/worker/engine-lookups/bolna` (D-1097), Bolna's caller lookup.
        It checks the secret we gave Bolna before reading anything.

        RAISED 63 -> 64 for `GET /v1/worker/voice` (D-1098), our own call loop asking whether the
        secret it holds is the console's. The same `verify_loop` as its three routes above, with
        the same 401; it reads nothing and answers one word.

        RAISED 64 -> 65 for `GET /v1/public/signup-terms`: the signup form shows the
        agreements and the no-cold-calls pledge it asks the owner to tick before anyone has
        an organization. Its body is the published documents' titles and versions, the
        acceptance wording and the pledge text, all code constants identical for everyone.

        RAISED 65 -> 67 for `POST /v1/worker/voice/{engine_call_id}/so-far` and `/leaving`
        (D-1122): our own loop keeping what was said so far, and saying it is about to end a
        call. The same `verify_loop` and 401 as its other routes; they act only on a live call
        our own id names, and answer nothing about it.

        RAISED 67 -> 68 for `POST /hooks/v1/resend` (D-1130): Resend's bounce, complaint and
        suppression reports. The Svix signature is verified over the raw bytes before parsing,
        an unset secret refuses, it takes no tenant and only queues the event.

        RAISED 68 -> 69 for `GET /v1/auth/client/session/status`: the public site's header
        asks whether a visitor is signed in without a 401 for every stranger. One boolean,
        the same `verify_session` as `/session`, client realm only.

        RAISED 69 -> 70 for `POST /v1/worker/voice/server` (D-1140): the call loop's own server
        saying how it stands. The same `verify_loop` and 401 as its other routes; it writes one
        Redis key and names no call and no client.

        RAISED 70 -> 71 for `POST /v1/worker/voice/{engine_call_id}/cannot-begin` (D-1144): our
        own loop saying it could not begin a call. The same `verify_loop` and 401 as `/leaving`;
        it acts only on a live call our own id names, and answers nothing about it."""
        assert len(exempt) <= 71, sorted(exempt)


# --- detection ----------------------------------------------------------------


class TestDetection:
    def test_a_new_route_under_a_public_prefix_is_reported(self, extra_public_route: str) -> None:
        """The whole reason this check exists: a route mounted under `/v1/auth/` is exempt
        from the RBAC registry by construction. It must not also be invisible."""
        problems = guard.audit(app)
        assert any(extra_public_route in problem for problem in problems), problems

    def test_a_declaration_for_a_route_that_no_longer_exists_is_reported(
        self, monkeypatch: pytest.MonkeyPatch, exempt: dict[str, object]
    ) -> None:
        """The registry may only shrink. A row outliving its route is a standing permission
        waiting for the path to be reused."""
        monkeypatch.setitem(
            guard.UNAUTHENTICATED_ROUTES,
            "POST /v1/auth/retired",
            guard.PublicRoute(why="a reason long enough to clear this check's length floor"),
        )
        problems = guard.audit(app)
        assert any("POST /v1/auth/retired" in problem for problem in problems), problems

    def test_a_credential_the_handler_does_not_contain_is_reported(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The clause that makes the registry a claim rather than a comment. Rename the
        verifier in the row and the row stops describing the code."""
        key = "POST /hooks/v1/razorpay"
        monkeypatch.setitem(
            guard.UNAUTHENTICATED_ROUTES,
            key,
            replace(guard.UNAUTHENTICATED_ROUTES[key], credential="verify_signature_v2"),
        )
        problems = guard.audit(app)
        assert any("verify_signature_v2" in problem for problem in problems), problems

    def test_a_mutating_route_with_no_credential_is_reported(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An unauthenticated write with nothing standing in for a session. Dropping the
        `credential` field is exactly how that would be written."""
        key = "POST /hooks/v1/razorpay"
        monkeypatch.setitem(
            guard.UNAUTHENTICATED_ROUTES,
            key,
            replace(guard.UNAUTHENTICATED_ROUTES[key], credential=None),
        )
        problems = guard.audit(app)
        assert any(key in problem and "names no credential" in problem for problem in problems)

    def test_a_permission_label_on_an_exempt_route_is_reported(
        self, exempt: dict[str, object]
    ) -> None:
        """A route under a public prefix that carries `x-whyb-permission` reads as
        protected in the OpenAPI schema and the generated TypeScript client, while the
        registry never looks at it."""
        route = exempt["POST /v1/auth/signup"]
        before = route.openapi_extra
        route.openapi_extra = {"x-whyb-permission": "org:manage"}
        try:
            problems = guard.audit(app)
        finally:
            route.openapi_extra = before
        assert any("org:manage" in problem for problem in problems), problems

    def test_a_prefix_that_covers_nothing_is_reported(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A prefix matching no live route is a standing exemption for whatever lands
        under it next — the failure mode this check was written to prevent, one level up."""
        monkeypatch.setattr(rbac, "PUBLIC_PREFIXES", (*rbac.PUBLIC_PREFIXES, "/v1/legacy/"))
        problems = guard.audit(app)
        assert any("/v1/legacy/" in problem for problem in problems), problems

    def test_a_thin_reason_is_reported(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """ "webhook" is not a reason. The floor cannot judge an argument, only refuse the
        absence of one."""
        key = "GET /healthz"
        monkeypatch.setitem(guard.UNAUTHENTICATED_ROUTES, key, guard.PublicRoute(why="webhook"))
        assert guard.thin_reasons() == [
            f"{key}: reason is 7 characters; {guard._MIN_REASON} is the floor"
        ]

    def test_broken_discovery_refuses_rather_than_passing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No exempt routes at all means discovery broke, not that the surface closed."""
        monkeypatch.setattr(rbac, "PUBLIC_PREFIXES", ())
        with pytest.raises(guard.PublicRouteError):
            guard.audit(app)


# --- calibration --------------------------------------------------------------


class TestCalibration:
    def test_a_signed_webhook_is_accepted_and_says_what_signs_it(
        self, exempt: dict[str, object]
    ) -> None:
        """Every mutating public route we have IS legitimately public and IS backed. If
        this ever passes with a `credential` of None, clause 4 has been relaxed into
        nothing."""
        mutating = {
            key: guard.UNAUTHENTICATED_ROUTES[key]
            for key in exempt
            if key.split(" ", 1)[0] in guard._MUTATING
        }
        assert mutating, "the tripwire: no mutating public routes means the set moved"
        assert all(entry.credential for entry in mutating.values()), mutating

    def test_a_read_only_probe_may_be_genuinely_open(self) -> None:
        """The health probes have no credential and must not be required to invent one —
        a liveness endpoint that needs a secret store is unrecoverable during an outage."""
        assert guard.UNAUTHENTICATED_ROUTES["GET /healthz/live"].credential is None

    def test_a_credential_named_only_in_prose_does_not_count(
        self, exempt: dict[str, object]
    ) -> None:
        """The narrowing that separates this from the check it was written from.

        `route-discipline-check.js` regexes the route config's SOURCE TEXT, so a comment
        mentioning `opsAuthGuard` satisfies it. Clause 4 reads the AST instead. This proves
        it: `verify_signature` IS in the payment webhook module's names, and a word that
        appears only in that module's prose is not — even though a substring search would
        find both.

        THE SUBJECT MOVED, and it is worth saying why rather than letting a diff say it.
        This was written against `POST /hooks/v1/clerk` and `verify_svix`, which D-177
        deleted with the identity mirror. The payment callback is the same shape — an
        unauthenticated write whose credential is an HMAC over the raw body — so the
        property is unchanged and only its example is new.
        """
        route = exempt["POST /hooks/v1/razorpay"]
        names = guard._referenced_names(route)
        assert "verify_signature" in names
        # `forgery` appears in that module's prose about why the HMAC is over raw bytes,
        # and nowhere in its code. If this ever passes, the check has gone back to reading
        # prose.
        assert "forgery" not in names
