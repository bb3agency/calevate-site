"""Session/identity endpoints.

`/v1/me` is the first call every frontend makes. It exists so the browser never has to
infer who it is talking as: the realm, the resolved tenant, the role and the permission
set all come from the server, and the UI renders from them rather than from a decoded
JWT it might read differently than we do.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, EmailStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.audit import write_audit
from apps.api.core.auth import (
    PermissionDependency,
    assert_view_as_may,
    client_request_ip,
    requires,
    tenant_of,
)
from apps.api.core.context import Principal
from apps.api.core.deps import db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import (
    ROLE_PERMISSIONS,
    VIEW_AS_WITHHELD_ACTS,
    permission_meta,
    withheld_from_view_as,
)
from apps.api.core.settings import get_settings
from apps.api.core.stepup import ClientActionCode, client_confirmation
from apps.api.kb.curation import CURATE_PERMISSION, may_curate_knowledge
from apps.api.tenancy import members as members_service

router = APIRouter(prefix="/v1", tags=["tenancy"])

Session = Annotated[AsyncSession, Depends(db)]


class OrganizationOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    slug: str
    status: str
    vertical_template: str | None = None


class MeOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    realm: str
    user_id: UUID | None
    role: str | None
    #: WHAT THIS SESSION MAY ACTUALLY DO, not what the role table grants — see the route.
    permissions: list[str]
    # The client UI renders a persistent banner when this is true, because an operator's
    # session inside a client account must never look like the client's own session. Since
    # D-587 the banner says what is true of a view-as session now: the controls work, and
    # every change is recorded against the operator who made it.
    impersonating: bool
    #: THE NAMED ACTS THIS SESSION MAY NOT PERFORM, even though it holds the permission.
    #:
    #: **THE HALF `permissions` CANNOT EXPRESS, AND THE DEFECT IT CLOSES.** D-587 filtered
    #: withheld PERMISSIONS out of the list above so the console would need no copy of the
    #: ruling — but six refusals are not permission-shaped. `org:manage` and `kb:write` are
    #: both writable in a view-as session, and `rbac.VIEW_AS_WITHHELD_ACTS` then refuses
    #: `org.membership` and `kb.self_approve` INSIDE them. So `useWriteAccess`, which asks
    #: only "is the permission in the list", rendered a working Invite button and a working
    #: Submit for review, and the server refused the click — a screen offering a control the
    #: API will not honour, which is the exact failure `EngineCapabilities` exists to
    #: prevent one layer down.
    #:
    #: Empty for everyone who is not impersonating, which is every client session: the acts
    #: are withheld from view-as and from nothing else, so a client must never see a list
    #: that reads like a restriction on them.
    withheld_acts: list[str] = []
    organization: OrganizationOut | None = None
    #: The signed-in person's own address and name, for the account page's "signed in as".
    #:
    #: Here rather than on `SessionOut`: the session read is a bootstrap poll that declares
    #: no permission, and a contact field on an undeclared route is what
    #: `scripts/check_redaction_exposure.py` rule 2 refuses. This route declares
    #: `org:read` and answers only the caller about themselves.
    #:
    #: `None` in a view-as session: the principal is an operator, not a member of this
    #: account, and the client UI must never look like the client's own session (D-22).
    email: str | None = None
    name: str | None = None
    #: The mobile number on this person's own login, E.164, or None. Set by them on the
    #: account page (`POST /v1/auth/client/mobile-number`, D-976) or by an invitation; read
    #: here because that route is undeclared and returns no contact field. `None` in a
    #: view-as session, as `email` is.
    phone: str | None = None


@router.get(
    "/me",
    response_model=MeOut,
    openapi_extra=permission_meta("org:read"),
    summary="Who am I, in which account, with what permissions",
)
async def me(session: Session, principal: Principal = Depends(requires("org:read"))) -> MeOut:
    """`requires("org:read")`, not `current_any`: the declaration in `openapi_extra`
    above and the dependency here must name the same permission.

    Nothing about who gets in changes — `requires()` defaults to `realm="any"` and so
    resolves the identical principal, `org:read` is not in `MUTATING_PERMISSIONS` so an
    impersonating admin is still admitted (D-22), and every role the DB enums allow
    holds `org:read`. What changes is that the route now enforces what it advertises,
    which is the property `assert_policy_registry_complete` checks at boot and
    `tests/authz_audit_test.py` asserts for every route at once. A declaration with no
    lock behind it reads as protected in the OpenAPI schema and the generated TS
    client; this was the last route where that was true.
    """
    org = None
    row = (
        await session.execute(
            text("SELECT id, name, slug, status, vertical_template FROM organizations LIMIT 1")
        )
    ).first()
    if row is not None:
        org = OrganizationOut(
            id=row[0], name=row[1], slug=row[2], status=row[3], vertical_template=row[4]
        )
    # THE EFFECTIVE SET, NOT THE ROLE'S SET, AND THE DIFFERENCE IS EXACTLY ONE PERMISSION.
    #
    # `permissions` is what `useWriteAccess` (apps/web/src/lib/api/hooks.ts) previews every
    # mutating control against, so a permission this endpoint under-reports is a control
    # the screen DISABLES on a server that would have allowed it. Since the founder's "give
    # the staff perms allowing option to owner", `kb:write` is no longer a role fact alone:
    # a staff member holds it in an account whose owner switched staff curation on
    # (`kb/curation.py`). Reporting the raw role table would have left that owner's staff
    # looking at a greyed-out Add-Knowledge form with a tooltip explaining a refusal the
    # API would not have made.
    #
    # ASKED THROUGH THE SAME PREDICATE THE GATE SPENDS, never re-derived from the column:
    # one answer to "may this person curate", so the preview and the enforcement cannot
    # drift. The preview stays a preview — the routes still refuse, and every screen keeps
    # its ProblemNotice as the backstop.
    permissions = set(ROLE_PERMISSIONS.get(principal.role or "", frozenset()))
    if await may_curate_knowledge(
        session,
        realm=principal.realm,
        role=principal.role,
        impersonating=principal.impersonating,
    ):
        permissions.add(CURATE_PERMISSION)
    withheld_acts: list[str] = []
    if principal.impersonating:
        # THE VIEW-AS RULING, APPLIED HERE SO THE CONSOLE NEEDS NO COPY OF IT (D-587).
        #
        # `requires()` refuses an operator the mutations `rbac.VIEW_AS_MUTATIONS` withholds
        # — the client's AI allowance, the platform surfaces — and `useWriteAccess` previews
        # every control against this list. Filtering here is what lets the browser stop
        # carrying a rule of its own: before D-587 it had one (`if (me.impersonating)
        # refuse everything`), which was a second copy of a server policy and would now be
        # wrong for six permissions out of thirteen. The screen asks "is it in the list",
        # the server decides what is in the list, and the two cannot drift.
        permissions = {p for p in permissions if withheld_from_view_as(p) is None}
        # AND THE ACTS, which the filter above cannot reach: `org:manage` and `kb:write`
        # SURVIVE it (both are writable in view-as) while `org.membership` and
        # `kb.self_approve` are refused inside them by `assert_view_as_may`. Sent whole
        # rather than per-screen for the same reason the permission list is: the server
        # owns the ruling, the console asks.
        withheld_acts = sorted(VIEW_AS_WITHHELD_ACTS)
    email: str | None = None
    name: str | None = None
    phone: str | None = None
    if not principal.impersonating and principal.user_id is not None:
        # `users` is global with no RLS; reading by the principal's own id is what scopes
        # it, so this can only ever return the caller's row.
        own = (
            await session.execute(
                text("SELECT email, name, phone FROM users WHERE id = :uid"),
                {"uid": principal.user_id},
            )
        ).first()
        if own is not None:
            email, name, phone = own[0], own[1], own[2]
    return MeOut(
        realm=principal.realm,
        user_id=principal.user_id,
        role=principal.role,
        permissions=sorted(permissions),
        impersonating=principal.impersonating,
        withheld_acts=withheld_acts,
        organization=org,
        email=email,
        name=name,
        phone=phone,
    )


class SupportContactOut(BaseModel):
    """Who answers a client who asks for a person (W12.3), from the console."""

    model_config = ConfigDict(extra="forbid")

    #: False until an operator sets both the number and the hours: the screen then offers
    #: no way to reach a person rather than a dead one.
    available: bool
    #: +91 form, for a call or a WhatsApp chat.
    phone: str | None
    hours: str | None


@router.get(
    "/help/contact",
    response_model=SupportContactOut,
    openapi_extra=permission_meta("org:read"),
    summary="The Calevate support number and the hours it is answered",
    description="Both are console settings; `available` is false until both are set.",
)
async def support_contact(
    principal: Principal = Depends(requires("org:read", realm="client")),
) -> SupportContactOut:
    settings = get_settings()
    phone = settings.support_contact_phone
    hours = (settings.support_contact_hours or "").strip() or None
    if phone is None or hours is None:
        return SupportContactOut(available=False, phone=None, hours=None)
    return SupportContactOut(available=True, phone=phone, hours=hours)


class MemberOut(BaseModel):
    """One colleague, as a control that has to NAME them needs them.

    **No email here**: this list is `org:read`, which staff hold, and an assignee picker
    writes an id and prints a name. The addresses are on `GET /v1/team/members`, which
    takes `org:manage` — the permission of the people who manage the team (D-660).

    `name` is nullable because `users.name` is: an invitation carries an address and,
    optionally, a name, so a colleague who typed neither has NULL
    (`authn/invitations.py`). The screen says "Unnamed member" rather than falling
    back to an address — a fallback that leaks is not a fallback.
    """

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str | None = None
    # `owner` or `staff` (DATA-MODEL §2). Present because the picker is also the place a
    # person answers "who can actually do this?" — and because a role is a fact about
    # our account, not about the person.
    role: str


@router.get(
    "/members",
    response_model=list[MemberOut],
    # `org:read`: every role in both realms holds it, it is not in MUTATING_PERMISSIONS,
    # and D-22 therefore leaves it readable to an impersonating operator — who needs to
    # see the same team list the client sees in order to explain a lead's owner. Not
    # `org:manage`: reading who is on the team is not the authority to change it.
    openapi_extra=permission_meta("org:read"),
    summary="Who is on this account's team — ids and display names, never emails",
)
async def list_members(
    session: Session,
    # BOUNDED, like every other list this API serves (D-302). A team picker's page is not
    # where a tenant's row count belongs: the whole result is materialised in memory and
    # serialised, so an account that grew past what a picker can render was an allocation
    # decided by somebody else's data. Two hundred is the house ceiling (`GET /v1/calls`,
    # `GET /v1/leads`), and it is the DEFAULT here rather than fifty because a picker that
    # silently shows half a team is a worse failure than a long list.
    limit: int = Query(200, ge=1, le=200),
    _: Principal = Depends(requires("org:read")),
) -> list[MemberOut]:
    """The team, for any control that has to name a colleague (M3 lead assignment).

    THE TENANCY CONTROL IS THE JOIN. `users` is a GLOBAL table with no RLS — identity
    crosses tenants (DATA-MODEL §2) — so `SELECT id, name FROM users` under a tenant
    session would return every user of the platform. `memberships` is FORCE-RLS'd on
    `tenant_id`, so driving the query from it is what scopes the answer, and there is no
    `WHERE tenant_id` here for the reason the whole codebase gives: a hand-written
    filter is a filter that can be forgotten, and its presence invites trusting it
    instead of the policy.

    Deactivated accounts are excluded. A deactivated user is refused at the auth guard
    on every request (BACKEND-PATTERNS §7), so offering them as an assignee would be
    offering work to somebody who cannot open the account — and `crm.service` refuses
    the assignment for the same reason, so a picker that listed them would be a control
    whose options the server rejects.
    """
    rows = (
        await session.execute(
            text(
                "SELECT m.user_id, u.name, m.role FROM memberships m "
                "JOIN users u ON u.id = m.user_id "
                "WHERE u.deactivated_at IS NULL "
                # Named people first, then by seniority of joining: a picker whose order
                # changes between renders is a picker people mis-click.
                "ORDER BY u.name NULLS LAST, m.created_at LIMIT :limit"
            ),
            {"limit": limit},
        )
    ).all()
    return [MemberOut(id=row[0], name=row[1], role=row[2]) for row in rows]


class MemberContactOut(BaseModel):
    """One colleague, as the person who MANAGES the team needs them: with their address.

    `email` is a contact identifier (`check_redaction_exposure.CONTACT_PII_FIELDS`), which
    D-436 allows in full on an operation that declares and enforces a permission; this one
    takes `org:manage`. There is NO last-active field, deliberately: the only record of
    activity is `auth_sessions.last_seen_at`, which belongs to a PERSON across every
    account they are a member of (so it would report activity in another tenant), is slid
    only every `IDLE_WRITE_FLOOR`, and is behind the deny-by-default `app.auth` policy that
    a tenant session cannot read.
    """

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str | None = None
    email: str
    role: str
    #: When they joined THIS account (the membership row), not when the person signed up.
    joined_at: datetime


@router.get(
    "/team/members",
    response_model=list[MemberContactOut],
    # `org:manage`, the permission every write on the team surface takes: the people who
    # can invite, re-role and remove a colleague are the people who need the address.
    # Readable in a view-as session (D-587 permits `org:manage`); the membership ACTS stay
    # withheld there by `MEMBERSHIP_WRITE`, and reading is not one of them.
    openapi_extra=permission_meta("org:manage"),
    summary="The team with email addresses, for the people who manage it",
)
async def list_team_members(
    session: Session,
    # Bounded for `list_members`'s reason, at the same house ceiling.
    limit: int = Query(200, ge=1, le=200),
    _: Principal = Depends(requires("org:manage")),
) -> list[MemberContactOut]:
    """Driven from `memberships` (FORCE-RLS on `tenant_id`) for `list_members`'s reason:
    `users` is global, so the join through the tenant's own memberships is the tenancy
    control. Deactivated accounts are excluded, as there. No log line carries an address
    (hard rule 6)."""
    rows = (
        await session.execute(
            text(
                "SELECT m.user_id, u.name, u.email, m.role, m.created_at FROM memberships m "
                "JOIN users u ON u.id = m.user_id "
                "WHERE u.deactivated_at IS NULL "
                "ORDER BY u.name NULLS LAST, m.created_at LIMIT :limit"
            ),
            {"limit": limit},
        )
    ).all()
    return [
        MemberContactOut(id=row[0], name=row[1], email=row[2], role=row[3], joined_at=row[4])
        for row in rows
    ]


# --- Team management (ROADMAP M3, "client staff roles") -----------------------------
#
# THE PERMISSION SPLIT IS THE DESIGN. Every read on this surface is `org:read`; every
# write is `org:manage`. That is not symmetry for its own sake — it is D-22. `org:manage`
# is in `MUTATING_PERMISSIONS`, so an impersonating operator is refused it, and a GET
# that asked for it would vanish from a support session at exactly the moment support is
# needed (`tests/impersonation_reads_test.py` walks the live route table and says so).
# A support engineer must be able to SEE who is on a client's team and must not be able
# to promote anyone; those two sentences are these two permissions.
#
# AUDIT ACTIONS CARRY THE TRANSITION IN THEIR NAME. `audit_log` has no detail column —
# `write_audit(summary=...)` goes to the log stream, NOT into the hashed row (see its
# docstring) — so "from what to what" has to live in a column that is actually persisted
# and hashed. `action` is that column, hence `member.role_changed:staff->owner`. The
# alternative, a `detail JSONB` column on `audit_log`, is a better answer and belongs to
# a migration on `apps/api/compliance/`, which this slice does not own.


class MemberRoleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["owner", "staff"]
    # The role the caller's screen was showing. Not redundant with `role`: it turns the
    # write into a CAS (BACKEND-PATTERNS §5) so a change another owner made in the
    # meantime is reported instead of overwritten.
    expected_role: Literal["owner", "staff"]


class MemberRemovedOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID
    previous_role: str
    # Leads this person still owns. Removing them does NOT unassign their work (see
    # `members.remove_member`), so the number is stated rather than left to be
    # discovered — an owner who removes a colleague and is told nothing has just made
    # some number of leads nobody's business without knowing it.
    leads_still_assigned: int


class InvitationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    role: Literal["owner", "staff"]


class InvitationOut(BaseModel):
    """A pending invitation — a live key to this account sitting in an inbox.

    `email` is the whole address (D-436): an owner has to be able to see that the
    address they typed is the one they meant, and to tell two invites at one domain
    apart. `org:read` gates the list; `PendingInvitation` records what the dots cost.
    """

    model_config = ConfigDict(extra="forbid")

    id: UUID
    email: str
    role: str
    invited_at: datetime
    expires_at: datetime


class InvitationCreatedOut(InvitationOut):
    """The one response that carries the raw token, exactly once.

    It is never stored (only its SHA-256 is) and never logged, so this response is the
    only place it will ever exist outside the invitee's browser. The client realm has no
    mailer of its own — `apps/workers/notifications.py` owns email delivery and
    registering a job there is outside this slice — so the owner is handed the link and
    sends it. When that job exists this field should stop being returned, because a
    token that is displayed is a token that can be pasted into the wrong window.
    """

    #: WAS `token: str`, and its removal is the point of D-190.
    #:
    #: This handed the raw invitation token back to the INVITER, because the client realm
    #: had no mailer when it was written and the owner was expected to forward the link.
    #: The realm has had a mailer since D-170, and the gap cost D-185: anyone able to issue
    #: an invitation could invite an address they do not control, read the token out of
    #: their own 201 and redeem it — taking the one global `users` row for that address.
    #: D-185 stopped that becoming somebody else's account and could NOT stop the squat,
    #: because the squat lives for exactly as long as anyone but the invitee sees the token.
    #:
    #: `delivery` replaces it: whether the link was queued, so the screen can say "we have
    #: emailed them" or "email is not configured — the link is in the outbox" rather than
    #: rendering a secret. Nothing in this response is a credential any more.
    delivery: str


def requires_membership_write() -> PermissionDependency:
    """`requires("org:manage")` plus the one thing a view-as session may not do with it.

    THE MEMBERSHIP SURFACE IS AN ACCESS GRANT, NOT A SETTING (D-587). `org:manage` became
    writable inside a view-as session because an operator on a support call has to be able
    to fix the account they are looking at — but inviting a colleague, changing a role and
    removing a member decide WHO MAY SIGN IN, and an invitation outlives the fifteen-minute
    grant that authorised it. The operator console has its own invitation surface for a
    client (`/v1/admin/tenants/{id}/invitations`, FLOWS §1), where the act is recorded as
    the operator's directly, so nothing is lost by keeping this door shut.

    A DEPENDENCY RATHER THAN FOUR CALLS, for `kb/curation.requires_kb_curation`'s reason:
    the four routes are one surface with one rule, and the fourth is where a per-handler
    line gets forgotten. It carries `calevate_permission` / `calevate_realm` because
    `rbac.route_enforcement` reads exactly those to prove at boot that the declared
    permission is the one enforced — a hand-rolled dependency without them fails
    `assert_policy_registry_complete`, correctly.
    """
    inner = requires("org:manage")

    async def _dep(request: Request) -> Principal:
        principal = await inner(request)
        assert_view_as_may(principal, "org.membership")
        return principal

    dep = cast("PermissionDependency", _dep)
    dep.calevate_permission = "org:manage"
    dep.calevate_realm = "any"
    return dep


#: Built once and shared by the four routes — FastAPI caches per request, and four
#: identical dependency objects would be four cache entries for one question.
MEMBERSHIP_WRITE: PermissionDependency = requires_membership_write()

ConfirmAction = Annotated[str | None, Header(alias="X-Confirm-Action")]


def invite_owner_confirmation(request: Request, email: str) -> str:
    """`invite_owner:<slug>:<address>` — bound to the address, so a code typed to invite one
    person as owner cannot be spent inviting another. Lower-cased the way the browser's
    `toLowerCase` does, so both sides build the same string."""
    return f"{client_confirmation(request, 'invite_owner')}:{email.strip().lower()}"


def promote_owner_confirmation(request: Request, user_id: UUID) -> str:
    """`promote_owner:<slug>:<user id>` — making a colleague an owner grants what an owner
    invitation grants, so it takes the same kind of code, bound to the person."""
    return f"{client_confirmation(request, 'promote_owner')}:{user_id}"


@router.post(
    "/invitations",
    response_model=InvitationCreatedOut,
    status_code=201,
    openapi_extra=permission_meta("org:manage"),
    summary="Invite a colleague to this account (owner only)",
)
async def invite_member(
    payload: InvitationIn,
    session: Session,
    request: Request,
    code: ClientActionCode,
    # `tenant_of`, not `principal.tenant_id`: the same dependency `deps.db` already
    # resolved (so it is cached, not re-authenticated) and the one that TYPES the value
    # as present. `Principal.tenant_id` is `UUID | None` because an admin principal
    # outside a tenant is a real shape; on a route whose session is tenant-scoped it
    # cannot be None, and saying so with a dependency beats saying so with a cast.
    tenant_id: UUID = Depends(tenant_of),
    principal: Principal = Depends(MEMBERSHIP_WRITE),
    x_confirm_action: ConfirmAction = None,
) -> InvitationCreatedOut:
    if payload.role == "owner":
        # An owner key outlives the session that issued it and survives a password reset,
        # so a session left open must not be enough to hand one out (D-730's ground).
        await code.require(x_confirm_action, invite_owner_confirmation(request, str(payload.email)))
    invitation_id = await members_service.send_team_invitation(
        session,
        tenant_id=tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        email=str(payload.email),
        role=payload.role,
    )
    await write_audit(
        session,
        action=f"member.invited:{payload.role}",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="invitation",
        object_id=str(invitation_id),
        ip=client_request_ip(request),
    )
    row = (
        await session.execute(
            text("SELECT email, created_at, expires_at FROM invitations WHERE id = :i"),
            {"i": invitation_id},
        )
    ).one()
    return InvitationCreatedOut(
        id=invitation_id,
        email=str(row[0]),
        role=payload.role,
        invited_at=row[1],
        expires_at=row[2],
        delivery="queued",
    )


@router.get(
    "/invitations",
    response_model=list[InvitationOut],
    openapi_extra=permission_meta("org:read"),
    summary="Invitations that can still be redeemed",
)
async def list_invitations(
    session: Session,
    # Bounded for the reason `list_members` is, with one more: an unused invitation is a
    # row the CALLER mints, so the length of this list is caller-controlled.
    limit: int = Query(200, ge=1, le=200),
    _: Principal = Depends(requires("org:read")),
) -> list[InvitationOut]:
    """`org:read`, deliberately. Who currently holds a key to this account is part of
    "who has access", which is the question a support session exists to answer; the
    authority to hand one out is the separate thing, and it is `org:manage` above."""
    return [
        InvitationOut(
            id=row.id,
            email=row.email,
            role=row.role,
            invited_at=row.invited_at,
            expires_at=row.expires_at,
        )
        for row in await members_service.list_pending_invitations(session, limit=limit)
    ]


@router.delete(
    "/invitations/{invitation_id}",
    response_model=InvitationOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Revoke an unused invitation (owner only)",
)
async def revoke_invitation(
    invitation_id: UUID,
    session: Session,
    request: Request,
    principal: Principal = Depends(MEMBERSHIP_WRITE),
) -> InvitationOut:
    # Read before the delete: the response has to name what was revoked, and after the
    # DELETE the row is gone. Same transaction, so a failed delete returns nothing.
    row = (
        await session.execute(
            text("SELECT email, role, created_at, expires_at FROM invitations WHERE id = :i"),
            {"i": invitation_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Invitation")
    await members_service.revoke_invitation(session, invitation_id)
    await write_audit(
        session,
        action=f"member.invitation_revoked:{row[1]}",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="invitation",
        object_id=str(invitation_id),
        ip=client_request_ip(request),
    )
    return InvitationOut(
        id=invitation_id,
        email=str(row[0]),
        role=str(row[1]),
        invited_at=row[2],
        expires_at=row[3],
    )


class ResentInvitationOut(BaseModel):
    """What a resend did. The token is not here, for `invite_member`'s reason (D-198)."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    email: str
    role: str
    expires_at: datetime
    last_sent_at: datetime
    send_count: int
    delivery: Literal["queued"]


