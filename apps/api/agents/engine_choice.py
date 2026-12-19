"""An agent's voice and model on an engine that HOSTS its voices: check it, and price it.

On an engine that speaks voices it hosts (`engine/catalogue.HostsVoices`: Bolna and our own
call loop), an agent names one of the voices an operator offered (`agents.engine_voice_id`, our
catalogue id, `agents/hosted_voices.py`) and may name one of our Google models
(`agents.engine_model_id` as `byok:<model>`, `agents/own_model.py`). Both are checked here
before anything is written to the vendor, and the answer is the rate key the agent's minutes
are metered at:

* nothing chosen — `platform`, with no read;
* a voice — its rate key: the Clear minute or the own-voice minute (Studio), D-687, D-688. A
  voice chosen anew that the operator has not added and enabled, a voice the engine no longer
  lists, and a voice whose minute is unattested are refused (hard rule 7, through
  `billing/engine_minutes.attested_rate_keys`). An agent keeps a voice that is merely no
  longer offered (D-880).

A PUBLISH also refuses an agent with no voice (`engine_voice_required`).

The refusals are in the CLIENT's audience: a publish refusal can reach a client's screen.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.engine import VoiceEngine

from apps.api.agents.hosted_voices import (
    STUDIO_VOICE_PROVIDER,
    HostedVoiceRow,
    hosted_voice_unofferable_reason,
    read_hosted_voice,
)
from apps.api.agents.own_model import own_model_of_choice
from apps.api.agents.voice_offer import tts_price_is_billable
from apps.api.billing.engine_minutes import EngineRateKey, attested_rate_keys, clear_rate_key
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.engine.catalogue import HostsVoices
from apps.api.engine.hosted_platform import engine_platform_label

log = get_logger(__name__)

#: Machine codes (the last segment of the problem `type`).
VOICE_CHOICE_NOT_OFFERED: Final = "engine_voice_choice_not_offered"
MODEL_CHOICE_NOT_OFFERED: Final = "engine_model_choice_not_offered"
VOICE_NOT_IN_CATALOGUE: Final = "engine_voice_not_in_catalogue"
VOICE_TIER_UNPRICED: Final = "engine_voice_tier_unpriced"
VOICE_NOT_ON_OFFER: Final = "engine_voice_not_on_offer"
VOICE_REQUIRED: Final = "engine_voice_required"
#: A client's sentence for a voice not on offer.
NOT_ON_OFFER_CLIENT: Final = "This voice is not on offer yet."


def _refusal(code: str, *, title: str, detail: str, remediation: str) -> ProblemError:
    log.warning("agent_engine_choice_refused", extra={"reason": code})
    return ProblemError(
        kind="business_rule", code=code, title=title, detail=detail, remediation=remediation
    )


def _not_offered(code: str, what: str) -> ProblemError:
    return _refusal(
        code,
        title=f"This account does not choose a {what} this way",
        detail=(
            f"The voice platform this account uses runs WHYB Voice's own {what}s, so a "
            f"{what} from the platform's own list cannot be set."
        ),
        remediation=f"Choose the {what} from the agent's voice and model settings instead.",
    )


def _not_in_catalogue() -> ProblemError:
    return _refusal(
        VOICE_NOT_IN_CATALOGUE,
        title="This voice is not offered",
        detail="The chosen voice is not on this account's list of voices.",
        remediation="Choose a voice from the list on the agent's voice settings.",
    )


@dataclass(frozen=True, slots=True)
class HostedChoice:
    """A checked voice: its catalogue row, and so its source and rate key."""

    row: HostedVoiceRow

    @property
    def rate_key(self) -> EngineRateKey:
        return self.row.rate_key

    @property
    def speaks_own_key(self) -> bool:
        return self.row.source == "byok"


async def _check_voice(
    session: AsyncSession,
    voice_id: str,
    *,
    tenant_id: UUID | None,
    attested: frozenset[str],
    platform: str,
    kept: bool,
) -> HostedChoice:
    try:
        row = await read_hosted_voice(session, voice_id)
    except ProblemError:
        raise _not_in_catalogue() from None
    if kept and not row.keepable:
        raise _refusal(
            VOICE_NOT_ON_OFFER,
            title="This voice is no longer available",
            detail="The voice this agent was set to can no longer be used for calls.",
            remediation="Choose another voice for this agent.",
        )
    if not kept and not row.offered_to(tenant_id):
        raise _refusal(
            VOICE_NOT_ON_OFFER,
            title="This voice is not on offer",
            detail=NOT_ON_OFFER_CLIENT,
            remediation="Choose another voice from the list.",
        )
    reason = hosted_voice_unofferable_reason(
        row,
        attested=attested,
        voice_key_priced=tts_price_is_billable(STUDIO_VOICE_PROVIDER),
        platform=platform,
        audience="client",
    )
    if reason is not None:
        raise _refusal(
            VOICE_TIER_UNPRICED,
            title="This voice has not been priced yet",
            detail=reason,
            remediation="Choose another voice.",
        )
    return HostedChoice(row=row)


async def require_engine_choice(
    session: AsyncSession,
    engine: VoiceEngine,
    *,
    voice_id: str | None,
    model_id: str | None,
    held_voice_id: str | None = None,
    for_publish: bool = False,
    tenant_id: UUID | None = None,
) -> EngineRateKey:
    """Refuse a choice the engine cannot run or we cannot price; else its rate key.

    `for_publish` adds what only a publish needs: on an engine that hosts its voices an
    agent must name one (the platform default speaks a voice nobody priced). A draft save may
    leave the voice empty.

    A model of OUR key (`byok:<model>`) is checked by `own_model.refuse_own_model_choice`;
    any other model id names no model an engine of ours runs and is refused.

    A voice equal to `held_voice_id` — the agent's own, and every publish's — is KEPT: it
    need not still be offered, only still usable and priced (`HostedVoiceRow.keepable`),
    so an operator who stops offering a voice does not stop every agent already on it from
    being republished (D-880). Choosing it anew needs it offered to `tenant_id`.
    """
    caps = engine.capabilities
    if own_model_of_choice(model_id) is not None:
        model_id = None
    hosting = engine if isinstance(engine, HostsVoices) else None
    if for_publish and hosting is not None and not caps.is_ours("tts") and voice_id is None:
        raise _refusal(
            VOICE_REQUIRED,
            title="Choose a voice before publishing",
            detail="This agent has no voice chosen, so its calls cannot be priced.",
            remediation="Choose a voice from the list on the agent's voice settings.",
        )
    if voice_id is not None and (caps.is_ours("tts") or hosting is None):
        raise _not_offered(VOICE_CHOICE_NOT_OFFERED, "voice")
    if model_id is not None:
        raise _not_offered(MODEL_CHOICE_NOT_OFFERED, "language model")
    if voice_id is None:
        # A draft with no voice yet: priced as the Clear minute, the rung every voice starts on.
        return clear_rate_key(engine.name)
    attested = await attested_rate_keys(session, engine=engine.name, at=datetime.now(UTC))
    choice = await _check_voice(
        session,
        voice_id,
        tenant_id=tenant_id,
        attested=attested,
        platform=engine_platform_label(engine),
        kept=voice_id == held_voice_id,
    )
    return choice.rate_key


async def engine_rate_key_for(
    session: AsyncSession, engine: VoiceEngine, *, voice_id: str | None, model_id: str | None
) -> EngineRateKey:
    """`require_engine_choice` for the agent a publish is about to send: its voice is the one
    it holds, so it is kept rather than chosen."""
    return await require_engine_choice(
        session,
        engine,
        voice_id=voice_id,
        model_id=model_id,
        held_voice_id=voice_id,
        for_publish=True,
    )


__all__ = [
    "MODEL_CHOICE_NOT_OFFERED",
    "NOT_ON_OFFER_CLIENT",
    "VOICE_CHOICE_NOT_OFFERED",
    "VOICE_NOT_IN_CATALOGUE",
    "VOICE_NOT_ON_OFFER",
    "VOICE_REQUIRED",
    "VOICE_TIER_UNPRICED",
    "HostedChoice",
    "engine_rate_key_for",
    "require_engine_choice",
]
