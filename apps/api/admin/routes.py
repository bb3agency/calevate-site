"""Admin-realm endpoints (FLOWS §1, §2; D-22).

Every route here is `realm="admin"`, so a client token cannot reach any of them even
if it somehow carried the permission — the realms are separate credential domains and
`verify_token` will not accept one realm's token for the other.

Impersonation (D-22) is audited on both halves, and both halves are now real. ⚠ It is no
longer READ-ONLY — D-587 lets a view-as session perform the mutations
`rbac.VIEW_AS_MUTATIONS` classifies as writable, each of them attributed to the operator
and to the grant (`audit_log.via_grant_id`). The admin-realm twins below did NOT become
redundant: the authorities they carry (`admin:tenants` among them) are exactly the ones
D-587 withholds from a view-as session, because they are platform acts rather than acts
inside a client's account. `POST /v1/admin/impersonation-grants` here MINTS the
short-lived, tenant-bound
grant without which `core/auth.py` refuses every impersonated request, and writes
`admin.impersonation_started` in the same transaction — so "authority was issued to
operator X for tenant Y at T" cannot be missing for a session that happened.
`core/auth.py::_record_impersonated_read` records the READS, coalesced per minute, and
carries the same `grant_id` so the two halves join. See `core/impersonation.py` for the
grant's shape, its bindings and why it needs no revocation list. STARTING one of those
sessions takes step-up (D-210) — the mint is the single door in front of every tenant-realm
read an operator can reach, including the raw transcript BACKEND-PATTERNS §7 names.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from calevate_shared.carrier import RecordableNumberProvider, engine_holding
from calevate_shared.verticals import BusinessTypeKey
from calevate_shared.verticals import all_keys as business_type_keys
from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.admin import onboarding, service
from apps.api.admin.business_type import queue_apply as queue_business_type_apply
from apps.api.agents import service as agents_service
from apps.api.agents.live_apply import queue_live_apply
from apps.api.authn.service import enqueue_invitation_email, find_subject_for_session
from apps.api.billing import credit_packs
from apps.api.billing import rates as billing_rates
from apps.api.billing import service as billing
from apps.api.billing import terms as billing_terms
from apps.api.billing.attribution import month_trial_cost_inr, paid_margin
from apps.api.billing.cap_routes import MAX_CLIENT_CAP_MIN, MAX_CLIENT_CAP_SPEND_INR
from apps.api.billing.floor_inputs import floor_inputs
from apps.api.billing.own_model_prompt import PromptBasis, floor_prompt_basis, tokens_of
from apps.api.billing.plans import IST, ist_billing_month, ist_month_window, parse_billing_month
from apps.api.billing.trials import start_new_account_trial, trial_overlaps
from apps.api.campaigns import engine_numbers
from apps.api.campaigns import service as campaigns_service
from apps.api.campaigns.engine_numbers import SyncOutcome
from apps.api.campaigns.number_catalog import NumberDirection
from apps.api.compliance.audit import write_audit
from apps.api.compliance.kyc import record_kyc
from apps.api.core.auth import client_request_ip, record_admin_tenant_read, requires
from apps.api.core.context import IMPERSONATE_HEADER, IMPERSONATION_GRANT_HEADER, Principal
from apps.api.core.deps import admin_db, db, global_db
from apps.api.core.errors import ProblemError
from apps.api.core.impersonation import (
    GRANT_TTL,
    VIEW_AS_MAX_AGE,
    ImpersonationGrant,
    mint_grant,
    renewable_grant,
)
from apps.api.core.logging import get_logger
from apps.api.core.rbac import ROLE_PERMISSIONS, permission_meta, role_has
from apps.api.core.schemas import MAX_OFFSET, Instant
from apps.api.core.stepup import StepUpGate
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.db.transition import transition_status
from apps.api.engine import acting_on, known_engine, reachable_among
from apps.api.kb import service as kb_service
from apps.api.kb import uploads as kb_uploads
from apps.api.tenancy.engine_workspace import engine_has_workspaces
from apps.api.tenancy.signup import clean_business_name
from apps.workers.account_closure import NOTICE_JOB, enqueue_notice_address_changed

log = get_logger(__name__)

router = APIRouter(prefix="/v1/admin", tags=["admin"])

GlobalSession = Annotated[AsyncSession, Depends(global_db)]
# Reads the tenant DIRECTORY (organizations) cross-tenant; nothing else.
AdminSession = Annotated[AsyncSession, Depends(admin_db)]
TenantSession = Annotated[AsyncSession, Depends(db)]

#: The two account columns the directory may be narrowed by, as the wire spells them.
#:
#: Written out rather than derived from `tenancy.models.ORG_STATUSES` / `PLAN_TIERS`
#: because a `Literal` cannot be built from a runtime tuple and still be a type.
#: `tests/admin_account_management_test.py` asserts each
#: of these IS the corresponding tuple, so a status added to the check constraint and not
#: to the filter fails a test rather than silently becoming unsearchable.
OrgStatusFilter = Literal["prospect", "onboarding", "active", "suspended", "churned"]
PlanTierFilter = Literal["managed", "prepaid", "self_serve", "trial"]


# --- Identity: who the console is talking as ----------------------------------


class AdminMeOut(BaseModel):
    """The admin realm's own identity document.

    `MeOut` (tenancy/routes.py) minus everything that is a property of a TENANT. There
    is no `organization`, because an admin principal resolved without
    `X-Impersonate-Org` has no tenant at all; and no `impersonating`, because a console
    screen that had to enter a client to ask who it was is precisely the shape this
    route removes. What is left — the role and the permission set — is the whole of what
    the console legitimately needs to preview its own gates.
    """

    model_config = ConfigDict(extra="forbid")

    # Constant by construction, and stated anyway: a component that can receive either
    # identity document must be able to tell them apart without inspecting the URL it
    # happened to call, and `MeOut.realm` is how the client realm already says it.
    realm: Literal["admin"]
    # `admin_users.id`: the value that appears in `audit_log.actor_id`,
    # so an operator reading "who am I" and an auditor reading "who did this" see one id.
    user_id: UUID
    role: str
    # The ROLE's full set, exactly as `/v1/me` reports it for the client realm. It is a
    # PREVIEW — every endpoint still enforces its own permission — and it is what lets a
    # control or a nav entry the session cannot use say so before the click.
    permissions: list[str]
    #: The operator's own sign-in address, so the account page can say which account this
    #: is. Read fresh from `admin_users` like `/v1/me` reads `users`; NULL only when the
    #: account was deactivated between the token check and this read.
    email: str | None = None


@router.get(
    "/me",
    response_model=AdminMeOut,
    openapi_extra=permission_meta("org:read"),
    summary="Who this operator is — the admin realm's own identity, no tenant involved",
    description=(
        "The admin console's answer to 'who am I and what may I do'. Authenticates an "
        "admin token with NO impersonation header and reads no tenant: the role comes "
        "from `admin_users` and the permission set from the role table, so nothing here "
        "depends on which client happens to be open."
    ),
)
async def admin_me(
    principal: Principal = Depends(requires("org:read", realm="admin")),
) -> AdminMeOut:
    """The admin realm's `/v1/me`, and the reason it had to be its own route.

    `/v1/me` resolves through `current_any`, which consults the ADMIN realm only when
    `X-Impersonate-Org` is present (`core/auth.py`) — so a bare admin token asking it is
    verified as a CLIENT token and refused. The console's only way to learn its own role
    was therefore to impersonate some tenant and read the answer from inside it, which
    needs a slug the cross-tenant screens do not have and spends `admin:impersonate` on a
    client nobody opened. Two admin screens could not do even that and derived their gate
    from their own route's 403 instead: three workarounds for one missing endpoint.

    **`org:read`, not `admin:tenants`.** The rule first: D-22 forbids gating a GET on a
    permission a view-as session is refused, `admin:tenants` is in
    `MUTATING_PERMISSIONS`, and `tests/impersonation_reads_test.py` walks the live route
    table for exactly that mistake — the same choice `holds_routes.py` and
    `health_routes.py` argue, and this route does not inherit the exemption list the
    older `/v1/admin/tenants` GETs carry. The reason beyond the rule is stronger: an
    identity read gated on the authority to MANAGE tenants would answer "what may I do"
    only to the accounts that may already do the most, and a narrower role could learn
    its own limits only by collecting 403s — which is the workaround this route deletes.
    `org:read` is the least-privileged permission in the table, every role in either
    realm holds it, and it is what `/v1/me` requires, so both identity endpoints answer
    to the same authority.

    **`realm="admin"` is what separates the realms**, never the permission: client roles
    hold `org:read` too, and it is the dependency's resolution against `admin_users` that
    a client token cannot pass.

    No session dependency on purpose. `Depends(db)` would drag in `tenant_of`, which for
    an admin principal without the header has no tenant to give — the un-callable shape
    `tests/route_shape_test.py` pins. This route touches no tenant table at all.
    """
    if principal.user_id is None or principal.role is None:  # pragma: no cover
        # Unreachable: `requires()` refuses a principal with no role, and
        # `_load_admin_principal` only returns one whose id came from `admin_users`. A
        # refusal rather than a cast, because this response is what the console believes
        # about itself — the one place a silently widened `None` would become a screen.
        raise ProblemError.forbidden("This account has no admin access.")
    subject = await find_subject_for_session("admin", principal.user_id)
    return AdminMeOut(
        realm="admin",
        user_id=principal.user_id,
        role=principal.role,
        permissions=sorted(ROLE_PERMISSIONS.get(principal.role, frozenset())),
        email=(subject.email or None) if subject is not None else None,
    )


class DirectoryTierMinutes(BaseModel):
    """One voice quality's whole minutes left, as `wallet_routes.TierMinutesOut` states it."""

    model_config = ConfigDict(extra="forbid")

    voice_tier: str
    label: str
    minutes: int


class TenantSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    slug: str
    status: str
    vertical_template: str | None
    live_agents: int
    calls_7d: int
    leads: int
    last_call_at: datetime | None
    #: When the account was created — the column the directory's default sort orders by.
    created_at: datetime | None = None
    capped: bool
    # Which BILLING MOTION this client is on (D-521). `prepaid` — the default — pays
    # from a credit balance and stops dialling outbound when it is empty; `managed` is
    # invoiced on a retainer and has no wallet at all. It is here because an operator
    # deciding anything about an account (why are their campaigns stopped? may they top
    # up?) needs to know which of the two they are looking at, and because the tier is
    # now settable, which makes it a fact somebody has to be able to read back.
    plan_tier: str
    # The human-action gates holding this client, by the gates' own rule names — the
    # flag `/v1/admin/compliance/holds` turns into a work queue. Empty for a client
    # nobody is waiting on, and for every client an OPERATOR created (both controls
    # exist because an unattended signup is a stranger, so they apply to `self_serve`
    # and `trial` only — `prepaid` and `managed` alike are outside them, D-521).
    holds: list[str]
    #: CREDIT LEFT, for a prepaid account: whole minutes per voice quality (what an
    #: operator quotes to a client first) and the rupee balance behind them. Both null
    #: for an invoiced account, which has no wallet; `minutes_left` alone is null while a
    #: trial is funding the calling (D-536). Only the directory routes fill these — the
    #: assistant's roster tool does not ask for them, and an absent value is null.
    credit_inr: Decimal | None = None
    minutes_left: list[DirectoryTierMinutes] | None = None
    #: The part of `credit_inr` held in no credit pack, so no minutes are quoted for it
    #: (minutes are priced pack by pack). Null when every rupee is in a pack.
    credit_unpacked_inr: Decimal | None = None


class OwnerIn(BaseModel):
    """The person who will own the account: their invite goes out with the account."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    name: str | None = Field(default=None, max_length=200)
    phone_e164: str | None = Field(default=None, pattern=r"^\+[1-9][0-9]{7,18}$")


class CreateOrgIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=120)
    # Optional: derived from the name when absent. IMMUTABLE once set (DB trigger),
    # because it lives in every client URL.
    slug: str | None = Field(default=None, max_length=40)
    #: REQUIRED, with no default (D-722): a default is how a chilli shop became a clinic.
    #: "Something else" (`custom`) is a choice like any other.
    vertical_template: BusinessTypeKey
    billing_email: EmailStr | None = None
    #: REQUIRED (D-695): an account is created together with its owner's invitation, in one
    #: transaction, so no account can exist that nobody was invited into.
    owner: OwnerIn


class CreateOrgOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    slug: str
    status: str
    #: Echoed back rather than assumed by the caller: the wizard reads the trade from the
    #: server on both the creation and the resume path, never from a radio button.
    vertical_template: str
    #: The owner's invitation, created and queued for email in the same transaction.
    invitation_id: UUID


class InviteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    role: Literal["owner", "staff"] = "owner"
    #: The invitee's name and mobile, as the operator heard them (D-695). Kept on the
    #: invitation and used to fill the new account's user when the link is accepted.
    name: str | None = Field(default=None, max_length=200)
    phone_e164: str | None = Field(default=None, pattern=r"^\+[1-9][0-9]{7,18}$")


class InviteOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The row, so the caller can revoke the thing it just created. Without it the wizard
    # could mint an invitation and had no handle on it — and since `create_invitation`
    # refuses a SECOND live token for one address, an operator whose first token was lost
    # would be locked out of that address for 72 hours with no control anywhere in the
    # admin realm (the revoke that existed is client-realm, and the client cannot sign in
    # yet — that is what the invitation is FOR).
    id: UUID
    #: WAS `token: str`, and its removal is the point of D-198 — the same removal D-190
    #: made on the client realm's `POST /v1/invitations`, which this route is the
    #: twin of and which it was left behind by.
    #:
    #: This handed the raw invitation token back to the OPERATOR and mailed nothing, so the
    #: onboarding wizard rendered a live owner credential on screen for a client account
    #: and the invitee was told by whatever channel the operator chose. D-190 records what
    #: that costs and why it is not a caveat: "the squat is possible for exactly as long as
    #: anyone but the invitee can see the token". D-185 stopped a squatted address becoming
    #: somebody else's account and explicitly could not stop the squat itself, naming the
    #: emailing of the token as the one thing that closes it — and then closed it on one of
    #: the two routes that mint invitations.
    #:
    #: The operator is a narrower attacker than "any tenant owner", which is why this half
    #: survived the first pass. It is not no attacker: `admin:tenants` is held by every
    #: `operator`, an invitation may name any address, and the resulting `users` row is
    #: GLOBAL and unique per address.
    #:
    #: `delivery` replaces it, exactly as on the client realm, so the wizard can say the
    #: link was sent rather than render a secret.
    delivery: str
    expires_in_hours: int


class TenantDirectoryPage(BaseModel):
    """One page of the client directory, and the size of the thing it is a page of.

    `total` is the count of accounts MATCHING THE FILTERS, not the number of clients on
    the platform: a console that showed the second while paging the first would tell an
    operator their search found 312 results and then show them four.
    """

    model_config = ConfigDict(extra="forbid")

    rows: list[TenantSummary]
    total: int
    limit: int
    offset: int


@router.get(
    "/tenants",
    response_model=TenantDirectoryPage,
    openapi_extra=permission_meta("admin:tenants"),
    # NOT "the client health overview" any more. This is the client DIRECTORY — the
    # roster, with the counters an operator wants beside a name — and it carried that
    # other title while nothing else did. `GET /v1/admin/client-health` is the health
    # overview now (`admin/health.py`), and it answers a different question: not "who are
    # my clients" but "which of them is about to churn or break". Two surfaces sharing
    # one name is how a reader ends up on the wrong one.
    summary="Client directory — search, filter and page the accounts",
    description=(
        "One page of the client roster. `q` matches the business name or the slug "
        "(case-insensitive, substring; `%` and `_` are searched for literally), `status` "
        "and `plan_tier` narrow to one value each, and `sort` orders by the account's own "
        "columns. All four are applied to the `organizations` table BEFORE the per-account "
        "counters are gathered, so a request costs one page of work rather than the whole "
        "platform. `total` counts the accounts matching the filters. There is deliberately "
        "no filter on `holds` or `capped`: those are computed per account inside a "
        "tenant-scoped session and cannot be reached from the paging query without "
        "widening tenant isolation — the ranked exception report at "
        "`GET /v1/admin/client-health` is the surface that answers 'who is in trouble'."
    ),
)
async def list_tenants(
    session: AdminSession,
    q: str | None = Query(
        None,
        max_length=200,
        description="Substring of the business name or the slug.",
    ),
    status: OrgStatusFilter | None = Query(None),
    plan_tier: PlanTierFilter | None = Query(None),
    # A `Literal`, so an unknown order is a 422 naming the four that work rather than a
    # silent fall back to "recent" — the refusal an operator (or a stale bookmark) can act
    # on. The service keeps its own fallback anyway: the fragment is interpolated into SQL
    # and that defence does not depend on a caller being well-behaved.
    sort: service.DirectorySort = Query(service.DEFAULT_DIRECTORY_SORT),
    limit: int = Query(25, ge=1, le=service.MAX_DIRECTORY_PAGE),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    _: Principal = Depends(requires("admin:tenants", realm="admin")),
) -> TenantDirectoryPage:
    rows = await service.tenant_overview(
        session,
        q=q,
        status=status,
        plan_tier=plan_tier,
        sort=sort,
        limit=limit,
        offset=offset,
        with_credit=True,
    )
    total = await service.tenant_directory_total(session, q=q, status=status, plan_tier=plan_tier)
    return TenantDirectoryPage(
        rows=[TenantSummary.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/tenants/{tenant_id}",
    response_model=TenantSummary,
    openapi_extra=permission_meta("admin:tenants"),
    summary="One client's directory record — the detail screen should not fetch the list",
)
async def get_tenant(
    tenant_id: UUID,
    session: AdminSession,
    request: Request,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
) -> TenantSummary:
    rows = await service.tenant_overview(session, tenant_id=tenant_id, with_credit=True)
    if not rows:
        raise ProblemError.not_found("Client")
    # D-482 L-1: a direct read of one client's record is in the ledger, like every other
    # per-tenant admin read (coalesced — see `record_admin_tenant_read`).
    await record_admin_tenant_read(
        session, request=request, principal=principal, tenant_id=tenant_id
    )
    return TenantSummary.model_validate(rows[0])


def notice_address_confirmation(tenant_id: UUID) -> str:
    """The `X-Confirm-Action` string for re-pointing where ONE client's notices go.

    A named function for `closure_routes.close_account_confirmation`'s reason: the value
    is part of an operator procedure, so changing its shape has to be a deliberate edit
    that fails a test rather than a reformat leaving the console sending a refused header.

    **WHY A CHANGE THAT GRANTS NOTHING TAKES A SECOND FACTOR.** `billing_email` is not a
    login identity — `users.email` is the credential and `apps/api/authn/` is the only
    thing that mints a session from one — so nobody gains access by moving it. What they
    gain is the CHANNEL: every notice this account is owed (the closure notice with its
    erasure date, the invoice, the hot-lead alert) is addressed from this column at
    delivery time, so an unattended console can quietly redirect a business's mail without
    touching a credential. That is the shape OWASP's registered-address control is written
    for, and the half of it we can enforce here — the operator proving it is still them —
    is worth the friction on a field that moves perhaps twice in an account's life.

    Bound to the TENANT, so a confirmation captured while correcting one client's address
    cannot be replayed against the next one in the directory.
    """
    return f"change_notice_address:{tenant_id}"


async def _pending_account_notices(session: AsyncSession, *, tenant_id: UUID) -> int:
    """How many of this account's notices are queued and not yet published.

    Counts `outbox_messages` rows for the account-notice job that are still `pending` AND
    carry no explicit recipient — those are exactly the rows that will resolve their
    address at delivery time from the column this edit just moved. A row that already
    carries `to` (the address-change notice itself) is not retargeted by anything and is
    not counted.

    `outbox_messages` has no tenant policy and deliberately cannot have one — the
    dispatcher scans across every tenant to order the queue by age (`db/registry.py`
    records the whole argument) — so the tenant is matched inside the payload, which is
    where the producers put it.
    """
    return int(
        (
            await session.execute(
                text(
                    "SELECT count(*) FROM outbox_messages "
                    "WHERE job = :job AND status = 'pending' "
                    "  AND payload ->> 'tenant_id' = :tid "
                    "  AND coalesce(payload ->> 'to', '') = ''"
                ),
                {"job": NOTICE_JOB, "tid": str(tenant_id)},
            )
        ).scalar()
        or 0
    )


class EditTenantIn(BaseModel):
    """The client's OWN details, and nothing else on the row.

    `extra="forbid"` and exactly the fields in `service.EDITABLE_TENANT_FIELDS`.
    `status`, `plan_tier`, the closure columns and the model choice each have their own
    route, their own permission and — for four of them — their own step-up; a
    general-purpose PATCH over `organizations` would quietly become a second door to all of
    them. `slug` is not offered because it is in client URLs and a trigger makes it
    immutable.

    **D-546 ADDED `vertical_template` AND THAT IS THE WHOLE OF "EVERYTHING EXCEPT THE
    SLUG".** The founder's words were taken to the column list rather than to a wish-list:
    `service.EDITABLE_TENANT_FIELDS` records what walking `Organization` found, and why
    there is no `phone` and no `language` field here to widen towards.

    The BUSINESS ADDRESS is deliberately not here. It lives in the business profile
    (`business_profiles.branches`, D-695) because a business can have
    several branches and the agent quotes them on the call, and it is already editable from
    view-as at `PATCH /v1/business-profile`. A second address on
    the organisation row would be a second answer to "where are you", and the one the agent
    reads would not be the one the operator just typed.
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=200)
    #: WHERE THE ACCOUNT'S NOTICES GO — the hot-lead alert, the closure notice, the
    #: invoice. NOT a login identity: the credential is `users.email` and `apps/api/authn/`
    #: is the only thing that mints a session from one, so changing this grants nobody
    #: access to anything. It is still a channel change, which is why the OLD address is
    #: told (see the route).
    billing_email: EmailStr | None = None
    #: WHICH TEMPLATE THIS BUSINESS IS. It picks the extraction schema a new agent is born
    #: with, decides whether subscriber KYC applies through
    #: `compliance/service`, and — the one an operator will not guess —
    #: `compliance/caller_memory.spdi_refuses_memory` refuses cross-call memory for a
    #: health type such as `clinic`, so moving a client ONTO one can withdraw a capability
    #: their agents are using today. That is why the route names the consequence rather
    #: than saving quietly.
    #:
    #: The SAME `BusinessTypeKey` `CreateOrgIn` takes, not a second list: a value outside
    #: it is a 422 that names the ones allowed, which is the refusal an operator can act on,
    #: and one list means the wizard and the correction cannot disagree about what a
    #: vertical is. It does NOT retro-fit existing agents' extraction schemas — those are
    #: per-agent rows an operator edits on the agent, and rewriting them from here would
    #: destroy fields a client has been collecting into.
    vertical_template: BusinessTypeKey | None = None

    @model_validator(mode="after")
    def _something_must_change(self) -> EditTenantIn:
        if self.name is None and self.billing_email is None and self.vertical_template is None:
            raise ValueError("send at least one field to change")
        return self


class EditTenantOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID
    #: The fields this call actually MOVED, which is not the fields it was sent. Saving a
    #: form unchanged returns `[]` — the honest result, and the one that keeps the audit
    #: chain a record of changes rather than of clicks.
    changed: list[str]
    #: HOW MANY OF THIS ACCOUNT'S NOTICES WERE STILL UNSENT WHEN THE ADDRESS MOVED, so the
    #: retarget is SAID rather than discovered (D-546).
    #:
    #: The finding it reports: `workers/account_closure.notify_account_closed` resolves its
    #: recipients AT DELIVERY TIME (`_recipients` reads `organizations.billing_email` and
    #: the account's active owners) and NOT at enqueue. Only the address-change notice
    #: carries an explicit `to`, and only because by then the row no longer holds the
    #: address it must reach. So a closure notice sitting in `outbox_messages` when this
    #: edit commits WILL be delivered to the new address.
    #:
    #: That is left as the behaviour and reported instead of being changed, deliberately:
    #: pinning recipients at enqueue would send a client's closure notice to an address the
    #: operator has since established is dead, which is the failure the resend path exists
    #: to fix. What was wrong was that it happened SILENTLY. It is now on the screen, in the
    #: response, and in the audit summary of the address change.
    #:
    #: Zero for every edit that does not touch the address, and zero for the ordinary case
    #: where nothing is queued.
    pending_notices_retargeted: int = 0


@router.patch(
    "/tenants/{tenant_id}",
    response_model=EditTenantOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Correct a client's business record — everything about it except the slug",
    description=(
        "Edits the details that are the client's own: the business name, the billing "
        "address their notices are sent to, and the vertical template. Every changed field "
        "is audited under its own action with the value it replaced. Saving unchanged "
        "values returns `changed: []` and writes nothing. The billing address is NOT a "
        "login identity — the credential is the member's own address and this grants "
        "nobody access — but it IS where the account's notices go, so changing it needs "
        "the header `X-Confirm-Action: change_notice_address:<tenant_id>`, the PREVIOUS "
        "address is told that it changed and given a way to object, and the response says "
        "how many already-queued notices will now be delivered to the new address. "
        "Refused for a client whose data has been erased. The slug cannot change (it is "
        "in every URL the client holds, and a database trigger refuses it); the business "
        "ADDRESS lives in the business profile; plan tier, credits, lifecycle state, "
        "closure, KYC and DLT registration each have their own screen, and this route "
        "deliberately cannot reach any of them."
    ),
)
async def edit_tenant(
    tenant_id: UUID,
    payload: EditTenantIn,
    request: Request,
    # Resolved BEFORE the handler body, so the session read cannot happen inside an open
    # transaction (`core/stepup.py` on `max_overflow=0`).
    step_up: StepUpGate,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
    x_confirm_action: str | None = Header(default=None),
) -> EditTenantOut:
    """The edit, the notice to the OLD address and the audit rows, in one transaction.

    ONE AUDIT ROW PER FIELD, each naming the field in its ACTION. `audit_log` has no
    payload column — a `summary` goes to the log stream keyed by the entry id
    (`compliance/audit.py` §7) — so a single `organization.updated` row carrying the
    changes inside a summary would put the answer to "who changed this client's contact
    address" outside the append-only, hash-chained record. `organization.name_changed` and
    `organization.billing_email_changed` are stored, chained and queryable; the old and new
    VALUES ride the summary into the log stream, which is where a value belongs and an
    address in particular (hard rule 6 keeps addresses out of the durable trail).

    **THE OLD ADDRESS IS TOLD.** Re-pointing where an account's notices go is the shape of
    a channel takeover even when it grants nothing, and the standard response is to notify
    the address being replaced so it can object — OWASP's control for a registered address
    is a notification-only message to the still-current address alongside the confirmation
    to the new one (owasp.org/www-community/pages/controls/
    Changing_Registered_Email_Address_For_An_Account, read via the OWASP www-community
    repository on 4 Sep 2026; EVIDENCE CLASS: VENDOR-PUBLISHED — the project's own page).
    What is NOT built here is the other half of that control, the confirmation the NEW
    address returns before the change takes effect: this is an operator acting on a client
    they have spoken to, not a self-service change by whoever holds a session, and there is
    no self-service edit of this field at all. The client-realm flow that would need both
    round trips does not exist yet, and D-538 records it as open rather than half-built.

    **WHAT WAS FOUND ABOUT NOTICES ALREADY IN THE QUEUE (D-546), STATED RATHER THAN
    QUIETLY CHANGED.** `workers/account_closure.notify_account_closed` resolves its
    recipients when it RUNS, not when it is enqueued: `_recipients` reads
    `organizations.billing_email` and the account's active owners at delivery. The only
    notice that carries an address in its payload is the address-change notice itself, and
    only because by the time it runs the row no longer holds the address it has to reach.
    So a closure notice sitting in `outbox_messages` when this edit commits is delivered to
    the NEW address.

    That behaviour is kept. Pinning recipients at enqueue would mail a client's closure
    notice — the one carrying a destruction date — to the address an operator has just
    established is dead, which is the exact failure the invitation resend path exists to
    repair. What was wrong is that it happened with nobody told: the count now comes back
    in `pending_notices_retargeted`, is rendered on the screen beside the save, and is its
    own audit row. `enqueue_notice_address_changed` is unaffected either way — it carries
    its recipient explicitly and reaches the address being replaced.

    **THE ADDRESS CHANGE TAKES A STEP-UP AND THE OTHER TWO FIELDS DO NOT.** The split is
    `set_tenant_status`'s own rule applied to a field rather than a verb: a second factor
    confirms the change that redirects something, and a business name or a vertical
    template redirects nothing and is corrected by typing the right value again.
    `notice_address_confirmation` argues why a change that grants no access still counts.
    """
    if payload.billing_email is not None:
        step_up.require(x_confirm_action, notice_address_confirmation(tenant_id))

    changes = {
        field: value
        for field, value in (
            (
                "name",
                None if payload.name is None else clean_business_name(payload.name, field="name"),
            ),
            ("billing_email", payload.billing_email),
            ("vertical_template", payload.vertical_template),
        )
        if value is not None
    }
    retargeted = 0
    async with tenant_session(tenant_id) as scoped:
        previous_notice_address = (
            await scoped.execute(
                text("SELECT billing_email FROM organizations WHERE id = :tid"),
                {"tid": tenant_id},
            )
        ).scalar()
        edits = await service.edit_tenant_profile(
            scoped, tenant_id=tenant_id, changes={k: str(v) for k, v in changes.items()}
        )
        for edit in edits:
            await write_audit(
                scoped,
                action=f"organization.{edit.field}_changed",
                actor=principal,
                tenant_id=tenant_id,
                object_type="organization",
                object_id=str(tenant_id),
                ip=client_request_ip(request),
                # Old -> new, to the log stream. The audit summary sanitizer redacts an
                # address, which is the right trade: the CHANGE is in the chained action
                # and the VALUE is in the operational record.
                summary={"field": edit.field, "before": edit.before, "after": edit.after},
            )
        if any(edit.field == "vertical_template" and edit.before is None for edit in edits):
            # An account with no type (or one given by default, D-722) gets its first chosen
            # type's lead details on agents that have none. Moving a typed account to
            # another type still leaves its fields alone (D-715): that stays a choice.
            await queue_business_type_apply(scoped, tenant_id=tenant_id)
        if any(edit.field == "name" for edit in edits):
            # Every agent's prompt names the business in its role sentence
            # (`calevate_shared.engine.role_sentence`).
            await queue_live_apply(
                scoped,
                scope="tenant",
                tenant_id=tenant_id,
                reason="business_name",
                requested_by=principal.user_id,
            )
        if any(edit.field == "billing_email" for edit in edits):
            retargeted = await _pending_account_notices(scoped, tenant_id=tenant_id)
            if retargeted:
                # A SECOND, SEPARATE ROW, because it is a second fact: "the address moved"
                # and "N notices we had already promised this client will now go to the new
                # one" are answers to different questions, and burying the count inside the
                # first row's summary would put it where nobody queries for it.
                await write_audit(
                    scoped,
                    action="organization.queued_notices_retargeted",
                    actor=principal,
                    tenant_id=tenant_id,
                    object_type="organization",
                    object_id=str(tenant_id),
                    ip=client_request_ip(request),
                    summary={"pending": retargeted},
                )
            if previous_notice_address:
                await enqueue_notice_address_changed(
                    scoped, tenant_id=tenant_id, to=str(previous_notice_address)
                )
    return EditTenantOut(
        tenant_id=tenant_id,
        changed=[edit.field for edit in edits],
        pending_notices_retargeted=retargeted,
    )


class TenantProfileOut(BaseModel):
    """A client's business record as the correction form reads it back (D-546).

    ITS OWN ROUTE RATHER THAN A WIDER `GET /v1/admin/tenants/{id}`, and the reason is the
    address. That endpoint is the DIRECTORY row — `service.tenant_overview` runs the same
    statement for every account when the console lists clients — so adding `billing_email`
    to it would disclose every client's contact address on the roster, on the detail screen
    and in the copilot's surface facts, to serve one form. One tenant, one read, recorded
    as an impersonation read because a business's contact address is that business's own
    data (D-482 L-1).

    `slug` is here and is NOT editable, deliberately: the form shows it greyed with the
    reason beside it, because a field an operator cannot find is a field they will ask
    about, and "it is in every URL your client has bookmarked" is the answer.
    """

    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID
    name: str
    slug: str
    status: str
    billing_email: str | None
    vertical_template: str | None
    #: The verticals this account may be moved to: the list the PATCH validates against
    #: (`calevate_shared/verticals.json`), so the form's options and the 422 cannot drift.
    verticals: list[str]


@router.get(
    "/tenants/{tenant_id}/profile",
    response_model=TenantProfileOut,
    openapi_extra=permission_meta("org:read"),
    summary="The client's own business record — what the correction form edits",
    description=(
        "The business name, the address this account's notices go to, the vertical "
        "template, the immutable slug and the verticals this client may be moved to. "
        "404 for a client whose data has been erased, matching the PATCH exactly so the "
        "form and the save cannot disagree about which accounts exist."
    ),
)
async def read_tenant_profile(
    tenant_id: UUID,
    request: Request,
    principal: Principal = Depends(requires("org:read", realm="admin")),
) -> TenantProfileOut:
    """`org:read`, not `admin:tenants`, and `list_tenant_invitations` above states why.

    D-22 forbids gating a GET on a permission a view-as session is refused, and
    `admin:tenants` is in `MUTATING_PERMISSIONS` — so gating this read on it would hide
    "what address do we have for this client" from the support session whose job is to
    read it back to them over the telephone. The PATCH keeps `admin:tenants`, because
    changing it is the separate thing.
    """
    async with tenant_session(tenant_id) as scoped:
        profile = await service.read_tenant_profile(scoped, tenant_id=tenant_id)
        await record_admin_tenant_read(
            scoped, request=request, principal=principal, tenant_id=tenant_id
        )
    return TenantProfileOut(
        tenant_id=profile.tenant_id,
        name=profile.name,
        slug=profile.slug,
        status=profile.status,
        billing_email=profile.billing_email,
        vertical_template=profile.vertical_template,
        # The list the PATCH validates against, never retyped (D-104).
        verticals=list(business_type_keys()),
    )


@router.post(
    "/tenants",
    response_model=CreateOrgOut,
    status_code=201,
    openapi_extra=permission_meta("admin:tenants"),
    summary="New client: the account, its free trial and its owner's invitation, in one "
    "transaction",
    description=(
        "Creates the organization and its retention policies, starts the free trial every new "
        "account starts with (the console's new-account trial terms; a trial set on the "
        "client's Credits page replaces it) and invites the owner. No agent is made: the owner "
        "makes the first one (D-853)."
    ),
)
async def create_tenant(
    payload: CreateOrgIn,
    request: Request,
    step_up: StepUpGate,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
    x_confirm_action: str | None = Header(default=None),
) -> CreateOrgOut:
    """The audit row is the birth transaction's LAST WRITE, not a second transaction.

    `on_created` is the hook `admin/service.py` already exposes for exactly this and
    self-serve signup already uses (`tenancy/signup.py::_audit`); the wizard was writing
    its row afterwards, on a different session, which is a second way of doing one thing
    and — when that write is the one that fails — a client account whose creation nobody
    recorded. Same transaction now: the tenant and the record of who created it commit
    together or not at all.

    The `global_db` dependency this route used to carry went with it: it existed only to
    give the second transaction a session, and a dependency nobody reads is a session
    opened per request for nothing.
    """
    step_up.require(x_confirm_action, CREATE_TENANT_CONFIRMATION)
    # `derive_slug` REFUSES rather than inventing one when the name yields no ASCII —
    # which on a Telugu-first product is the ordinary case, not an edge one. See it for
    # what the old constant fallback did to the second client with a Telugu name.
    name = clean_business_name(payload.name, field="name")
    slug = payload.slug or service.derive_slug(name)

    owner_email = str(payload.owner.email)
    invited: list[UUID] = []

    async def _born(scoped: AsyncSession, tenant_id: UUID) -> None:
        # ONE TRANSACTION FOR THE ACCOUNT, ITS OWNER'S INVITATION AND THE INVITE EMAIL
        # (D-695). They used to be separate steps, and an operator who closed the tab
        # between them left an account nobody had been invited into. The email goes
        # through the outbox in this transaction, so a rollback sends nothing.
        await write_audit(
            scoped,
            action="admin.tenant_created",
            actor=principal,
            tenant_id=tenant_id,
            object_type="organization",
            object_id=str(tenant_id),
            ip=client_request_ip(request),
            summary={"slug": slug, "vertical": payload.vertical_template},
        )
        invitation_id, token = await service.create_invitation(
            scoped,
            tenant_id=tenant_id,
            email=owner_email,
            role="owner",
            created_by=principal.user_id,
            invitee_name=(payload.owner.name or "").strip() or None,
            invitee_phone=payload.owner.phone_e164,
        )
        await enqueue_invitation_email(scoped, to=owner_email, token=token)
        await write_audit(
            scoped,
            action="admin.invitation_created",
            actor=principal,
            tenant_id=tenant_id,
            object_type="invitation",
            object_id=str(invitation_id),
            ip=client_request_ip(request),
            summary={"role": "owner"},
        )
        invited.append(invitation_id)
        # Every new account starts its free trial at birth, as a signup does (D-853).
        await start_new_account_trial(
            scoped,
            tenant_id=tenant_id,
            actor=principal,
            ip=client_request_ip(request),
            reason="new account",
        )

    created = await service.create_organization(
        name=name,
        slug=slug,
        vertical_template=payload.vertical_template,
        # The owner gets the account's notices until somebody changes the address.
        billing_email=str(payload.billing_email) if payload.billing_email else owner_email,
        created_by=principal.user_id,
        on_created=_born,
    )
    return CreateOrgOut.model_validate({**created, "invitation_id": invited[0]})