@router.post(
    "/invitations/{invitation_id}/resend",
    response_model=ResentInvitationOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Send a pending invitation again (owner only)",
    description=(
        "Mails the invitation again to the address it already has. The link in the "
        "earlier email stops working and the 72-hour clock restarts. Limited to one send "
        "every two minutes and ten sends in all; past that, revoke it and invite again. "
        "404 if it has been accepted, revoked or has expired."
    ),
)
async def resend_invitation(
    invitation_id: UUID,
    session: Session,
    request: Request,
    principal: Principal = Depends(MEMBERSHIP_WRITE),
) -> ResentInvitationOut:
    resent = await members_service.resend_and_mail_invitation(
        session, actor_role=principal.role, invitation_id=invitation_id
    )
    await write_audit(
        session,
        action=f"member.invitation_resent:{resent.role}",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="invitation",
        object_id=str(invitation_id),
        ip=client_request_ip(request),
    )
    return ResentInvitationOut(
        id=resent.id,
        email=resent.email,
        role=resent.role,
        expires_at=resent.expires_at,
        last_sent_at=resent.last_sent_at,
        send_count=resent.send_count,
        delivery="queued",
    )


@router.patch(
    "/members/{user_id}",
    response_model=MemberOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Change a colleague's role (owner only)",
)
async def set_member_role(
    user_id: UUID,
    payload: MemberRoleIn,
    session: Session,
    request: Request,
    code: ClientActionCode,
    principal: Principal = Depends(MEMBERSHIP_WRITE),
    x_confirm_action: ConfirmAction = None,
) -> MemberOut:
    if payload.role == "owner" and payload.expected_role != "owner":
        await code.require(x_confirm_action, promote_owner_confirmation(request, user_id))
    previous = await members_service.change_member_role(
        session,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        target_user_id=user_id,
        new_role=payload.role,
        expected_role=payload.expected_role,
    )
    if previous != payload.role:
        await write_audit(
            session,
            action=f"member.role_changed:{previous}->{payload.role}",
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="membership",
            # The TARGET's `users.id`. `users` rows outlive memberships, so this stays
            # resolvable after the person is removed — which is exactly the case a
            # reader asking "why did they have access?" is asking about.
            object_id=str(user_id),
            ip=client_request_ip(request),
        )
    name = (
        await session.execute(
            text(
                "SELECT u.name FROM memberships m JOIN users u ON u.id = m.user_id "
                "WHERE m.user_id = :u"
            ),
            {"u": user_id},
        )
    ).scalar()
    return MemberOut(id=user_id, name=name, role=payload.role)


