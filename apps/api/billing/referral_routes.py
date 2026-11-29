"""The partner programme's routes (D-1055): the owner's partner link, and the public terms.

- `GET /v1/billing/partner-link` (`billing:read`): this account's link, or none yet, and the
  published reward.
- `POST /v1/billing/partner-link` (`org:manage`): mint the link on first ask. Safe to repeat;
  the second call returns the same code.
- `GET /v1/public/partner-terms`: the reward amount, or null while the founder has not set
  it, for the public `/partners` page. Identical for everyone.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.referrals import (
    ensure_partner_code,
    published_reward_inr,
    read_partner_code,
)
from apps.api.billing.service import to_paise
from apps.api.billing.topup_band import topup_min_inr
from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import db
from apps.api.core.rbac import permission_meta
from apps.api.core.schemas import Strict

router = APIRouter(prefix="/v1/billing/partner-link", tags=["billing"])
public_router = APIRouter(prefix="/v1/public", tags=["public"])

Session = Annotated[AsyncSession, Depends(db)]
LinkReader = Annotated[Principal, Depends(requires("billing:read", realm="client"))]
LinkMaker = Annotated[Principal, Depends(requires("org:manage", realm="client"))]

#: The page that reads this is server-rendered and the body changes only when an operator
#: saves the setting, so a minute of shared cache costs a minute of staleness at most.
PARTNER_TERMS_CACHE_CONTROL: Final = "public, max-age=60"


class PartnerTermsOut(Strict):
    """What the public partner page may print. Money as exact decimal strings (hard rule 7).

    `reward_inr` is null until the founder sets it; the page then says rewards are being
    finalised and shows no figure."""

    reward_inr: str | None
    #: The smallest top-up there is; a first payment of at least this earns the reward.
    min_first_payment_inr: str


class PartnerLinkOut(Strict):
    #: Null until the owner asks for a link.
    code: str | None
    reward_inr: str | None


def _reward() -> str | None:
    reward = published_reward_inr()
    return None if reward is None else str(to_paise(reward))


@public_router.get(
    "/partner-terms",
    response_model=PartnerTermsOut,
    summary="The partner programme's reward, for the public partner page",
    description=(
        "Unauthenticated and identical for everyone: the reward a partner receives as calling "
        "credit when a business it referred first pays, or null while it is being decided, and "
        "the smallest first payment that counts. Nothing about the caller is read or returned."
    ),
)
async def read_partner_terms(response: Response) -> PartnerTermsOut:
    response.headers["Cache-Control"] = PARTNER_TERMS_CACHE_CONTROL
    return PartnerTermsOut(
        reward_inr=_reward(), min_first_payment_inr=str(to_paise(topup_min_inr()))
    )


@router.get(
    "",
    response_model=PartnerLinkOut,
    openapi_extra=permission_meta("billing:read"),
    summary="This account's partner link code, if its owner has made one",
    description="The code in the partner link, or null, and the reward as published.",
)
async def get_partner_link(session: Session, principal: LinkReader) -> PartnerLinkOut:
    assert principal.tenant_id is not None
    code = await read_partner_code(session, tenant_id=principal.tenant_id)
    return PartnerLinkOut(code=code, reward_inr=_reward())


@router.post(
    "",
    response_model=PartnerLinkOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Make this account's partner link. Safe to repeat: the code never changes",
    description=(
        "Mints the account's partner code on the first call and returns it on every later one. "
        "Requires `org:manage`."
    ),
)
async def make_partner_link(
    session: Session, request: Request, principal: LinkMaker
) -> PartnerLinkOut:
    assert principal.tenant_id is not None
    code, minted = await ensure_partner_code(session, tenant_id=principal.tenant_id)
    if minted:
        await write_audit(
            session,
            action="partner.link_made",
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="organizations",
            object_id=str(principal.tenant_id),
            ip=client_request_ip(request),
        )
    return PartnerLinkOut(code=code, reward_inr=_reward())


__all__ = ["PartnerLinkOut", "PartnerTermsOut", "public_router", "router"]
