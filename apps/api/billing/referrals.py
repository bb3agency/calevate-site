"""The partner programme: partner links, signup attribution and the referral reward (D-1055).

An account's owner asks for a partner link; it carries a code minted once
(`ensure_partner_code`). A business that signs up with that code is attributed to the
partner in its birth transaction (`resolve_partner_code`, then `attribute_referral`). When
the referred account makes its FIRST payment (`first_payment.on_payment_credited`, the one
hook every payment path calls) the partner is owed a reward, promised through the outbox in
that transaction (`owe_referral_reward`). `apps/workers/referral_rewards` pays it.

The reward is CALLING CREDIT, never cash: a grant on the partner's own wallet through
`credit_routes.record_grant`, so it is spent at the list rates, shown apart from paid credit,
audited and told to the partner and to every super admin exactly as an operator's grant is
(D-890). Its ledger reference is `referral-<referred account id>`, so one referred account
can pay one reward however often the job runs; `first_payment._claim` already makes the
first payment happen once per account.

The amount is the founder's (`Settings.partner_referral_reward_inr`) and has no default.
Unset, nothing is credited and `partner_reward_unpriced` asks an operator to grant it by hand
under the same reference, so a later automatic run cannot pay it twice.

What does not count: a complimentary conversion or an operator's conversion is not a payment
(`first_payment` module docstring), and an account cannot refer itself or an account its
signing-up person already belongs to.
"""

from __future__ import annotations

import secrets
from decimal import Decimal
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.reliability.service import enqueue_outbox_once

log = get_logger(__name__)

#: The ARQ name of `workers/referral_rewards.credit_referral_reward`.
REFERRAL_REWARD_JOB: Final = "credit_referral_reward"

#: Ten characters with no 0/o, 1/l or i, so a code read aloud or copied by hand survives.
#: Within the `ck_organizations_partner_code_shape` alphabet (`[a-z2-9]`).
CODE_ALPHABET: Final = "abcdefghjkmnpqrstuvwxyz23456789"
CODE_LENGTH: Final = 10

#: The words on the partner's ledger row and in the notice it receives.
REWARD_REASON: Final = "Partner referral reward"

_FIELD: Final = "partner_code"


def reward_reference(referred_tenant_id: UUID) -> str:
    """The grant reference for one referred account's reward: its idempotency key."""
    return f"referral-{referred_tenant_id}"


def published_reward_inr() -> Decimal | None:
    """The reward as the founder set it, or None while it is being decided."""
    return get_settings().partner_referral_reward_inr


def _mint() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normalise_code(raw: str) -> str:
    """What a person typed or a link carried, as stored: trimmed and lower case."""
    return raw.strip().lower()


async def read_partner_code(session: AsyncSession, *, tenant_id: UUID) -> str | None:
    """This account's code, or None if its owner has not asked for a link."""
    row = (
        await session.execute(
            text("SELECT partner_code FROM organizations WHERE id = :tid"), {"tid": tenant_id}
        )
    ).first()
    return None if row is None else row.partner_code


async def ensure_partner_code(session: AsyncSession, *, tenant_id: UUID) -> tuple[str, bool]:
    """This account's code, minted on first ask. Returns (code, minted now).

    `WHERE partner_code IS NULL` makes two concurrent first asks converge on one code: the
    loser's update matches nothing and it reads the winner's. A collision with another
    account's code fails the unique constraint, which a savepoint turns into another draw;
    at 31^10 codes the second draw is a formality.
    """
    for _ in range(5):
        candidate = _mint()
        try:
            async with session.begin_nested():
                minted = (
                    await session.execute(
                        text(
                            "UPDATE organizations SET partner_code = :code, updated_at = now() "
                            "WHERE id = :tid AND partner_code IS NULL RETURNING partner_code"
                        ),
                        {"code": candidate, "tid": tenant_id},
                    )
                ).first()
        except IntegrityError as exc:  # the unique index: another account holds this code
            if "uq_organizations_partner_code" not in str(exc.orig):
                raise
            continue
        if minted is not None:
            log.info("partner_code_minted", extra={"tenant_id": str(tenant_id)})
            return str(minted.partner_code), True
        existing = await read_partner_code(session, tenant_id=tenant_id)
        if existing is not None:
            return existing, False
    raise RuntimeError("could not mint a partner code that no other account holds")


