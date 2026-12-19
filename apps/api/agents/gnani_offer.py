"""What is still to do before clients can be given Gnani's voices, and the switch's own gate.

The switch is `Settings.gnani_voices_enabled`. Five things come first, and saving it on is refused
while one is missing, because each failure is one nobody would see on a screen: without the key or a
voice nothing is offered; without a price a call is costed wrong (hard rule 7); and without the
clients having been told, a company they never heard of is sent what their agents say (DPA clause
5). Switching it off is never refused.

`Settings.gnani_test_tenant_ids` names accounts that may use the voices first, so that they can be
judged on a phone. It asks for the same four things and not for the clients having been told:
only our own accounts, or ones that agreed, may be named.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.hosted_voices import is_gnani_voice, list_hosted_voices
from apps.api.billing.cost_attestations import GNANI_VOICE_SUBJECT, attested_cost
from apps.api.billing.engine_minutes import (
    attested_rate_keys,
    clear_rate_key,
    own_voice_rate_key,
)
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session
from apps.api.engine.gnani_voices import gnani_test_accounts

#: The one engine that speaks them (`hosted_voices.speaks_here`).
_ENGINE = "pipecat"


@dataclass(frozen=True, slots=True)
class GnaniReadiness:
    enabled: bool
    key_saved: bool
    price_inr_per_kchar: Decimal | None
    #: The Clear minute, which a call in the stand-in's voice costs, and the minute without a
    #: voice, which a call in Gnani's does.
    minutes_attested: bool
    voices_on: int
    disclosed: bool

    @property
    def missing(self) -> list[str]:
        """What an operator still has to do before every client may have them, in order."""
        told = "Tell clients about Gnani, then record it in Platform configuration."
        return [*self.missing_to_test, *([] if self.disclosed else [told])]

    @property
    def missing_to_test(self) -> list[str]:
        """What an operator still has to do before an account they name may, in order."""
        steps = [
            (self.key_saved, "Save the Gnani API key."),
            (self.price_inr_per_kchar is not None, "Attest what Gnani's voice costs."),
            (self.minutes_attested, "Attest the Clear and the Studio minute of our own call loop."),
            (self.voices_on > 0, "Add a Gnani voice and switch it on."),
        ]
        return [step for done, step in steps if not done]

    @property
    def ready(self) -> bool:
        return not self.missing


async def gnani_readiness(session: AsyncSession) -> GnaniReadiness:
    settings = get_settings()
    now = datetime.now(UTC)
    price = await attested_cost(session, subject=GNANI_VOICE_SUBJECT, at=now)
    attested = await attested_rate_keys(session, engine=_ENGINE, at=now)
    rows = await list_hosted_voices(session)
    return GnaniReadiness(
        enabled=settings.gnani_voices_enabled,
        key_saved=bool((settings.gnani_api_key or "").strip()),
        price_inr_per_kchar=None if price is None else price.value,
        minutes_attested={clear_rate_key(_ENGINE), own_voice_rate_key(_ENGINE)} <= attested,
        voices_on=sum(
            is_gnani_voice(row.voice_id) and row.state == "enabled" and row.withdrawn_at is None
            for row in rows
        ),
        disclosed=settings.gnani_disclosed,
    )


def _not_ready(missing: list[str], what: str) -> ProblemError:
    return ProblemError.business_rule("gnani_voices_not_ready", what, remediation=" ".join(missing))


async def _accounts(wanted: set[UUID]) -> dict[UUID, str]:
    async with admin_session() as directory:
        rows = await directory.execute(
            text("SELECT id, name FROM organizations WHERE id = ANY(:ids) AND deleted_at IS NULL"),
            {"ids": list(wanted)},
        )
        return {row[0]: str(row[1]) for row in rows.all()}


async def named_test_accounts() -> list[tuple[UUID, str]]:
    """The accounts named for testing, by name. One closed since is left out."""
    named = gnani_test_accounts()
    found = await _accounts(set(named)) if named else {}
    return sorted(found.items(), key=lambda row: row[1].lower())


async def assert_gnani_may_be_tested(session: AsyncSession, stored: object) -> None:
    """Refuse naming an account that is not a client's, or one more before its calls could be
    spoken and costed. Taking accounts off is never refused."""
    entries = [part.strip() for part in str(stored or "").split(",") if part.strip()]
    try:
        wanted = {UUID(entry) for entry in entries}
    except ValueError:
        wanted = None
    added = wanted - gnani_test_accounts() if wanted is not None else set()
    if wanted is None or added - (await _accounts(added)).keys():
        raise ProblemError.business_rule(
            "gnani_test_account_unknown",
            "One of these is not a client account.",
            remediation="Pick the accounts by name on the Gnani card of the Voices page.",
        )
    missing = (await gnani_readiness(session)).missing_to_test if added else []
    if missing:
        raise _not_ready(missing, "Gnani voices cannot be tested yet.")


async def assert_gnani_may_switch_on(session: AsyncSession, stored: object) -> None:
    if stored is not True:
        return
    missing = (await gnani_readiness(session)).missing
    if missing:
        raise _not_ready(missing, "Gnani voices cannot be switched on yet.")


__all__ = [
    "GnaniReadiness",
    "assert_gnani_may_be_tested",
    "assert_gnani_may_switch_on",
    "gnani_readiness",
    "named_test_accounts",
]