@router.delete(
    "/members/{user_id}",
    response_model=MemberRemovedOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Remove a colleague from this account (owner only)",
)
async def remove_member(
    user_id: UUID,
    session: Session,
    request: Request,
    principal: Principal = Depends(MEMBERSHIP_WRITE),
) -> MemberRemovedOut:
    previous, still_assigned = await members_service.remove_member(
        session, actor_user_id=principal.user_id, target_user_id=user_id
    )
    await write_audit(
        session,
        # The role they HELD when access was taken away — the fact a later reader needs,
        # and the one the deleted row can no longer supply.
        action=f"member.removed:{previous}",
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="membership",
        object_id=str(user_id),
        ip=client_request_ip(request),
    )
    return MemberRemovedOut(
        user_id=user_id, previous_role=previous, leads_still_assigned=still_assigned
    )


# THE CLERK-ERA INVITATION-ACCEPT ENDPOINT WAS HERE, AND IT IS GONE (D-177).
#
# `POST /v1/invitations/accept` took a token from an already-signed-in caller, compared
# the invitation's address against the `users` row Clerk had mirrored, and created the
# membership. It was correct for the world it was written in and it is a SECOND way to do
# one thing in this one: `POST /v1/auth/client/invitations/accept` takes `{token,
# password, name}`, creates the `users` row, sets the password, burns the invitation
# through the same `admin_service.accept_invitation` this route called, and issues a
# session — one call where there used to be a vendor sign-up followed by this.
#
# It is also strictly stronger, which is why the collapse loses nothing. The address comes
# from the INVITATION rather than from whatever address the caller had signed in with, so
# `invitation_wrong_recipient` — the refusal an honest invitee met when their vendor
# account used their other address — cannot arise. There is no comparison left to get
# wrong, and the recipient binding this route argued for is now structural.
#
# `admin_service.accept_invitation` and its CAS on `used_at` are untouched and still the
# only burner; `tests/member_invitations_test.py` drives them through the surviving route.

__all__ = ["MemberOut", "router"]