def _unknown(code: str) -> ProblemError:
    return ProblemError(
        kind="validation",
        code="partner_code_unknown",
        title="That partner code is not recognised",
        detail=f"No partner uses the code {code}.",
        fields=[
            {
                "field": _FIELD,
                "rule": "exists",
                "message": "Not recognised. Check the code, or leave it empty.",
            }
        ],
        remediation="Copy the code from your partner's link again, or leave the field empty.",
    )


async def resolve_partner_code(
    directory: AsyncSession, *, raw: str | None, user_id: UUID
) -> UUID | None:
    """The account a signup's partner code names, or None when none was given.

    `directory` is an `admin_session`: the code names ANOTHER account, which RLS would hide.
    It returns only the id, which the signup writes onto the new account and never shows.
    A code of the person's own account is refused: a business does not refer itself.
    """
    if raw is None or not raw.strip():
        return None
    code = normalise_code(raw)
    if len(code) != CODE_LENGTH or any(ch not in CODE_ALPHABET for ch in code):
        raise _unknown(code[:24])
    row = (
        await directory.execute(
            text(
                "SELECT o.id FROM organizations o WHERE o.partner_code = :code "
                "AND o.closed_at IS NULL AND o.deleted_at IS NULL"
            ),
            {"code": code},
        )
    ).first()
    if row is None:
        raise _unknown(code)
    partner = UUID(str(row.id))
    # Memberships are the partner's own rows, so they are read under its RLS, not the
    # directory's.
    async with tenant_session(partner) as scoped:
        own = (
            await scoped.execute(
                text("SELECT 1 FROM memberships WHERE tenant_id = :tid AND user_id = :uid"),
                {"tid": partner, "uid": user_id},
            )
        ).first()
    if own is not None:
        raise ProblemError(
            kind="validation",
            code="partner_code_own_account",
            title="That is your own partner code",
            detail="A partner code counts for a business someone else runs.",
            fields=[
                {
                    "field": _FIELD,
                    "rule": "not_own",
                    "message": "This is your own account's code. Leave it empty.",
                }
            ],
        )
    return partner


async def attribute_referral(
    session: AsyncSession, *, tenant_id: UUID, referred_by: UUID | None
) -> None:
    """Record the partner on the new account, in its birth transaction. Once: nothing else
    writes the column."""
    if referred_by is None:
        return
    await session.execute(
        text(
            "UPDATE organizations SET referred_by_tenant_id = :partner "
            "WHERE id = :tid AND referred_by_tenant_id IS NULL"
        ),
        {"partner": referred_by, "tid": tenant_id},
    )
    log.info(
        "signup_referral_attributed",
        extra={"tenant_id": str(tenant_id), "partner_tenant_id": str(referred_by)},
    )


async def owe_referral_reward(session: AsyncSession, *, tenant_id: UUID) -> bool:
    """Promise the partner's reward for this account's first payment, in the payment's own
    transaction. True when one was owed. Call only after `first_payment._claim` stamped the
    account paid; the dedupe key makes a replay owe nothing more."""
    row = (
        await session.execute(
            text("SELECT referred_by_tenant_id FROM organizations WHERE id = :tid"),
            {"tid": tenant_id},
        )
    ).first()
    partner = None if row is None else row.referred_by_tenant_id
    if partner is None:
        return False
    await enqueue_outbox_once(
        session,
        job=REFERRAL_REWARD_JOB,
        payload={"referred_tenant_id": str(tenant_id), "partner_tenant_id": str(partner)},
        dedupe_key=f"referral:{tenant_id}",
    )
    return True


__all__ = [
    "CODE_ALPHABET",
    "CODE_LENGTH",
    "REFERRAL_REWARD_JOB",
    "REWARD_REASON",
    "attribute_referral",
    "ensure_partner_code",
    "normalise_code",
    "owe_referral_reward",
    "published_reward_inr",
    "read_partner_code",
    "resolve_partner_code",
    "reward_reference",
]
