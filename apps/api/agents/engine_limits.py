"""Refuse a publish the engine could not carry out — before the vendor write.

Two refusals live here. An agent that places calls must have first words, because an
outbound call on an engine that requires a first utterance (`engine/hosted_platform.
HostedAgentLimits.call_opening_required`) starts with them. And an engine metered by the
minute must have its base minute priced (hard rule 7). An engine that asks neither answers
at once, which keeps every other engine's publish path exactly as it was.
"""

from __future__ import annotations

from datetime import UTC, datetime

from calevate_shared.call_script import opening_line_of
from calevate_shared.engine import (
    AgentConfig,
    VoiceEngine,
    join_first_words,
    said_as_taught,
    said_notices,
)
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.engine_minutes import (
    ATTESTED_MINUTE_ENGINES,
    base_rate_key,
    engine_minute_is_billable,
)
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.engine.hosted_platform import engine_greeting, hosted_agent_limits

log = get_logger(__name__)

#: Machine codes (the last segment of the problem `type`).
OPENING_REQUIRED = "engine_opening_required"
MINUTE_UNPRICED = "engine_minute_unpriced"
#: The alarm that tells the operator a client was refused for want of a minute rate.
PUBLISH_REFUSED_UNPRICED_ALARM = "engine_publish_refused_unpriced"


def _first_words_chars(engine: VoiceEngine, cfg: AgentConfig) -> int:
    # The text the engine holds as the greeting on every direction: the opening line and the
    # notices switched on (D-861, D-865), so an outbound agent with neither has no first
    # words. `join_first_words` is `compose_first_utterance` taken apart, so this counts the
    # text a publish sends, the salutation an introducing agent opens with included.
    first_words = join_first_words(
        cfg.opening_line,
        said_as_taught(
            opening_line_of(cfg.system_prompt), body=cfg.system_prompt, business=cfg.business
        ),
        ai_notice=cfg.ai_notice,
        language=cfg.language_primary,
        said=said_notices(cfg.system_prompt, business=cfg.business),
    )
    return len(engine_greeting(engine, notices=cfg.opening_line, first_words=first_words))


def refuse_over_engine_limits(engine: VoiceEngine, cfg: AgentConfig) -> None:
    """Raise a plain-language `ProblemError` if `cfg` places calls with no first words on an
    engine whose outbound call requires them."""
    if cfg.direction == "inbound":
        return
    if hosted_agent_limits(engine).call_opening_required and not _first_words_chars(engine, cfg):
        log.warning(
            "agent_publish_refused_engine_limit",
            extra={"agent_id": cfg.agent_id, "engine": engine.name, "reason": OPENING_REQUIRED},
        )
        raise ProblemError(
            kind="business_rule",
            code=OPENING_REQUIRED,
            title="An opening line is needed to make calls",
            detail="Every outgoing call starts with an opening line, and none is written here.",
            remediation=(
                "Write the opening line in the campaign's script. To save an agent without "
                "one, set it to answer incoming calls only."
            ),
        )


__all__ = [
    "MINUTE_UNPRICED",
    "OPENING_REQUIRED",
    "refuse_over_engine_limits",
    "refuse_unpriced_engine",
]


async def refuse_unpriced_engine(session: AsyncSession, engine: VoiceEngine) -> None:
    """Refuse to publish on an engine metered by the minute when its base minute is unpriced.

    Hard rule 7: an engine that reports no call cost (`billing/engine_minutes.py`) can only
    meter a minute at an attested rate, and a live agent on it would place calls nobody can
    price. `engine_minute_is_billable` is the one door; an engine not metered this way
    answers at once without a query.
    """
    if engine.name not in ATTESTED_MINUTE_ENGINES:
        return
    if await engine_minute_is_billable(
        session, engine=engine.name, rate_key=base_rate_key(engine.name), at=datetime.now(UTC)
    ):
        return
    log.warning(
        "agent_publish_refused_engine_limit",
        extra={"engine": engine.name, "reason": MINUTE_UNPRICED},
    )
    # The operator's remedy travels on the alert. The refusal itself is read by a CLIENT
    # publishing their own agent, who cannot open the ops console.
    alert(
        "CORE_LOGIC",
        PUBLISH_REFUSED_UNPRICED_ALARM,
        detail=(
            "A publish was refused because the voice platform's base per-minute rate is not "
            "recorded. Record it in the ops console (Platform configuration, Voice engine, "
            "Per-minute rates), then ask the client to publish again."
        ),
        engine=engine.name,
    )
    raise ProblemError(
        kind="business_rule",
        code=MINUTE_UNPRICED,
        title="Calling isn't priced on our side yet",
        detail="Calling isn't priced on our side yet. We've been told. Nothing was published.",
        remediation="Publish again once we let you know it is fixed.",
    )
