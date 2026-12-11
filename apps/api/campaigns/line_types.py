"""What kind of line each campaign number is, once the phone company has said (WP3).

`campaign_contacts` has no column for it, and this lane adds no migration, so a line type
lives in Redis: one key per (tenant, number), under a keyed pseudonym of the number rather than
the number itself, expiring after `Settings.plivo_lookup_keep_days`. The tenant is inside the
MAC, so one person on two clients' lists is two unrelated keys (`compliance/caller_ref` argues
the same construction). A lost Redis costs a second lookup, never a wrong answer.

The lookup itself is `apps/workers/plivo_reads.look_up_campaign_lines`; this module holds what
the campaign screens and that job share: the cache, the switch, and the stand-down.

THE STAND-DOWN. When Lookup refuses (an India account it does not serve, a number type it does
not cover), the job must stop spending and say so once. Turning the console switch off needs an
operator identity this job does not have (`platform_settings.updated_by`), so the job records
the switch's stored revision instead, and the switch counts as off while that revision is the
one in force. Switching it off and on again writes a new revision, which re-arms it.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Sequence
from typing import Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.authn.hashing import derived_ring
from apps.api.core.errors import ProblemError
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.ops.config_service import current_revision
from apps.api.reliability.service import enqueue_outbox

#: HKDF `info` of the key the number pseudonyms are MACed under (RFC 5869 §3.2 separation).
LINE_TYPE_INFO: Final = b"calevate/number-line-type/v1"
_KEY_PREFIX: Final = "calevate:line_type"
#: The switch revision a refusal stood the lookup down at.
STOOD_DOWN_KEY: Final = "calevate:plivo_lookup:stood_down"
SWITCH: Final = "plivo_lookup_on"
#: Plivo's word for a landline (`carrier.type`).
LANDLINE: Final = "fixed"
#: The worker job that looks a campaign's numbers up (`apps/workers/plivo_reads`).
LOOKUP_JOB: Final = "look_up_campaign_lines"


def _ref(tenant_id: UUID, phone_e164: str) -> str:
    key = derived_ring(LINE_TYPE_INFO)[0]
    message = b"\x00".join((str(tenant_id).encode(), phone_e164.encode()))
    return hmac.new(key, message, hashlib.sha256).hexdigest()[:32]


def cache_key(tenant_id: UUID, phone_e164: str) -> str:
    return f"{_KEY_PREFIX}:{tenant_id}:{_ref(tenant_id, phone_e164)}"


async def known_types(tenant_id: UUID, phones: Sequence[str]) -> dict[str, str]:
    """The line type held for each of `phones` that has one."""
    if not phones:
        return {}
    held = await get_redis().mget([cache_key(tenant_id, phone) for phone in phones])
    return {phone: str(kind) for phone, kind in zip(phones, held, strict=True) if kind}


async def remember(tenant_id: UUID, phone_e164: str, line_type: str) -> None:
    days = get_settings().plivo_lookup_keep_days
    await get_redis().set(cache_key(tenant_id, phone_e164), line_type, ex=days * 86400)


async def lookup_switched_on(session: AsyncSession) -> bool:
    """The console switch is on and no refusal has stood it down since it was last saved."""
    if not get_settings().plivo_lookup_on:
        return False
    stood_down = await get_redis().get(STOOD_DOWN_KEY)
    return stood_down is None or stood_down != str(await current_revision(session, SWITCH))


async def stand_down(session: AsyncSession) -> bool:
    """Stand the lookup down at the switch's current revision. True the first time for that
    revision, so its alarm is raised once."""
    revision = str(await current_revision(session, SWITCH))
    before = await get_redis().set(STOOD_DOWN_KEY, revision, get=True)
    return bool(before != revision)


async def queue_lookup(session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID) -> bool:
    """Queue this campaign's lookup in the upload's own transaction, while the switch is on.
    The job re-checks the stand-down, which needs a read this request need not pay for."""
    if not get_settings().plivo_lookup_on:
        return False
    await enqueue_outbox(
        session,
        job=LOOKUP_JOB,
        payload={"tenant_id": str(tenant_id), "campaign_id": str(campaign_id)},
    )
    return True


async def campaign_numbers(session: AsyncSession, campaign_id: UUID) -> list[str]:
    """The numbers this campaign would call (nobody the owner left out). RLS scopes it."""
    rows = await session.execute(
        text(
            "SELECT phone_e164 FROM campaign_contacts WHERE campaign_id = :cid "
            "AND left_out IS NULL ORDER BY created_at, id"
        ),
        {"cid": campaign_id},
    )
    return [str(row[0]) for row in rows]


async def campaign_landlines(
    session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID
) -> tuple[list[str], int, int]:
    """(the landline numbers on the campaign, how many numbers were checked, how many there are)."""
    found = await session.execute(
        text("SELECT 1 FROM campaigns WHERE id = :cid"), {"cid": campaign_id}
    )
    if found.scalar() is None:
        raise ProblemError.not_found("Campaign")
    phones = await campaign_numbers(session, campaign_id)
    known = await known_types(tenant_id, phones)
    landlines = [phone for phone in phones if known.get(phone) == LANDLINE]
    return landlines, len(known), len(phones)


__all__ = [
    "LANDLINE",
    "LINE_TYPE_INFO",
    "LOOKUP_JOB",
    "STOOD_DOWN_KEY",
    "SWITCH",
    "cache_key",
    "campaign_landlines",
    "campaign_numbers",
    "known_types",
    "lookup_switched_on",
    "queue_lookup",
    "remember",
    "stand_down",
]
