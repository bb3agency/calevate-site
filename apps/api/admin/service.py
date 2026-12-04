"""Client onboarding (FLOWS §1) — the wizard's server side.

The wizard is 8 steps and every one is idempotent and resumable, because onboarding a
client is a conversation that spans days, not a form submission. This module implements
the steps that create durable state. The test-call gate (step 7) depends on the pilot and
is explicitly not stubbed here, and step 6's number is not ours to obtain at all — the
client takes the connection on their own operator account (Model B, FLOWS §10) and an
operator RECORDS it with `POST /v1/admin/tenants/{tenant_id}/numbers`.

**Retention policies** are written at creation. SEC-COMP §1's 90-day recording floor is a
legal obligation from the first call, not from whenever someone remembers to configure it —
and the DB CHECK will reject anything lower.

No agent is made at creation (D-853): the owner makes the first one, and a starter job
brings its extraction fields from the business type (`agents/starters`).
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from typing import Any, Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.admin.holds import NO_HOLDS, read_tenant_holds
from apps.api.billing.lots import read_open_lots
from apps.api.billing.rates import PREPAID_TIERS
from apps.api.billing.service import get_balance, to_paise
from apps.api.billing.trials import read_trial
from apps.api.billing.wallet import tier_minutes
from apps.api.compliance.retention_defaults import DEFAULT_RETENTION_POLICIES
from apps.api.compliance.service import SELF_SERVE_TIERS, spend_capped
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.crm.lead_definition import BECAME_LEADS_SQL
from apps.api.db.base import uuid7
from apps.api.db.like import contains_pattern
from apps.api.db.session import admin_session, tenant_session
from apps.api.tenancy.business_copy import queue_generation
from apps.api.tenancy.lifecycle import assert_account_open
from apps.api.tenancy.models import DEFAULT_PLAN_TIER as _DEFAULT_PLAN_TIER
from apps.api.tenancy.onboarding import complete_onboarding_if_finished

log = get_logger(__name__)

SLUG_RE = re.compile(r"^[a-z0-9-]{3,40}$")
#: What an erased account's slug is renamed to start with (`workers/retention.
#: _MARK_ERASED_SQL`); no new account may take one.
ERASED_SLUG_PREFIX: Final = "erased-"
INVITE_TTL = timedelta(hours=72)


async def tenant_exists(session: AsyncSession, tenant_id: UUID) -> bool:
    """Is this a live organization? The one definition, so every surface that names a
    tenant in its path answers a mistyped uuid the same way.

    Soft-deleted counts as absent: `deleted_at` is set by the erasure path and a tenant
    on its way out must not be creditable, cappable or dialable. Callers turn a False
    into `ProblemError.not_found("Client")` — a 404 rather than an FK violation
    rendered as a 500, or worse a cheerful 200 describing a tenant that is not there.

    It lives here, with `create_organization`, because organizations are this module's
    subject; the billing routes that ask it are callers, not owners.
    """
    found = (
        await session.execute(
            text("SELECT 1 FROM organizations WHERE id = :tid AND deleted_at IS NULL"),
            {"tid": tenant_id},
        )
    ).first()
    return found is not None


async def organization_on_record(session: AsyncSession, tenant_id: UUID) -> bool:
    """Does an organizations row exist at all, erased (soft-deleted) or not?

    For the one surface whose subject IS the deletion — the erasure record and its
    certificate — where `tenant_exists` would hide the certificate the moment the erasure
    succeeded. Everything else asks `tenant_exists`.
    """
    found = (
        await session.execute(
            text("SELECT 1 FROM organizations WHERE id = :tid"), {"tid": tenant_id}
        )
    ).first()
    return found is not None


def slugify(name: str) -> str:
    """The ASCII slug a business name yields, or `""` when it yields none.

    **The empty string is a real answer and callers must handle it** — use
    `derive_slug` rather than this function unless you genuinely want the raw
    derivation. It used to return the constant `"client"` instead, which on a
    Telugu-first product (D-36) was the DEFAULT path and not an edge case: every
    character of `మా క్లినిక్` and `नमस्ते क्लिनिक` is outside `[a-z0-9]`, so the first
    such client silently became `/c/client` and every one after it was refused
    `slug_taken` — a 409 with no remediation, on a name the operator never typed.

    Transliteration was the obvious alternative and is not available: no ASCII-folding
    library is installed (`unidecode`/`text-unidecode`/`python-slugify` are all absent),
    `unicodedata.normalize("NFKD", …)` folds Latin diacritics but reduces Indic scripts
    to nothing, and adding a dependency to the tenant-creation path is a supply-chain
    decision (hard rule 9) rather than a slug fix. Asking is strictly better than
    guessing here anyway: the slug is IMMUTABLE once written, it appears in every client
    URL, and the person creating the account is sitting in front of the form.

    Truncation happens BEFORE the strip so a name cut at 40 characters cannot leave a
    trailing hyphen; `SLUG_RE` would accept `sunrise-clinic-and-diagnostics-centre-hyd-`
    and nobody wants that in a URL.
    """
    return re.sub(r"[^a-z0-9]+", "-", name.lower())[:40].strip("-")


def derive_slug(name: str) -> str:
    """The slug to use when the caller did not pick one — or an actionable refusal.

    The ONE derivation both motions share (the admin wizard and self-serve signup, via
    `tenancy.signup.derive_slug`), so a business gets the same URL whichever door it
    came through, and gets the same sentence when we cannot build one.

    A refusal rather than a generated `client-7f3a2b`: an opaque URL is permanent, it is
    what the client's staff type every day, and the operator can answer the question in
    two seconds. `fields` names `slug` so the form can focus the input the caller has to
    fill in — which is also why the old behaviour was worse than it looked, since it
    reported `invalid_slug` against a field the caller had left blank on purpose.
    """
    slug = slugify(name)
    if not SLUG_RE.match(slug):
        raise ProblemError(
            kind="validation",
            code="slug_not_derivable",
            title="Choose a web address",
            detail=(
                "We could not build a web address out of that business name, so please choose one."
            ),
            fields=[
                {
                    "field": "slug",
                    "rule": "required",
                    "message": "3-40 characters of a-z, 0-9 and -",
                }
            ],
            remediation=(
                "Enter the web address for this client yourself — for example "
                "'sri-traders'. It appears in every client URL and cannot be changed "
                "later."
            ),
        )
    return slug


async def assert_slug_available(session: AsyncSession, slug: str) -> None:
    """Slugs are IMMUTABLE once set (a DB trigger enforces it) and appear in client
    URLs, so this check is the only chance to get it right."""
    if not SLUG_RE.match(slug):
        raise ProblemError(
            kind="validation",
            code="invalid_slug",
            title="Invalid slug",
            detail="A slug is 3-40 characters of lowercase letters, numbers and hyphens.",
            fields=[{"field": "slug", "rule": "pattern", "message": "a-z, 0-9 and - only"}],
        )
    # The prefix is code rather than a `reserved_slugs` row because that table matches
    # whole slugs: erasure renames a released slug to `erased-<32 hex of the id>` (D-954),
    # and a new account holding one would collide with the next erasure's rename.
    reserved = (
        slug.startswith(ERASED_SLUG_PREFIX)
        or (
            await session.execute(
                text("SELECT 1 FROM reserved_slugs WHERE slug = :slug"), {"slug": slug}
            )
        ).first()
        is not None
    )
    if reserved:
        raise ProblemError(
            kind="conflict",
            code="slug_reserved",
            title="We could not complete that",
            detail="That name is reserved by the platform.",
            fields=[
                {
                    "field": "slug",
                    "rule": "reserved",
                    "message": "Reserved. Choose another web address.",
                }
            ],
            remediation="Pick a different business name or slug.",
        )
    taken = (
        await session.execute(
            text("SELECT 1 FROM organizations WHERE slug = :slug"), {"slug": slug}
        )
    ).first()
    if taken:
        raise await slug_taken(session, slug)


async def slug_taken(session: AsyncSession, slug: str) -> ProblemError:
    """The refusal for a slug another account holds, named against the field with a free
    alternative. The generic 409 advice ("reload and try again") cannot help here: the
    holder is a live or closed-but-not-yet-erased account, and the same name is refused on
    every retry until that account is erased (D-954)."""
    suggestion = await _free_slug_like(session, slug)
    return ProblemError(
        kind="conflict",
        code="slug_taken",
        title="That web address is taken",
        detail=f"Another account already uses /c/{slug}.",
        fields=[
            {
                "field": "slug",
                "rule": "unique",
                "message": "Taken. Choose another web address.",
            }
        ],
        remediation=(
            f"Choose another web address, for example '{suggestion}'."
            if suggestion
            else "Choose another web address."
        ),
        status=409,
    )


async def _free_slug_like(session: AsyncSession, slug: str) -> str | None:
    """`slug-2` .. `slug-9`, the first no account or reservation holds, or None."""
    candidates = [f"{slug[:37]}-{n}" for n in range(2, 10)]
    used = set(
        (
            await session.execute(
                text(
                    "SELECT slug FROM organizations WHERE slug = ANY(:c) "
                    "UNION SELECT slug FROM reserved_slugs WHERE slug = ANY(:c)"
                ),
                {"c": candidates},
            )
        ).scalars()
    )
    return next((c for c in candidates if c not in used), None)


#: RE-EXPORTED, NOT RESTATED (D-521). The value moved to `tenancy/models.py` beside
#: `PLAN_TIERS`, because `billing.service.plan_tier_of` needs the same answer for a row it
#: cannot see and the money layer may not import an admin module. Every caller that says
#: `admin.service.DEFAULT_PLAN_TIER` still resolves; there is one definition.
DEFAULT_PLAN_TIER = _DEFAULT_PLAN_TIER

# Extra writes a caller needs INSIDE the tenant's birth transaction. Called with the
# open session and the new tenant id, after every row above has been written.
TenantRootHook = Callable[[AsyncSession, UUID], Awaitable[None]]


async def create_organization(
    *,
    name: str,
    slug: str,
    vertical_template: str,
    billing_email: str | None,
    created_by: UUID | None,
    plan_tier: str | None = None,
    owner_user_id: UUID | None = None,
    on_created: TenantRootHook | None = None,
) -> dict[str, Any]:
    """Wizard step 1's skeleton: org and retention defaults, plus, for the motions that
    know them at creation time, the PLAN TIER and the OWNER. No agent (D-853): a new
    account has none until its owner makes the first, which brings its own extraction
    fields (`agents/starters`). The free trial a new account starts with is each creation
    route's own `on_created` write (`billing/trials.start_new_account_trial`), not this
    function's: the dev seed and test fixtures call it too and are not customer accounts.

    Runs in ONE transaction: a half-created tenant (an org with no retention policy) is
    worse than no tenant, because the pipeline would happily process calls for it. A
    failure at any statement therefore rolls the whole thing back and leaves the slug free
    for the retry.

    `plan_tier` and `owner_user_id` exist so self-serve signup does not have to open a
    SECOND transaction for the two facts that distinguish its motion (D-34). It used
    to, and paid for it with a compensating soft-delete on failure — a compensation
    that can itself fail, and that when it succeeds leaves a shell holding a slug the
    DB trigger makes immutable. Both facts are ordinary tenant-scoped rows: the tier is
    a column on the org row itself, and `memberships` is FORCE-RLS'd on `tenant_id`
    with `WITH CHECK (tenant_id = app.tenant_id)` (migration 8c31d0f4ab27), which the
    birth transaction's own GUC already satisfies. The USER row lives outside RLS in
    the global `users` table, but nothing here writes it — the FK is checked by the
    RI machinery, which is not subject to row security. So the membership genuinely
    belongs in this transaction; it was never blocked from being here.

    The default tier is `DEFAULT_PLAN_TIER`, `prepaid`. Since D-707 every client is on
    prepaid credits: the operator wizard passes no tier and signup passes only its own
    two, so no production caller writes a retired tier (`tenancy.models.
    RETIRED_PLAN_TIERS`); `tests/plan_tier_split_test.py` holds both callers to that.
    The default membership is still none — an operator invites the owner afterwards
    (FLOWS §2), so there is no user to point at yet.

    `on_created` is the escape hatch for the caller's OWN last write (signup's audit
    row), so "the tenant exists" and "the tenant's creation was audited" commit or fail
    together instead of the second being a separate, unprotected step.

    The availability probe below runs in its own transaction, one round trip before the
    insert, so two operators creating the same client at once can both pass it. The
    UNIQUE index is the arbiter that cannot be raced, and its violation is translated
    back into the SAME 409 the probe would have produced — see the handler below.
    """
    tenant_id = uuid7()

    # The uniqueness probe MUST see every tenant's slug. Under `untenanted_session`
    # RLS would hide them all and the check would always pass, leaving the unique
    # index as the only line of defence for a case it should catch cleanly here.
    async with admin_session() as probe:
        await assert_slug_available(probe, slug)

    # FORCE RLS derives WITH CHECK from USING, so creating a tenant root requires the
    # new org's own GUC — generate the id first, then insert under it (the pattern the
    # RLS tests pin down).
    try:
        await _write_tenant_root(
            tenant_id=tenant_id,
            name=name,
            slug=slug,
            vertical_template=vertical_template,
            billing_email=billing_email,
            created_by=created_by,
            plan_tier=plan_tier or DEFAULT_PLAN_TIER,
            owner_user_id=owner_user_id,
            on_created=on_created,
        )
    except IntegrityError as exc:
        # The probe lost a race with a concurrent create. Reaching the wizard as a 500
        # would tell the operator nothing and break the user-safe-message rule; the
        # answer is the one the probe would have given a moment earlier.
        async with admin_session() as probe:
            taken = (
                await probe.execute(
                    text("SELECT 1 FROM organizations WHERE slug = :slug"), {"slug": slug}
                )
            ).first()
            if taken:
                raise await slug_taken(probe, slug) from exc
        raise

    log.info(
        "org_created",
        extra={"tenant_id": str(tenant_id), "vertical": vertical_template},
    )
    return {
        "id": tenant_id,
        "slug": slug,
        "status": "onboarding",
        # Echoed so the wizard's intake step can pick this trade's examples from the
        # SERVER's answer rather than from the radio button it happens to still hold —
        # the same place a resumed wizard reads it from.
        "vertical_template": vertical_template,
        # NOT `plan_tier`: `admin/routes.py` builds an `extra="forbid"` response model
        # straight from this dict, so a new key here is a 500 on the wizard. Signup
        # adds the tier to its own return value, where a caller asked for it.
    }


async def _write_tenant_root(
    *,
    tenant_id: UUID,
    name: str,
    slug: str,
    vertical_template: str,
    billing_email: str | None,
    created_by: UUID | None,
    plan_tier: str,
    owner_user_id: UUID | None,
    on_created: TenantRootHook | None,
) -> None:
    """The single transaction the tenant is born in — see `create_organization`."""
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO organizations (id, name, slug, status, vertical_template, "
                "billing_email, plan_tier, created_by, created_at, updated_at) VALUES (:id, "
                ":name, :slug, 'onboarding', :vertical, :email, :tier, :by, now(), now())"
            ),
            {
                "id": tenant_id,
                "name": name,
                "slug": slug,
                "vertical": vertical_template,
                "email": billing_email,
                "tier": plan_tier,
                "by": created_by,
            },
        )
        for policy in DEFAULT_RETENTION_POLICIES:
            await session.execute(
                text(
                    "INSERT INTO retention_policies (id, tenant_id, data_category, ttl_days, "
                    "action, created_at) VALUES (:id, :tid, :cat, :ttl, :action, now())"
                ),
                {
                    "id": uuid7(),
                    "tid": tenant_id,
                    "cat": policy["data_category"],
                    "ttl": policy["ttl_days"],
                    "action": policy["action"],
                },
            )
        # New leads are called from day one: the account's "Call new leads" (D-940).
        from apps.api.follow_ups.runner import ensure_call_new_leads

        await ensure_call_new_leads(session, tenant_id=tenant_id)
        if owner_user_id is not None:
            # `ON CONFLICT DO NOTHING` for the same reason `accept_invitation` has it:
            # one owner per (tenant, user) whatever the caller retries. The user must
            # already exist in `users` — the FK says so, and an owner id naming
            # nobody must fail the whole birth rather than create a tenant nobody can
            # enter.
            await session.execute(
                text(
                    "INSERT INTO memberships (id, tenant_id, user_id, role, created_at, "
                    "updated_at) VALUES (:id, :tid, :uid, 'owner', now(), now()) "
                    "ON CONFLICT (tenant_id, user_id) DO NOTHING"
                ),
                {"id": uuid7(), "tid": tenant_id, "uid": owner_user_id},
            )
        # The account's own examples and suggestions are written once it exists (D-827), by
        # the worker after this transaction commits, never inside the request.
        await queue_generation(session, tenant_id=tenant_id, trigger="signup")
        # NO VOICE WORKSPACE IS QUEUED AT BIRTH (D-695): a workspace slot is scarce and paid
        # for, and an account nobody pays for must not hold one. What owes a workspace is
        # decided elsewhere; the operator's "Create workspace now" queues one by hand.
        if on_created is not None:
            await on_created(session, tenant_id)


async def _refuse_taken_address(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    email: str,
    other_than: UUID | None = None,
) -> None:
    """Refuse an address already on this account's team or holding a live invitation.

    Asked by every write that points an invitation at an address: the mint, and a resend
    that corrects the address. `other_than` is the invitation being re-pointed, which is
    itself live and must not count against its own new address.

    Takes a per-account, per-address lock held to commit, before the two reads the write
    depends on: no unique index covers "one live invitation per address" (expiry is a
    clock, not a column an index can name), so two presses at once both found none and
    both wrote one.
    """
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"invitation:{tenant_id}:{email.strip().lower()}"},
    )

    already = (
        await session.execute(
            text(
                "SELECT 1 FROM memberships m JOIN users u ON u.id = m.user_id "
                "WHERE lower(u.email) = lower(:e)"
            ),
            {"e": email},
        )
    ).first()
    if already is not None:
        raise ProblemError.business_rule(
            "member_already_on_team",
            "That person is already on this account.",
            remediation="Change their role from the team list instead of inviting them again.",
        )

    pending = (
        await session.execute(
            text(
                "SELECT 1 FROM invitations WHERE lower(email) = lower(:e) "
                "AND used_at IS NULL AND expires_at > now() "
                "AND (CAST(:other AS uuid) IS NULL OR id <> CAST(:other AS uuid))"
            ),
            {"e": email, "other": other_than},
        )
    ).first()
    if pending is not None:
        # Refused rather than silently replaced: issuing a second live token for one
        # address doubles the number of keys to that account in somebody's inbox, and
        # quietly revoking the first would break a link that may already be in transit.
        raise ProblemError.conflict(
            "invitation_already_pending",
            "There is already an unused invitation for that address.",
            remediation="Revoke the pending invitation first if you want to send a new link.",
        )


async def create_invitation(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    email: str,
    role: str,
    created_by: UUID | None,
    invitee_name: str | None = None,
    invitee_phone: str | None = None,
) -> tuple[UUID, str]:
    """Single-use, 72h, HASHED at rest (FLOWS §2). Returns `(id, RAW token)`; the token
    is returned exactly once — it is never stored and never logged, so a leaked database
    does not hand out account access.

    THE TWO REFUSALS LIVE HERE, not in one caller. This is the only statement in the
    system that mints an invitation row, and it had two callers enforcing two different
    rulebooks: `tenancy/members.py` refused an address already on the team and refused a
    second live token for one address, while the wizard's `POST
    /v1/admin/tenants/{id}/invitations` refused neither. So the console's own "Create
    invite" button, pressed twice — which is exactly what an operator does when the
    first token scrolls out of view — put TWO live owner credentials for one client
    account into somebody's inbox, and revoking the one you can see leaves the other
    working. The rule was never realm-specific; it was only ever written down in the
    realm that happened to be built second.

    Both reads run under the caller's tenant session, so they can only answer about THIS
    account: "is this address already here" must not become a way to probe whether an
    address exists on the platform.

    What stays with the CALLER is the authorization question, because it differs
    legitimately: `members.create_team_invitation` checks that an owner may grant the
    role it is handing out, and an admin-realm operator has no membership role to check
    against — they hold `admin:tenants` instead, which the route asserts.

    Returning the id rather than making the caller re-find the row by token hash: the
    hash is the only exact key an outside lookup has, and re-deriving it means hashing
    the secret a second time in a second place.

    THE THIRD REFUSAL, added for the same reason as the first two: the account has to be
    open. See `assert_account_open` — before it, `POST /v1/admin/tenants/{typo}/invitations`
    was a 500 and an invitation into a closed account was a 201.
    """
    await assert_account_open(session, tenant_id=tenant_id)
    await _refuse_taken_address(session, tenant_id=tenant_id, email=email)

    invitation_id = uuid7()
    raw = secrets.token_urlsafe(32)
    await session.execute(
        text(
            "INSERT INTO invitations (id, tenant_id, email, role, token_hash, expires_at, "
            "created_by, invitee_name, invitee_phone, created_at, updated_at) "
            "VALUES (:id, :tid, :email, :role, :hash, "
            # ONE CLOCK PER DEADLINE (D-322). This was `datetime.now(UTC) + INVITE_TTL`,
            # the API process's clock, while BOTH readers of the column compare it with
            # the database's: `expires_at > now()` in the pending-invitation probe above
            # and in `accept_invitation`'s burn. A deadline written by one clock and
            # judged by another is wrong by the skew between them — and by the age of the
            # transaction as well, because `now()` is transaction START time while the
            # Python expression is evaluated when the statement is built, so an invitation
            # created after other work in the same request silently outlived its stated
            # 72 hours by however long that work took.
            "now() + make_interval(secs => :ttl_s), :by, :iname, :iphone, now(), now())"
        ),
        {
            "id": invitation_id,
            "tid": tenant_id,
            "email": email,
            "role": role,
            "hash": sha256(raw.encode()).hexdigest(),
            "ttl_s": INVITE_TTL.total_seconds(),
            "by": created_by,
            "iname": invitee_name,
            "iphone": invitee_phone,
        },
    )
    return invitation_id, raw


#: The shortest gap between two sends of one invitation. A rate limit rather than a
#: refusal, and a small one: the legitimate motion here is "they say it never arrived,
#: send it again", which happens twice in a minute while an operator is on the telephone
#: with the client. What it is actually stopping is the console's own button being held
#: down and a mailbox being used as an outbound spam relay against an address the operator
#: chose — so it is a floor on the SEND, and the previous link dies on every one of them.
RESEND_MIN_INTERVAL = timedelta(minutes=2)

#: How many times one invitation may be sent before the operator has to stop and do
#: something else. Ten is enough for any honest sequence of "it went to spam, try again"
#: and far short of anything that reads as delivery-by-repetition; past it the answer is a
#: telephone call, which is also the only way to establish that the ADDRESS is wrong.
RESEND_MAX_SENDS = 10


@dataclass(frozen=True, slots=True)
class ResentInvitation:
    """What a resend produced: the row it rotated and the state the console renders."""

    id: UUID
    email: str
    role: str
    token: str
    expires_at: datetime
    last_sent_at: datetime
    send_count: int


#: The fields an operator may edit on a client's own record, and NOTHING else on the row.
#:
#: A whitelist of two rather than "whatever the body carries", because `organizations` also
#: holds `status`, `plan_tier`, `deleted_at`, the closure columns and `default_llm_model` —
#: each of which has its own route, its own permission and, for three of them, its own
#: step-up. A general-purpose PATCH over the table would quietly become a second door to
#: all of them, and the first thing through it would be a lifecycle change with no reason
#: and no confirmation.
#:
#: `slug` is absent and could not be added: it is in client URLs and a trigger makes it
#: immutable (migration 05bba2f3c19c). `billing_email` IS here and is NOT a login
#: identity — the credential is `users.email` and `apps/api/authn/` is the only thing that
#: mints a session from it. What this column decides is where the account's NOTICES go
#: (`workers/notifications`, `workers/account_closure`), which is why the caller notifies
#: the old address as well as writing the new one.
#:
#: ⚠ **D-546 (6 Sep 2026) WIDENED THIS FROM TWO TO THREE AND THAT IS THE WHOLE WIDENING**,
#: because the founder's *"edit covers everything except the slug"* was taken to the COLUMN
#: LIST rather than to a wish-list of fields. Walking `tenancy/models.Organization`, the
#: business record holds exactly one more detail with no screen of its own —
#: `vertical_template` — and every remaining column is either the slug, a surface with its
#: own route and permission (`status`, `plan_tier`, `default_llm_model`, the closure four,
#: `caller_memory_attested_*`, `staff_may_curate_knowledge`), a system column
#: (`created_by`, `deleted_at`), or the intake answer sheet, which is edited on the intake
#: screen where an operator can see the questions the answers belong to.
#:
#: **THERE IS NO `phone` AND NO `language` COLUMN ON `organizations`, AND THIS LIST WILL
#: NOT INVENT ONE.** The business's telephone numbers live in the `intake` answer sheet
#: (the agent quotes them on a call) and in `campaign_numbers`; the language a client is
#: served in is `agents.language_primary`, chosen per AGENT because a clinic may answer in
#: Telugu and call out in English. Adding either here would be a second place to write a
#: fact that already has one.
EDITABLE_TENANT_FIELDS: Final = ("name", "billing_email", "vertical_template")


@dataclass(frozen=True, slots=True)
class TenantFieldEdit:
    """One field an operator changed, with the value it replaced.

    The OLD value is carried out of the statement that replaced it rather than read
    beforehand, for `set_plan_tier`'s reason: a separate SELECT is a guess about a value
    another operator may have changed between the two statements, and the audit row has to
    name what this write actually replaced.
    """

    field: str
    before: str | None
    after: str | None


_EDIT_TENANT = (
    "UPDATE organizations o SET {assignments}, updated_at = now() "
    "FROM organizations old "
    "WHERE o.id = old.id AND o.id = :tid AND o.deleted_at IS NULL "
    "RETURNING {returning}"
)


@dataclass(frozen=True, slots=True)
class TenantProfile:
    """A client's own business record, as the edit form has to read it back.

    EXISTS BECAUSE THE DIRECTORY DOES NOT CARRY THE ADDRESS. `tenant_overview` selects
    `id, name, slug, status, vertical_template, plan_tier` for EVERY account in one pass,
    and `billing_email` was deliberately not among them — a roster that lists every
    client's contact address is a roster that discloses one whenever anybody opens it.
    Widening that select to serve one form would have put the address on the directory,
    the detail screen and the copilot's surface facts at once, so the read is its own,
    scoped to one tenant, and recorded as an impersonation read at the route (D-482 L-1).

    `slug` rides along and is deliberately NOT editable — the form shows it, greyed, with
    the reason. A field a client has bookmarked into every URL they hold is worth saying
    "this one cannot change" about, rather than leaving an operator to wonder why it is
    missing.
    """

    tenant_id: UUID
    name: str
    slug: str
    status: str
    billing_email: str | None
    vertical_template: str | None


async def read_tenant_profile(session: AsyncSession, *, tenant_id: UUID) -> TenantProfile:
    """The editable business record for one client, or a 404.

    `deleted_at IS NULL` matches `edit_tenant_profile`'s own WHERE clause exactly, so the
    form and the save agree about which accounts exist: a screen that renders an erased
    client's details next to a Save button that answers 404 is the disagreement
    `tenant_exists` was written to end.

    A CLOSED account is readable and editable, on purpose. An operator on the telephone
    with a departing client correcting the address their closure notice goes to is the
    case that motivated the edit route at all.
    """
    row = (
        await session.execute(
            text(
                "SELECT id, name, slug, status, billing_email, vertical_template "
                "FROM organizations WHERE id = :tid AND deleted_at IS NULL"
            ),
            {"tid": tenant_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Client")
    return TenantProfile(
        tenant_id=row[0],
        name=row[1],
        slug=row[2],
        status=row[3],
        billing_email=row[4],
        vertical_template=row[5],
    )


async def edit_tenant_profile(
    session: AsyncSession, *, tenant_id: UUID, changes: Mapping[str, str]
) -> list[TenantFieldEdit]:
    """Change a client's own details. Returns ONLY the fields this call actually moved.

    An unchanged field is not an edit and must not produce an audit row: an operator who
    opens the form, changes the name and saves must leave one record saying the name
    changed, not two saying the name changed and the address stayed the same. So the
    comparison is done here, from the values the statement returned, rather than by
    trusting that the caller sent only differences.

    ONE STATEMENT, `FROM organizations old`, exactly as `set_plan_tier` does: the
    pre-UPDATE snapshot of the same row comes back with the write, so the audit row names
    the value this statement replaced instead of a value some other transaction may have
    replaced in between.

    `deleted_at IS NULL` in the WHERE clause and not merely in a preceding check: editing
    the contact details of a client whose data has been erased is editing a record that no
    longer describes anything, and the certificate says so. A closed-but-not-erased account
    IS editable, deliberately — an operator on the telephone with a departing client
    correcting the address their closure notice goes to is exactly the case.

    Raises on a field outside `EDITABLE_TENANT_FIELDS`. That is a programming error rather
    than an operator input — the route's schema is `extra="forbid"` and names them all — so
    it raises rather than rendering a message, the shape `set_plan_tier` uses for the same
    class of defence in depth.
    """
    unknown = sorted(set(changes) - set(EDITABLE_TENANT_FIELDS))
    if unknown:
        raise ValueError(f"{unknown} is not an editable tenant field")
    if not changes:
        return []

    # Column names are interpolated, and they are safe BY CONSTRUCTION rather than by
    # escaping: every one has just been proved a member of a module-level literal tuple.
    # The VALUES are bound. This is the same construction `db/transition.py::_identifier`
    # argues for its own `extra_set`.
    fields = [field for field in EDITABLE_TENANT_FIELDS if field in changes]
    assignments = ", ".join(f"{field} = :{field}" for field in fields)
    if "vertical_template" in fields:
        # Choosing a type IS confirming one (D-722): the default it replaces and the AI's
        # suggestion stop applying in the same statement.
        assignments += (
            ", unconfirmed_business_type = NULL, suggested_business_type = NULL, "
            "suggested_business_type_reason = NULL, business_type_suggested_at = NULL"
        )
    returning = ", ".join(f"old.{field}, o.{field}" for field in fields)
    row = (
        await session.execute(
            text(_EDIT_TENANT.format(assignments=assignments, returning=returning)),
            {"tid": tenant_id, **{field: changes[field] for field in fields}},
        )
    ).first()
    if row is None:
        # No visible, un-erased row with that id. The caller owns the 404 for the reason
        # `set_plan_tier` gives — `tenant_exists` is where "this client does not exist"
        # is decided once for every surface.
        raise ProblemError.not_found("Client")

    values = tuple(row)
    edits: list[TenantFieldEdit] = []
    for index, field in enumerate(fields):
        before, after = values[index * 2], values[index * 2 + 1]
        if before != after:
            edits.append(
                TenantFieldEdit(
                    field=field,
                    before=str(before) if before is not None else None,
                    after=str(after) if after is not None else None,
                )
            )
    return edits


async def resend_invitation(
    session: AsyncSession,
    *,
    invitation_id: UUID,
    email: str | None = None,
) -> ResentInvitation:
    """Re-cut the key for an invitation nobody has redeemed. Returns the RAW token once.

    ═══ IT ROTATES THE ROW; IT DOES NOT MINT A SECOND ONE ═══

    The obvious implementation is revoke-then-create, and it is wrong in two ways that
    both matter. It produces two audit lineages for one invitation, so "we have sent this
    five times" is a query nobody writes; and between the DELETE and the INSERT the
    account has NO live invitation, so a failure in the second half leaves an operator
    who pressed "resend" with less than they started with — on the wizard's owner invite,
    that is an account nobody can get into.

    Rotating `token_hash` in place makes the security property structural rather than
    enforced: **the previous link stops working in the same statement that mints the new
    one**, because `accept_invitation` matches on the hash and there is only ever one row.
    `create_invitation`'s `invitation_already_pending` refusal — two live keys to one
    account in somebody's inbox — is left exactly as it is; it now guards a door nobody
    needs to walk through.

    ═══ THE ADDRESS MAY BE CORRECTED, AND WHY THAT IS NOT A HOLE ═══

    `email` re-points the invitation at a different mailbox. That is the founder's actual
    case: a client mistyped their address at signup, so they can receive NOTHING and no
    self-service recovery can reach them — every one of those flows sends a token to the
    address that does not work.

    It is not an account-takeover path, and the reason is that there is no account to take
    over. This acts ONLY on an invitation with `used_at IS NULL`: nobody has redeemed it,
    no `users` row was created from it, no credential exists and no session has ever been
    minted for it. The moment one has, this refuses (the CAS below) and the address is a
    LOGIN IDENTITY — changing that is a different act with a different, stronger flow, and
    this deliberately cannot perform it.

    What it does carry is an operator attestation: an admin typing a corrected address is
    asserting they established it out of band, and the route records it as an attestation
    rather than as a verified fact. The address still starts UNVERIFIED — redemption does
    not mark it proved (D-185), and one `email_verify` round trip the person completes
    themselves is what does.

    ═══ THE FOUR REFUSALS ═══

    * **No such live invitation** (used, expired, revoked, or another tenant's under RLS)
      → 404. One answer for all of them, deliberately: an id that names another tenant's
      row must not be distinguishable from one that names nothing (D-65).
    * **The account is closed** → `assert_account_open`, the same predicate the mint and
      the burn already ask. Re-cutting a key to an account on a retention clock is the
      thing that check exists to stop, and a resend is a mint.
    * **Sent too recently** → `invitation_resend_too_soon`, carrying the seconds to wait.
    * **Sent too many times** → `invitation_resend_exhausted`. Not a lockout: revoking the
      invitation and issuing a fresh one is available and is the honest motion at that
      point, because ten failed sends is evidence about the ADDRESS, not about the link.

    The rate limit is read under the row's lock and computed by the database's own clock.
    Unlocked, two clicks both read "sent long enough ago" and both rotated the key, which
    mailed two links, killed the first at once and could carry `send_count` past
    `RESEND_MAX_SENDS`. Comparing an API-process clock with a database-written column
    would be wrong by the skew between them (D-322).

    A corrected address is refused on the mint's own terms (`_refuse_taken_address`):
    re-pointing at an address with a live invitation would leave two keys for it, and at a
    member would burn the invitation on redemption without granting its role.
    """
    live = (
        await session.execute(
            text(
                # `send_count` and the seconds still to wait, computed by the DATABASE
                # from its own clock — see the docstring on why comparing a column the
                # database wrote against the API process's clock is wrong by the skew.
                "SELECT tenant_id, send_count, "
                "  EXTRACT(EPOCH FROM (last_sent_at + :gap - now()))::int "
                "FROM invitations "
                "WHERE id = :id AND used_at IS NULL AND expires_at > now() "
                "FOR UPDATE"
            ),
            {"id": invitation_id, "gap": RESEND_MIN_INTERVAL},
        )
    ).first()
    if live is None:
        raise ProblemError.not_found("Invitation")
    tenant_id, send_count, wait_s = live

    await assert_account_open(session, tenant_id=UUID(str(tenant_id)))
    if email is not None:
        await _refuse_taken_address(
            session, tenant_id=UUID(str(tenant_id)), email=email, other_than=invitation_id
        )

    if int(send_count) >= RESEND_MAX_SENDS:
        raise ProblemError.business_rule(
            "invitation_resend_exhausted",
            "This invitation has been sent as many times as we will send it.",
            remediation=(
                "Telephone the client to check the address, then revoke this invitation "
                "and issue a new one."
            ),
        )
    if int(wait_s) > 0:
        raise ProblemError.business_rule(
            "invitation_resend_too_soon",
            "That invitation was sent a moment ago.",
            remediation=f"Wait {int(wait_s)} more second(s) before sending it again.",
        )

    raw = secrets.token_urlsafe(32)
    rotated = (
        await session.execute(
            text(
                "UPDATE invitations SET token_hash = :hash, email = COALESCE(:email, email), "
                # THE CLOCK RESTARTS WITH THE LINK. A resend that kept the original
                # `expires_at` would hand somebody a key that expires in four minutes,
                # which is the invitation failing for a second reason after failing once.
                "  expires_at = now() + make_interval(secs => :ttl_s), "
                "  last_sent_at = now(), send_count = send_count + 1, updated_at = now() "
                # The CAS. Re-asserted rather than trusted from the read above: an
                # invitation redeemed between the two statements must lose, because the
                # winner would otherwise be rotating the key of somebody who is now a
                # member — and `used_at IS NULL` is the same predicate the burn itself is
                # a CAS on.
                "WHERE id = :id AND used_at IS NULL "
                "RETURNING email, role, expires_at, last_sent_at, send_count"
            ),
            {
                "id": invitation_id,
                "hash": sha256(raw.encode()).hexdigest(),
                "email": email,
                "ttl_s": INVITE_TTL.total_seconds(),
            },
        )
    ).first()
    if rotated is None:
        # Redeemed underneath us. 404 rather than 409, and the same 404 the read above
        # gives: the person is a member now, so there is no live invitation with that id,
        # which is exactly what this surface is asked about.
        raise ProblemError.not_found("Invitation")

    return ResentInvitation(
        id=invitation_id,
        email=str(rotated[0]),
        role=str(rotated[1]),
        token=raw,
        expires_at=rotated[2],
        last_sent_at=rotated[3],
        send_count=int(rotated[4]),
    )


async def accept_invitation(session: AsyncSession, *, raw_token: str, user_id: UUID) -> UUID:
    """Burn the invitation and create the membership. The burn is a CAS on
    `used_at IS NULL` (BACKEND-PATTERNS §5): two clicks on the same emailed link must
    produce one membership, not two.

    THE ACCOUNT IS CHECKED AFTER THE BURN AND THE BURN IS UNDONE BY THE ROLLBACK, which is
    the point: `assert_account_open` needs a tenant id, and the CAS is what supplies it
    atomically — reading the invitation first to learn the tenant, then burning, is a
    read-then-write of exactly the shape BACKEND-PATTERNS §5 refuses. The caller runs this
    inside `tenant_session`, so the raised refusal rolls the UPDATE back and the invitation
    is still unused; `tests/tenant_birth_test.py` asserts that, because a closed account
    silently eating somebody's single-use link would be a worse defect than the one this
    closes.
    """
    token_hash = sha256(raw_token.encode()).hexdigest()
    row = (
        await session.execute(
            text(
                "UPDATE invitations SET used_at = now(), updated_at = now() "
                "WHERE token_hash = :hash AND used_at IS NULL AND expires_at > now() "
                "RETURNING tenant_id, role"
            ),
            {"hash": token_hash},
        )
    ).first()
    if row is None:
        raise ProblemError(
            kind="business_rule",
            code="invitation_invalid",
            title="Invitation is not usable",
            detail="This invitation has already been used or has expired.",
            remediation="Ask us for a fresh invite.",
        )
    tenant_id, role = row
    await assert_account_open(session, tenant_id=UUID(str(tenant_id)))
    await session.execute(
        text(
            "INSERT INTO memberships (id, tenant_id, user_id, role, created_at, updated_at) "
            "VALUES (:id, :tid, :uid, :role, now(), now()) "
            "ON CONFLICT (tenant_id, user_id) DO NOTHING"
        ),
        {"id": uuid7(), "tid": tenant_id, "uid": user_id, "role": role},
    )
    # The first person to join finishes an onboarding whose business profile is already
    # complete (D-695).
    await complete_onboarding_if_finished(session, tenant_id=UUID(str(tenant_id)))
    return UUID(str(tenant_id))


#: How the directory may be ordered: wire value -> the `ORDER BY` fragment it means.
#:
#: A MAPPING rather than a string the caller supplies, because the fragment is
#: interpolated into SQL and a sort read off the wire is an injection. Every column named
#: here is on `organizations` and therefore orderable in the SAME statement that pages —
#: which is why `calls_7d` and `last_call_at` are NOT offered: they are counted per tenant
#: in the loop below, so ordering by one would mean counting every account before choosing
#: a page, and the page would then be the thing the pre-filter exists to avoid.
DirectorySort = Literal["recent", "oldest", "name", "name_desc"]

DIRECTORY_SORTS: Final[Mapping[DirectorySort, str]] = {
    "recent": "created_at DESC",
    "oldest": "created_at ASC",
    "name": "lower(name) ASC",
    "name_desc": "lower(name) DESC",
}

#: What an unsorted request means. Newest first: an operator opening the console is
#: usually looking for the account somebody just created.
DEFAULT_DIRECTORY_SORT: Final[DirectorySort] = "recent"

#: The largest page the directory will build. A bound on WORK rather than a display
#: preference: every row on it opens a tenant-scoped session and asks that session several
#: questions — `tenant_overview` below measures the whole block at ~3.3 ms per account.
MAX_DIRECTORY_PAGE: Final = 100

#: The predicate, spelled ONCE and used by both the page and its total. Two copies is how
#: a count and a list come to disagree about how many accounts matched.
#:
#: Every parameter is CAST before the NULL test because these arrive as bound `None` and
#: Postgres cannot infer a type for a bare parameter on its own.
_DIRECTORY_WHERE = (
    "WHERE deleted_at IS NULL "
    "  AND (CAST(:tid AS uuid) IS NULL OR id = CAST(:tid AS uuid)) "
    "  AND (CAST(:status AS text) IS NULL OR status = :status) "
    "  AND (CAST(:plan_tier AS text) IS NULL OR plan_tier = :plan_tier) "
    "  AND (CAST(:like AS text) IS NULL OR name ILIKE :like OR slug ILIKE :like)"
)


def _directory_params(
    *,
    tenant_id: UUID | None,
    q: str | None,
    status: str | None,
    plan_tier: str | None,
) -> dict[str, Any]:
    """Bind values for `_DIRECTORY_WHERE`, with the search turned into a LIKE pattern.

    `%` and `_` typed by the operator are escaped rather than honoured: a client called
    `A_B` must find itself, and a search for `%` must not return the whole platform.
    Postgres' default LIKE escape is the backslash, so no `ESCAPE` clause is needed.
    """
    needle = (q or "").strip()
    like = None
    if needle:
        like = contains_pattern(needle)
    return {
        "tid": tenant_id,
        "status": status,
        "plan_tier": plan_tier,
        "like": like,
    }


async def tenant_directory_total(
    session: AsyncSession,
    *,
    q: str | None = None,
    status: str | None = None,
    plan_tier: str | None = None,
) -> int:
    """How many accounts match — the number a page of them is a window onto.

    Its own statement rather than a `count(*) OVER ()` on the page, because the page's
    `LIMIT` is applied to `organizations` and the expensive part of a directory row is
    what happens AFTER that (a tenant-scoped session per account). Counting is one index
    scan over one table and costs nothing to ask separately.
    """
    return int(
        (
            await session.execute(
                text(f"SELECT count(*) FROM organizations {_DIRECTORY_WHERE}"),
                _directory_params(tenant_id=None, q=q, status=status, plan_tier=plan_tier),
            )
        ).scalar()
        or 0
    )


async def tenant_overview(
    session: AsyncSession,
    *,
    tenant_id: UUID | None = None,
    q: str | None = None,
    status: str | None = None,
    plan_tier: str | None = None,
    sort: DirectorySort = DEFAULT_DIRECTORY_SORT,
    limit: int | None = None,
    offset: int = 0,
    with_credit: bool = False,
) -> list[dict[str, Any]]:
    """The admin's client DIRECTORY — every account, with the counters that belong beside
    a name.

    `with_credit` adds each prepaid account's credit left — whole minutes per voice
    quality first, the rupee balance second — read inside the same tenant-scoped session
    by the functions the client's own credits screen uses (`wallet.tier_minutes`,
    `service.get_balance`), so the roster cannot quote a figure the client does not see.
    Opt-in because it costs three more round trips per prepaid account: the two directory
    routes page their walk and ask for it; the assistant's unpaged roster tool does not.

    **THE SEARCH, THE FILTERS AND THE PAGE ARE APPLIED TO `organizations`, BEFORE THE
    PER-TENANT LOOP** — which is what makes them worth having rather than cosmetic. The
    N+1 described below is unchanged in SHAPE and now bounded in SIZE: a request pays for
    the accounts it asked for, not for the platform. That is the "paging the response"
    escape this docstring used to name as an admin-console contract change; the contract
    changed (`GET /v1/admin/tenants` answers an envelope now), so the change is here.

    `sort` is looked up in `DIRECTORY_SORTS` and an unknown value falls back to the
    default rather than reaching the statement — the caller's route refuses it first, and
    this is the second line of that defence because the fragment is interpolated.

    NOT the health overview: that is `admin/health.py`, and it answers the other question
    ("which client is about to churn or break") as a ranked exception report. This one is
    the roster, and it stays deliberately dumb — counts, not judgements — because an
    operator looking up a client should not have to read a verdict to find a slug.

    Two passes, deliberately. The DIRECTORY (names, slugs, status) comes from the
    `app.admin` session, which widens `organizations` and nothing else. The COUNTS come
    from a normal tenant-scoped session per client — because `app.admin` does not
    unlock `calls` or `leads`, and it should not: an operator listing clients has no
    business reading call rows in the same query.

    That makes this N+1 by construction. At M1 scale (one to a few dozen clients) it is
    a handful of fast counts, and the alternative is widening RLS across every tenant
    table for a dashboard. Revisit with a materialized `tenant_health` table if the
    client list ever gets long enough to notice — not before.

    **THE N+1 HAS A NUMBER NOW, AND ITS CONSTANT IS SMALLER THAN IT WAS** (D-218). 312
    accounts took 1,027 ms warm — 3.3 ms each — and the per-account cost broke down as
    connection checkout + `set_config` 0.90 ms, the four counts 0.55 ms, `holds` 0.95 ms,
    `capped` 0.45 ms. `holds` being the largest term was the finding: each blocker opens
    by reading the account's plan tier, and **for a `managed` account those two reads are
    the whole call** — both returned `None` for any tier outside `SELF_SERVE_TIERS` before
    touching a compliance table. (D-692 made `kyc_blocker` tier-blind; the directory keeps
    the self-serve line for its holds badge, and managed clients' KYC reviews are listed
    by `GET /v1/admin/kyc/reviews`.) Two round trips per account to re-read a column this loop
    is already holding. It is skipped below for the tiers that cannot be held; measured
    994.3 ms → 701.7 ms over 312 managed accounts.

    What that does NOT do is change the SHAPE, and the shape is what the deferral above
    is about. Closing it needs one of two things this function may not do: widening
    `calls`/`leads`/`kyc_records` for `app.admin` (hard rule 1, and `admin/holds.py`
    rejects it at length — a policy is table-scoped, so widening to count rows also hands
    over the rows), or paging the response, which is an admin-console contract change
    rather than a query change. The materialized `tenant_health` table remains the named
    escape, and the number above is what it should be judged against.

    `holds` rides that SAME per-tenant session (`admin.holds.read_tenant_holds`), so
    the directory says which clients are waiting on a human without a second pass and
    without `kyc_records` being widened for `app.admin`. The work QUEUE at
    `/v1/admin/compliance/holds` is the same predicate, filtered and ordered for triage —
    and it has ALWAYS pre-filtered its candidate set by tier for the reason this function
    now does. The two surfaces disagreeing about which accounts can even be held was the
    older defect underneath the slow one.

    `capped` rides it for the same reason and with the same discipline: it is
    `compliance.spend_capped` — the predicate that REFUSES the dial — not a second
    reading of `spend_state.capped` that happens to be in the same statement as the
    counts. See the call site for what the second reading got wrong and what asking
    properly costs.
    """
    # `tenant_id` narrows the SAME query to one client. The detail screen used to pull
    # the whole list and find its client in the browser, which pays the N+1 above once
    # per page view for a single row.
    # SUBSCRIPT, not `.get()`: `check_raw_sql` resolves an index into a container of
    # literals (every value of this mapping was typed here) and cannot trace a method
    # call, so the traceable spelling is what lets this fragment be interpolated at all.
    # The fallback is unchanged — an unknown sort takes the default.
    order_by = DIRECTORY_SORTS[sort if sort in DIRECTORY_SORTS else DEFAULT_DIRECTORY_SORT]
    # A SECOND ORDERING COLUMN, and it is not decoration: `created_at` and `lower(name)`
    # are both non-unique, so a page boundary that fell inside a tie could show one
    # account on page 1 and again on page 2 while hiding a third. The primary key breaks
    # every tie the same way for every page.
    params = _directory_params(tenant_id=tenant_id, q=q, status=status, plan_tier=plan_tier)
    window = ""
    if limit is not None:
        window = " LIMIT :limit OFFSET :offset"
        params |= {"limit": limit, "offset": offset}
    directory = (
        await session.execute(
            text(
                # `plan_tier` is selected for the hold pre-filter below. It is already on
                # the row this statement reads, so it costs nothing, and reading it here
                # is what lets the loop decide without a round trip.
                "SELECT id, name, slug, status, vertical_template, plan_tier, created_at "
                f"FROM organizations {_DIRECTORY_WHERE} "
                f"ORDER BY {order_by}, id DESC{window}"
            ),
            params,
        )
    ).all()

    overview: list[dict[str, Any]] = []
    for org in directory:
        tenant_id = org[0]
        async with tenant_session(tenant_id) as scoped:
            counts = (
                await scoped.execute(
                    text(
                        "SELECT "
                        "  (SELECT count(*) FROM agents WHERE status = 'live' "
                        "     AND deleted_at IS NULL), "
                        "  (SELECT count(*) FROM calls "
                        "     WHERE started_at > now() - interval '7 days' "
                        "     AND forwarding_test_id IS NULL), "
                        # Leads, not everyone called (`crm/lead_definition`).
                        f"  (SELECT count(*) FROM {BECAME_LEADS_SQL} AS bl), "
                        "  (SELECT max(started_at) FROM calls WHERE forwarding_test_id IS NULL)"
                    )
                )
            ).first()
            # THE PRE-FILTER `held_tenants` HAS ALWAYS APPLIED, and this surface did not
            # (D-218). The holds badge is drawn on the self-serve tier line the work queue
            # uses, so a managed account is answered here from the tier this loop is
            # already holding instead of with a per-account round trip on the widest-read
            # screen in the console. Measured: 0.95 ms of a 3.3 ms account, the largest of
            # the four terms.
            #
            # `SELF_SERVE_TIERS` is IMPORTED, never re-spelled, and it is a filter on the
            # CANDIDATE SET rather than a second copy of the rule — exactly the
            # distinction `admin/holds.py::_DIRECTORY` argues for its own use of the same
            # constant. The blocker still decides for every account this lets through.
            # If the tier line ever moves, it moves in `compliance/service.py` and both
            # surfaces follow it.
            holds = (
                await read_tenant_holds(scoped, tenant_id=tenant_id)
                if org[5] in SELF_SERVE_TIERS
                else NO_HOLDS
            )
            # THE GATE'S OWN PREDICATE, not a copy of it. This column used to be a fifth
            # scalar subquery in the statement above — `(SELECT capped FROM spend_state
            # LIMIT 1)` — which is the same flag but a DIFFERENT QUESTION: `capped` is
            # only ever armed by the post-call meter, and `compliance.spend_capped` reads
            # `month` alongside it because a capped outbound-only tenant meters nothing
            # and so can never clear its own flag (see that function's docstring). Without
            # the month, a tenant capped in July wore a red "capped" badge here all
            # through August while the dial gate happily dialled for them — and the
            # operator reading this screen had no way to tell which of the two was right.
            #
            # Asked through the function rather than by adding `AND month = :month` to the
            # subquery, because a second copy of the predicate is how the first one drifted:
            # `admin/health.py` already calls `spend_capped` for exactly this fact, and two
            # admin surfaces disagreeing about whether a client is capped is worse than
            # either being wrong on its own.
            #
            # THE COST, measured rather than assumed (the standard `admin/health.py` sets):
            # one extra round trip per account on a session that is already open —
            # **0.41 ms median, 0.49 ms p95** on the verification database (500 samples
            # over 5 tenants), which is the same as the four-count statement above it
            # because a primary-key lookup on `spend_state` costs a round trip and nothing
            # else. Against ~2 ms per account for the whole block, and against a directory
            # that is N+1 by construction (see above), it is not the term that decides when
            # this loop has to become the materialized `tenant_health` table.
            capped = await spend_capped(scoped, tenant_id=tenant_id)
            credit = (
                await _directory_credit(scoped, tenant_id=tenant_id)
                if with_credit and org[5] in PREPAID_TIERS
                else _NO_CREDIT
            )
        overview.append(
            {
                "id": tenant_id,
                "name": org[1],
                "slug": org[2],
                "status": org[3],
                "vertical_template": org[4],
                # WHICH BILLING MOTION, on the roster (D-521). It was selected here for
                # the hold pre-filter and thrown away, so the console could not show it —
                # survivable while `managed` was the silent default and every account was
                # the same, and not survivable now that `prepaid` is the default and
                # `managed` is a deliberate exception: an operator has to be able to SEE
                # which clients are invoiced before deciding anything about one.
                "plan_tier": org[5],
                # What the default sort ("recent") orders by. Without it on the row, a
                # newest-first list reads as unsorted against the columns it does show.
                "created_at": org[6],
                "live_agents": int(counts[0] or 0) if counts else 0,
                "calls_7d": int(counts[1] or 0) if counts else 0,
                "leads": int(counts[2] or 0) if counts else 0,
                "last_call_at": counts[3] if counts else None,
                "capped": capped,
                # Which human-action gates hold this client, in the gates' own rule
                # names. Empty, always, for every client an operator created — both
                # controls are about unattended signups (D-521 split that question from
                # the billing one, so `prepaid` is outside them too).
                "holds": list(holds.rules),
                **credit,
            }
        )
    return overview


#: An invoiced account has no wallet, so it has no credit to quote: null, never a zero.
_NO_CREDIT: Final[dict[str, Any]] = {
    "credit_inr": None,
    "minutes_left": None,
    "credit_unpacked_inr": None,
}


async def _directory_credit(session: AsyncSession, *, tenant_id: UUID) -> dict[str, Any]:
    """A prepaid account's credit left, the way its own credits screen states it.

    Minutes are null while a trial is active (D-536): the wallet is not what limits that
    client's calling, so a runway computed from it would be a limit they will not meet —
    the same suppression `wallet.read_wallet` applies. The balance is still given: it is
    a fact about the ledger, not a promise about calling.
    """
    balance = await get_balance(session, tenant_id=tenant_id)
    trial = await read_trial(session, tenant_id=tenant_id)
    on_trial = trial is not None and trial.is_active(at=datetime.now(UTC))
    minutes = None if on_trial else await tier_minutes(session, tenant_id=tenant_id)
    # Minutes are summed pack by pack, so a balance held in no pack (an opening credit
    # written straight to the ledger) shows as rupees with zero minutes. Said, not hidden.
    in_packs = sum(
        (lot.credits_remaining for lot in await read_open_lots(session, tenant_id=tenant_id)),
        Decimal("0"),
    )
    unpacked = balance.amount_inr - in_packs
    return {
        "credit_unpacked_inr": to_paise(unpacked) if unpacked > 0 else None,
        "credit_inr": to_paise(balance.amount_inr),
        "minutes_left": (
            None
            if minutes is None
            else [
                {"voice_tier": tier.voice_tier, "label": tier.label, "minutes": tier.minutes}
                for tier in minutes
            ]
        ),
    }


__all__ = [
    "DEFAULT_PLAN_TIER",
    "EDITABLE_TENANT_FIELDS",
    "INVITE_TTL",
    "RESEND_MAX_SENDS",
    "RESEND_MIN_INTERVAL",
    "DirectorySort",
    "ResentInvitation",
    "TenantFieldEdit",
    "TenantRootHook",
    "accept_invitation",
    "assert_account_open",
    "assert_slug_available",
    "create_invitation",
    "create_organization",
    "derive_slug",
    "edit_tenant_profile",
    "read_tenant_profile",
    "resend_invitation",
    "slugify",
    "tenant_directory_total",
    "tenant_overview",
]