@router.post(
    "/tenants/{tenant_id}/invitations",
    response_model=InviteOut,
    status_code=201,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Wizard step 8 — single-use 72h invite (token hashed at rest)",
)
async def invite_member(
    tenant_id: UUID,
    payload: InviteIn,
    request: Request,
    step_up: StepUpGate,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
    x_confirm_action: str | None = Header(default=None),
) -> InviteOut:
    """One transaction: the key and the record of who cut it.

    The audit used to run on a separate `global_db` session AFTER the invitation had
    committed, so the failure mode was a live owner credential for a client account with
    nothing anywhere saying who issued it — the single worst row in this table to be
    missing. It is written last inside the tenant's own transaction now (`write_audit`
    appends in the caller's transaction by design, and `audit_log` is not tenant-RLS'd),
    which is what `tenancy/signup.py` and `create_tenant` above already do.

    The tenant session is not merely a scope: `invitations` is RLS'd, so this is also
    what makes `create_invitation`'s reads answer about THIS account only.

    THE LINK IS MAILED HERE AND NOT HANDED BACK (D-198). This route is the twin of
    `tenancy/routes.py::invite_member`, which D-190 moved onto the mailer; this one kept
    returning the raw token and sending nothing, so the wizard displayed a live owner
    credential and the invitee heard from nobody. The enqueue is in the SAME transaction as
    the invitation row for the reason D-190 gives: an invitation committed without its mail
    is a person who is never told, and a mail sent for a row that rolled back is a link that
    does not work.
    """
    step_up.require(x_confirm_action, invite_member_confirmation(tenant_id))
    async with tenant_session(tenant_id) as scoped:
        invitation_id, token = await service.create_invitation(
            scoped,
            tenant_id=tenant_id,
            email=str(payload.email),
            role=payload.role,
            created_by=principal.user_id,
            invitee_name=(payload.name or "").strip() or None,
            invitee_phone=payload.phone_e164,
        )
        await enqueue_invitation_email(scoped, to=str(payload.email), token=token)
        await write_audit(
            scoped,
            action="admin.invitation_created",
            actor=principal,
            tenant_id=tenant_id,
            object_type="invitation",
            object_id=str(invitation_id),
            ip=client_request_ip(request),
            # The email is redacted by the audit summary sanitizer; the ROLE is what a
            # later review actually needs.
            summary={"role": payload.role},
        )
    return InviteOut(
        id=invitation_id,
        delivery="queued",
        expires_in_hours=int(service.INVITE_TTL.total_seconds() // 3600),
    )


class PendingInviteOut(BaseModel):
    """One live key to a client's account, as the console may see it.

    The address IN FULL, like the client realm's own list — one row, one rendering, in
    both realms (D-436). An operator cancelling a duplicate invite has to be able to say
    which address it was for, and the console is the desk a client rings when they
    cannot see the invite themselves.
    """

    model_config = ConfigDict(extra="forbid")

    id: UUID
    email: str
    role: str
    invited_at: datetime
    expires_at: datetime
    #: WHEN THE LINK WAS LAST SENT AND HOW MANY TIMES (D-538). The founder asked for both
    #: on screen — "say when the last one was sent and to which address" — and they are
    #: the two facts that turn "they still have not signed up" into a decision: a link
    #: sent four minutes ago is not yet a problem, and one sent five times to an address
    #: that never answers is a telephone call rather than a sixth click.
    #:
    #: `invited_at` is the MINT and this is the SEND; after a resend they differ, and
    #: reading the wrong one tells an operator to wait when they need not.
    last_sent_at: datetime
    send_count: int


@router.get(
    "/tenants/{tenant_id}/invitations",
    response_model=list[PendingInviteOut],
    openapi_extra=permission_meta("org:read"),
    summary="Invitations to this account that can still be redeemed",
    description=(
        "The keys to this client's account that exist in somebody's inbox right now. "
        "This is what makes the duplicate refusal actionable: "
        "minting a second live token for one address is refused, and an operator who did "
        "not issue the first one needs to be able to see and cancel it."
    ),
)
async def list_tenant_invitations(
    tenant_id: UUID,
    request: Request,
    # The same ceiling as the client-realm twin, `GET /v1/invitations` (D-302): one
    # question, one bound, so an operator and the client are reading the same list.
    limit: int = Query(200, ge=1, le=200),
    principal: Principal = Depends(requires("org:read", realm="admin")),
) -> list[PendingInviteOut]:
    """`org:read`, NOT `admin:tenants`, and `tests/impersonation_reads_test.py` is why.

    D-22 forbids gating a GET on a permission a view-as session is refused, and
    `admin:tenants` is in `MUTATING_PERMISSIONS` — so gating this read on it would hide
    "who currently holds a key to this account" from a support session looking at exactly
    that. `list_unfinished_onboardings` above states the same rule for the same reason;
    the mint and the cancel keep `admin:tenants`, because handing out or destroying a
    credential is the separate thing.

    Widening the read to `org:read` is safe on its own terms: an impersonating support
    session may already see every member of the account, and an outstanding invitation
    is the same fact one step earlier.

    Runs in the tenant's own RLS scope, so a tenant id that names nothing can never see
    another account's invitations — but an empty list is NOT the right answer to one
    either, and it used to be. "No key to this account is outstanding" is the exact claim
    this endpoint exists to make actionable, and on a mistyped id it was made about
    nobody, next to a mint control that answers 404 for the same id
    (`assert_account_open`). One screen, two verdicts on whether the client exists.
    """
    from apps.api.db.session import tenant_session
    from apps.api.tenancy import members as members_service

    async with tenant_session(tenant_id) as scoped:
        if not await service.tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        rows = await members_service.list_pending_invitations(scoped, limit=limit)
        # D-482 L-1: the addresses holding keys to this account are the client's data.
        await record_admin_tenant_read(
            scoped, request=request, principal=principal, tenant_id=tenant_id
        )
    return [
        PendingInviteOut(
            id=row.id,
            email=row.email,
            role=row.role,
            invited_at=row.invited_at,
            expires_at=row.expires_at,
            last_sent_at=row.last_sent_at,
            send_count=row.send_count,
        )
        for row in rows
    ]


@router.delete(
    "/tenants/{tenant_id}/invitations/{invitation_id}",
    status_code=204,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Revoke an unused invitation from the console (the wizard's way out)",
    description=(
        "Deletes an invitation that has not been redeemed, so a fresh one can be issued "
        "for the same address. An invitation accepted between the click and the request "
        "is NOT deleted — the CAS on `used_at IS NULL` answers 404, because the person is "
        "now a member and removing them is a different act on a different surface."
    ),
)
async def revoke_tenant_invitation(
    tenant_id: UUID,
    invitation_id: UUID,
    request: Request,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
) -> None:
    """The admin half of `DELETE /v1/invitations/{id}`, which is client-realm.

    It has to exist HERE rather than being reached by impersonation for two reasons that
    both come from decisions already made: the membership surface is withheld from a
    view-as session (`rbac.VIEW_AS_WITHHELD_ACTS["org.membership"]` — an invitation is an
    access grant that outlives the grant authorising it, and D-587 kept that with the
    client); and the account this matters most for has no
    member yet — the wizard's owner invite is minted before anybody can sign in, so the
    client-realm control has nobody to press it.

    The same `members_service.revoke_invitation` does the work, in the tenant's own RLS
    scope, so an id belonging to another tenant is invisible and answers 404 rather than
    confirming it exists (D-65). 204: there is nothing to say about a row that is gone,
    and the caller already knows which id it asked about.

    The DELETE and its audit row share one transaction, for the reason `invite_member`
    above gives: the row is deleted rather than flagged, so `audit_log` is the ONLY
    record that this key ever existed, and a separate transaction is a way for it not to
    be written.
    """
    from apps.api.tenancy import members as members_service

    async with tenant_session(tenant_id) as scoped:
        role = await members_service.revoke_invitation(scoped, invitation_id)
        await write_audit(
            scoped,
            action=f"admin.invitation_revoked:{role}",
            actor=principal,
            tenant_id=tenant_id,
            object_type="invitation",
            object_id=str(invitation_id),
            ip=client_request_ip(request),
        )


class ResendInviteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: A CORRECTED address, when the one on file cannot receive mail. Omitted means "send
    #: it again to the address it already has", which is the ordinary case.
    #:
    #: THIS IS AN OPERATOR ATTESTATION AND IS RECORDED AS ONE. An admin typing an address
    #: here is asserting they established it out of band — a telephone call, a signed
    #: form — and that assertion is what the audit row carries: `attested: true`, the
    #: operator, and the fact that nothing verified the mailbox. It is NOT a verification,
    #: and the address does not become verified by being redeemed either (D-185): one
    #: `email_verify` round trip the person completes themselves is what does that, and
    #: `SessionOut.email_verified` is what reports it.
    #:
    #: It is safe here for a reason specific to this row rather than a general one: an
    #: unredeemed invitation has no account behind it. No `users` row was created from it,
    #: no credential exists, no session was ever minted. `resend_invitation` acts only on
    #: `used_at IS NULL`, so the moment somebody HAS redeemed it this stops being
    #: reachable — and from then on the address is a login identity, which is a different
    #: act on a different surface.
    email: EmailStr | None = None
    #: Why the address is being corrected. Required WITH `email` and refused without it,
    #: because an attestation with no stated ground is a claim rather than a record — the
    #: same rule `record_kyc` applies to a rejection and `LifecycleIn` to a suspension.
    attestation: str | None = Field(default=None, min_length=3, max_length=500)

    @model_validator(mode="after")
    def _a_corrected_address_states_its_ground(self) -> ResendInviteIn:
        if self.email is not None and not (self.attestation or "").strip():
            raise ValueError("changing the address needs a note saying how it was established")
        if self.email is None and self.attestation:
            raise ValueError("an attestation belongs with a corrected address")
        return self


class ResendInviteOut(BaseModel):
    """What the resend did. The TOKEN IS NOT HERE — see `invite_member` and D-198."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    #: The address it actually went to, in full, so the operator can read back to the
    #: client what they just did (the same disclosure `PendingInviteOut` already makes).
    email: str
    delivery: Literal["queued"]
    expires_at: datetime
    last_sent_at: datetime
    send_count: int


@router.post(
    "/tenants/{tenant_id}/invitations/{invitation_id}/resend",
    response_model=ResendInviteOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Send the invite link again — same invitation, new link, old one dead",
    description=(
        "Re-cuts the key for an invitation nobody has redeemed and mails it. The PREVIOUS "
        "link stops working immediately: this rotates the token on the same row rather "
        "than minting a second invitation, so two live keys to one account cannot exist. "
        "The 72-hour clock restarts with the link. Optionally corrects the address, which "
        "is the path for a client who mistyped it at signup and can therefore receive "
        "nothing — that is recorded as an OPERATOR ATTESTATION, not as a verified "
        "address, and it needs a note saying how the new address was established. "
        "Rate-limited to one send every two minutes and ten sends in total; past that, "
        "telephone the client and issue a fresh invitation. 404 if the invitation has "
        "been redeemed, revoked or has expired."
    ),
)
async def resend_tenant_invitation(
    tenant_id: UUID,
    invitation_id: UUID,
    payload: ResendInviteIn,
    request: Request,
    step_up: StepUpGate,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
    x_confirm_action: str | None = Header(default=None),
) -> ResendInviteOut:
    """The rotation, the mail and the audit row in ONE transaction.

    Same reasoning as `invite_member` above and one degree sharper. A rotation that
    committed without its mail would kill a link that WAS working and put nothing in its
    place — strictly worse than not pressing the button — and a mail sent for a rotation
    that rolled back is a link that does not work. `enqueue_invitation_email` puts the
    promise in the same transaction as the row it describes.

    The audit row names the send and, where there was one, the attestation and its ground.
    The ADDRESS is not in the summary: the audit summary sanitizer redacts addresses, and
    the fact a reviewer needs from this row is that an operator changed the recipient on
    their own word — the address itself is on the invitation and on the screen.

    A corrected address takes the same step-up as issuing an invitation: it mails a live
    owner key to a mailbox the operator names, which is the act `invite_member` gates. A
    plain resend to the address already on file does not, because it sends nothing to
    anybody new.
    """
    if payload.email is not None:
        step_up.require(
            x_confirm_action, readdress_invitation_confirmation(tenant_id, invitation_id)
        )
    async with tenant_session(tenant_id) as scoped:
        resent = await service.resend_invitation(
            scoped,
            invitation_id=invitation_id,
            email=str(payload.email) if payload.email else None,
        )
        await enqueue_invitation_email(scoped, to=resent.email, token=resent.token)
        await write_audit(
            scoped,
            # TWO ACTIONS, NOT ONE WITH A FLAG, AND THAT IS WHERE THE ATTESTATION LIVES.
            # `audit_log` has no `summary` column — the summary is hashed into nothing and
            # goes to the log stream keyed by the entry id (`compliance/audit.py` §7) — so
            # a `{"address_changed": true}` inside it would NOT be in the append-only,
            # hash-chained record that an operator or a regulator later queries. The
            # ACTION is a stored column and is covered by the chain, so the distinction
            # that matters rides there: `readdressed` says a person re-pointed an
            # invitation at an address nothing verified, on their own word. It is
            # queryable, unforgeable and impossible to confuse with an address the
            # invitee proved (which is `users.email_verified_at`, and which this does not
            # set — D-185).
            action=(
                "admin.invitation_readdressed"
                if payload.email is not None
                else "admin.invitation_resent"
            ),
            actor=principal,
            tenant_id=tenant_id,
            object_type="invitation",
            object_id=str(invitation_id),
            ip=client_request_ip(request),
            # The operator's stated GROUND, to the log stream. Not the address: the
            # summary sanitizer redacts it, and the address is on the invitation and on
            # the screen already.
            summary={
                "send_count": resent.send_count,
                "role": resent.role,
                "attestation": payload.attestation,
            },
        )
    return ResendInviteOut(
        id=resent.id,
        email=resent.email,
        delivery="queued",
        expires_at=resent.expires_at,
        last_sent_at=resent.last_sent_at,
        send_count=resent.send_count,
    )


class UnfinishedOnboardingOut(BaseModel):
    """One account whose onboarding is not finished — the account, never anyone at it."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID
    name: str
    slug: str
    created_at: datetime
    vertical_template: str
    # False until somebody accepts an invitation: never invited, invite outstanding and
    # link expired all still need the operator's invite step.
    owner_present: bool
    # Setup steps the client has answered or skipped, out of `steps_total`.
    steps_done: int
    steps_total: int
    # What still stops an agent going live (`tenancy.business_profile.go_live_blockers`).
    blockers: list[str]
    # When the client last saved their business profile; null if never.
    profile_saved_at: datetime | None
    # A live invitation is out. With `owner_present` false and this false, nobody has
    # been invited into the account at all.
    invite_pending: bool


@router.get(
    "/onboarding/unfinished",
    response_model=list[UnfinishedOnboardingOut],
    openapi_extra=permission_meta("org:read"),
    summary="Onboardings not finished: no owner yet, or a business profile not ready",
    description=(
        "Every account still in onboarding whose owner has not accepted an invitation, "
        "or whose business profile still lacks what an agent needs to go live, most "
        "recently worked on first. Read-only."
    ),
)
async def list_unfinished_onboardings(
    session: AdminSession,
    principal: Principal = Depends(requires("org:read", realm="admin")),
) -> list[UnfinishedOnboardingOut]:
    """The operator's work list on `/admin/new`: whom to invite, and whose setup to chase.

    `org:read`, not `admin:tenants`: D-22 forbids gating a GET on a permission a view-as
    session is refused, and this is a read.
    """
    del principal  # the dependency IS the authorization; the identity is not needed
    return [
        UnfinishedOnboardingOut(
            tenant_id=row.tenant_id,
            name=row.name,
            slug=row.slug,
            created_at=row.created_at,
            vertical_template=row.vertical_template,
            owner_present=row.owner_present,
            steps_done=row.steps_done,
            steps_total=row.steps_total,
            blockers=list(row.blockers),
            profile_saved_at=row.profile_saved_at,
            invite_pending=row.invite_pending,
        )
        for row in await onboarding.unfinished_onboardings(session)
    ]


class OwnerStatusOut(BaseModel):
    """Whether anybody can sign in to this account yet."""

    model_config = ConfigDict(extra="forbid")

    owner_present: bool
    #: A live invitation is out. Both false: nobody has been invited (D-695's leftover
    #: accounts), and the console offers the invite.
    invite_pending: bool


@router.get(
    "/tenants/{tenant_id}/owner-status",
    response_model=OwnerStatusOut,
    openapi_extra=permission_meta("org:read"),
    summary="Has anybody joined this account, and is an invitation still out?",
)
async def get_owner_status(
    tenant_id: UUID,
    request: Request,
    principal: Principal = Depends(requires("org:read", realm="admin")),
) -> OwnerStatusOut:
    async with tenant_session(tenant_id) as scoped:
        exists = (
            await scoped.execute(
                text("SELECT 1 FROM organizations WHERE id = :t"), {"t": tenant_id}
            )
        ).first()
        if exists is None:
            raise ProblemError.not_found("Client")
        status = await onboarding.owner_status(scoped)
        # D-482 L-1: whether anybody has joined is read from the client's own rows.
        await record_admin_tenant_read(
            scoped, request=request, principal=principal, tenant_id=tenant_id
        )
    return OwnerStatusOut(owner_present=status.owner_present, invite_pending=status.invite_pending)


#: The step-up strings for the operator writes D-731 put behind a second factor: creating a
#: client, inviting someone into one, recording a number for one, and recording its KYC.
#: Each is bound to the tenant it changes (creation has no tenant yet), so a confirmation
#: captured for one account cannot be replayed against another.
CREATE_TENANT_CONFIRMATION: Final = "create_tenant"


def invite_member_confirmation(tenant_id: UUID) -> str:
    return f"invite_member:{tenant_id}"


def readdress_invitation_confirmation(tenant_id: UUID, invitation_id: UUID) -> str:
    """Bound to the invitation as well as the client, so a header captured while
    correcting one invitation cannot re-point another."""
    return f"readdress_invitation:{tenant_id}:{invitation_id}"


def provision_number_confirmation(tenant_id: UUID) -> str:
    return f"provision_number:{tenant_id}"


def record_kyc_confirmation(tenant_id: UUID) -> str:
    return f"record_kyc:{tenant_id}"


class ImpersonationGrantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The tenant to view, by SLUG — the same handle `X-Impersonate-Org` carries, the
    #: same one client URLs use (D-10), and the only one every console call site holds.
    #: See the route for why the grant is addressed by slug and bound to the id.
    slug: str = Field(min_length=1, max_length=100)

    #: The grant this one CONTINUES, if the console already holds a live one for this
    #: tenant (D-210). Present it and the new grant keeps its predecessor's `auth_time`;
    #: omit it, or present one that cannot be continued, and a fresh session starts.
    #:
    #: IN THE BODY RATHER THAN IN `X-Impersonation-Grant`, deliberately. That header means
    #: "this request is being made INSIDE the named tenant" and `core/auth.py` reads it
    #: with `X-Impersonate-Org` beside it; a mint is made from the operator's own admin
    #: session and is not inside anything. Reusing the header would make the mint the one
    #: request where it means something else. RFC 8693, whose claim shape this grant
    #: already borrows, carries the token being exchanged in the request body for the same
    #: reason — it is an input to the exchange, not a credential for it.
    renew: str | None = Field(default=None, max_length=4096)


class ImpersonationGrantOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Echoed so the caller can be sure the session it caches is the one it asked for.
    slug: str
    #: The wire form of the grant, for `X-Impersonation-Grant`. Opaque to the console.
    grant: str
    #: When it stops being accepted. The console re-mints shortly before this rather
    #: than discovering the expiry as a failed request in front of an operator.
    expires_at: datetime


@router.post(
    "/impersonation-grants",
    openapi_extra=permission_meta("admin:impersonate"),
    summary="Mint the short-lived grant a view-as session needs (D-22, D-587)",
    description=(
        "Begins a 'view as client' session and returns the grant that "
        f"authorises it. Send it as `{IMPERSONATION_GRANT_HEADER}` alongside "
        f"`{IMPERSONATE_HEADER}: <slug>` on every request into that account; without it "
        "the request is refused. The grant is bound to this operator and this tenant and "
        "expires in minutes.\n\n"
        "The session may CHANGE the account, not only read it, and every change is "
        "recorded against you: the audit row names your operator id, the client, and "
        "this grant. What it may not do is spend the client's money or AI allowance, "
        "grant anyone access to their account, give a consent, accept an agreement or "
        "file an erasure — those stay with the client, and the platform surfaces stay in "
        "the operator console.\n\n"
        "Starting a session needs the operator's signed-in admin session and "
        "`admin:impersonate`, and no code (D-791). This route is accepted from the "
        "operator console's origin only. To extend a session, send the grant currently "
        "held as `renew`, here or at `/impersonation-grants/renew`; it is continued for "
        "up to an hour from the mint that started it."
    ),
)
async def mint_impersonation_grant(
    payload: ImpersonationGrantIn,
    session: AdminSession,
    request: Request,
    principal: Principal = Depends(requires("admin:impersonate", realm="admin")),
) -> ImpersonationGrantOut:
    """Issue one grant, and record that authority was issued.

    **This route replaced `POST /tenants/{tenant_id}/impersonate`, which minted nothing.**
    That endpoint wrote `admin.impersonation_started` and handed back the header name;
    entry to a tenant was the header alone, so nothing forced an operator through it and
    the console never called it. The row was therefore absent for every real session —
    D-22's "session start ... audit-logged" was decorative. `core/auth.py` now refuses
    any impersonated request without a grant, so the row cannot be skipped: a grant
    cannot exist without it.

    **Addressed by SLUG, bound to the ID.** The tenant-in-the-path convention exists so
    an admin WRITE names its target unambiguously in the audit log; this creates no
    tenant data, and its caller is the browser, which holds a slug everywhere view-as is
    initiated (including `/c/<slug>?view=admin`, where no id is in scope at all). Making
    the console resolve an id to ask for a grant that resolves it back would be a lookup
    invented for one caller. What matters for safety is the BINDING, and that is the
    immutable id: `core/impersonation.py` puts `organizations.id` in the grant and
    compares it against the id the request's slug resolves to.

    **An impersonating session may not mint.** RFC 8693 allows chained delegation
    (nested `act`); we do not, and this is where that is refused rather than merely
    unimplemented. `admin:impersonate` is deliberately not a mutating permission — D-22
    forbids gating reads on one — so `requires()` would not have caught it.

    **No second factor at the door (D-791, amending D-210 and D-730 for entry only).** The
    founder removed the per-entry code because every client page an operator opened asked
    for one; an operator now enters on the admin session (itself MFA-gated at sign-in,
    `verify_token`) and `admin:impersonate`. What still bounds an entry: the start row
    below on every mint, the grant bound to this operator and this tenant, `GRANT_TTL`,
    the refusal to mint from the client console's origin, and the per-read role check and
    audit row on raw transcripts (hard rule 5).

    **Renewal keeps the session's clock.** A console holding a live grant for this tenant
    sends it back as `renew` and the new grant inherits its `auth_time`, so the start rows
    say which entries are one session extending itself; `VIEW_AS_MAX_AGE` caps how long a
    chain kept alive from the client console can run before it returns here.
    """
    if principal.impersonating:
        raise ProblemError.forbidden(
            "Start view-as from the operator console, not from inside another account."
        )
    admin_id = principal.user_id
    if admin_id is None:
        # Unreachable: `current_admin` resolves an `admin_users` row or refuses. Stated
        # rather than asserted so a future change to Principal cannot make it silent.
        raise ProblemError.forbidden("This account has no admin access.")

    tenant_id = (
        await session.execute(
            text("SELECT id FROM organizations WHERE slug = :slug AND deleted_at IS NULL"),
            {"slug": payload.slug},
        )
    ).scalar()
    if tenant_id is None:
        raise ProblemError.not_found("Client")

    now = datetime.now(UTC)
    renewed = renewable_grant(
        payload.renew, admin_id=admin_id, tenant_id=UUID(str(tenant_id)), now=now
    )
    auth_time = renewed.auth_time if renewed is not None else now

    return await _issue_grant(
        session,
        request,
        principal,
        slug=payload.slug,
        tenant_id=UUID(str(tenant_id)),
        admin_id=admin_id,
        auth_time=auth_time,
        renewed=renewed,
    )


class ImpersonationGrantRenewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=1, max_length=100)
    #: The live grant this one continues. Required: this route renews and never starts.
    renew: str = Field(min_length=1, max_length=4096)


@router.post(
    "/impersonation-grants/renew",
    openapi_extra=permission_meta("admin:impersonate"),
    summary="Extend a view-as session the operator already holds (D-730)",
    description=(
        "Continues a view-as session from the grant currently held, for up to an hour "
        "from the mint that started it. It never STARTS one: a missing, foreign, expired "
        "or out-of-window grant is refused, and the operator re-enters the client from "
        "the operator console. This is the one grant route the client console may call."
    ),
)
async def renew_impersonation_grant(
    payload: ImpersonationGrantRenewIn,
    session: AdminSession,
    request: Request,
    principal: Principal = Depends(requires("admin:impersonate", realm="admin")),
) -> ImpersonationGrantOut:
    """The renewal half of `mint_impersonation_grant`, on its own path (D-730).

    The client console runs a view-as session and has to keep it alive past the fifteen
    minute grant, but it must not be able to START one: an injected script on the client
    console would otherwise turn the operator's cookie into a grant for any tenant. A path
    that only renews is what the client origin may call; starting stays on the operator
    console's origin.
    """
    if principal.impersonating:
        raise ProblemError.forbidden(
            "Start view-as from the operator console, not from inside another account."
        )
    admin_id = principal.user_id
    if admin_id is None:
        raise ProblemError.forbidden("This account has no admin access.")
    tenant_id = (
        await session.execute(
            text("SELECT id FROM organizations WHERE slug = :slug AND deleted_at IS NULL"),
            {"slug": payload.slug},
        )
    ).scalar()
    if tenant_id is None:
        raise ProblemError.not_found("Client")
    renewed = renewable_grant(
        payload.renew,
        admin_id=admin_id,
        tenant_id=UUID(str(tenant_id)),
        now=datetime.now(UTC),
    )
    if renewed is None:
        raise ProblemError(
            kind="permission",
            code="view_as_renewal_refused",
            title="Open this client again",
            detail="This view-as session has ended and cannot be extended from here.",
            remediation="Open the client again from the operator console.",
        )
    return await _issue_grant(
        session,
        request,
        principal,
        slug=payload.slug,
        tenant_id=UUID(str(tenant_id)),
        admin_id=admin_id,
        auth_time=renewed.auth_time,
        renewed=renewed,
    )


async def _issue_grant(
    session: AsyncSession,
    request: Request,
    principal: Principal,
    *,
    slug: str,
    tenant_id: UUID,
    admin_id: UUID,
    auth_time: datetime,
    renewed: ImpersonationGrant | None,
) -> ImpersonationGrantOut:
    """Mint one grant and write its start row: the two halves no path may separate."""
    token, grant = mint_grant(tenant_id=tenant_id, admin_id=admin_id, auth_time=auth_time)
    # In the SAME transaction as nothing else: the row is the whole side effect, and it
    # commits with the response. A grant handed out whose start row rolled back is the
    # exact defect this route exists to remove.
    await write_audit(
        session,
        action="admin.impersonation_started",
        actor=principal,
        tenant_id=grant.tenant_id,
        object_type="organization",
        object_id=str(grant.tenant_id),
        ip=client_request_ip(request),
        # `grant_id` is what joins this row to the `admin.impersonation_read` rows the
        # session goes on to produce (`core/auth.py`). Ids and instants only.
        #
        # `renews` carries the PREDECESSOR'S grant id, so the ledger says which start rows
        # are one view-as session extending itself and which are an operator walking
        # through the door again — the difference between four entries an hour and four
        # entries an hour that each cost a second factor. `auth_time` dates the step-up
        # the whole chain rests on, which is the field an auditor asking "was this
        # session ever re-authenticated?" actually needs.
        summary={
            "grant_id": str(grant.grant_id),
            "expires_at": grant.expires_at.isoformat(),
            "ttl_s": int(GRANT_TTL.total_seconds()),
            "auth_time": grant.auth_time.isoformat(),
            "renews": str(renewed.grant_id) if renewed is not None else None,
            "window_s": int(VIEW_AS_MAX_AGE.total_seconds()),
        },
    )
    return ImpersonationGrantOut(slug=slug, grant=token, expires_at=grant.expires_at)


# --- Knowledge base: the MUTATING half (FLOWS §7) ------------------------------
# These live on the admin router, not the client one, because approving a client's
# knowledge is OUR act and not theirs: the tenant is named in the PATH rather than
# inferred from a session, which makes every approval self-documenting in the audit log.
# (The original reason was D-22 — an admin reached a tenant only by impersonation, and
# impersonation was read-only. D-587 removed that constraint and did not move these
# routes: a curated approval performed as ourselves, on a path that names the tenant, is
# the clearer record, and `kb/curation.py`'s staff-switch argument depends on the
# approval never being an inherited client authority.)


class RejectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=500)


