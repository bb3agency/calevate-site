"""Credit a partner its referral reward (D-1055).

Promised by `billing/referrals.owe_referral_reward` in the transaction that credited the
referred account's first payment. One run:

1. Read the reward the founder set. Unset: raise `partner_reward_unpriced` with both account
   ids and the reference to grant under, and stop. Nothing is credited without a figure.
2. Credit it to the partner's wallet as a grant, through `credit_routes.record_grant` in the
   partner's own tenant session, under `referral-<referred account id>`. A replay finds the
   entry and credits nothing; an operator who granted by hand under that reference (for any
   amount) has already paid it, and the run stops there.

A partner account that has since closed is not credited (`partner_reward_partner_gone`).
Nothing is logged but ids (hard rule 6).
"""

from __future__ import annotations

from typing import Any, Final
from uuid import UUID

from arq import Retry
from calevate_shared.backoff import ladder_delay_s
from sqlalchemy import text

from apps.api.billing.credit_routes import record_grant
from apps.api.billing.referrals import (
    REFERRAL_REWARD_JOB,
    REWARD_REASON,
    published_reward_inr,
    reward_reference,
)
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.db.session import tenant_session

log = get_logger(__name__)

JOB_NAME: Final = REFERRAL_REWARD_JOB
_RETRY_S: Final = (60.0, 300.0)


async def credit_referral_reward(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Retried: arq drops a job that raises anything but `Retry`, and the promise of this
    reward is already spent from the outbox. A second run credits nothing twice."""
    try:
        return await _credit(payload)
    except Exception as exc:
        attempt = job_try(ctx)
        if attempt >= WORKER_MAX_TRIES:
            raise
        log.warning("partner_reward_retry", extra={"error": type(exc).__name__})
        raise Retry(defer=ladder_delay_s(_RETRY_S, attempt)) from exc


async def _credit(payload: dict[str, Any]) -> str:
    referred = UUID(str(payload["referred_tenant_id"]))
    partner = UUID(str(payload["partner_tenant_id"]))
    reference = reward_reference(referred)
    amount = published_reward_inr()
    if amount is None:
        alert(
            "WORKER_TERMINAL",
            "partner_reward_unpriced",
            detail=(
                "A referred account made its first payment and no partner reward is set. "
                f"Grant it by hand on the partner's account under the reference {reference}."
            ),
            tenant_id=str(partner),
            referred_tenant_id=str(referred),
        )
        return "unpriced"
    async with tenant_session(partner) as session:
        open_account = (
            await session.execute(
                text(
                    "SELECT 1 FROM organizations WHERE id = :tid "
                    "AND closed_at IS NULL AND deleted_at IS NULL"
                ),
                {"tid": partner},
            )
        ).first()
        if open_account is None:
            alert(
                "WORKER_TERMINAL",
                "partner_reward_partner_gone",
                detail="The partner account is closed, so its referral reward was not credited.",
                tenant_id=str(partner),
                referred_tenant_id=str(referred),
            )
            return "partner_gone"
        try:
            granted = await record_grant(
                session,
                tenant_id=partner,
                amount=amount,
                grant_reference=reference,
                reason=REWARD_REASON,
                principal=None,
                ip=None,
            )
        except ProblemError as refused:
            if refused.code != "grant_reference_conflict":
                raise
            # An operator already granted this reward by hand, for another amount.
            log.info(
                "partner_reward_already_granted",
                extra={"tenant_id": str(partner), "referred_tenant_id": str(referred)},
            )
            return "already_granted"
    log.info(
        "partner_reward_credited",
        extra={
            "tenant_id": str(partner),
            "referred_tenant_id": str(referred),
            "recorded": granted.recorded,
        },
    )
    return "credited" if granted.recorded else "already_granted"


__all__ = ["JOB_NAME", "credit_referral_reward"]
