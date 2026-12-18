"""The client's business token: when Meta says it ends, and what happens when Meta refuses it
(D-784).

Embedded Signup hands us one token per client and no way to renew it: when it stops working,
only the owner going through Meta's window again (Reconnect) brings a new one
(`signup.connect`, which re-seals the same connection in place). So everything here exists to
make that moment visible before a caller is told "I've sent it on WhatsApp" and nothing goes:

* at connect, Meta's own reading of the token (`graph.token_info`) is stored, and when it states
  an expiry the check job is queued (`workers/whatsapp_meta.check_whatsapp_token`), which asks
  the owner to reconnect `whatsapp_reconnect_warning_days` before it and marks the token
  invalid when the day passes;
* any refusal of the token by Meta (error 190 or HTTP 401 on any call, or the owner removing
  our app in Meta Business settings) marks it invalid at once.

An invalid token puts the account in `needs_attention`; the owner's screen shows Reconnect.
Ids only in logs and alarms (hard rule 6).
"""

from __future__ import annotations

from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.reliability.service import enqueue_outbox_once

log = get_logger(__name__)

#: `workers/whatsapp_meta.check_whatsapp_token`.
TOKEN_CHECK_JOB: Final = "check_whatsapp_token"
#: The `setup_error` an invalid token leaves, so the screen and the operator read one cause.
TOKEN_INVALID_ERROR: Final = "whatsapp_token_invalid"


async def record_token_info(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    account_id: UUID,
    expires_at: datetime | None,
) -> None:
    """Store Meta's stated expiry, and queue the check that warns before it."""
    await session.execute(
        text(
            "UPDATE whatsapp_accounts SET token_expires_at = :exp, token_checked_at = now(), "
            "updated_at = now() WHERE id = :id"
        ),
        {"id": account_id, "exp": expires_at},
    )
    if expires_at is None:
        return
    await enqueue_outbox_once(
        session,
        job=TOKEN_CHECK_JOB,
        payload={"tenant_id": str(tenant_id), "account_id": str(account_id)},
        # One check per stated expiry: a reconnect that brings a new date queues its own.
        dedupe_key=f"whatsapp-token:{account_id}:{int(expires_at.timestamp())}",
    )


async def mark_token_invalid(session: AsyncSession, *, account_id: UUID, cause: str) -> bool:
    """Meta refused the token. True when this call is the one that noticed."""
    result = await session.execute(
        text(
            "UPDATE whatsapp_accounts SET token_invalid_at = now(), status = 'needs_attention', "
            "setup_error = :err, updated_at = now() "
            "WHERE id = :id AND status <> 'disconnected' AND token_invalid_at IS NULL "
            "RETURNING tenant_id"
        ),
        {"id": account_id, "err": TOKEN_INVALID_ERROR},
    )
    row = result.first()
    if row is None:
        return False
    log.warning("whatsapp_token_invalid", extra={"account_id": str(account_id), "cause": cause})
    alert(
        "WORKER_DELIVERY",
        "whatsapp_token_invalid",
        detail=(
            "Meta no longer accepts a client's WhatsApp key; nothing sends from that number "
            "until the owner presses Reconnect WhatsApp"
        ),
        tenant_id=str(row[0]),
        account_id=str(account_id),
        cause=cause,
    )
    return True


async def mark_token_invalid_for_credential(
    session: AsyncSession, *, credential_id: UUID, cause: str
) -> bool:
    """`mark_token_invalid` for the account a sending credential belongs to. A key pasted by
    hand has no account, and nothing is marked."""
    account_id = (
        await session.execute(
            text(
                "SELECT id FROM whatsapp_accounts WHERE credential_id = :c "
                "AND status <> 'disconnected'"
            ),
            {"c": credential_id},
        )
    ).scalar_one_or_none()
    if account_id is None:
        return False
    return await mark_token_invalid(session, account_id=UUID(str(account_id)), cause=cause)


__all__ = [
    "TOKEN_CHECK_JOB",
    "TOKEN_INVALID_ERROR",
    "mark_token_invalid",
    "mark_token_invalid_for_credential",
    "record_token_info",
]