class KbReviewOut(BaseModel):
    """The review verdict, as a DECLARED model rather than a `dict[str, str]` (D-303).

    These two handlers returned a bare mapping, which is not a shape — it is the absence
    of one. Three things read a response model and none of them can read a mapping:
    `scripts/check_redaction_exposure.py` walks response models and is structurally blind
    to a route that declares none, the generated TypeScript client renders it as an index
    signature so the frontend hand-writes its own interface, and BACKEND-PATTERNS §1's
    "the response model IS the output whitelist" has nothing to whitelist. Nothing leaked
    here — the value is a literal three lines below — but the guardrail could not have
    said so, which is the same argument `tests/response_shape_test.py` already made for
    the panels.
    """

    model_config = ConfigDict(extra="forbid")

    status: Literal["approved", "rejected"]


class PublishOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: UUID
    version: int
    status: str


@router.post(
    "/tenants/{tenant_id}/kb/{source_id}/approve",
    response_model=KbReviewOut,
    openapi_extra=permission_meta("agents:write"),
    summary="Approval gate (D-28: stays ours whichever RAG provider wins)",
    description=(
        "Approve a submitted knowledge source; approving makes it live, with its publish "
        "queued in the same transaction (D-951). Idempotent: approving a source that is "
        "already approved returns 200 and changes nothing — the first reviewer stays "
        "the recorded approver. 409 means the source is in another state (rejected, "
        "archived) and the response names it. 404 means this tenant has no source with "
        "that id."
    ),
)
async def approve_kb(
    tenant_id: UUID,
    source_id: UUID,
    session: AdminSession,
    request: Request,
    principal: Principal = Depends(requires("agents:write", realm="admin")),
) -> KbReviewOut:
    """Approve, queue the publish, and audit ONLY a real approval.

    Approved means live (D-951): the publish is queued in the approval's own transaction,
    exactly as the client's own acceptance does (`kb.uploads.approve_and_publish`).

    A repeat is a success but not a second `kb.approved` row: the audit log answers
    "who let this text reach the agent, and when", and a row per button press makes
    that question harder to answer, not easier. `integrations/routes.py::
    deactivate_endpoint` and `tenancy.members` make the same call for the same reason.
    """
    async with tenant_session(tenant_id) as scoped:
        approved = await kb_uploads.approve_and_publish(
            scoped, tenant_id=tenant_id, source_id=source_id, approved_by=principal.user_id
        )
        if approved:
            await write_audit(
                scoped,
                action="kb.approved",
                actor=principal,
                tenant_id=tenant_id,
                object_type="kb_source",
                object_id=str(source_id),
                ip=client_request_ip(request),
            )
    return KbReviewOut(status="approved")


@router.post(
    "/tenants/{tenant_id}/kb/{source_id}/reject",
    response_model=KbReviewOut,
    openapi_extra=permission_meta("agents:write"),
    summary="Refuse a submitted source, with a reason the client can act on",
    description=(
        "Reject a submitted knowledge source. Idempotent: rejecting an already-rejected "
        "source returns 200 and keeps the reason the first reviewer gave. 409 means the "
        "source is in another state (approved, archived) and the response names it. 404 "
        "means this tenant has no source with that id."
    ),
)
async def reject_kb(
    tenant_id: UUID,
    source_id: UUID,
    payload: RejectIn,
    session: AdminSession,
    request: Request,
    principal: Principal = Depends(requires("agents:write", realm="admin")),
) -> KbReviewOut:
    """Reject, and audit ONLY a real rejection — see `approve_kb` for why."""
    async with tenant_session(tenant_id) as scoped:
        rejected = await kb_service.reject_source(
            scoped, source_id=source_id, reason=payload.reason
        )
        if rejected:
            await write_audit(
                scoped,
                action="kb.rejected",
                actor=principal,
                tenant_id=tenant_id,
                object_type="kb_source",
                object_id=str(source_id),
                ip=client_request_ip(request),
                summary={"reason": payload.reason},
            )
    return KbReviewOut(status="rejected")


@router.post(
    "/tenants/{tenant_id}/kb/{source_id}/publish",
    response_model=PublishOut,
    openapi_extra=permission_meta("agents:write"),
    summary="Push to the engine KB and make this the active version",
    description=(
        "Not a step after approval: approving already publishes (D-951). This is the "
        "rollback door (republish an earlier version, FLOWS §7) and the repair door "
        "`runbooks/kb-out-of-sync.md` re-runs after a refused publish."
    ),
)
async def publish_kb(
    tenant_id: UUID,
    source_id: UUID,
    session: AdminSession,
    request: Request,
    principal: Principal = Depends(requires("agents:write", realm="admin")),
) -> PublishOut:
    async with tenant_session(tenant_id) as scoped:
        version = await kb_service.publish_source(scoped, tenant_id=tenant_id, source_id=source_id)
        await write_audit(
            scoped,
            action="kb.published",
            actor=principal,
            tenant_id=tenant_id,
            object_type="kb_source",
            object_id=str(source_id),
            ip=client_request_ip(request),
            summary={"version": version},
        )
    return PublishOut(source_id=source_id, version=version, status="live")


