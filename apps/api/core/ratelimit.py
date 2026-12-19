"""Named rate-limit profiles, and the fixed-window counter every surface shares.

WHAT THIS IS FOR. nginx already applies per-real-IP `limit_req` zones at the edge
(`infra/nginx/rate-zones.conf.template` names the zones and their rates). That is a real
defence and this module ADDS to it rather than replacing it, because there are three things
the edge structurally cannot do:

1. **Per-tenant.** nginx keys on `$binary_remote_addr`. One Indian SMB behind one NAT is
   the ordinary case, so per-IP alone punishes the wrong party — every user of a tenant
   shares a bucket with every other user of that tenant AND with anyone else on that
   ISP's CGNAT. The tenant is only knowable after authentication (see
   `core/auth.py::charge_tenant_quota`), which is inside the app.
2. **Per-family isolation.** The edge sees one `/hooks` vhost. Our `/hooks` routes are
   lead intake, Meta intake (GET verify + POST) and the Razorpay payment callback;
   sharing one bucket means a lead-intake flood 429s the PAYMENT webhook. They get
   separate profiles here, and ingest is keyed on the
   `webhook_id` in the path — the natural per-tenant dimension for a surface with no
   session.
3. **Cost weighting.** A 1-row read and a 20,000-row CSV export are one request each to
   nginx. `bulk_read`, `bulk_write` and `costly` below are the difference.

The edge and the app both cap bodies: `infra/nginx/whyb.conf.template` sets
`client_max_body_size` to 2m on the api vhost (20m on Pip's two upload paths only, D-781),
25m on the console vhosts and 10m on `/hooks`, and `core/middleware.MAX_BODY_BYTES` is the
app's 2 MiB. The app cap is the one that counts chunked bodies too — an earlier version of
this paragraph claimed the edge alone applied it, and that belief was the reason nobody
worried that `BodyLimitMiddleware` read `Content-Length` and therefore saw
nothing at all of a `Transfer-Encoding: chunked` body (D-135).

WHY FIXED WINDOW AND NOT A TOKEN BUCKET. A fixed window admits up to 2x the nominal rate
across a boundary, which a sliding window or GCRA would not. It is kept because the
expensive surfaces (call dispatch, campaign launch) are additionally guarded by
idempotency and spend caps, so this only has to stop obvious abuse — and because a
counter that is one INCR is a counter nobody has to reason about at 3am. If that stops
being true, the replacement is a Lua GCRA script, not a second counter alongside this one.

THE PROFILE TABLE IS ENFORCED. `tests/rate_limit_census_test.py` walks
`rbac.iter_api_routes(app)` and fails if any route resolves to no rule, so a new route
cannot be born unlimited; it also fails if a rule matches NO route, so a typo in a
pattern cannot leave a cost weight silently inert.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import time
from dataclasses import dataclass

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis

log = get_logger(__name__)

#: The Redis key namespace. Everything under it is ephemeral and expiring — a limiter
#: bucket is never a system of record (`core/redis.py`).
KEY_PREFIX = "whyb:rl"

#: How long a key outlives its window before Redis reclaims it.
_TTL_SLACK_S = 1


@dataclass(frozen=True, slots=True)
class LimitProfile:
    """One named cost class.

    `per_client` is the ceiling for ONE caller — the bearer-token fingerprint when the
    request carries one, else the client IP. `per_tenant` is the ceiling for the whole
    tenant across all of its callers, or None where the surface has no tenant (signup,
    the identity mirror).

    WHICH OF THE TWO IS LARGER IS A PROPERTY OF THE SURFACE, not an invariant. On `/v1`
    the tenant ceiling is the larger one, because many callers share one tenant. On
    `webhook_ingest` it is the smaller one, because the relationship inverts: Meta
    delivers every tenant's leads from Facebook's own addresses, so the IP dimension is a
    near-global ceiling and the per-`webhook_id` dimension is the tenant's own.

    `tenant_from_last_path_segment` is how a surface with no session still gets a tenant
    dimension: the `webhook_id` trailing `/hooks/v1/ingest/...` identifies the lead
    source, and therefore the tenant, without authenticating anything.

    `fail_closed` is what a request on this surface gets when the counter cannot be
    reached: refused with a 503 rather than let through. Reads fail open, because a
    limiter outage must not take the dashboard down while the edge's zones still stand.
    A profile that spends money or moves data in bulk fails closed, because for those the
    edge's per-IP zone is no bound at all: one address at nginx's 300r/m `client_api` zone
    is 18,000 LLM calls, dials or emails an hour (OWASP API Security Top 10 2023, API4 and
    API6).
    """

    name: str
    per_client: int
    per_tenant: int | None
    window_s: int = 60
    tenant_from_last_path_segment: bool = False
    fail_closed: bool = False


#: The one place a number is chosen. Sized against what a real screen does: the client
#: dashboard polls every 20s and a screen fans out to ~6 queries, so ~18 req/min/user is
#: ordinary and 240 is ~13x that; a tenant ceiling of 900 is ~50 concurrent users, well
#: past any SMB and still a stop on a runaway client-side loop.
PROFILES: dict[str, LimitProfile] = {
    # No app-level limit. `/healthz` must answer an uptime monitor and a load balancer
    # even while the platform is refusing everything else, and the edge's `health` zone
    # (60r/m) is the ceiling that applies. The detail behind `/healthz/ready` is gated by
    # `ops:manage`, not by volume.
    "exempt": LimitProfile("exempt", per_client=0, per_tenant=None),
    # Sign-in and account creation. The tightest profile, matching the edge's `auth`
    # zone. `tenancy/signup.py` additionally spends a per-identity and per-IP hourly
    # quota — this is the per-minute floor under it, not a replacement.
    "auth": LimitProfile("auth", per_client=20, per_tenant=None),
    "client_api": LimitProfile("client_api", per_client=240, per_tenant=900),
    # The operator console fans out harder than a client screen (a tenant list plus a
    # health strip plus a queue view), and there are few operators. No tenant dimension:
    # an operator acting on tenant X must not be throttled by tenant X's own dashboard
    # traffic, and the per-operator ceiling is the one that means anything here.
    "admin_api": LimitProfile("admin_api", per_client=300, per_tenant=None),
    # A vendor round trip, an LLM call or an email send. Each one costs money or a
    # third-party quota, and no human clicks these 30 times a minute.
    "costly": LimitProfile("costly", per_client=30, per_tenant=60, fail_closed=True),
    # The same ceiling for the one costly act that moves toward SAFETY: switching an agent
    # off. It stays available while the counter is unreachable, because refusing a client
    # who is trying to stop their agent answering calls is worse than one unmetered vendor
    # write; the per-IP nginx zone still bounds it.
    "stop": LimitProfile("stop", per_client=30, per_tenant=60),
    # Pip's file upload (D-781): each request streams up to 20 MB into storage, so it has a
    # ceiling of its own, per person and per account, below `costly`.
    "upload": LimitProfile("upload", per_client=20, per_tenant=60, fail_closed=True),
    # Bulk data OUT: the 20,000-row export, the DPDP subject export, an invoice
    # recomputed over usage_events. The tightest non-auth profile because this is the
    # shape data exfiltration takes.
    "bulk_read": LimitProfile("bulk_read", per_client=6, per_tenant=12, fail_closed=True),
    # Bulk data IN: a chunked CSV upload is several requests by design, so this is looser
    # than `bulk_read` while still bounding the write amplification.
    "bulk_write": LimitProfile("bulk_write", per_client=20, per_tenant=40, fail_closed=True),
    # Lead intake from a client's own web forms and CRMs. Keyed per `webhook_id`, which
    # IS the tenant dimension on a surface with no session, so one client's form flood
    # cannot 429 another client's leads — nor the payment and identity webhooks below.
    "webhook_ingest": LimitProfile(
        "webhook_ingest",
        per_client=600,
        per_tenant=300,
        tenant_from_last_path_segment=True,
    ),
    # The payment provider's callback. Its own bucket because losing one of these means
    # a client paid and was not credited until the reconciliation sweep.
    "webhook_payment": LimitProfile("webhook_payment", per_client=300, per_tenant=None),
    # A licensed KYC aggregator reporting one verification outcome. Its own profile and
    # not `webhook_payment`'s, because the name is what an operator reads off a 429 and
    # "payment" would send them to the wrong vendor. No tenant dimension: the tenant is
    # what the delivery is being resolved to and is unknown until after the signature
    # check, so a per-tenant bucket could not be chosen without trusting the body.
    # 120/min per address absorbs a provider's retry burst — the real traffic is one
    # delivery per verification attempt — while keeping an unauthenticated door bounded
    # by something other than nginx.
    "webhook_verification": LimitProfile("webhook_verification", per_client=120, per_tenant=None),
    # Meta's WhatsApp webhooks for every client's account (D-784). Its own bucket because the
    # name is what an operator reads off a 429. No tenant dimension: the WABA that names the
    # client is inside the signed body. Meta batches up to 1,000 updates in one delivery and
    # retries for up to 7 days, so a 429 here costs latency, never an event.
    "webhook_meta": LimitProfile("webhook_meta", per_client=600, per_tenant=None),
    # Resend's delivery reports (D-1130): one per email sent at most, from Svix's senders.
    # Resend retries for about 28 hours, so a 429 costs latency, never an event.
    "webhook_email": LimitProfile("webhook_email", per_client=600, per_tenant=None),
    # Browser-tier violation reports (D-541). Its own profile because the caller is a
    # BROWSER with no session and no tenant, and because the traffic shape is unlike every
    # other unauthenticated surface here: one page load that trips a policy can emit a
    # handful of reports in a second and then nothing for a day. 60/min per IP absorbs a
    # genuinely broken screen without letting a single address turn the collector into a
    # log-writing amplifier; there is no tenant dimension because a report names no tenant
    # (and `security/csp_reports.py` strips the page path that would have implied one).
    "csp_report": LimitProfile("csp_report", per_client=60, per_tenant=None),
    # The public self-serve rate card (D-545). Its own profile because the caller is
    # unlike every other: it is OUR OWN marketing site's server, so the per-IP dimension
    # is a ceiling on the whole site's page views rather than on one person — every
    # `/pricing`, `/roi` and homepage render is one read from one address. 600/min is
    # ten page views a second, which is the edge's `browser` zone rate for the same
    # reason (`infra/nginx/rate-zones.conf.template`), and the route costs one settings
    # read and five Decimal divisions — no database, no vendor, nothing a flood can
    # amplify. No tenant dimension because there is no tenant.
    "public_read": LimitProfile("public_read", per_client=600, per_tenant=None),
    # The public API (D-1047). `per_client` is one KEY's ceiling (the middleware keys the
    # bucket on the bearer's fingerprint; `core/auth.current_api_key` counts the key's own
    # bucket against this or the lower figure the key's owner set), `per_tenant` the whole
    # account's across every key. Below `client_api` because an integration is one process
    # where a dashboard is many people; a costly call (a dial, a launch) is weighted by the
    # rules below exactly as on the console.
    "public_api": LimitProfile("public_api", per_client=120, per_tenant=600),
    # The voice engine's door (`/v1/worker/**`: in-call actions and caller lookups), for
    # `webhook_ingest`'s reason: the caller is the engine serving EVERY tenant from a
    # handful of egress addresses, so a per-caller ceiling is a near-global one, and a 429
    # here is a caller whose opt-out or call-back was not recorded. The tenant dimension is
    # absent because the tenant is resolved from the per-agent secret, not a path segment.
    # 600 is the platform's declared per-caller ceiling, `webhook_ingest`'s number; going
    # past it is a decision-log entry (`tests/rate_limit_census_test.py`).
    "worker_api": LimitProfile("worker_api", per_client=600, per_tenant=None),
    # Anything the table does not name: 404 probes, a path that has not been routed yet.
    # NOT reachable from a mounted API route — the census test fails the build first —
    # so this exists purely so that scanning for unrouted paths is not free.
    "unmatched": LimitProfile("unmatched", per_client=60, per_tenant=None),
}


def _compile(pattern: str) -> re.Pattern[str]:
    """`/v1/leads/*/call` → a regex matching BOTH `/v1/leads/018f.../call` (what the
    middleware sees, before routing) and `/v1/leads/{lead_id}/call` (what the census test
    and the post-auth charge see, after routing).

    One matcher for both is the point: a `{lead_id}` segment is a non-empty run of
    non-slash characters, exactly like a concrete id, so the same pattern answers for the
    live path and for the route template. A second table keyed by template would be a
    second answer to "which profile is this route", and the two would drift the first
    time somebody renamed a path parameter.

    `**` is a trailing wildcard meaning "this prefix and anything under it, including
    nothing" — so `/v1/**` covers `/v1` itself.
    """
    segments = [s for s in pattern.split("/") if s]
    parts: list[str] = []
    for index, segment in enumerate(segments):
        if segment == "**":
            if index != len(segments) - 1:
                raise ValueError(f"`**` must be the last segment: {pattern}")
            parts.append("(?:/.*)?")
            break
        parts.append("/" + ("[^/]+" if segment == "*" else re.escape(segment)))
    return re.compile("^" + "".join(parts) + "$")


@dataclass(frozen=True, slots=True)
class Rule:
    """A path pattern (plus optionally the methods it applies to) → a profile name."""

    pattern: str
    profile: str
    methods: frozenset[str] | None = None

    @property
    def matcher(self) -> re.Pattern[str]:
        return _matcher(self.pattern)

    @property
    def specificity(self) -> tuple[int, int, int]:
        """How specific this rule is, so resolution never depends on table ORDER.

        Declaration-order-wins is what this table did when it was five prefixes, and it
        is the kind of coupling that turns "add a rule" into "add a rule in the right
        place, and nothing tells you where that is". Ranked by: segments matched before
        any `**`, then literal (non-wildcard) segments, then whether the rule names
        methods. `tests/rate_limit_census_test.py` asserts no two rules tie for any live
        route, so "most specific" is always a single answer.
        """
        segments = [s for s in self.pattern.split("/") if s and s != "**"]
        literals = sum(1 for s in segments if s != "*")
        return (len(segments), literals, 1 if self.methods else 0)

    def matches(self, path: str, method: str) -> bool:
        if self.methods is not None and method.upper() not in self.methods:
            return False
        return self.matcher.match(path) is not None


_COMPILED: dict[str, re.Pattern[str]] = {}


def _matcher(pattern: str) -> re.Pattern[str]:
    compiled = _COMPILED.get(pattern)
    if compiled is None:
        compiled = _compile(pattern)
        _COMPILED[pattern] = compiled
    return compiled


def _m(*methods: str) -> frozenset[str]:
    return frozenset(methods)


#: Path → profile. Order here is for the READER; resolution uses `Rule.specificity`.
#:
#: Adding a route under an existing family needs no entry — `/v1/**` and the two admin
#: prefixes cover it. An entry is needed when the route is MORE expensive than its
#: family, and the census test's "every rule matches at least one route" assertion is
#: what stops one of those entries from quietly becoming a fossil after a rename.
RULES: tuple[Rule, ...] = (
    # --- unauthenticated surfaces -------------------------------------------------
    Rule("/healthz/**", "exempt"),
    # Served outside prod only (`core/bootstrap.py`), but the limiter must still know
    # what they are in the environments that do serve them.
    Rule("/openapi.json", "exempt"),
    Rule("/docs/**", "exempt"),
    Rule("/redoc/**", "exempt"),
    Rule("/v1/auth/**", "auth"),
    Rule("/hooks/v1/ingest/**", "webhook_ingest"),
    Rule("/hooks/v1/razorpay", "webhook_payment"),
    Rule("/hooks/v1/kyc/**", "webhook_verification"),
    Rule("/hooks/v1/meta/whatsapp", "webhook_meta"),
    Rule("/hooks/v1/resend", "webhook_email"),
    # No method set, deliberately: this is a FAMILY rule (like `/hooks/v1/razorpay`
    # above) and not a cost weight over one. `tests/rate_limit_census_test` reads
    # `Rule.methods` as the structural difference between the two, and a cost weight is
    # required to be tighter than the family beneath it — there is no family beneath this
    # path, because `/reports` is its own top-level surface.
    Rule("/reports/v1/csp", "csp_report"),
    # A FAMILY rule too (no method set): `/v1/public/` is the unauthenticated read
    # surface, and anything mounted under it later inherits this ceiling rather than
    # `client_api`'s — which was sized for one signed-in person, not for a site.
    Rule("/v1/public/**", "public_read"),
    Rule("/v1/worker/**", "worker_api"),
    # The public API's family and its cost weights (D-1047).
    Rule("/api/v1/**", "public_api"),
    Rule("/api/v1/calls", "costly", _m("POST")),
    Rule("/api/v1/leads", "costly", _m("POST")),
    Rule("/api/v1/campaigns/*/contacts", "bulk_write", _m("POST")),
    Rule("/api/v1/campaigns/*/launch", "costly", _m("POST")),
    # --- families -----------------------------------------------------------------
    Rule("/v1/**", "client_api"),
    Rule("/v1/admin/**", "admin_api"),
    Rule("/v1/ops/**", "admin_api"),
    # --- cost-weighted: bulk data out ---------------------------------------------
    # ⚠ **NO METHOD FILTER, AND IT USED TO BE `GET`-ONLY (18 Sep 2026).** There are two
    # shapes of this route — `GET` and the `POST` that carries the lens in its body (D-181) —
    # and the POST is the one the console actually uses, so the tightest non-auth profile in
    # this table was bound to the shape nobody sends. The POST fell through to `client_api`:
    # 240/min instead of 6, on the full contact list, i.e. 40x the ceiling on exactly "the
    # shape data exfiltration takes", which is this profile's own words. Both shapes share
    # the permission and the `leads.export` audit row; only the limiter diverged.
    Rule("/v1/leads/export.csv", "bulk_read"),
    Rule("/v1/calls/export.csv", "bulk_read"),
    Rule("/v1/compliance/subject-export", "bulk_read", _m("POST")),
    Rule("/v1/billing/invoice", "bulk_read", _m("GET")),
    # Each row builds a whole statement (`billing/history.statement_page`), up to twelve.
    Rule("/v1/billing/statements", "bulk_read", _m("GET")),
    Rule("/v1/admin/tenants/*/invoice", "bulk_read", _m("GET")),
    # --- cost-weighted: bulk data in ----------------------------------------------
    Rule("/v1/leads/bulk", "bulk_write", _m("POST")),
    Rule("/v1/campaigns/*/contacts", "bulk_write", _m("POST")),
    # --- cost-weighted: a vendor round trip, an LLM call, or an email --------------
    # The other doors that ring a real phone. Each has its own gate (the dial gate, the trial
    # day cap), which bounds how many calls connect but not how fast the gate is asked.
    Rule("/v1/calls/*/callback", "costly", _m("POST")),
    # Make a call: the one form every screen dials through, now or at a booked time.
    Rule("/v1/one-calls", "costly", _m("POST")),
    # The swipe's WhatsApp follow-up sends a message on the client's own account (D-869).
    Rule("/v1/leads/*/whatsapp", "costly", _m("POST")),
    Rule("/v1/trial/calls", "costly", _m("POST")),
    Rule("/v1/trial/get-ready", "costly", _m("POST")),
    Rule("/v1/admin/tenants/*/trial/test-call", "costly", _m("POST")),
    Rule("/v1/inbound-lines/*/test-call", "costly", _m("POST")),
    Rule("/v1/campaigns/*/test-call", "costly", _m("POST")),
    # An inbound line's own engine agent (D-997): putting it live and saving its script are a
    # publish with its read-back, a number on it is a vendor binding, and Pip's draft is a
    # model call; the same work as `/v1/agents/*/script/apply`.
    Rule("/v1/inbound-lines/*/publish", "costly", _m("POST")),
    Rule("/v1/inbound-lines/*/script", "costly", _m("PUT")),
    Rule("/v1/inbound-lines/*/numbers", "costly", _m("POST")),
    Rule("/v1/inbound-lines/*/proposal", "costly", _m("POST")),
    Rule("/v1/campaigns/*/script/proposal", "costly", _m("POST")),
    Rule("/v1/company-training/proposal", "costly", _m("POST")),
    # A campaign's own engine agent (D-1003): a change to its settings or notes republishes it
    # with its read-back (Start is weighted below). Schedule makes none (D-1010).
    Rule("/v1/campaigns/*/settings", "costly", _m("PUT")),
    Rule("/v1/campaigns/*/notes", "costly", _m("PUT")),
    # A campaign's sources go into What your agents know: a link is resolved and fetched as
    # `/v1/kb/links` is, and a file is stored as `/v1/kb/uploads` is.
    Rule("/v1/campaigns/*/sources/link", "costly", _m("POST")),
    Rule("/v1/campaigns/*/sources/upload", "upload", _m("POST")),
    # Clients' WhatsApp (D-784): each makes several Graph calls on the client's own Meta
    # account, and Meta caps template creation at 100 an hour per account.
    Rule("/v1/whatsapp/connect", "costly", _m("POST")),
    Rule("/v1/whatsapp/accounts/*/finish", "costly", _m("POST")),
    Rule("/v1/whatsapp/templates", "costly", _m("POST")),
    # The forwarding test (D-746): real calls we pay for, also capped per client per day.
    Rule("/v1/forwarding/lines/*/tests", "costly", _m("POST")),
    # The in-app copilot (`apps/api/copilot/`). `costly` for the reason that profile names
    # — it is literally "an LLM call" — and this one is the only route in the family that
    # can make SEVERAL of them for one click (`copilot/service.MAX_TURNS`). It is also the
    # route with no `Idempotency-Key` in front of it: `copilot/routes.py` argues why a
    # stream has nothing to replay, and names this profile as what bounds a double-click
    # instead.
    Rule("/v1/copilot/ask", "costly", _m("POST")),
    Rule("/v1/copilot/uploads", "upload", _m("POST")),
    # The other routes whose body may pass 2 MiB (`middleware.ROUTE_BODY_LIMITS`): up to
    # 20 MB spooled to disk and stored per request is not a `client_api` rate.
    Rule("/v1/kb/uploads", "upload", _m("POST")),
    Rule("/v1/compliance/kyc/documents", "upload", _m("POST")),
    Rule("/v1/campaigns/contacts/from-excel", "upload", _m("POST")),
    # The other LLM and engine round trips a client starts with one click. Each is gated on
    # the AI allowance, which bounds the money but not the rate: at `client_api` (240/min)
    # one session could queue a model call every quarter second.
    Rule("/v1/calls/*/translation", "costly", _m("POST")),
    Rule("/v1/agents/*/script/tests", "costly", _m("POST")),
    Rule("/v1/agents/*/try-chat", "costly", _m("POST")),
    Rule("/v1/campaigns/*/rehearse", "costly", _m("POST")),
    Rule("/v1/inbound-lines/*/rehearse", "costly", _m("POST")),
    Rule("/v1/kb/teach/upload", "costly", _m("POST")),
    # "Meet your agent" (D-855): each queues speech-to-text or a model call.
    Rule("/v1/first-run/recordings", "costly", _m("POST")),
    Rule("/v1/first-run/brief", "costly", _m("PUT")),
    # The new first run: naming the agent has Pip draft the company training, and "What
    # first?" has Pip write the line's or the campaign's script.
    Rule("/v1/first-run/agent", "costly", _m("PUT")),
    Rule("/v1/first-run/work", "costly", _m("POST")),
    Rule("/v1/copilot/routines/*/run", "costly", _m("POST")),
    Rule("/v1/campaigns/*/launch", "costly", _m("POST")),
    # Starting leads on a Follow-up queues their calls, as a launch does.
    Rule("/v1/follow-ups/*/start", "costly", _m("POST")),
    Rule("/v1/billing/topups/intent", "costly", _m("POST")),
    Rule("/v1/kb/sources", "costly", _m("POST")),
    Rule("/v1/invitations", "costly", _m("POST")),
    # Each new request emails every operator; the open-request index already makes a repeat
    # tap a read, so this only has to stop a loop.
    Rule("/v1/call-lines/requests", "costly", _m("POST")),
    # Accepting an agreement (migration a9d4e70c31b8). `costly` is not about money here —
    # nothing is spent — but about what the profile's own comment says: "no human clicks
    # these 30 times a minute". There are four agreements and each is accepted once, so a
    # caller doing this at `client_api` rates is stuffing an append-only contract ledger,
    # and every row of it is evidence somebody has to read later.
    Rule("/v1/legal/acceptances", "costly", _m("POST")),
    Rule("/v1/lead-sources/*/test", "costly", _m("POST")),
    # Sends a REAL request to the tenant's configured endpoint and can deliver a real
    # WhatsApp message. Its two siblings above and below are `costly` for exactly that
    # reason; this one resolved to `client_api` (240/min), which made an authenticated
    # money-burner and a public-host prober out of the one action surface a person clicks.
    Rule("/v1/agents/*/actions/*/test", "costly", _m("POST")),
    # Proves a stored connection by calling its vendor (Razorpay, an OAuth token endpoint).
    Rule("/v1/integrations/credentials/*/test", "costly", _m("POST")),
    # The client's own apply and undo push the agent to the voice platform: several vendor
    # writes on the platform's shared key per click, the same work as the admin routes
    # below, which were weighted while these fell through to `client_api`.
    Rule("/v1/agents/*/script/apply", "costly", _m("POST")),
    Rule("/v1/agents/*/script/undo", "costly", _m("POST")),
    # The same vendor writes behind other doors: activating and preparing are a publish with
    # its read-back (`lifecycle.activate_agent`), switching off tells the voice platform to
    # stop answering the agent's numbers, and the opening-line edit puts the script live.
    Rule("/v1/agents/*/activate", "costly", _m("POST")),
    Rule("/v1/agents/*/prepare", "costly", _m("POST")),
    Rule("/v1/agents/*/deactivate", "stop", _m("POST")),
    Rule("/v1/agents/*/script/opening-line", "costly", _m("PUT")),
    # A number bought or released in the client's own workspace on the voice platform.
    Rule("/v1/numbers/own/purchase", "costly", _m("POST")),
    Rule("/v1/numbers/own/*/release", "costly", _m("POST")),
    # `/v1/kb/sources`' sibling: each link is resolved through the egress guard and queued
    # for a fetch of a host the client names.
    Rule("/v1/kb/links", "costly", _m("POST")),
    # A forced re-read fetches the client's link again or re-reads the PDF; a repeat while
    # one is reading queues nothing (`kb/reading.queue_read`), but each click after it
    # settles is a fetch and a read job.
    Rule("/v1/kb/uploads/*/read", "costly", _m("POST")),
    # Each queues a model pass with `force=True` (`field_suggestions.queue_pass`).
    Rule("/v1/campaigns/*/lead-suggestions/check", "costly", _m("POST")),
    Rule("/v1/inbound-lines/*/lead-suggestions/check", "costly", _m("POST")),
    # Each emails a six-digit code to an address the caller types. Adding an address sends
    # one and removing it is free, so add/remove in a loop mails any inbox from our domain.
    Rule("/v1/team-alerts/contacts", "costly", _m("POST")),
    Rule("/v1/team-alerts/contacts/*/code", "costly", _m("POST")),
    Rule("/v1/lead-sources/*/meta/**", "costly", _m("POST")),
    Rule("/v1/integrations/endpoints/**", "costly", _m("POST")),
    # The ADMIN copilot (`copilot/admin_routes.py`). `/v1/copilot/ask` is weighted for the
    # reason its comment gives — an LLM call, several per click — and this one is the same
    # code path spending the PLATFORM's money rather than a client's, so it had the
    # stronger claim on a weight and was the one without it.
    Rule("/v1/admin/copilot/ask", "costly", _m("POST")),
    Rule("/v1/admin/copilot/uploads", "upload", _m("POST")),
    Rule("/v1/admin/call-complaints/*/proof", "upload", _m("POST")),
    Rule("/v1/admin/tenants/*/invitations", "costly", _m("POST")),
    # Model calls on the platform's own key, one click each.
    Rule("/v1/admin/tenants/*/business-copy/refresh", "costly", _m("POST")),
    Rule("/v1/admin/tenants/*/campaigns/*/lead-suggestions/check", "costly", _m("POST")),
    Rule("/v1/admin/tenants/*/inbound-lines/*/lead-suggestions/check", "costly", _m("POST")),
    Rule("/v1/admin/tenants/*/agents/*/publish", "costly", _m("POST")),
    Rule("/v1/admin/tenants/*/agents/*/apply", "costly", _m("POST")),
    Rule("/v1/admin/tenants/*/agents/*/undo", "costly", _m("POST")),
    # Speaks a line on our voice key, charged per character by the provider.
    Rule("/v1/admin/tenants/*/agents/*/voice-tuning/preview", "costly", _m("POST")),
    # The client's sample (D-843), on the same key; also capped per account per IST day.
    Rule("/v1/agents/*/voice-tuning/preview", "costly", _m("POST")),
    Rule("/v1/agents/*/voice-tuning/preview-line", "costly", _m("POST")),
    # A work's first words, spoken in parts on the same key under the same daily cap.
    Rule("/v1/agents/*/first-words", "costly", _m("POST")),
    Rule("/v1/ops/secrets/*/test", "costly", _m("POST")),
    # The language review's two paid helps: a clip spoken on our voice key, a model call.
    Rule("/v1/ops/speaking/*/hear", "costly", _m("POST")),
    Rule("/v1/ops/speaking/*/suggest", "costly", _m("POST")),
    Rule("/v1/ops/secrets/kek/rewrap", "costly", _m("POST")),
)


def resolve_rule(path: str, method: str) -> Rule | None:
    """The most specific rule for this (path, method), or None when the table names none.

    None is what the census test refuses for a mounted route. At runtime it means an
    unrouted path, which `profile_for` gives the `unmatched` profile.

    A linear scan of the whole table, MEASURED at 9-14µs on this machine for the two
    shapes that matter (a deep `/v1` path, a `/hooks` path). It runs at most twice per
    request — once in the middleware on the concrete path, once in the post-auth tenant
    charge on the route template — against a request that is about to do at least one
    round trip to Postgres. A prefix trie would be faster and would be the wrong trade:
    ~35 rules is not a data structure problem, and the flat tuple is what makes the table
    readable to the next person deciding where a new route belongs.
    """
    candidates = [rule for rule in RULES if rule.matches(path, method)]
    if not candidates:
        return None
    return max(candidates, key=lambda rule: rule.specificity)


def profile_for(path: str, method: str) -> LimitProfile:
    rule = resolve_rule(path, method)
    return PROFILES[rule.profile if rule is not None else "unmatched"]


#: The longest a caller-supplied bucket key may be. Redis keys are memory, and every
#: dimension below is derived from something a stranger controls — a path segment, a
#: header. An unbounded key space is a way to spend our RAM without authenticating.
_MAX_SUBJECT = 64
_SUBJECT_SAFE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def bucket_subject(raw: str | None) -> str:
    """A caller-supplied value, made safe to put in a Redis key.

    Anything too long, empty or carrying an unexpected character collapses to one shared
    `invalid` bucket rather than being rejected: this is a limiter, and the right answer
    to a weird key is "you share a small bucket with the other weird keys", not a 500.
    """
    if raw is None:
        return "none"
    candidate = raw.strip()
    if not candidate or len(candidate) > _MAX_SUBJECT or not _SUBJECT_SAFE.match(candidate):
        return "invalid"
    return candidate


#: The IPv6 prefix one caller is counted as. A /64 is the smallest network an ISP hands a
#: subscriber (RFC 6177 §2, RFC 7421), so one person can rotate through 2^64 source
#: addresses at will; counting each address apart gave every IPv6 caller an unlimited number
#: of per-address buckets. Cloudflare passes the visitor's IPv6 address in `CF-Connecting-IP`
#: unless Pseudo IPv4 is switched on, and it is off by default
#: (developers.cloudflare.com/network/pseudo-ipv4, VENDOR-PUBLISHED, read 6 Dec 2026).
IPV6_CALLER_PREFIX = 64


def address_bucket(address: str | None) -> str | None:
    """The caller an ADDRESS stands for, for a per-address limit: an IPv4 address as it is,
    an IPv6 address as its /64 network, an IPv4-mapped IPv6 address as its IPv4 address.

    For limiters only. An audit row keeps the exact address (`core/auth.client_request_ip`);
    this is the unit a limit is counted in. None and anything unparseable pass through
    unchanged, so each caller keeps its own refusal for those."""
    if address is None:
        return None
    try:
        parsed = ipaddress.ip_address(address.strip())
    except ValueError:
        return address
    if isinstance(parsed, ipaddress.IPv6Address):
        if parsed.ipv4_mapped is not None:
            return str(parsed.ipv4_mapped)
        network = ipaddress.IPv6Network((parsed, IPV6_CALLER_PREFIX), strict=False)
        return str(network.network_address)
    return str(parsed)


def fingerprint(value: str) -> str:
    """A stable pseudonym for a LIVE CREDENTIAL, and for nothing else.

    ONE CALLER, ON PURPOSE: the bearer token in `core.middleware.RateLimitMiddleware.
    _subjects`. A token is the one bucket subject in this platform that must not reach
    Redis in the clear, because a Redis dump would then be a set of usable sessions.
    Identifiers and addresses are NOT that — they go through `bucket_subject` — and the
    signup quota used to hash both of its subjects here on a privacy argument that could
    not hold: an unkeyed hash of an IPv4 address is an encoding of a 32-bit space, and the
    same address is written in the clear by the caller dimension of this very module and
    kept permanently in `audit_log.ip` (SEC-COMP §5). See `tenancy/signup.py::_consume`.

    `blake2s`, NOT the builtin `hash()`. `str.__hash__` is salted per PROCESS (PEP 456,
    on by default since 3.3), and this deployment runs uvicorn with two workers: one
    token therefore occupied one bucket per worker, so the effective limit was N times
    the declared one and changed on every restart. The old key also truncated to 32 bits,
    which is ~77k tokens to a 50% collision by the birthday bound — one tenant consuming
    another tenant's limiter bucket.

    `digest_size=16` — 128 bits, so the birthday bound is 2^64 distinct live tokens
    before an even chance of one collision, against a bucket population bounded by the
    limiter's own window. Not 32 bytes: the digest is a Redis key component on every
    request, and doubling it buys nothing the threat model can use.

    Unkeyed rather than an HMAC: the input is a high-entropy credential, so there is no
    dictionary to walk, and a key here would be a fourth secret to rotate for no gain in
    the threat model this defends (BACKEND-PATTERNS §4 keys the IDEMPOTENCY fingerprint
    because that one pseudonymises a low-entropy tenant/user id). That argument is a
    property of the INPUT, which is why the docstring now names the one input it is true
    of rather than the shape of a caller.
    """
    return hashlib.blake2s(value.encode("utf-8"), digest_size=16).hexdigest()


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    retry_after_s: int
    #: `over_limit` and `unavailable` are different refusals and the caller must be able
    #: to say so: one is 429 "you are going too fast", the other is 503 "we cannot tell".
    #: Collapsing them would put "the counter is down" in front of a user as a rate limit
    #: they did not hit.
    reason: str = "ok"
    #: True when this call CREATED the counter — the first request in this window for
    #: this bucket. `RateLimitMiddleware` charges the MINTING of a per-token bucket to the
    #: address that minted it (see `_subjects` there), which is what stops a stranger
    #: opting out of the per-caller dimension by inventing a credential. Reported as a
    #: boolean rather than as the raw count on purpose: the counter's value is this
    #: module's business, "was this bucket new" is the only part a caller may act on.
    first_in_window: bool = False
    #: The Redis key this call counted against, or None when nothing was counted. Only
    #: `forget` reads it.
    bucket_key: str | None = None
    #: The ceiling this bucket was counted against and what is left of it, when something
    #: was counted: what the public surface's `RateLimit` field reports (`limit_fields`).
    limit: int | None = None
    remaining: int | None = None
    resets_in_s: int = 0


#: The answer when NOTHING WAS COUNTED — an unlimited profile, or a counter we could not
#: reach. `first_in_window` is false here by construction: no bucket was created, so
#: nothing may be charged for having created one.
_ALLOWED = Decision(allowed=True, retry_after_s=0)


async def consume(
    profile: LimitProfile,
    dimension: str,
    subject: str,
    limit: int,
    *,
    fail_open: bool | None = None,
) -> Decision:
    """Count one request against `(profile, dimension, subject)` and say whether it may
    proceed.

    ONE COUNTER FOR THE WHOLE PLATFORM, with the failure policy as a parameter rather
    than as a second implementation. Unless the caller says otherwise the policy is the
    profile's (`LimitProfile.fail_closed`): reads fail OPEN, because Redis is not a system
    of record and a limiter outage must not take the dashboard down; spend and bulk fail
    CLOSED. The signup quota (`tenancy/signup.py`) passes `fail_open=False`, because
    nothing else bounds an unattended tenant factory. Taking the default from the profile
    is what makes the per-tenant charge in `core/auth.py` follow the same policy as the
    per-caller charge in the middleware without either restating it.
    """
    if fail_open is None:
        fail_open = not profile.fail_closed
    if limit <= 0:
        return _ALLOWED
    window = profile.window_s
    now = time.time()
    key = f"{KEY_PREFIX}:{profile.name}:{dimension}:{subject}:{int(now // window)}"
    retry_after = max(1, window - int(now % window))
    try:
        redis = get_redis()
        pipe = redis.pipeline()
        pipe.incr(key)
        # Set the TTL in the SAME round trip, and only if the key has none. The previous
        # shape — INCR, then EXPIRE when the count came back 1 — leaves an immortal key
        # if the process dies in between, and an immortal counter is a bucket that is
        # 429 forever. `EXPIRE ... NX` is Redis 7.0+; docker-compose, CI and the VPS all
        # pin redis:7.
        pipe.expire(key, window + _TTL_SLACK_S, nx=True)
        count = int((await pipe.execute())[0])
    except Exception:
        log.warning("ratelimit_unavailable", extra={"profile": profile.name})
        if fail_open:
            return Decision(allowed=True, retry_after_s=0, reason="unavailable")
        return Decision(allowed=False, retry_after_s=retry_after, reason="unavailable")

    if count <= limit:
        return Decision(
            allowed=True,
            retry_after_s=0,
            first_in_window=count == 1,
            bucket_key=key,
            limit=limit,
            remaining=limit - count,
            resets_in_s=retry_after,
        )
    return Decision(
        allowed=False,
        retry_after_s=retry_after,
        reason="over_limit",
        bucket_key=key,
        limit=limit,
        remaining=0,
        resets_in_s=retry_after,
    )


async def forget(decision: Decision) -> None:
    """Delete the bucket `decision` counted against, so its next request is first again.

    For a per-token bucket whose mint the address refused: kept, its second request is not
    `first_in_window`, so the address is never charged for it and every invented credential
    buys `per_client - 1` requests past a spent address. DELETE rather than DECR, because
    a DECR landing after the key expired would create a counter with no TTL. Fails open:
    a bucket we could not delete is one more window of the old behaviour, never a refusal.
    """
    if decision.bucket_key is None:
        return
    try:
        await get_redis().delete(decision.bucket_key)
    except Exception:
        log.warning("ratelimit_unforgettable")


def limit_fields(policies: list[tuple[str, int, Decision]]) -> dict[str, str]:
    """The `RateLimit-Policy` and `RateLimit` response fields for counted buckets.

    The IETF httpapi draft's Structured Fields syntax (draft-ietf-httpapi-ratelimit-
    headers-11, May 2026, https://datatracker.ietf.org/doc/html/draft-ietf-httpapi-
    ratelimit-headers-11): a policy is a quoted name with `q` (quota) and `w` (window,
    seconds); the current state is the same name with `r` (remaining) and `t` (seconds
    until it resets). Chosen over the `X-RateLimit-*` folk headers because an integrator's
    HTTP library can read one standard rather than our spelling of three numbers.

    `policies` is `(name, window_s, decision)`; a decision that counted nothing (a limiter
    outage failing open) is left out rather than reported as full.
    """
    counted = [(n, w, d) for n, w, d in policies if d.limit is not None and d.remaining is not None]
    if not counted:
        return {}
    return {
        "RateLimit-Policy": ", ".join(f'"{n}";q={d.limit};w={w}' for n, w, d in counted),
        "RateLimit": ", ".join(f'"{n}";r={d.remaining};t={d.resets_in_s}' for n, w, d in counted),
    }


def too_many_requests(decision: Decision) -> ProblemError:
    """One refusal shape for every dimension.

    The body never names WHICH dimension was exhausted: telling an unauthenticated caller
    "you hit the per-tenant limit" tells them a tenant exists and that their neighbours
    are busy. The operator gets that detail in the log line instead.

    A counter we could not reach is a 503, not a 429: the caller hit no limit, and a 429
    would tell them they had (RFC 6585 §4 defines 429 as the user having sent too many
    requests).
    """
    if decision.reason == "unavailable":
        return ProblemError(
            kind="transient",
            code="rate_limit_unavailable",
            title="Temporarily unavailable",
            detail="We're busy for a moment and could not do that.",
            status=503,
            remediation="Try again in a minute.",
            headers={"Retry-After": str(decision.retry_after_s)},
        )
    return ProblemError(
        kind="transient",
        code="rate_limited",
        title="Too many requests",
        detail="There have been too many attempts in a short time.",
        status=429,
        remediation=f"Retry in {decision.retry_after_s}s.",
        headers={"Retry-After": str(decision.retry_after_s)},
    )


__all__ = [
    "KEY_PREFIX",
    "PROFILES",
    "RULES",
    "Decision",
    "LimitProfile",
    "Rule",
    "address_bucket",
    "bucket_subject",
    "consume",
    "fingerprint",
    "forget",
    "limit_fields",
    "profile_for",
    "resolve_rule",
    "too_many_requests",
]
