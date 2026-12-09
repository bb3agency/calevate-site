"""`POST /v1/auth/signup` — the self-serve way in (D-34 motion 2, FLOWS §2 route 1).

Mounted under `/v1/auth` for two reasons that happen to agree: it is the sign-in
surface's sibling, and `/v1/auth/` is on `rbac.PUBLIC_PREFIXES` — which is the honest
classification, because **no permission can gate a caller who has no organization
yet**. The locks on this route are a verified first-party session with no membership
(`current_identity`) and the signup quota. Both are asserted in
`tests/self_serve_test.py`.

The business logic lives in `tenancy/signup.py`; this file is the boundary: shapes in,
shapes out, and the order the checks run in.

`public_router` serves `GET /v1/public/business-types`, the list every business-type picker
renders (signup, the admin console's new-client form and its type screens), so the web holds
no copy of it, and `GET /v1/public/signup-terms`, the agreements and pledge the signup form's
two ticks accept.

NOT mounted here — the integrator wires these routers into `main.py`.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal
from uuid import UUID

from calevate_shared import verticals
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field

from apps.api.admin.service import _free_slug_like as free_slug_like
from apps.api.admin.service import assert_slug_available
from apps.api.billing.referrals import resolve_partner_code
from apps.api.compliance.outbound_pledge import PLEDGE_TEXT, PLEDGE_TEXT_SHA256, PLEDGE_VERSION
from apps.api.core.auth import client_request_ip, current_identity
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.session import admin_session
from apps.api.legal import catalogue, statements
from apps.api.tenancy.signup import (
    SelfServeTier,
    SignupTerms,
    assert_email_verified,
    assert_signup_open,
    assert_signup_quota,
    assert_terms_complete,
    clean_business_name,
    create_self_serve_tenant,
    derive_slug,
)

log = get_logger(__name__)

router = APIRouter(prefix="/v1/auth", tags=["signup"])
# `/v1/public/` is the prefix the RBAC registry skips (`core/rbac.PUBLIC_PREFIXES`): signup
# renders the list before its caller has an organization.
public_router = APIRouter(prefix="/v1/public", tags=["public"])

#: The list changes only with a deploy, and is the same for every reader.
BUSINESS_TYPES_CACHE_CONTROL: Final = "public, max-age=300"

Identity = Annotated[UUID, Depends(current_identity)]


class BusinessTypeExamplesOut(BaseModel):
    """The placeholders the admin console shows while it creates an account of this type
    (`calevate_shared.verticals.EXAMPLE_KEYS`)."""

    model_config = ConfigDict(extra="forbid")

    org_name: str | None = None
    org_slug: str | None = None
    knowledge_title: str | None = None
    knowledge_answer: str | None = None
    extraction_reason: str | None = None
    script_brief: str | None = None
    extraction_label: str | None = None
    extraction_options: str | None = None
    end_call_rules: str | None = None
    lead_search: str | None = None
    booking_job_title: str | None = None
    booking_job_line: str | None = None


class BusinessTypeOptionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str
    label: str
    #: What choosing the type does: the details every lead of that business captures.
    hint: str
    #: Whether the type has its own starting lead details; without them a business's own
    #: are drafted by AI from its details, as `custom`'s are.
    has_standard_set: bool
    #: None for a type the file gives no examples, which shows the neutral ones.
    examples: BusinessTypeExamplesOut | None


class BusinessTypesOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Every type, in picker order; `custom` is the one for a business that fits none.
    choices: list[BusinessTypeOptionOut]
    custom: str


def business_types_out() -> BusinessTypesOut:
    return BusinessTypesOut(
        choices=[
            BusinessTypeOptionOut(
                value=row.key,
                label=row.label,
                hint=row.hint,
                has_standard_set=bool(row.fields),
                examples=BusinessTypeExamplesOut(**row.examples) if row.examples else None,
            )
            for row in verticals.all_types()
        ],
        custom=verticals.CUSTOM,
    )


@public_router.get(
    "/business-types",
    response_model=BusinessTypesOut,
    summary="Every business type a picker offers",
    description=(
        "The business types in picker order, each with its label, what choosing it does and "
        "the examples the admin console shows for it. The same list `POST /v1/auth/signup` "
        "and the admin account forms accept."
    ),
)
async def list_business_types(response: Response) -> BusinessTypesOut:
    response.headers["Cache-Control"] = BUSINESS_TYPES_CACHE_CONTROL
    return business_types_out()


class SignupDocumentOut(BaseModel):
    """One agreement the signup form asks for, at the version a signup must echo."""

    model_config = ConfigDict(extra="forbid")

    slug: str
    title: str
    #: Where to read it: the public `/legal/<slug>` page.
    href: str
    version: str


class SignupTermsOut(BaseModel):
    """What the signup form's two ticks agree to (D-855: two promises, two ticks).

    Every string is the server's, so the versions a signup echoes are the ones the person
    was shown, and a form left open across a publication is refused rather than recorded.
    """

    model_config = ConfigDict(extra="forbid")

    #: The agreements every publish, test call and dial needs, in catalogue order.
    documents: list[SignupDocumentOut]
    acceptance_statement: str
    acceptance_statement_version: str
    #: The no-cold-calls pledge (D-692), the same text the verify-business screen shows.
    pledge_version: int
    pledge_text: str
    pledge_text_sha256: str


#: Not cached: after a stale-version refusal the form reads this again, and a cached copy
#: would hand it back the versions that were just refused.
SIGNUP_TERMS_CACHE_CONTROL: Final = "no-store"


def signup_terms_out() -> SignupTermsOut:
    return SignupTermsOut(
        documents=[
            SignupDocumentOut(
                slug=spec.slug,
                title=spec.title,
                href=f"/legal/{spec.slug}",
                version=spec.current_version,
            )
            for spec in catalogue.DOCUMENTS
            if spec.slug in catalogue.ACCEPTABLE_SLUGS
        ],
        acceptance_statement=statements.statement_text(),
        acceptance_statement_version=statements.statement_version(),
        pledge_version=PLEDGE_VERSION,
        pledge_text=PLEDGE_TEXT,
        pledge_text_sha256=PLEDGE_TEXT_SHA256,
    )


@public_router.get(
    "/signup-terms",
    response_model=SignupTermsOut,
    summary="The agreements and the no-cold-calls pledge the signup form asks for",
    description=(
        "The four agreements with their current versions and the wording the owner agrees "
        "to, and the current no-cold-calls pledge. `POST /v1/auth/signup` records both "
        "against the new account's owner and refuses a version that is no longer current."
    ),
)
async def read_signup_terms(response: Response) -> SignupTermsOut:
    response.headers["Cache-Control"] = SIGNUP_TERMS_CACHE_CONTROL
    return signup_terms_out()


class SignupDocumentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=1, max_length=64)
    version: str = Field(min_length=1, max_length=64)


class SignupAgreementsIn(BaseModel):
    """The first tick: every agreement, at the version the form was served."""

    model_config = ConfigDict(extra="forbid")

    documents: list[SignupDocumentIn] = Field(min_length=1, max_length=8)
    statement_version: str = Field(min_length=1, max_length=64)


class SignupPledgeIn(BaseModel):
    """The second tick: the no-cold-calls pledge, as the form was served it."""

    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class SignupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    business_name: str = Field(min_length=2, max_length=120)
    # Optional: derived from the business name when absent. Validated for shape,
    # reserved-ness and collision server-side (there is no operator here to catch it),
    # and immutable once set.
    slug: str | None = Field(default=None, min_length=3, max_length=40)
    #: REQUIRED, with no default (D-722): the business says what it is.
    vertical_template: str = Field(max_length=40)
    billing_email: EmailStr | None = None
    # `managed` is deliberately not in this Literal: it is the invoiced motion, the one
    # with no wallet gate in front of it, and it is not self-assignable.
    plan_tier: SelfServeTier = "self_serve"
    #: The code from a partner's link, or typed in (D-1055). Optional: most businesses come
    #: without one. An unknown code is refused with a field message rather than dropped, so
    #: the person can correct it; their own account's code is refused too.
    partner_code: str | None = Field(default=None, max_length=24)
    #: REQUIRED, both: no account is made without its agreements and the pledge, each its
    #: own tick (D-855). The person signing up becomes the owner and is the accepter.
    agreements: SignupAgreementsIn
    pledge: SignupPledgeIn


class SignupOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID
    slug: str
    name: str
    plan_tier: str
    status: str
    role: str
    # What the account still needs before it can dial (R-11): credit, and a
    # KYC-verified number. Stated by the API so the UI does not have to encode the
    # compliance rules a second time.
    next_steps: list[str]


class SlugAvailabilityOut(BaseModel):
    """Whether a web address could be taken now. Says taken or free and nothing about who
    holds it; a free alternative comes with a taken one."""

    model_config = ConfigDict(extra="forbid")

    slug: str
    available: bool
    #: Why not: `invalid` (not 3-40 of a-z, 0-9 and -), `reserved` or `taken`.
    reason: Literal["invalid", "reserved", "taken"] | None = None
    #: The sentence to show beside the field.
    message: str | None = None
    #: A free address like it, offered for a taken one.
    suggestion: str | None = None


#: The refusals `assert_slug_available` raises, as this route's reasons.
_SLUG_REASONS: Final[dict[str, Literal["invalid", "reserved", "taken"]]] = {
    "invalid_slug": "invalid",
    "slug_reserved": "reserved",
    "slug_taken": "taken",
}


class SlugAvailabilityIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: In the body, never the URL: what a prospect types stays out of access logs, as the
    #: signup itself does.
    slug: str = Field(min_length=1, max_length=60)


@router.post(
    "/signup/slug-availability",
    response_model=SlugAvailabilityOut,
    summary="Whether a workspace web address is free, before signing up",
    description=(
        "For the signup form, as the address is typed: free, or taken / reserved / not a valid "
        "address, with the sentence to show and, for a taken one, a free address like it. "
        "Asked by a signed-in person with no workspace yet, rate-limited as sign-in is. A free "
        "answer is not a hold: `POST /v1/auth/signup` checks again and is the authority."
    ),
)
async def slug_availability(payload: SlugAvailabilityIn, user_id: Identity) -> SlugAvailabilityOut:
    del user_id  # the lock: a signed-in identity, so the check is not an open directory
    wanted = payload.slug.strip()
    async with admin_session() as session:
        try:
            await assert_slug_available(session, wanted)
        except ProblemError as refused:
            reason = _SLUG_REASONS.get(refused.code)
            if reason is None:
                raise
            return SlugAvailabilityOut(
                slug=wanted,
                available=False,
                reason=reason,
                message=_slug_message(refused),
                suggestion=await free_slug_like(session, wanted) if reason == "taken" else None,
            )
    return SlugAvailabilityOut(slug=wanted, available=True)


def _slug_message(refused: ProblemError) -> str | None:
    fields = refused.fields or []
    first = fields[0] if fields else None
    return str(first.get("message")) if isinstance(first, dict) and first.get("message") else None


@router.post(
    "/signup",
    response_model=SignupOut,
    status_code=201,
    summary="Create a self-serve tenant for the signed-in user (D-34, FLOWS §2)",
    description=(
        "The caller holds a first-party session and no organization yet. Creates the "
        "organization and its retention policies, makes the caller its owner and starts "
        "the free trial (test calls only until the first payment). No agent is made: the "
        "owner makes the first one (D-853). The agreements and the no-cold-calls pledge "
        "the form showed (`GET /v1/public/signup-terms`) are recorded in the same "
        "transaction, accepted by the new owner; a version that is no longer current is "
        "refused and no account is made."
    ),
)
async def signup(payload: SignupIn, request: Request, user_id: Identity) -> SignupOut:
    """Order matters: is signup open → is this caller within quota → is the request
    coherent → build the tenant.

    The quota is consumed before the DB work and after the cheap checks, so a malformed
    body is free and a refused slug is not (see `assert_signup_quota`).
    """
    await assert_signup_open()
    # THE CALLER'S ADDRESS, not the socket peer. Behind the edge the peer is nginx,
    # so the per-IP half of the quota was one bucket for the entire internet — a
    # 30/hour cap on the PLATFORM (see `assert_signup_quota`).
    caller_ip = client_request_ip(request)
    await assert_signup_quota(user_id=user_id, ip=caller_ip)
    # BEFORE any tenant is written, and before the body is looked at: an unproved
    # mailbox is a property of the CALLER, not of what they typed, so a caller who has
    # to go and confirm their address should not first be told their slug is taken.
    await assert_email_verified(user_id)

    # `custom` is a business that fits none of the templates; it starts with the core lead
    # details only and its own are drafted once from its business details
    # (`agents/lead_fields`), as the operator wizard does.
    if not verticals.is_known(payload.vertical_template):
        # A value from outside the list is a client bug or a probe, not a business type;
        # refusing it beats silently seating the business on the neutral set.
        raise ProblemError(
            kind="validation",
            code="unknown_vertical_template",
            title="Unknown business type",
            detail="That business type is not one we have a template for.",
            fields=[
                {
                    "field": "vertical_template",
                    "rule": "enum",
                    "message": f"one of: {', '.join(sorted(verticals.all_keys()))}",
                }
            ],
        )

    terms = SignupTerms(
        documents=tuple((doc.slug, doc.version) for doc in payload.agreements.documents),
        statement_version=payload.agreements.statement_version,
        pledge_version=payload.pledge.version,
        pledge_text_sha256=payload.pledge.text_sha256,
    )
    assert_terms_complete(terms)

    # Cleaned BEFORE the slug is derived from it, so the derivation and the stored name
    # see the same string — a name whose only content is spacing or invisible characters
    # is refused here rather than becoming a workspace nobody can name.
    business_name = clean_business_name(payload.business_name)
    slug = payload.slug or derive_slug(business_name)
    async with admin_session() as directory:
        referred_by = await resolve_partner_code(
            directory, raw=payload.partner_code, user_id=user_id
        )
    created = await create_self_serve_tenant(
        user_id=user_id,
        name=business_name,
        slug=slug,
        vertical_template=payload.vertical_template,
        billing_email=str(payload.billing_email) if payload.billing_email else None,
        plan_tier=payload.plan_tier,
        ip=caller_ip,
        referred_by=referred_by,
        terms=terms,
    )

    return SignupOut(
        tenant_id=created["id"],
        slug=created["slug"],
        name=business_name,
        plan_tier=created["plan_tier"],
        status=created["status"],
        role=created["role"],
        next_steps=[
            "Your free trial has started: meet your first agent. Tell it its job in your own "
            "words, and it rings your phone so you hear it.",
            "When you are ready to go live, add credit. Then verify your business and "
            "choose your phone number.",
        ],
    )


__all__ = ["public_router", "router"]