class TierSplitOut(BaseModel):
    """The margin's cost side, split by the OVERAGE RUNG each minute was metered on.

    A rung is one of the plan's two overage-rate slots (`plans.overage_rate` and
    `plans.overage_rate_second`) and **not a voice quality** — nothing about which voice
    spoke chooses one, and which voice did is a different fact on a different key
    (`usage_events.meta.voice_tier`, `agents/voices.py`).

    Nested inside the margin card rather than mounted as its own route because it answers
    a question about THAT card's `cost_inr`: an operator seeing a thin margin needs to
    know which agreed rate the cost sits behind before they can act on it, and a second
    endpoint means a second round trip to learn one number's composition.
    `billing.tier_usage` sums to the same `_tier_totals` the margin does, so the rungs
    add up to `cost_inr` exactly — they are a partition of it, not a parallel estimate.

    `unattributed` is the honest third bucket: rows a path could not attribute a rung to.
    It is reported separately because "we know which rate this ran on" and "we never
    knew" are different facts, and a bill resolves that ambiguity in the CLIENT's favour
    (`minutes_billable_second_rung` folds it in) while this report must not.

    Every field is required on the wire. A Pydantic default here would generate an
    OPTIONAL TypeScript property and the screen would have to branch on a case the
    server never emits — a trap this repo has now been bitten by four times.
    """

    model_config = ConfigDict(extra="forbid")

    minutes_base_rung: str
    minutes_second_rung: str
    minutes_unattributed: str
    cost_base_rung_inr: str
    cost_second_rung_inr: str
    cost_unattributed_inr: str
    # ⚠ DEPRECATED, STEP 1 OF TWO (hard rule 8, D-558). The four fields above replace
    # these four, carrying the identical figures from the identical expression in
    # `billing.tier_usage`. The console prefers the new names and falls back to these, so
    # a bundle and an API that are one release apart in either direction still render the
    # card. STEP 2 deletes these four and that fallback together.
    #
    # `deprecated=` is deliberately NOT used here — it warns on every attribute access
    # and FastAPI reads every field on every response; `json_schema_extra` puts the same
    # `deprecated: true` on the wire without putting a warning in an operator's log.
    minutes_premium: str = Field(
        description=(
            "DEPRECATED — renamed to `minutes_base_rung`, which carries the identical "
            "figure. Removed in the next release."
        ),
        json_schema_extra={"deprecated": True},
    )
    minutes_value: str = Field(
        description=(
            "DEPRECATED — renamed to `minutes_second_rung`, which carries the identical "
            "figure. Removed in the next release."
        ),
        json_schema_extra={"deprecated": True},
    )
    cost_premium_inr: str = Field(
        description=(
            "DEPRECATED — renamed to `cost_base_rung_inr`, which carries the identical "
            "figure. Removed in the next release."
        ),
        json_schema_extra={"deprecated": True},
    )
    cost_value_inr: str = Field(
        description=(
            "DEPRECATED — renamed to `cost_second_rung_inr`, which carries the identical "
            "figure. Removed in the next release."
        ),
        json_schema_extra={"deprecated": True},
    )


class MarginOut(BaseModel):
    """Per-client margin (D-12).

    Every money field is a STRING: the values are `Decimal` (hard rule 7) and the route
    stringifies them at the boundary, because a JSON float cannot hold a rupee amount
    exactly. They must stay strings all the way to the screen.
    """

    model_config = ConfigDict(extra="forbid")

    month: str
    minutes_used: str
    calls: int
    revenue_inr: str
    #: The phone number rental inside `revenue_inr` (D-665) — its cost is a `number_rental`
    #: usage row inside `cost_inr`. Always set by the route; the default only keeps it
    #: optional in the generated web types.
    rental_revenue_inr: str = "0.00"
    cost_inr: str
    margin_inr: str
    # None rather than "0.0" when nothing has been billed: "0% margin" and "nothing
    # billed yet" are different facts, and an operator acts differently on each.
    margin_pct: str | None
    #: HOW MANY LEGS THIS MONTH COULD NOT BE PRICED, so `cost_inr` is read as a FLOOR and
    #: `margin_pct` as a CEILING when it is non-zero.
    #:
    #: A COUNT and never a rupee estimate: those usage rows carry no cost because nobody
    #: could honestly price them (an unattested rate or fee), and totalling them would be
    #: exactly the fabrication the NULL exists instead of.
    legs_unpriced: int
    tiers: TierSplitOut
    #: The trial split the Spend page publishes (`billing/attribution.paid_margin`): our cost
    #: of calls a free trial covered, kept out of the margin on paid calling. Defaulted only
    #: so older generated types stay valid; the route always sets them.
    trial_cost_inr: str = "0.00"
    trial_in_month: bool = False
    paid_cost_inr: str = "0.00"
    paid_margin_inr: str = "0.00"
    paid_margin_pct: str | None = None


@router.get(
    "/tenants/{tenant_id}/margin",
    response_model=MarginOut,
    openapi_extra=permission_meta("billing:read"),
    summary="Revenue vs OUR cost for one client (D-12) — the number G2 gates on",
)
async def tenant_margin(
    tenant_id: UUID,
    session: AdminSession,
    request: Request,
    month: str | None = None,
    principal: Principal = Depends(requires("billing:read", realm="admin")),
) -> MarginOut:
    """Admin realm only. `unit_cost_paid` is our supplier pricing — it is the reason
    this lives here and not beside the client's usage panel.

    Runs under a tenant-scoped session because `usage_events` is RLS'd and stays that
    way: `app.admin` opens the client DIRECTORY, never their data (migration
    b57e2f9c4a13). An operator reads one client's numbers by entering that client's
    scope deliberately, exactly like impersonation does for pages.
    """
    async with tenant_session(tenant_id) as scoped:
        # A tenant with no usage and a tenant that does not exist both aggregate to
        # zero, so without this the mistyped id came back as a clean ₹0 margin card —
        # a number about a client, computed from nothing, on the read D-12 says G2
        # gates on. `read_credits` and `tenant_invoice`, the other two money reads on
        # this screen, already answer 404 here.
        if not await service.tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        margin = await billing.margin_for_tenant(scoped, tenant_id=tenant_id, month=month)
        # Asked for the month the MARGIN resolved, never the request's `month` — that
        # argument is None on the common call and the two reads would then be free to
        # land either side of a month boundary, publishing a cost total and a rung split
        # for different months on one card.
        tiers = await billing.tier_usage(scoped, tenant_id=tenant_id, month=str(margin["month"]))
        trial_cost = await month_trial_cost_inr(
            scoped, tenant_id=tenant_id, month=str(margin["month"])
        )
        window_start, window_next = ist_month_window(str(margin["month"]))
        trial_in_month = trial_cost > 0 or await trial_overlaps(
            scoped, tenant_id=tenant_id, start=window_start, end=window_next
        )
        # D-482 L-1, last in the transaction (the chain lock is held until COMMIT).
        await record_admin_tenant_read(
            scoped, request=request, principal=principal, tenant_id=tenant_id
        )
    del session
    flat = {k: (str(v) if isinstance(v, Decimal) else v) for k, v in margin.items()}
    # Projected through the response model's OWN field list rather than a prefix filter:
    # `tier_usage` also returns `month` (already on the card) and the two
    # `minutes_billable_*` figures, which are a PRICING rule and not a partition of
    # `cost_inr` — publishing them beside it would invite a reader to reconcile two
    # things that are not meant to add up. Naming the fields once means a field added to
    # either side is a KeyError here, not a silently missing tile.
    flat["tiers"] = {name: str(tiers[name]) for name in TierSplitOut.model_fields}
    paid = paid_margin(
        revenue_inr=Decimal(str(margin["revenue_inr"])),
        cost_inr=Decimal(str(margin["cost_inr"])),
        trial_cost_inr=trial_cost,
    )
    flat["trial_cost_inr"] = str(trial_cost)
    flat["trial_in_month"] = trial_in_month
    flat["paid_cost_inr"] = str(paid.cost_inr)
    flat["paid_margin_inr"] = str(paid.margin_inr)
    flat["paid_margin_pct"] = None if paid.margin_pct is None else str(paid.margin_pct)
    return MarginOut.model_validate(flat)


# --------------------------------------------------------- campaign prerequisites
#
# Numbers and DLT templates are what the campaign launch gate checks (SEC-COMP §3), and
# neither is a thing we obtain. **We do not buy the number** — Model B: the client takes
# the connection on their own carrier account, passes that operator's KYC,
# stays the subscriber of record and issues us revocable credentials (`docs/legal/
# LEGAL-OPS-PLAYBOOK.md` §9; published Terms clause 3). What `provision_number` below does
# is RECORD the number they bought, so the launch gate can match its series. **And we
# cannot file a template under the client's PE**: the client is the Principal Entity, they
# register their own headers and templates on their own DLT login (`:359`, `:373`), and we
# do not hold those portal credentials. What we realistically do is DRAFT the template
# content for them to file, and record the registrar's verdict when it comes back.
#
# These stay ADMIN-ONLY writes all the same: both are compliance facts the launch gate
# reads, and a client who could mark their own template "approved" would be launching
# under a registration that does not exist. The client realm reads them to pick one.


class ProvisionNumberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    e164: str = Field(min_length=8, max_length=20, pattern=r"^\+[1-9][0-9]{7,18}$")
    # The series decides what the number may lawfully dial (DATA-MODEL §6).
    series: Literal["140", "160", "standard"]
    agent_id: UUID | None = None
    # Who holds this number. Required. `thinnest` is a number rented in ThinnestAI's
    # console, accepted only on that engine (`provision_number` below); `plivo` is a
    # client's own connection, which is never the caller id on an engine that dials only
    # its own numbers (`agents.service.agent_outbound_numbers`; the campaign gate refuses
    # it as `number_not_on_carrier`).
    provider: RecordableNumberProvider
    # Which legs the number was bought for. `inbound` (the column's own default) cannot
    # place outbound calls; the dial gate refuses it by name (`number_inbound_only`).
    direction: NumberDirection = "inbound"
    purpose: str | None = Field(default=None, max_length=120)
    # **THE FIELD WHOSE ABSENCE BROKE EVERY INBOUND PUBLISH (GAP-1, D-537).** The voice
    # platform addresses a number by its OWN handle, not by the E.164, and
    # `phone_numbers.engine_number_ref` had no writer anywhere in production code: this
    # body is `extra="forbid"`, so an operator who knew the handle could not send it, and
    # `route_inbound_numbers` then refused every bind with `engine_number_not_linked` —
    # one CORE_LOGIC alarm per number, on a publish that reported success.
    #
    # OPTIONAL, because it is genuinely unknown when a client's own connection is first
    # recorded: the handle exists only once the number has been introduced to the voice
    # platform account, which is a later step. `POST /v1/admin/numbers/tenants/{tenant_id}
    # /{number_id}/engine-ref` is where it lands then, and it routes in the same request.
    #
    # NOT VALIDATED beyond a length: the vendor types this field three different ways
    # across its own pages, so a format check would refuse the value the vendor issued.
    engine_number_ref: str | None = Field(default=None, min_length=1, max_length=200)


class NumberCreatedOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    e164: str
    series: str
    dlt_status: str


class NumberAgentIn(BaseModel):
    """Which agent answers this number — or `null`, which detaches it.

    ONE FIELD AND IT IS NULLABLE, rather than a route per direction. Attach and detach are
    the same decision written two ways ("who answers this number"), and a `DELETE` beside a
    `POST` would be two implementations of one transition — the second of which is where
    the drift starts. `null` is an ordinary value here, not an omission: `extra="forbid"`
    plus a required field means an operator cannot detach by accident with an empty body.
    """

    model_config = ConfigDict(extra="forbid")

    agent_id: UUID | None


class NumberAgentOut(BaseModel):
    """What the number is attached to now, and what the voice platform was actually told.

    The counts are `route_inbound_numbers`' own, so a screen can say "attached, but the
    platform refused the routing" instead of implying a phone that rings. Reporting only
    the column would be the defect this route closes, one layer further out.
    """

    model_config = ConfigDict(extra="forbid")

    number_id: UUID
    agent_id: UUID | None
    bound: int
    released: int
    failed: int
    unsupported: int
    #: On a voice platform whose numbers are attached through its own number API
    #: (ThinnestAI, D-691): whether it now agrees with this attachment. `partial` and
    #: `refused` have alarmed `engine_number_attachment_failed`.
    platform_attachment: SyncOutcome = "not_applicable"


class DltStatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dlt_status: Literal["pending", "registered", "blocked"]


class NumberDltStatusOut(BaseModel):
    """What the number's DLT status is now — declared, for `KbReviewOut`'s reasons."""

    model_config = ConfigDict(extra="forbid")

    dlt_status: Literal["pending", "registered", "blocked"]


class RegisterTemplateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    classification: Literal["promotional", "transactional", "service"]
    body: str = Field(min_length=10, max_length=2000)
    dlt_ref: str | None = Field(default=None, max_length=120)


class TemplateStatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["draft", "submitted", "approved", "rejected"]
    dlt_ref: str | None = Field(default=None, max_length=120)


class TemplateRegisteredOut(BaseModel):
    """The template we just filed, and the ONE status a registration may start in."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    status: Literal["submitted"]


class TemplateStatusOut(BaseModel):
    """The registrar's verdict as recorded — declared, for `KbReviewOut`'s reasons."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["draft", "submitted", "approved", "rejected"]


class DltRegistrationIn(BaseModel):
    """What the registrar says about THIS CLIENT's Principal Entity (SEC-COMP §3).

    Two statuses rather than one `ready` flag, because they fail separately and the
    next action differs: an unregistered entity is a ₹5,900 registration the CLIENT
    takes out in their own name on the registrar's portal — they are the Principal
    Entity — and a missing TM link is an authorisation only they can grant from that
    same login. Both are theirs; what is ours is the TM-ID they bind and our acceptance
    of the chain. The launch gate names them separately for the same reason.
    """

    model_config = ConfigDict(extra="forbid")

    status: Literal["not_started", "submitted", "active", "suspended", "rejected"]
    tm_link_status: Literal["not_linked", "pending", "active", "revoked"]
    # The registrar's PE id. Required for `active` by a DB CHECK — an active
    # registration that cannot say which registration it is, is a claim, not a fact.
    pe_id: str | None = Field(default=None, max_length=120)
    entity_name: str | None = Field(default=None, max_length=200)
    registered_at: Instant | None = None


class KycRecordIn(BaseModel):
    """What an operator recorded after verifying a business's identity (R-11).

    Deliberately NOT a document upload. Indian business-connection KYC is satisfied
    against the entity's registry documents (DoT's Aug-2023/May-2024 business-connection
    instructions — see `apps/api/compliance/kyc.py` for the sources), and the documents
    themselves belong with the licensee's Customer Acquisition Form, not in our
    database. What we keep is the REFERENCE: which registry, which identifier, who
    signed, and where the pack is filed. There is no field here that could carry an
    Aadhaar or a personal PAN, and a DB CHECK stands behind that.

    `verified_at` is absent on purpose and is stamped by the database. An operator who
    could supply the date a verification happened could supply any date, and the whole
    value of that column to an auditor is that it records when the system observed the
    fact — `dlt_registrations.verified_at` means the same thing for the same reason.
    """

    model_config = ConfigDict(extra="forbid")

    status: Literal["not_started", "submitted", "in_review", "verified", "rejected", "expired"]
    entity_type: (
        Literal[
            "sole_proprietorship",
            "partnership",
            "llp",
            "private_limited",
            "public_limited",
            "trust_or_society",
            "huf",
        ]
        | None
    ) = None
    # Entity registries only. Aadhaar and personal PAN are not members and never will
    # be: this record must not become a store of natural persons' identity documents.
    document_kind: (
        Literal["cin", "llpin", "gstin", "udyam", "shop_establishment", "trade_licence"] | None
    ) = None
    document_ref: str | None = Field(default=None, max_length=64)
    signatory_name: str | None = Field(default=None, max_length=200)
    # Where the verification pack lives — a ticket id or an object key, never a
    # credential and never a document.
    evidence_ref: str | None = Field(default=None, max_length=200)
    rejection_reason: str | None = Field(default=None, max_length=500)


class KycRecordOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID
    status: str
    document_kind: str | None
    document_ref: str | None


class DltRegistrationOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID
    status: str
    tm_link_status: str
    pe_id: str | None


async def _number_held_on(engine: str, e164: str) -> str:
    """The handle of a number an engine's account holds, read from its own list: a hand-typed
    one is the value most likely to be wrong, and a number it does not hold answers nobody."""
    adapter = known_engine(engine)
    listed = [] if adapter is None else await adapter.list_engine_numbers()
    found = next((n.engine_number_ref for n in listed if n.e164 == e164), None)
    if found is None:
        raise ProblemError.business_rule(
            "engine_number_not_held",
            "This number is not in the voice platform's account.",
            remediation="Buy or import it there first, then record it here.",
        )
    return found


@router.post(
    "/tenants/{tenant_id}/numbers",
    response_model=NumberCreatedOut,
    status_code=201,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Record a calling number for the client — the series is the compliance-bearing field",
    description=(
        "Records a telephone number held for this client, "
        "so the campaign launch gate can match its series against a "
        "campaign's classification. The client opens no operator account and issues no "
        "credentials. `dlt_status` starts `pending` and is a separate, deliberate step. A "
        "number held on the voice platform (`provider: thinnest`) must be on the platform's "
        "own list (`engine_number_not_held`), may not be another client's line "
        "(`engine_number_answered_by_other_client`), and a rented one is priced from the "
        "attested monthly rate with its first month collected."
    ),
)
async def provision_number(
    tenant_id: UUID,
    payload: ProvisionNumberIn,
    session: AdminSession,
    request: Request,
    step_up: StepUpGate,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
    x_confirm_action: str | None = Header(default=None),
) -> NumberCreatedOut:
    """Recording the client's own connection — and why a mistyped uuid is a 404.

    The number is the CLIENT's: they bought it on their own operator account and stay the
    subscriber of record (Model B, `docs/legal/LEGAL-OPS-PLAYBOOK.md` §9). This route
    files it against their tenant so the launch gate can read its series; it asks no
    operator for anything.

    A mistyped tenant uuid used to be a 409 about a NUMBER.
    `provision_number` maps every `IntegrityError` to `number_taken` ("This number is
    already recorded against an account"), which is the right answer
    for the UNIQUE index it was written for and the wrong one for the tenant foreign
    key. An operator who mistyped the client id was told to go looking for whoever
    holds a number nobody holds. `service.tenant_exists` is the ONE definition of "is
    this a live organization" and exists so every surface naming a tenant in its path
    answers a mistyped uuid the same way — asked here rather than the predicate copied,
    exactly as `set_tenant_status` and `record_commercial_terms` ask it.

    An engine-held provider is accepted only while that engine can be reached: the number is
    looked up in what it really holds. It need not be the selected one, because a client is
    given its number on the next engine BEFORE a switch to it (D-1097).
    """
    step_up.require(x_confirm_action, provision_number_confirmation(tenant_id))
    holder = engine_holding(payload.provider)
    if holder is not None and reachable_among({holder}) is None:
        raise ProblemError(
            kind="validation",
            code="number_provider_not_on_this_engine",
            title="That number provider is not used by this deployment",
            detail=(
                "This deployment has no key for the voice platform that holds this number, so it "
                "cannot be checked or used."
            ),
            remediation="Add that platform's key in Settings, then record the number again.",
        )
    async with tenant_session(tenant_id) as scoped:
        if not await service.tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        if holder is not None and engine_has_workspaces(holder):
            # Checked against the voice platform's own list, priced and attached (D-691):
            # a hand-typed number on that platform is recorded exactly as one picked from
            # its list on the engine numbers screen.
            with acting_on(holder):
                number_id = (
                    await engine_numbers.record_engine_number(
                        scoped,
                        tenant_id=tenant_id,
                        e164=payload.e164,
                        series=payload.series,
                        direction=payload.direction,
                        agent_id=payload.agent_id,
                        purpose=payload.purpose,
                        engine_number_ref=payload.engine_number_ref,
                    )
                ).number_id
        elif holder is not None:
            held = await _number_held_on(holder, payload.e164)
            number_id = await agents_service.provision_number(
                scoped,
                tenant_id=tenant_id,
                e164=payload.e164,
                series=payload.series,
                agent_id=payload.agent_id,
                provider=payload.provider,
                direction=payload.direction,
                purpose=payload.purpose,
                engine_number_ref=held,
            )
        else:
            number_id = await agents_service.provision_number(
                scoped,
                tenant_id=tenant_id,
                e164=payload.e164,
                series=payload.series,
                agent_id=payload.agent_id,
                provider=payload.provider,
                direction=payload.direction,
                purpose=payload.purpose,
                engine_number_ref=payload.engine_number_ref,
            )
        await write_audit(
            scoped,
            action="number.provisioned",
            actor=principal,
            tenant_id=tenant_id,
            object_type="phone_number",
            object_id=str(number_id),
            ip=client_request_ip(request),
            # The series, never the number itself (hard rule 6).
            summary={"series": payload.series},
        )
    return NumberCreatedOut(
        id=number_id, e164=payload.e164, series=payload.series, dlt_status="pending"
    )


