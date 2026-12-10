"""Studio voices: our Cartesia key, installed where Studio calls run (D-687, D-1097).

On Bolna and on our own call loop every call carries our keys, so holding the Cartesia key in
the console and, on Bolna, installed in our Bolna account (`workers/bolna_keys`) is the whole
set-up; the picker offers Studio once the voices have been listed and the key is held
(`studio_open_to`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.hosted_voices import (
    STUDIO_VOICE_PROVIDER,
    own_voice_key_ready,
    studio_voices_listed,
)
from apps.api.agents.voice_offer import tts_price_is_billable
from apps.api.billing.engine_minutes import attested_rate_keys, own_voice_rate_key
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.engine.catalogue import HostsVoices, OwnVoiceKeyState

log = get_logger(__name__)


async def studio_open_to(session: AsyncSession, *, tenant_id: UUID | None) -> bool:
    """May a Studio voice be offered: to the account `tenant_id`, or, with None, on this
    deployment at all? Every account is alike: once Studio voices have been listed, while our
    Cartesia key is held. The price of each voice is the per-voice question
    (`hosted_voices.hosted_voice_unofferable_reason`)."""
    del tenant_id
    if not await studio_voices_listed(session):
        return False
    return bool(get_settings().cartesia_api_key)


@dataclass(frozen=True, slots=True)
class StudioReadiness:
    """Whether Studio can be sold on this deployment, and what is missing."""

    console_key: bool
    #: The engine answers that our Cartesia key is installed where calls run.
    engine_holds_key: bool
    minute_attested: bool
    synthesis_priced: bool
    voices_listed: bool

    @property
    def ready(self) -> bool:
        return (
            self.console_key
            and self.engine_holds_key
            and self.minute_attested
            and self.synthesis_priced
            and self.voices_listed
        )

    def missing(self) -> list[str]:
        """What an operator still has to do, in order."""
        steps = []
        if not self.console_key:
            steps.append("Save the Cartesia API key in the ops console Secrets panel.")
        if not self.engine_holds_key:
            steps.append("Run Studio ready to install our key where calls run.")
        if not self.minute_attested:
            steps.append("Attest the Studio voice's per-minute rate (our own voice key).")
        if not self.synthesis_priced:
            steps.append("Attest the Cartesia TTS price.")
        if not self.voices_listed:
            steps.append("Run Studio ready again to list the Studio voices.")
        return steps


async def studio_readiness(
    session: AsyncSession, engine: HostsVoices, *, state: OwnVoiceKeyState | None = None
) -> StudioReadiness:
    held = state if state is not None else await engine.own_key_state()
    attested = await attested_rate_keys(session, engine=engine.name, at=datetime.now(UTC))
    return StudioReadiness(
        console_key=bool(get_settings().cartesia_api_key),
        engine_holds_key=own_voice_key_ready(held),
        minute_attested=own_voice_rate_key(engine.name) in attested,
        synthesis_priced=tts_price_is_billable(STUDIO_VOICE_PROVIDER),
        voices_listed=await studio_voices_listed(session),
    )


__all__ = [
    "StudioReadiness",
    "studio_open_to",
    "studio_readiness",
]
