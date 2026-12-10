"""Studio voices: our Cartesia key, installed where Studio calls run (D-687, D-1097).

On Bolna and on our own call loop every call carries our keys, so holding the Cartesia key in
the console and, on Bolna, installed in our Bolna account is the whole set-up. "Studio ready"
(`prepare_studio`) installs it where it is missing and reads the answer back; the picker offers
Studio once the voices have been listed and the key is held (`studio_open_to`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.hosted_voices import (
    STUDIO_VOICE_PROVIDER,
    own_voice_key_ready,
    studio_voices_listed,
)
from apps.api.agents.voice_offer import tts_price_is_billable
from apps.api.billing.engine_minutes import attested_rate_keys, own_voice_rate_key
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.engine.catalogue import HostsVoices, OwnVoiceKeyState

log = get_logger(__name__)

#: A client publishing a Studio agent reads this when our key is not in place. No vendor name
#: (D-679).
STUDIO_ACCOUNT_NOT_READY: Final = "studio_account_not_ready"


def studio_account_not_ready() -> ProblemError:
    return ProblemError(
        kind="dependency",
        code=STUDIO_ACCOUNT_NOT_READY,
        title="Studio voices could not be set up for this account",
        detail=(
            "This agent was not published and nothing changed for your callers. Studio "
            "voices need a short setup on our side, and it is not finished."
        ),
        remediation=(
            "Try publishing again in a few minutes, or choose a Clear voice. If it keeps "
            "failing, contact us."
        ),
        status=503,
    )


def _no_cartesia_key() -> ProblemError:
    return ProblemError(
        kind="business_rule",
        code="studio_voice_key_missing",
        title="No Cartesia key is installed",
        detail="Studio voices speak on our Cartesia key, and none is set on this deployment.",
        remediation="Install the Cartesia API key in the ops console, then run this again.",
    )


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


@dataclass(frozen=True, slots=True)
class StudioPrepared:
    readiness: StudioReadiness
    #: The key was not installed and this call installed it.
    key_installed: bool


async def prepare_studio(
    session: AsyncSession, engine: HostsVoices, *, model: str | None = None
) -> StudioPrepared:
    """THE "STUDIO READY" ACT: install our Cartesia key where calls run, unless the engine
    already answers that it holds it, and read the answer back. IDEMPOTENT."""
    api_key = get_settings().cartesia_api_key
    if not api_key:
        raise _no_cartesia_key()
    before = await engine.own_key_state()
    state = before
    if not own_voice_key_ready(before):
        await engine.install_own_voice_key(
            provider=STUDIO_VOICE_PROVIDER, api_key=api_key, model=model
        )
        state = await engine.own_key_state()
    readiness = await studio_readiness(session, engine, state=state)
    installed = not own_voice_key_ready(before) and own_voice_key_ready(state)
    log.info("studio_prepared", extra={"key_installed": installed, "ready": readiness.ready})
    return StudioPrepared(readiness=readiness, key_installed=installed)


async def require_studio_key(engine: HostsVoices) -> None:
    """A Studio publish: the engine must answer that our key is installed, read live."""
    state = await engine.own_key_state()
    if not own_voice_key_ready(state):
        log.warning("studio_publish_key_not_ready", extra={"using": state.using})
        raise studio_account_not_ready()


__all__ = [
    "STUDIO_ACCOUNT_NOT_READY",
    "StudioPrepared",
    "StudioReadiness",
    "prepare_studio",
    "require_studio_key",
    "studio_account_not_ready",
    "studio_open_to",
    "studio_readiness",
]