@router.post(
    "/tenants/{tenant_id}/numbers/{number_id}/dlt-status",
    response_model=NumberDltStatusOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Record what the DLT registrar decided about this number",
)
async def set_number_dlt_status(
    tenant_id: UUID,
    number_id: UUID,
    payload: DltStatusIn,
    session: AdminSession,
    request: Request,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
) -> NumberDltStatusOut:
    async with tenant_session(tenant_id) as scoped:
        await agents_service.set_number_dlt_status(
            scoped, number_id=number_id, dlt_status=payload.dlt_status
        )
        await write_audit(
            scoped,
            action="number.dlt_status_set",
            actor=principal,
            tenant_id=tenant_id,
            object_type="phone_number",
            object_id=str(number_id),
            ip=client_request_ip(request),
            summary={"dlt_status": payload.dlt_status},
        )
    return NumberDltStatusOut(dlt_status=payload.dlt_status)


@router.post(
    "/tenants/{tenant_id}/numbers/{number_id}/agent",
    response_model=NumberAgentOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Choose which agent answers this number — or detach it — and route it now",
    description=(
        "Points a recorded number at an agent, or at nothing when `agent_id` is null, and "
        "tells the voice platform in the same request rather than waiting for the next "
        "publish. Detaching RELEASES the binding at the platform: leaving it in place "
        "would keep an agent answering a number our own screens say it is not on. "
        "An agent that only makes calls gets it as the line it calls out from. "
        "Refused with `agent_archived` for a deleted agent, with `number_released` for a "
        "number given back, and with a 404 for an agent or number belonging to another client. The "
        "counts say what the platform was told."
    ),
)
async def set_number_agent(
    tenant_id: UUID,
    number_id: UUID,
    payload: NumberAgentIn,
    session: AdminSession,
    request: Request,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
) -> NumberAgentOut:
    """The step between a recorded number and a ringing phone (D-576).

    **THE SHAPE IS `set_number_engine_ref`'s, deliberately**, because it is the same act
    one field over: a tenant-scoped POST that writes one column on `phone_numbers` and
    reaches the engine inside the same request, whose response is what the engine was
    told. `agents_service.attach_number_to_agent` holds every refusal — including the
    cross-tenant one, which is `assert_visible`'s answer under this session's RLS and not
    a comparison of two ids the caller supplied (hard rule 1, D-331).

    **IT LIVES HERE AND NOT IN `admin/number_routes.py`** because that module is the
    operator's surface for a number we BUY — search, buy, link, release, each gated on the
    reseller authorisation nobody holds yet. This number is the CLIENT's own connection
    (Model B), recorded by `provision_number` two routes up and given its registrar status
    by `set_number_dlt_status` one route up. Attaching it to an agent is the third fact of
    that same record, and it must work on a deployment where nothing is purchasable.

    The audit row is written for `provision_number`'s reason: this changes which agent
    answers a client's business line, and "who did that, and when" is not answerable
    afterwards unless the request says so. Agent ids, never the number (hard rule 6).
    """
    async with tenant_session(tenant_id) as scoped:
        if not await service.tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        routing = await agents_service.attach_number_to_agent(
            scoped, number_id=number_id, agent_id=payload.agent_id
        )
        attachment = await engine_numbers.sync_number_attachment(scoped, number_id=number_id)
        await write_audit(
            scoped,
            action="number.agent_set",
            actor=principal,
            tenant_id=tenant_id,
            object_type="phone_number",
            object_id=str(number_id),
            ip=client_request_ip(request),
            summary={
                "agent_id": str(payload.agent_id) if payload.agent_id else None,
                "bound": routing.bound,
                "released": routing.released,
                "failed": routing.failed,
                "platform_attachment": attachment,
            },
        )
    return NumberAgentOut(
        number_id=number_id,
        agent_id=payload.agent_id,
        bound=routing.bound,
        released=routing.released,
        failed=routing.failed,
        unsupported=routing.unsupported,
        platform_attachment=attachment,
    )


@router.post(
    "/tenants/{tenant_id}/dlt-templates",
    response_model=TemplateRegisteredOut,
    openapi_extra=permission_meta("admin:tenants"),
    status_code=201,
    summary="Register a voice template — created `submitted`, never `approved`",
)
async def register_template(
    tenant_id: UUID,
    payload: RegisterTemplateIn,
    session: AdminSession,
    request: Request,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
) -> TemplateRegisteredOut:
    """A mistyped tenant uuid is a 404 here, and it used to be a 500.

    `dlt_templates.tenant_id` has an FK, so an id no organization holds reached the
    INSERT and came back as `internal_error` — an operator was told "the team has been
    alerted" for a typo they could fix themselves, and the team was alerted for it.
    Same guard, same predicate and same reason as `record_commercial_terms` above.
    """
    async with tenant_session(tenant_id) as scoped:
        if not await service.tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        template_id = await campaigns_service.register_dlt_template(
            scoped,
            tenant_id=tenant_id,
            classification=payload.classification,
            body=payload.body,
            dlt_ref=payload.dlt_ref,
        )
        await write_audit(
            scoped,
            action="dlt_template.registered",
            actor=principal,
            tenant_id=tenant_id,
            object_type="dlt_template",
            object_id=str(template_id),
            ip=client_request_ip(request),
            summary={"classification": payload.classification},
        )
    return TemplateRegisteredOut(id=template_id, status="submitted")


@router.post(
    "/tenants/{tenant_id}/dlt-templates/{template_id}/status",
    response_model=TemplateStatusOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Approve or reject per the registrar — `approved` unlocks the launch gate",
)
async def set_template_status(
    tenant_id: UUID,
    template_id: UUID,
    payload: TemplateStatusIn,
    session: AdminSession,
    request: Request,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
) -> TemplateStatusOut:
    """AUDITED, and deliberately NOT a `transition_status` state machine. Checked 2026-08.

    This is a registrar-fact RECORDER, the same species as `set_number_dlt_status` above
    and `ops.service.record_tm_registration` ("deliberately a full overwrite: there is
    one registration and this is its current state"), and it is the reason those two are
    not on `db/transition.py::transition_status` either. The three answers that module
    discriminates are already the three this endpoint gives, but the middle one is
    reached from the opposite direction and must stay that way:

    * **A different status is not a conflict — it is the news.** The registrar moves a
      template both ways, and `approved -> rejected` is a WITHDRAWAL. Constraining this
      to a `from_statuses` set would make a revocation unrecordable and leave
      `campaigns.service.launch_blockers` reading `approved` for a template the
      registrar has pulled, which is SEC-COMP §1's most common registration failure
      dialling on. `tests/campaign_dispatch_audit_test.py::
      test_a_revoked_dlt_template_stops_the_campaign_before_the_next_dial` pins exactly
      that move, and the gate's behaviour is what it pins.
    * **Absent is already a 404, never a 409.** The service raises
      `ProblemError.not_found` on `rowcount == 0`, and the UPDATE runs inside
      `tenant_session(tenant_id)`, so another tenant's template id updates no row and
      gets the same 404 an id that never existed gets (hard rule 1).
    * **Re-recording the same status is a 200 AND a real audit row**, which is the one
      place this diverges from `set_tenant_status`'s `changed` guard and does so on
      purpose: there is no state machine here to be already-satisfied. A second POST is
      an operator asserting "I checked with the registrar again just now, and it still
      says submitted". `dlt_templates` has no `verified_at` to hold that, so the audit
      row IS the record of the re-verification — the same fact `record_tm_registration`
      stamps on the row it owns.

    A single conditional UPDATE, so there is no read-then-write to race: two operators
    recording two registrar verdicts is last-writer-wins over an external fact, and the
    audit log carries both readings in order.
    """
    async with tenant_session(tenant_id) as scoped:
        await campaigns_service.set_template_status(
            scoped, template_id=template_id, status=payload.status, dlt_ref=payload.dlt_ref
        )
        await write_audit(
            scoped,
            action="dlt_template.status_set",
            actor=principal,
            tenant_id=tenant_id,
            object_type="dlt_template",
            object_id=str(template_id),
            ip=client_request_ip(request),
            summary={"status": payload.status},
        )
    return TemplateStatusOut(status=payload.status)


@router.post(
    "/tenants/{tenant_id}/dlt-registration",
    response_model=DltRegistrationOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Record the client's DLT Principal Entity registration and its Calevate TM link",
    description=(
        "The third registration in the same family as the number header and the voice "
        "template, and the one the campaign launch gate reads as `pe_registration_*` / "
        "`tm_link_not_active`. Upserts: re-recording is what happens every time we "
        "re-verify with the registrar."
    ),
)
async def record_dlt_registration(
    tenant_id: UUID,
    payload: DltRegistrationIn,
    session: AdminSession,
    request: Request,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
) -> DltRegistrationOut:
    """The operator surface `campaigns.service.record_dlt_registration` was written for.

    It shipped with no route at all — deliberately none for CLIENTS, since a client who
    could mark their own PE registration `active` would be marking the launch gate green
    on a registration that does not exist — but with nothing for OPS either, which left
    the fact settable only by hand-written SQL against production. Same family, same
    permission and same shape as `set_number_dlt_status` and `set_template_status`
    above: `admin:tenants`, tenant named in the PATH, work done inside
    `tenant_session(tenant_id)` so RLS is what isolates it.

    The tenant-in-path form is not a style choice. An admin-realm mutation that infers
    its tenant from the session is un-callable by construction (D-22 refuses every
    mutating permission while impersonating, and without the header an admin principal
    has no tenant at all) — the failure this repo has already hit twice, now pinned by
    `tests/route_shape_test.py::test_no_admin_realm_mutation_infers_its_tenant_from_the_session`.
    """
    if payload.status == "active" and not (payload.pe_id or "").strip():
        # `ck_dlt_registrations_active_registration_names_its_pe` would refuse this in
        # the database; caught here so the operator gets a problem+json naming the
        # missing field instead of a 500 out of an IntegrityError.
        raise ProblemError(
            kind="validation",
            code="pe_registration_id_required",
            title="A registration number is required",
            detail="Recording a PE registration as active needs the registrar's PE id.",
            remediation="Send pe_id with the registration number the registrar issued.",
        )
    async with tenant_session(tenant_id) as scoped:
        # A mistyped tenant uuid is a 404, not a 500 — the third member of the family
        # `register_template` and `record_kyc_verification` were fixed in (D-133), and
        # the one that was missed because it is an UPSERT rather than an INSERT and so
        # reads like a write that cannot fail. `dlt_registrations.tenant_id` carries
        # `fk_dlt_registrations_tenant_id_organizations`, and `ON CONFLICT` does not
        # excuse a foreign key: an id no organization holds reached the statement and
        # came back as `internal_error` with an operator alert attached, for a typo the
        # operator could have fixed themselves.
        if not await service.tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        await campaigns_service.record_dlt_registration(
            scoped,
            tenant_id=tenant_id,
            pe_id=payload.pe_id,
            entity_name=payload.entity_name,
            status=payload.status,
            tm_link_status=payload.tm_link_status,
            registered_at=payload.registered_at,
        )
        await write_audit(
            scoped,
            action="dlt_registration.recorded",
            actor=principal,
            tenant_id=tenant_id,
            object_type="dlt_registration",
            object_id=str(tenant_id),
            ip=client_request_ip(request),
            # The registrar's identifiers are the client's own business identity, not PII
            # under hard rule 6 — and the PE id is the whole point of the audit row: it is
            # what a regulator asks us to evidence.
            summary={
                "status": payload.status,
                "tm_link_status": payload.tm_link_status,
                "pe_id": payload.pe_id,
            },
        )
    return DltRegistrationOut(
        tenant_id=tenant_id,
        status=payload.status,
        tm_link_status=payload.tm_link_status,
        pe_id=payload.pe_id,
    )


@router.post(
    "/tenants/{tenant_id}/kyc",
    response_model=KycRecordOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Record the outcome of verifying this business's identity (R-11's last gate)",
    description=(
        "Records what Calevate verified about a client's business, against which "
        "registry document, and who verified it. Upserts: re-recording is what happens "
        "on every re-verification. Only a `verified` record clears the identity gate "
        "(every plan tier) and opens outbound dialling for a self-serve account. There "
        "is deliberately no client-facing twin — a business that could mark its own "
        "identity verified would be marking the telecom gate green on a check nobody "
        "performed."
    ),
)
async def record_kyc_verification(
    tenant_id: UUID,
    payload: KycRecordIn,
    session: AdminSession,
    request: Request,
    step_up: StepUpGate,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
    x_confirm_action: str | None = Header(default=None),
) -> KycRecordOut:
    """Ops's half of SURFACES §2b's "Number purchase + KYC: gated".

    Same family, same permission and same shape as `record_dlt_registration` above:
    `admin:tenants`, tenant named in the PATH — an admin-realm mutation that infers its
    tenant from the session is un-callable by construction under D-22 — and the work
    done inside `tenant_session(tenant_id)` so RLS is what isolates it.

    The two pre-emptive validations below duplicate CHECK constraints on purpose: the
    database is the enforcement, and these exist so an operator gets a problem+json
    naming the missing field instead of a 500 out of an IntegrityError. Same device
    `record_dlt_registration` uses for `pe_registration_id_required`.
    """
    step_up.require(x_confirm_action, record_kyc_confirmation(tenant_id))
    if payload.status == "verified" and not (payload.document_ref or "").strip():
        raise ProblemError(
            kind="validation",
            code="kyc_document_required",
            title="A verified record must name what was verified",
            detail=(
                "Recording a business as verified needs the registry document it was "
                "verified against."
            ),
            remediation="Send document_kind and document_ref (e.g. the CIN or GSTIN).",
        )
    if payload.status == "rejected" and not (payload.rejection_reason or "").strip():
        raise ProblemError(
            kind="validation",
            code="kyc_rejection_reason_required",
            title="A rejection must say why",
            detail=(
                "A rejected verification with no reason recorded is a support ticket "
                "nobody can close."
            ),
            remediation="Send rejection_reason describing what was missing or wrong.",
        )

    async with tenant_session(tenant_id) as scoped:
        # A mistyped tenant uuid is a 404, not a 500: `kyc_records.tenant_id` has an FK,
        # so an id no organization holds reached the upsert and surfaced as
        # `internal_error`. The two validations above exist so an operator gets a
        # problem+json naming the missing field instead of an IntegrityError; this is
        # the same argument for the field they are most likely to get wrong, since it is
        # the only one they copy rather than type.
        if not await service.tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        await record_kyc(
            scoped,
            tenant_id=tenant_id,
            status=payload.status,
            entity_type=payload.entity_type,
            document_kind=payload.document_kind,
            document_ref=payload.document_ref,
            signatory_name=payload.signatory_name,
            evidence_ref=payload.evidence_ref,
            rejection_reason=payload.rejection_reason,
            verified_by_admin_id=principal.user_id,
        )
        await write_audit(
            scoped,
            action="kyc.recorded",
            actor=principal,
            tenant_id=tenant_id,
            object_type="kyc_record",
            object_id=str(tenant_id),
            ip=client_request_ip(request),
            # The registry identifier is the client's own business identity, published in a
            # public register — not PII under hard rule 6, and it is the whole point of the
            # audit row: it is what a regulator asks us to evidence. `signatory_name` is
            # deliberately NOT copied here; the name of a natural person adds nothing an
            # auditor needs and the audit log is read cross-tenant.
            summary={
                "status": payload.status,
                "document_kind": payload.document_kind,
                "document_ref": payload.document_ref,
            },
        )
    return KycRecordOut(
        tenant_id=tenant_id,
        status=payload.status,
        document_kind=payload.document_kind,
        document_ref=payload.document_ref,
    )


# ------------------------------------------------------------ commercial terms
#
# SURFACES §1 "Commercials" and "Controlled mutations with audit: plan changes … cap
# raises". `plans` has held the whole commercial relationship since the first migration
# and NOTHING in this product wrote one: every invoice, margin figure, dispatch ceiling
# and setup-fee charge resolved a row an operator had to INSERT by hand against
# production. `billing/terms.py` is the writer; this is the surface over it.


# The floor and ceiling on every amount. Rupee ceilings are shared verbatim with the
# CLIENT's own cap route rather than re-picked here — a client may never set a cap
# looser than the admin's, so two different maxima would mean an admin ceiling a client
# could not match. Raise them together or not at all.
MAX_RATE_INR = Decimal("1000.0000")
MAX_FEE_INR = MAX_CLIENT_CAP_SPEND_INR
MAX_INCLUDED_MIN = 1_000_000
# Concurrency is engine capacity, not money. 10 is the column's own default and the
# number `campaign_dispatch` falls back to; the ceiling here is a typo guard.
MAX_CONCURRENCY = 500


def spend_ceiling_confirmation(tenant_id: UUID) -> str:
    """The step-up string for LOOSENING one tenant's spend ceiling.

    A named function rather than an inline f-string, for the reason
    `ops/routes.py::spend_cap_confirmation` gives: the value is part of an operator
    procedure, so changing its shape has to be a deliberate edit that fails a test
    rather than a reformat that leaves a console sending a header the API refuses.

    Bound to the TENANT, so a confirmation captured while raising one client's ceiling
    cannot be replayed against another's.
    """
    return f"raise_spend_ceiling:{tenant_id}"


def _current_month_start() -> datetime:
    """The first instant of the CURRENT IST billing month, in UTC.

    The floor under both window bounds below. A closed month is priced at its own last
    instant (`billing/plans.month_pricing_instant`), so a row dated INTO a closed month
    wins the resolver's total order there and silently re-prices an invoice the client
    has already been sent — the same defect as editing the row, arrived at from the
    other side. The floor is what makes "a plan change is a new dated row" honest
    rather than merely insert-shaped.
    """
    year, mon = parse_billing_month(ist_billing_month(datetime.now(UTC)))
    return datetime(year, mon, 1, tzinfo=IST).astimezone(UTC)


class CommercialTermsIn(BaseModel):
    """The terms an operator agreed, as they cross the wire.

    **Every amount is a STRING** (`"9999.00"`), never a JSON number: `2500.10` has
    already been through a binary float by the time Pydantic sees it, and these are
    exact NUMERIC rupee amounts (hard rule 7). The two rate fields carry FOUR decimal
    places and the fees two, matching their columns and the invoice's own arithmetic —
    `qty x unit = amount` only holds if the rate is published unrounded.

    **`null` means UNSET on every field, and unset is not zero.** An `overage_rate` of
    0 is free minutes; an absent one is a plan that quotes no overage at all. Nothing
    here is defaulted to a number: this endpoint refuses to invent a price.
    """

    model_config = ConfigDict(extra="forbid")

    setup_fee_inr: Decimal | None = Field(
        default=None, ge=0, le=MAX_FEE_INR, max_digits=12, decimal_places=2
    )
    monthly_fee_inr: Decimal | None = Field(
        default=None, ge=0, le=MAX_FEE_INR, max_digits=12, decimal_places=2
    )
    included_minutes: int | None = Field(default=None, ge=0, le=MAX_INCLUDED_MIN)
    overage_rate_inr: Decimal | None = Field(
        default=None, ge=0, le=MAX_RATE_INR, max_digits=12, decimal_places=4
    )
    # THE OPEN FOUNDER DECISION, and the surface is not blocked on it: the field is
    # settable and stays NULL until somebody decides the number. No default is offered
    # here or anywhere else — TRD §10.1's cost bands are unmeasured pilot gates, so a
    # retail second rate derived from them would be invention wearing a citation
    # (`billing/models.py::Plan.overage_rate_second` carries the full argument).
    overage_rate_second_inr: Decimal | None = Field(
        default=None, ge=0, le=MAX_RATE_INR, max_digits=12, decimal_places=4
    )
    # ⚠ DEPRECATED, STEP 1 OF TWO (hard rule 8, D-558) — the name above replaces it.
    # STILL ACCEPTED so a console bundle one release behind can still record terms;
    # `_one_second_rate` below resolves the pair and REFUSES a request that sends both
    # with different figures, because silently picking one of two disagreeing rates is
    # how a client ends up billed at a number nobody typed. STEP 2 deletes this field
    # and that validator together.
    overage_rate_value_inr: Decimal | None = Field(
        default=None,
        ge=0,
        le=MAX_RATE_INR,
        max_digits=12,
        decimal_places=4,
        description=(
            "DEPRECATED — renamed to `overage_rate_second_inr`. Still accepted; sending "
            "both with different values is refused. Removed in the next release."
        ),
        json_schema_extra={"deprecated": True},
    )
    # WHAT A CLIENT PAYS EXTRA, PER MINUTE, FOR CHOOSING A DEARER LANGUAGE MODEL (D-455).
    # The other open founder decision on this row, and settable for the same reason
    # `overage_rate_second_inr` is: `billing/rates.py::llm_cost_inr_per_minute` says what
    # the dearer model costs US and says in as many words that it is not a client price,
    # so deriving a retail surcharge from it here would publish our margin as a rate. NULL
    # is "this plan quotes no model surcharge" and is what every plan holds today — a
    # model choice then moves the bill by ₹0.00, exactly as it did before the column
    # existed. FOUR decimal places like the rates beside it, because it is added to one.
    llm_model_surcharge_inr: Decimal | None = Field(
        default=None, ge=0, le=MAX_RATE_INR, max_digits=12, decimal_places=4
    )
    hard_cap_minutes: int | None = Field(default=None, ge=0, le=MAX_CLIENT_CAP_MIN)
    hard_cap_spend_inr: Decimal | None = Field(
        default=None, ge=0, le=MAX_CLIENT_CAP_SPEND_INR, max_digits=12, decimal_places=2
    )
    concurrency_ceiling: int = Field(default=10, ge=1, le=MAX_CONCURRENCY)
    # The row's VALID TIME, half-open `[from, to)` (DATA-MODEL §8, `billing/plans.py`).
    # `null` from = "since forever", `null` to = "until further notice" — which is what
    # an open-ended retainer is, and what every plan row in the database already looks
    # like.
    effective_from: Instant | None = None
    effective_to: Instant | None = None

    @field_validator(
        "setup_fee_inr",
        "monthly_fee_inr",
        "overage_rate_inr",
        "overage_rate_second_inr",
        "overage_rate_value_inr",
        "llm_model_surcharge_inr",
        "hard_cap_spend_inr",
        mode="before",
    )
    @classmethod
    def _never_a_float(cls, value: Any) -> Any:
        return billing.refuse_json_float(value)

    @property
    def second_overage_rate_inr(self) -> Decimal | None:
        """THE plan's second overage rate, from whichever of the two names carried it.

        The new name wins; the deprecated one is the fallback for a console that has not
        been redeployed (step 1 of hard rule 8's two-step, D-558). Read as a property
        rather than resolved into a field so the request stays exactly what was sent —
        `_one_second_rate` compares the pair, and a validator that rewrote one of them
        would delete the evidence it needs.
        """
        if self.overage_rate_second_inr is not None:
            return self.overage_rate_second_inr
        return self.overage_rate_value_inr

    @model_validator(mode="after")
    def _one_second_rate(self) -> CommercialTermsIn:
        """A request may name the second overage rate under either name — never under
        both with different figures.

        REFUSED rather than resolved, because there is no reading of two disagreeing
        rates that is safe on a money field: picking the new one silently discards a
        number an operator typed, and picking the old one silently discards the one they
        typed second. The operator is told which two figures conflict and re-sends one.
        Equal values pass — a client that populates both from one input is doing the
        correct thing during the deprecation.
        """
        both_named = (
            self.overage_rate_second_inr is not None and self.overage_rate_value_inr is not None
        )
        if both_named and self.overage_rate_second_inr != self.overage_rate_value_inr:
            raise ValueError(
                "overage_rate_second_inr and the deprecated overage_rate_value_inr are "
                "the same rate and were sent with different values "
                f"({self.overage_rate_second_inr} and {self.overage_rate_value_inr}) — "
                "send overage_rate_second_inr only"
            )
        return self

    @model_validator(mode="after")
    def _no_retainer_terms(self) -> CommercialTermsIn:
        """D-707: every client is on prepaid credits, so no new terms may quote a setup
        fee, a monthly fee, included minutes or an overage rate. The fields are still
        ACCEPTED as null for one release (hard rule 8's two-step), so a console one
        release behind can still record ceilings; a figure in any of them is refused."""
        retired = {
            "setup fee": self.setup_fee_inr,
            "monthly fee": self.monthly_fee_inr,
            "included minutes": self.included_minutes,
            "overage rate": self.overage_rate_inr,
            "second overage rate": self.overage_rate_second_inr,
            "second overage rate (old name)": self.overage_rate_value_inr,
        }
        named = sorted(name for name, value in retired.items() if value is not None)
        if named:
            raise ValueError(
                f"No {', '.join(named)}: retainer terms have ended — every client buys "
                "prepaid credits, and any monthly fee is the platform-wide switch in the "
                "ops console"
            )
        return self

    @model_validator(mode="after")
    def _window_is_a_window(self) -> CommercialTermsIn:
        """A window that ends before it starts is in effect never; a window that starts
        in a CLOSED billing month re-prices a statement the client already has.

        Both are refused here AND by `ck_plans_window_ordered` in the database for the
        first of them — this exists so an operator gets a problem+json naming the field
        instead of a 500 out of an IntegrityError, the same device `record_kyc` uses.
        """
        floor = _current_month_start()
        for name, moment in (
            ("effective_from", self.effective_from),
            ("effective_to", self.effective_to),
        ):
            if moment is not None and moment < floor:
                raise ValueError(
                    f"{name} cannot fall in a closed billing month — a statement that "
                    "has already been rendered must not be re-priced"
                )
        if (
            self.effective_from is not None
            and self.effective_to is not None
            and self.effective_to <= self.effective_from
        ):
            raise ValueError("effective_to must be after effective_from")
        return self


class PlanMarginOut(BaseModel):
    """The gross margin of a committed-volume bundle's rates at our cost floor (D-469).

    Returned on every plan the operator reads or writes, so the margin of a bundle is a
    number on the screen that sets it — not something discovered when a client reconciles.
    The effective committed rate is `monthly_fee / included_min`; both it and the overage
    rate are judged against the Clear cost floor of the deployment's engine and `MIN_GROSS_MARGIN`
    (`billing/rates.py`, the same floor the prepaid packs use). Money and ratios are exact
    strings (hard rule 7); `null` where a rate is unset, never a zero standing in for it.
    """

    model_config = ConfigDict(extra="forbid")

    #: `monthly_fee / included_min`, per minute, quantized for display. `null` when the
    #: bundle sets no committed rate (no `monthly_fee`, or no positive `included_min`).
    effective_committed_rate_inr_per_min: str | None
    #: Gross margin of that committed rate as a fraction (`"0.9630"`). `null` when there is
    #: no committed rate to judge.
    committed_gross_margin: str | None
    #: The overage rate as set, and its gross margin. Both `null` when overage is unset.
    overage_rate_inr_per_min: str | None
    overage_gross_margin: str | None
    #: Which of the set rates are at/above cost but under the target margin — surfaced
    #: LOUDLY and allowed (a thin-margin pilot is a deliberate founder call), never a
    #: silent below-target sale. A below-COST rate is refused at the write path and never
    #: reaches this list. Names are `"committed"` / `"overage"`.
    below_target_margin: list[str]
    #: The target and the cost basis, so the screen can label the numbers above without a
    #: second copy of either constant.
    min_gross_margin: str
    cost_floor_inr_per_min: str
    #: **WHICH SPEAKING RATE THAT FLOOR WAS STRUCK AT (D-557).** A margin computed from a
    #: measurement and a margin computed from an assumption are different claims, and a
    #: panel that shows them identically is the defect D-557 closes. This one is deliberately
    #: the FROZEN assumed basis and always will be: it is a REFUSAL surface (a bundle below
    #: it is rejected at the write path), and a veto that moved with a measurement would
    #: refuse terms tomorrow that it accepted today because twenty more calls were answered —
    #: D-556's settlement, one leg over. The measured floor is published beside it on the
    #: operator's own screens (`GET /v1/ops/rate-card`, `GET /v1/admin/spend/tts-speaking-
    #: rate`), which is where a warning belongs.
    cost_floor_basis: str


class PlanRowOut(BaseModel):
    """One dated agreement, as an operator reads it. Money as exact strings throughout."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    setup_fee_inr: str | None
    monthly_fee_inr: str | None
    included_minutes: int | None
    overage_rate_inr: str | None
    overage_rate_second_inr: str | None
    # ⚠ DEPRECATED, STEP 1 OF TWO (hard rule 8, D-558) — the identical figure under the
    # name `overage_rate_second_inr` replaces it. Emitted so a console one release behind
    # still renders the rate; STEP 2 deletes it.
    overage_rate_value_inr: str | None = Field(
        description=(
            "DEPRECATED — renamed to `overage_rate_second_inr`, which carries the "
            "identical figure. Removed in the next release."
        ),
        json_schema_extra={"deprecated": True},
    )
    # Per minute, added to whichever rung above a minute landed on, for the minutes the
    # client's own model choice upgraded (D-455). Null when this plan quotes none.
    llm_model_surcharge_inr: str | None
    hard_cap_minutes: int | None
    hard_cap_spend_inr: str | None
    # The CLIENT's own ceilings on this row, read-only here. Shown because the cap in
    # force is the stricter of the pair (`billing/caps.py`) and a panel without this
    # half cannot explain why a client is capped below their plan.
    client_cap_minutes: int | None
    client_cap_spend_inr: str | None
    concurrency_ceiling: int
    effective_from: datetime | None
    effective_to: datetime | None
    created_at: datetime
    # Does this row actually say what the client pays? False for the cap-only row the
    # client's own stop button mints — in effect for every reader, agreeing no price.
    states_pricing: bool
    # The margin of this bundle's committed and overage rates at our cost floor (D-469).
    margin: PlanMarginOut


class CommercialTermsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID
    # `none` | `unpriced` | `lapsed` | `set` — the server's own name for what an
    # operator is looking at, never re-derived on the screen (`billing/terms.py`).
    state: str
    in_effect: PlanRowOut | None
    # Every row, newest agreement first by VALID time — the resolver's own order, so the
    # row at the top of the screen is the row the invoice would pick.
    history: list[PlanRowOut]
    # The step-up header a LOOSENING write must carry. Served rather than hardcoded in
    # the console, so the string an operator is asked for cannot drift from the one the
    # API compares against.
    loosening_confirmation: str


class RecordTermsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_id: UUID
    # False when the submitted terms were already the terms in effect and nothing was
    # written. The console reports it rather than claiming a change it did not make.
    changed: bool
    superseded_plan_id: UUID | None
    state: str
    # The margin of the terms just submitted, at our cost floor (D-469). Carries
    # `below_target_margin` so the console can warn loudly on a below-target bundle that
    # was accepted; a below-COST bundle never reaches here — it is refused with a 422.
    margin: PlanMarginOut


#: Gross margins are published as a FRACTION (`"0.2400"`), the same unit as
#: `min_gross_margin` in the very same payload, so an operator compares two numbers rather
#: than a percent against a fraction. Four places because `MIN_GROSS_MARGIN` is two and a
#: bundle's margin lands between the printed steps often enough that two would round the
#: comparison itself.
_MARGIN_Q: Final[Decimal] = Decimal("0.0001")


def _ratio(value: Decimal | None) -> str | None:
    """A gross-margin fraction as exact digits, or absent when there is no rate to judge."""
    return None if value is None else str(value.quantize(_MARGIN_Q, rounding=ROUND_HALF_UP))


async def _bundle_floor_inputs() -> billing_rates.FloorInputs:
    """The floor inputs a bundle is judged at, now (D-840)."""
    async with untenanted_session() as session:
        return await floor_inputs(
            session, engine=credit_packs.deployment_engine(), at=datetime.now(UTC)
        )


def _bundle_cost_floor(own_model: PromptBasis | None, inputs: billing_rates.FloorInputs) -> Decimal:
    """The Clear floor a committed bundle is judged at: the engine this deployment runs
    (D-681), the same floors the prepaid card is sold at, our model's half struck at
    `own_model` (`billing/own_model_prompt.floor_prompt_basis`)."""
    return billing_rates.cost_floor_inr_per_min(
        billing_rates.VALUE_VOICE_TIER,
        engine=credit_packs.deployment_engine(),
        own_model_prompt_tokens=tokens_of(own_model),
        inputs=inputs,
    )


def _margin_out(
    terms: billing_terms.CommercialTerms,
    *,
    own_model: PromptBasis | None,
    inputs: billing_rates.FloorInputs,
) -> PlanMarginOut:
    """The margin verdict on one set of commercial terms (D-469).

    Built from `rates.committed_plan_margin`, which owns the arithmetic and the two
    founder-approved constants; this function only formats. The effective committed rate is
    published through `billing.rate_to_display` — it is a RATE, not a rupee amount, and
    `monthly_fee / included_min` divides exactly as often as it does not (₹9,999/2,000 is
    ₹4.9995), so rounding it to paise here would print a rate that does not reproduce the
    fee it came from.
    """
    verdict = billing_rates.committed_plan_margin(
        monthly_fee=terms.monthly_fee,
        included_min=terms.included_min,
        overage_rate=terms.overage_rate,
        cost=_bundle_cost_floor(own_model, inputs),
    )
    rate = verdict.effective_committed_rate
    return PlanMarginOut(
        effective_committed_rate_inr_per_min=(
            None if rate is None else str(billing.rate_to_display(rate))
        ),
        committed_gross_margin=_ratio(verdict.committed.margin if verdict.committed else None),
        overage_rate_inr_per_min=_amount(terms.overage_rate),
        overage_gross_margin=_ratio(verdict.overage.margin if verdict.overage else None),
        below_target_margin=list(verdict.below_target()),
        min_gross_margin=str(billing_rates.MIN_GROSS_MARGIN),
        cost_floor_inr_per_min=str(_bundle_cost_floor(own_model, inputs)),
        cost_floor_basis=billing_rates.ASSUMED_SPEAKING_RATE.label
        + ("" if own_model is None else f"; our model at {own_model.label}"),
    )


def _plan_out(
    record: billing_terms.PlanRecord,
    *,
    own_model: PromptBasis | None,
    inputs: billing_rates.FloorInputs,
) -> PlanRowOut:
    terms = record.terms
    return PlanRowOut(
        margin=_margin_out(terms, own_model=own_model, inputs=inputs),
        id=record.id,
        setup_fee_inr=_amount(terms.setup_fee),
        monthly_fee_inr=_amount(terms.monthly_fee),
        included_minutes=terms.included_min,
        overage_rate_inr=_amount(terms.overage_rate),
        overage_rate_second_inr=_amount(terms.overage_rate_second),
        overage_rate_value_inr=_amount(terms.overage_rate_second),
        llm_model_surcharge_inr=_amount(terms.llm_model_surcharge),
        hard_cap_minutes=terms.hard_cap_min,
        hard_cap_spend_inr=_amount(terms.hard_cap_spend),
        client_cap_minutes=record.client_cap_min,
        client_cap_spend_inr=_amount(record.client_cap_spend),
        concurrency_ceiling=terms.concurrency_ceiling,
        effective_from=terms.effective_from,
        effective_to=terms.effective_to,
        created_at=record.created_at,
        states_pricing=record.states_pricing,
    )


def _amount(value: Decimal | None) -> str | None:
    """A rupee amount as its exact digits, or absent. Never a float, never a zero
    standing in for "unset" (hard rule 7, and `MarginOut` makes the same call)."""
    return None if value is None else str(value)


@router.get(
    "/tenants/{tenant_id}/commercial-terms",
    response_model=CommercialTermsOut,
    openapi_extra=permission_meta("billing:read"),
    summary="What this client pays, and every dated agreement behind it (SURFACES §1)",
    description=(
        "The `plans` rows for one client, newest agreement first by valid time, with the "
        "one in effect now resolved by the same expression the invoice uses. `state` "
        "names what an operator is looking at: `none` (no terms have ever been set — the "
        "state every new tenant is in), `unpriced` (a row is in effect but states no "
        "price), `lapsed` (rows exist and none is in effect, which is a "
        "misconfiguration), or `set`."
    ),
)
async def read_commercial_terms(
    tenant_id: UUID,
    request: Request,
    principal: Principal = Depends(requires("billing:read", realm="admin")),
) -> CommercialTermsOut:
    """`billing:read`, matching the margin route — commercial terms are the same class
    of fact and an operator who may see one may see the other. It is not
    `admin:tenants`: D-22 forbids gating a GET on a permission a view-as session
    is refused, and this is a read.

    **WHY ONBOARDING DOES NOT SEED A PLAN ROW, AND THIS STATE EXISTS INSTEAD.**
    `admin.service.create_organization` writes `organizations.plan_tier` and stops, so a
    new tenant has NO `plans` row and `state` is `none`. The rejected alternative was to
    seed one during the wizard, and it was rejected on two grounds:

    - **a seeded row would have to carry numbers nobody agreed.** Every amount would be
      NULL (we must not invent prices) or invented. An all-NULL row is, for every reader
      in this codebase, EXACTLY equivalent to no row at all — `caps.read_caps` returns
      the same all-NULL view, `usage_summary` prices the same nothing, the setup-fee
      cron charges the same nothing — so it would buy no correctness at all, only the
      APPEARANCE of a configured account;
    - **and it would destroy a distinction the platform already relies on.**
      `plans.warn_no_plan_in_effect` logs only when a tenant HAS plan rows and none is
      in effect, precisely because "never priced" and "priced, and the window closed" are
      different failures with different remedies. Seeding makes every new tenant look
      like the second one forever.

    So the absence is SURFACED instead: an explicit state with an operator's name on it,
    which the console renders as a refusal to be resolved rather than as an empty panel
    or a zero. The cost, stated: a tenant can go live unpriced. That is already true
    today and is now visible on the screen that can fix it, rather than discoverable
    from a ₹0.00 invoice at the end of the month.
    """
    async with tenant_session(tenant_id) as scoped:
        # 404 BEFORE `state` is computed, because `none` is a claim about a client. An
        # absent tenant has no plan rows either, so this read answered 200 `state: none`
        # — "no terms have ever been set" — for an id that names nobody, and the console
        # offered the form to price them. Its own POST (and `read_credits`,
        # `tenant_invoice`, `read_feature_flags`, `get_tenant`) already answer 404 here,
        # so the two halves of one screen disagreed about whether the client exists.
        if not await service.tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        view = await billing_terms.read_terms(scoped, tenant_id=tenant_id)
        # D-482 L-1: what a client pays is their data; the read joins the ledger.
        await record_admin_tenant_read(
            scoped, request=request, principal=principal, tenant_id=tenant_id
        )
    own_model = await floor_prompt_basis()
    inputs = await _bundle_floor_inputs()
    return CommercialTermsOut(
        tenant_id=tenant_id,
        state=view.state,
        in_effect=(
            _plan_out(view.in_effect, own_model=own_model, inputs=inputs)
            if view.in_effect
            else None
        ),
        history=[_plan_out(record, own_model=own_model, inputs=inputs) for record in view.history],
        loosening_confirmation=spend_ceiling_confirmation(tenant_id),
    )


@router.post(
    "/tenants/{tenant_id}/commercial-terms",
    response_model=RecordTermsOut,
    status_code=201,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Agree new commercial terms — a NEW dated row, never an edit to an old one",
    description=(
        "Records what this client pays from a given instant. Always an INSERT: the row "
        "that priced a month the client has already been billed for is never touched, "
        "because an invoice here is derived and re-rendering it reads `plans` again. "
        "Leave `effective_from` null for terms that apply now and until further notice; "
        "set it to a future instant to prepare a change, which takes effect on that "
        "instant and not before. Idempotent — submitting the terms already in effect "
        "writes nothing, returns `changed: false` and records no audit row. Raising or "
        "REMOVING a spend ceiling additionally needs a superadmin and the "
        "`X-Confirm-Action` header the read publishes."
    ),
)
async def record_commercial_terms(
    tenant_id: UUID,
    payload: CommercialTermsIn,
    session: AdminSession,
    request: Request,
    # Resolved BEFORE this handler body runs, so the session read cannot happen inside an
    # open transaction — `core/stepup.py` on `max_overflow=0`.
    step_up: StepUpGate,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
    x_confirm_action: str | None = Header(default=None),
) -> RecordTermsOut:
    """The write SURFACES §1 promises, and the reasons for each of its three refusals.

    **`admin:tenants`, tenant in the PATH, work inside `tenant_session`** — the house
    pattern every other mutation in this module follows, and not a style choice: an
    admin-realm mutation that inferred its tenant from the session would be un-callable
    by construction under D-22, which `tests/route_shape_test.py` pins.

    **A LOOSENING needs a superadmin AND a step-up.** `core/rbac.py`'s role table
    reserves "cap raises" for `superadmin` and says each such switch "additionally needs
    step-up confirmation", and `plans.hard_cap_*` is the ceiling the dispatch gate
    enforces — there is no way to write terms without writing it. The rule is applied to
    the CHANGE rather than to the route, because gating the whole endpoint on
    `ops:manage` would stop an operator completing an onboarding, which is their job:
    tightening a ceiling, or setting the first ceiling a tenant has ever had, is
    ordinary work; raising one, or removing it, is the dangerous direction and the only
    one that needs the second key (`terms.loosened_ceilings` defines it, and states why
    a tenant with no ceiling today cannot be "loosened").

    **Audited on a REAL change only.** `record_terms` returns `changed=False` when the
    submitted terms already are the terms in effect, and no audit row is written for it —
    the convention `approve_kb` and `integrations.deactivate_endpoint` established. The
    audit log answers "who changed what this client pays"; a row per button press makes
    that question harder to answer, not easier.

    The summary carries the plan ids and the SHAPE of the change, never the amounts. A
    client's commercial terms are not PII under hard rule 6, but `audit_log` is read
    cross-tenant and the row the amounts are on is the durable record of them — the id
    is what an auditor needs to reach it.
    """
    terms = billing_terms.CommercialTerms(
        setup_fee=payload.setup_fee_inr,
        monthly_fee=payload.monthly_fee_inr,
        included_min=payload.included_minutes,
        overage_rate=payload.overage_rate_inr,
        overage_rate_second=payload.second_overage_rate_inr,
        llm_model_surcharge=payload.llm_model_surcharge_inr,
        hard_cap_min=payload.hard_cap_minutes,
        hard_cap_spend=payload.hard_cap_spend_inr,
        concurrency_ceiling=payload.concurrency_ceiling,
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
    )

    async with tenant_session(tenant_id) as scoped:
        if not await service.tenant_exists(scoped, tenant_id):
            # A mistyped uuid must not mint a plan row for a tenant that is not there —
            # `plans.tenant_id` has an FK, so it would fail as a 500 rather than a 404.
            raise ProblemError.not_found("Client")

        current = await billing_terms.plan_in_effect(
            scoped, tenant_id=tenant_id, at=terms.effective_from
        )
        loosened = billing_terms.loosened_ceilings(current, terms)
        if loosened:
            # Both keys, and the ROLE check first: a step-up header is a confirmation,
            # not an authorisation, so an operator who may not do this at all should be
            # told that rather than being asked to confirm.
            if principal.role is None or not role_has(principal.role, "ops:manage"):
                raise ProblemError.forbidden(
                    "Raising or removing a client's spend ceiling needs a superadmin. "
                    "Tightening one, or setting a first ceiling, does not."
                )
            step_up.require(x_confirm_action, spend_ceiling_confirmation(tenant_id))

        # No margin guard here since D-707: terms can no longer quote a retainer price, so
        # there is no committed or overage rate to judge. Minutes are sold only through the
        # prepaid card, which carries its own guard (`credit_packs`).
        result = await billing_terms.record_terms(scoped, tenant_id=tenant_id, terms=terms)
        view = await billing_terms.read_terms(scoped, tenant_id=tenant_id)
        if result.changed:
            await write_audit(
                scoped,
                action="plan.terms_recorded",
                actor=principal,
                tenant_id=tenant_id,
                object_type="plan",
                object_id=str(result.plan_id),
                ip=client_request_ip(request),
                summary={
                    "supersedes": str(result.superseded.id) if result.superseded else None,
                    "effective_from": (
                        payload.effective_from.isoformat() if payload.effective_from else None
                    ),
                    "effective_to": (
                        payload.effective_to.isoformat() if payload.effective_to else None
                    ),
                    # Which ceilings this write loosened, by name. The one fact a later
                    # review of a cap raise is actually looking for.
                    "loosened": list(loosened),
                    # And whether the write TIGHTENED one far enough to stop this client's
                    # outbound calling on the spot. `record_terms` re-arms the gate in the
                    # same transaction as the insert (a ceiling accepted whose gate is not
                    # armed is a ceiling that does nothing until the next call meters), so
                    # this row is the record of an operator having done that.
                    "capped_now": result.capped_now,
                },
            )

    return RecordTermsOut(
        plan_id=result.plan_id,
        changed=result.changed,
        superseded_plan_id=result.superseded.id if result.superseded else None,
        state=view.state,
        # The terms as SUBMITTED, which is what the operator is looking at. On an
        # idempotent no-op (`changed=False`) these are also the terms in effect, so the
        # figure is right either way.
        margin=_margin_out(
            terms, own_model=await floor_prompt_basis(), inputs=await _bundle_floor_inputs()
        ),
    )


# ------------------------------------------------------------- account lifecycle
#
# `organizations.status` carried a five-value CHECK from the first migration, was READ
# by the health board's ended-account filter, and was WRITTEN by nothing anywhere. This
# is SURFACES §1's "suspend/reactivate, offboarding trigger", and the reason it is not
# merely a colour on a screen is `compliance.service.account_stopped_blocker`: the dial
# gate now refuses a suspended account, so suspending stops the campaigns.


# The transitions an OPERATOR may make, and what each may come from.
#
# `prospect` and `onboarding` are absent as TARGETS on purpose: they are wizard states
# the tenant is born into and moves out of, not switches. `churned` is absent as a
# SOURCE from every entry — it is terminal here, and deliberately so: `core/auth.py`
# already excludes a churned org from every membership resolution, so its users are
# locked out and its data is on the retention clock. A request to leave `churned`
# therefore gets the 409 `transition_status` raises, naming the state it found;
# `admin/closure_routes.py::restore` is the one door back and clears all four closure
# columns together.
#
# ⚠ **`churned` IS NO LONGER A TARGET EITHER (D-546, 6 Sep 2026), AND THIS TABLE USED TO
# CARRY IT.** It is still a legal STORED value — `tenancy/models.ORG_STATUSES` keeps it,
# the CHECK constraint keeps it, `ck_organizations_closed_implies_churned` REQUIRES it for
# every closed account, and rows hold it today — so nothing here rewrites history and no
# migration was written. What it stopped being is something an operator can newly SELECT.
#
# The ground is that this route's close and `POST .../closure` were two ways to end one
# client, and the reachable one was the worse one: it wrote a status, told the client
# nothing, set no erasure deadline and had no undo, while the other does all three. Two
# ways to do one thing is a defect even when both work (CLAUDE.md), and here the second one
# also LOOKED terminal on a screen while the database was perfectly willing to reopen the
# account. Closing now has exactly one door.
_LIFECYCLE_FROM: dict[str, tuple[str, ...]] = {
    "active": ("prospect", "onboarding", "suspended"),
    "suspended": ("prospect", "onboarding", "active"),
}

# The states an operator must explain. Stopping a client's outbound calling is a support
# fact somebody will have to answer for later, and "why is this account suspended" with
# no answer is the ticket nobody can close (`record_kyc` refuses a reasonless rejection
# for the same reason).
_NEEDS_REASON = ("suspended",)


class LifecycleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: TWO MEMBERS, NOT THREE (D-546). `churned` was removed from the Literal rather than
    #: only from `_LIFECYCLE_FROM`, so the refusal is a 422 naming the two states an
    #: operator may set — and the generated console client cannot offer a third — instead
    #: of a 409 that reads as "not from this state" and invites a retry from another one.
    status: Literal["active", "suspended"]
    # Goes into the audit row verbatim. Required for the two stopping states.
    reason: str | None = Field(default=None, min_length=3, max_length=500)

    @model_validator(mode="after")
    def _stopping_states_explain_themselves(self) -> LifecycleIn:
        if self.status in _NEEDS_REASON and not (self.reason or "").strip():
            raise ValueError(f"a reason is required when setting an account {self.status}")
        return self


class LifecycleOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID
    status: str
    # False when the account was ALREADY in this state — a success (RFC 9110 §9.2.2),
    # and the flag that keeps the audit log a record of transitions rather than clicks.
    changed: bool


@router.post(
    "/tenants/{tenant_id}/status",
    response_model=LifecycleOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Suspend or reactivate a client account — the switch that stops dialling",
    description=(
        "Moves `organizations.status` between `active` and `suspended`. Suspending an "
        "account stops its OUTBOUND calling at the next dial: `compliance.check_dispatch` "
        "refuses `account_suspended`, so the campaign tick, the 'call this lead' button "
        "and the lead-callback webhook all stop, and the campaign launch gate names the "
        "same rule. Inbound answering is deliberately unaffected — the caller initiated "
        "it, and dropping it punishes them rather than the account. Idempotent: setting "
        "the state an account is already in returns 200 and writes no audit row. **This "
        "route can no longer CLOSE an account**: `POST /v1/admin/tenants/{tenant_id}/"
        "closure` is the one way, because closing owes the client a notice, an erasure "
        "date and an undo window that a bare status flip gave none of. 409 names the "
        "state found when the move is not allowed from it — a closed account is reopened "
        "by `DELETE .../closure` and by nothing here. 404 means no such client."
    ),
)
async def set_tenant_status(
    tenant_id: UUID,
    payload: LifecycleIn,
    session: AdminSession,
    request: Request,
    principal: Principal = Depends(requires("admin:tenants", realm="admin")),
) -> LifecycleOut:
    """The repo's shared state-transition primitive, not a second discriminator.

    `db/transition.py::transition_status` answers the three questions a transition has:
    already-in-state is a SUCCESS, a different state is a 409 naming what was found, and
    an absent (or, under RLS, another tenant's) row is a 404. Writing a fourth copy of
    that CAS-then-name-the-zero-row shape is the drift that module exists to stop.

    **This route deliberately does not touch `plans`.** Closing an account does NOT end
    its commercial terms, and that is a money decision rather than an omission: the final
    invoice for the month a client churned in is still derived, and a window closed at
    the moment of churn would leave that month with no plan in effect and render their
    last statement at ₹0.00 (`billing/plans.py` — an ended window prices nothing, on
    purpose). Terms are ended where terms are agreed: a dated row on the commercials
    surface, whose `effective_to` an operator sets knowing what it costs.

    **A soft-deleted client is a 404 here, and that had to be said explicitly.**
    `transition_status` keys on the id alone, and `organizations.deleted_at` is not part
    of any status: an offboarded tenant therefore answered 200 `changed: true` to a
    suspend, while `GET /v1/admin/tenants/{id}` — which filters `deleted_at IS NULL` —
    answered 404 for that same id on the screen the operator was looking at.
    `service.tenant_exists` is the ONE definition of "is this a live organization" (it
    exists precisely so every surface naming a tenant in its path answers a mistyped uuid
    the same way), so it is asked here rather than having the predicate copied. A CLOSED
    account still reaches the transition and still gets the 409 that names `churned`:
    closed and deleted are different facts, only one of them is reversible, and reopening
    is `DELETE .../closure` — which clears the closure columns in the same statement, so it
    cannot leave the row `ck_organizations_closed_implies_churned` refuses.

    **NO STEP-UP HERE ANY MORE, AND THAT IS BECAUSE THE DANGEROUS MOVE LEFT** (D-546).
    This route used to carry one, on the `churned` transition alone: it was the only
    irreversible act reachable from the console with nothing but a live admin session.
    Closing now lives at `closure_routes.close`, which carries its own step-up bound to its
    own confirmation string (`close_and_schedule_erasure:<id>`) — so the second factor
    moved with the act rather than being deleted. What is left here is a reversible pair:
    an operator who suspends the wrong account reactivates it, and the required reason and
    the audit row already make both answerable. Adding ceremony to a reversible act is how
    operators learn to type past ceremony.

    `close_account_confirmation` went with it. It named a header nothing now demands, and a
    console still sending one would be sending a confirmation of nothing.
    """
    async with tenant_session(tenant_id) as scoped:
        if not await service.tenant_exists(scoped, tenant_id):
            raise ProblemError.not_found("Client")
        changed = await transition_status(
            scoped,
            table="organizations",
            entity="Client",
            row_id=tenant_id,
            to_status=payload.status,
            from_statuses=_LIFECYCLE_FROM[payload.status],
        )
        if changed:
            await write_audit(
                scoped,
                action=f"tenant.{payload.status}",
                actor=principal,
                tenant_id=tenant_id,
                object_type="organization",
                object_id=str(tenant_id),
                ip=client_request_ip(request),
                # The reason verbatim — it is why somebody stopped a business's calls, and
                # the whole value of the row. No prior status: `from_statuses` is a SET and
                # the CAS does not report which member it matched, so any "from" here would
                # be a second read's guess rather than the transition's own fact.
                summary={"status": payload.status, "reason": payload.reason},
            )
    return LifecycleOut(tenant_id=tenant_id, status=payload.status, changed=changed)


__all__ = ["router"]
