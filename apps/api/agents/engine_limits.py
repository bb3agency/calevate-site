"""Refuse a publish whose text will not fit the engine's own fields — before the vendor write.

On an engine that holds our agent in its records (ThinnestAI today), the composed prompt,
the first words (notices, then opening line) and an outbound call's first utterance each
land in a vendor field with a ceiling (`engine/hosted_platform.HostedAgentLimits`). Two
other responses were rejected:

* **Truncating to fit.** `compose_engine_prompt` puts the confidentiality rule and hard
  rule 5's truthful-answer block LAST, so the characters a cut removes are exactly the ones
  no client may lose. A shortened opening line drops a disclosure mid-sentence.
* **Letting the vendor refuse.** Its 400 arrives after `create_agent` may already have
  happened for a sibling field, reads as a dependency failure an operator retries, and
  names a vendor field the client has never seen.

So the check runs on the config `publish_agent` is about to send, and the refusal says how
many characters to cut from the part the client wrote. An engine with no limits answers at
once, which keeps every other engine's publish path exactly as it was.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from calevate_shared.call_script import opening_line_of
from calevate_shared.engine import (
    AgentConfig,
    DisclosurePosture,
    VoiceEngine,
    compose_opening_line,
    compose_placed_call_first_words,
    introduces_itself,
    join_first_words,
    said_as_taught,
    said_notices,
    spoken_ai_notice,
)
from calevate_shared.opening_notices import NONE_SAID, SaidNotices
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.call_rules import opening_most
from apps.api.agents.prompt_size import PromptSize, measure
from apps.api.billing.engine_minutes import (
    ATTESTED_MINUTE_ENGINES,
    base_rate_key,
    engine_minute_is_billable,
)
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.engine.capabilities import engine_capabilities
from apps.api.engine.hosted_platform import engine_greeting, hosted_agent_limits

log = get_logger(__name__)

#: Machine codes (the last segment of the problem `type`).
PROMPT_TOO_LONG = "engine_prompt_too_long"
OPENING_TOO_LONG = "engine_greeting_too_long"
OPENING_REQUIRED = "engine_opening_required"
#: A notice switch refused because the notice would not fit after the opening line (D-846).
NOTICE_NEEDS_ROOM = "opening_line_too_long_for_notice"
MINUTE_UNPRICED = "engine_minute_unpriced"
#: The alarm that tells the operator a client was refused for want of a minute rate.
PUBLISH_REFUSED_UNPRICED_ALARM = "engine_publish_refused_unpriced"


def greeting_limit(engine: VoiceEngine, direction: str) -> int | None:
    """The most characters `engine` speaks first for an agent of `direction`, or None.

    The greeting ceiling on every direction, and on one that dials also the per-call
    opening's, which carries the same text."""
    limits = hosted_agent_limits(engine)
    caps = [limits.greeting_chars]
    if direction != "inbound":
        caps.append(limits.call_opening_chars)
    known = [cap for cap in caps if cap is not None]
    return min(known) if known else None


def greeting_chars(
    engine: VoiceEngine,
    *,
    notices: str,
    opening: str,
    ai_notice: str,
    language: str,
    said: SaidNotices = NONE_SAID,
) -> int:
    """The length of what `engine` holds as the greeting for these notices and opening line.

    `join_first_words` is `compose_first_utterance` taken apart, so a screen measuring an
    agent's stored lines and the publish measuring its config count the same text, the
    salutation an introducing agent opens with included (D-865). `said`: the notice words
    woven into `opening` (D-971)."""
    first_words = join_first_words(
        notices, opening, ai_notice=ai_notice, language=language, said=said
    )
    return len(engine_greeting(engine, notices=notices, first_words=first_words))


def _posture_chars(
    engine: VoiceEngine,
    posture: DisclosurePosture,
    *,
    opening: str,
    language: str,
    said: SaidNotices = NONE_SAID,
) -> int:
    recorded = engine_capabilities(engine).records_audio
    return greeting_chars(
        engine,
        notices=compose_opening_line(posture, call_is_recorded=recorded),
        opening=opening,
        ai_notice=spoken_ai_notice(posture),
        language=language,
        said=said,
    )


def unsaid_posture(
    posture: DisclosurePosture, opening: str, said: SaidNotices = NONE_SAID
) -> DisclosurePosture:
    """`posture` with each notice `opening` says in its woven words (`said`) switched off:
    its stored sentence is not added to the greeting (`join_first_words`, D-971), so it
    takes no room."""
    return posture.model_copy(
        update={
            "ai_disclosure_enabled": posture.ai_disclosure_enabled and not said.says_ai_in(opening),
            "recording_notice_enabled": (
                posture.recording_notice_enabled and not said.says_recorded_in(opening)
            ),
        }
    )


def opening_room(
    engine: VoiceEngine,
    *,
    posture: DisclosurePosture,
    direction: str,
    language: str,
    opening: str = "",
    said: SaidNotices = NONE_SAID,
) -> int | None:
    """How many characters the opening line may have with these notices and still be spoken.
    With `opening`, a notice it says in its own words takes no room of its own (D-971).

    None where nothing limits it: no ceiling, or an engine whose greeting holds the notices
    alone. Negative when the notices by themselves are over."""
    limit = greeting_limit(engine, direction)
    if limit is None or not hosted_agent_limits(engine).greeting_is_first_words:
        return None
    posture = unsaid_posture(posture, opening, said)
    # Measured with a line that ends on its own mark, so the separator between notices and
    # line counts and no full stop is added to it (`join_first_words` closes an unmarked
    # opening with one, which a bare "x" would count against the notices).
    probe = "x."
    return limit - (_posture_chars(engine, posture, opening=probe, language=language) - len(probe))


@dataclass(frozen=True, slots=True)
class GreetingBudget:
    """How the agent's first words sit against the engine's ceiling (D-846): the opening
    line's length now, and the room it has with the notices on now and with each notice
    switch turned on, so a screen can count down before anything is refused."""

    limit: int
    opening_chars: int
    opening_room: int
    opening_room_with_ai_disclosure: int
    opening_room_with_recording_notice: int
    #: The platform's own ceiling on the line (`call_rules.opening_most`: the room a placed
    #: call's name and reason take, and a woven notice), which every writer holds it to. The
    #: engine's room is what it CAN speak; this is what keeps the caller's first turn within
    #: seconds, so a screen counts down from the smaller of the two.
    opening_advised: int


def greeting_budget(
    engine: VoiceEngine,
    *,
    posture: DisclosurePosture,
    opening: str,
    direction: str,
    language: str,
    said: SaidNotices = NONE_SAID,
) -> GreetingBudget | None:
    """The budget for an agent with this posture and opening line, or None where the engine
    sets no ceiling on what the opening line may be."""

    def room(switch: str | None = None) -> int | None:
        turned = posture if switch is None else posture.model_copy(update={switch: True})
        return opening_room(
            engine,
            posture=turned,
            direction=direction,
            language=language,
            opening=opening,
            said=said,
        )

    limit = greeting_limit(engine, direction)
    now = room()
    # Every room is None together: each is None exactly when the engine sets no ceiling.
    if limit is None or now is None:
        return None
    return GreetingBudget(
        limit=limit,
        opening_chars=len(opening.strip()),
        opening_room=now,
        opening_room_with_ai_disclosure=room("ai_disclosure_enabled") or 0,
        opening_room_with_recording_notice=room("recording_notice_enabled") or 0,
        opening_advised=opening_most(opening, placed=direction == "outbound"),
    )


def refuse_notice_without_room(
    engine: VoiceEngine,
    *,
    agent_id: str,
    direction: str,
    posture: DisclosurePosture,
    opening: str,
    language: str,
    cause: str,
    said: SaidNotices = NONE_SAID,
) -> None:
    """Refuse a switch that adds a notice the greeting has no room for, before it is saved.

    Without this the switch is saved and the refusal arrives from the publish as
    `engine_greeting_too_long`, which names neither the switch nor the way back. The publish
    check stays the final guard; this only says the same thing earlier, about its cause.
    `cause` is the sentence naming what the switch adds; `posture` has the switch turned."""
    limit = greeting_limit(engine, direction)
    if limit is None:
        return
    length = _posture_chars(engine, posture, opening=opening, language=language, said=said)
    if length <= limit:
        return
    log.info(
        "agent_notice_refused_no_room",
        extra={"agent_id": agent_id, "engine": engine.name, "over_chars": length - limit},
    )
    raise ProblemError(
        kind="business_rule",
        code=NOTICE_NEEDS_ROOM,
        title="Shorten the opening line to switch this on",
        detail=(
            f"{cause} With it, what the agent says first would be {length:,} characters, and "
            f"at most {limit:,} can be spoken there. Nothing was changed."
        ),
        remediation=(
            f"Shorten the agent's opening line by at least {length - limit:,} characters, "
            "then switch this on again."
        ),
    )


def refuse_opening_over_limit(
    engine: VoiceEngine,
    *,
    agent_id: str,
    direction: str,
    posture: DisclosurePosture,
    opening: str,
    language: str,
    placed: bool = False,
    said: SaidNotices = NONE_SAID,
) -> None:
    """Refuse a new opening line that would not fit with the notices, before it is saved.

    `placed`: the opening a "both" agent says on the calls it places (D-920), which rides
    each dial rather than the greeting field, so only the dial's ceiling binds it. `said`:
    the notice words woven into it (D-971)."""
    if placed:
        limit = hosted_agent_limits(engine).call_opening_chars
        recorded = engine_capabilities(engine).records_audio
        notices = compose_opening_line(posture, call_is_recorded=recorded)
        ai_notice = spoken_ai_notice(posture)
        length = len(
            join_first_words(notices, opening, ai_notice=ai_notice, language=language, said=said)
        )
    else:
        limit = greeting_limit(engine, direction)
        length = _posture_chars(engine, posture, opening=opening, language=language, said=said)
    if limit is None:
        return
    if length <= limit:
        return
    log.info(
        "agent_opening_refused_no_room",
        extra={"agent_id": agent_id, "engine": engine.name, "over_chars": length - limit},
    )
    raise ProblemError(
        kind="business_rule",
        code=OPENING_TOO_LONG,
        title="This opening line is too long",
        detail=(
            f"With the notices said with it, what the agent says first would be "
            f"{length:,} characters, and at most {limit:,} can be spoken there. Nothing was "
            "saved."
        ),
        remediation=f"Shorten it by at least {length - limit:,} characters.",
    )


@dataclass(frozen=True, slots=True)
class FirstWordsOver:
    """First words of `cfg` longer than the engine speaks there."""

    length: int
    cap: int
    #: The opening of the calls a "both" agent places, rather than its greeting.
    placed: bool


def _greeting_length(engine: VoiceEngine, cfg: AgentConfig) -> int:
    # The text the engine holds as the greeting on every direction: on ThinnestAI the
    # opening line and the notices switched on (D-861, D-865), so the ceiling and the
    # outbound requirement apply to both together.
    return greeting_chars(
        engine,
        notices=cfg.opening_line,
        opening=said_as_taught(
            opening_line_of(cfg.system_prompt), body=cfg.system_prompt, business=cfg.business
        ),
        ai_notice=cfg.ai_notice,
        language=cfg.language_primary,
        said=said_notices(cfg.system_prompt, business=cfg.business),
    )


def first_words_over_limit(engine: VoiceEngine, cfg: AgentConfig) -> FirstWordsOver | None:
    """The first of `cfg`'s first words over the engine's ceiling, or None when they fit."""
    length = _greeting_length(engine, cfg)
    limit = greeting_limit(engine, cfg.direction)
    if limit is not None and length > limit:
        return FirstWordsOver(length=length, cap=limit, placed=False)
    placed = compose_placed_call_first_words(cfg)
    placed_cap = hosted_agent_limits(engine).call_opening_chars
    if placed is not None and placed_cap is not None and len(placed) > placed_cap:
        # A "both" agent's opening on the calls it places rides each dial (D-920); one too
        # long would be dropped at dial time for the answering greeting.
        return FirstWordsOver(length=len(placed), cap=placed_cap, placed=True)
    return None


def refuse_over_engine_limits(engine: VoiceEngine, cfg: AgentConfig) -> None:
    """Raise a plain-language `ProblemError` if `cfg` cannot be held by `engine` as is."""
    limits = hosted_agent_limits(engine)
    if limits.prompt_chars is not None:
        _check_prompt(engine, cfg, limits.prompt_chars)
    over = first_words_over_limit(engine, cfg)
    if over is not None:
        raise _opening_too_long(engine, cfg, length=over.length, cap=over.cap, placed=over.placed)
    if cfg.direction == "inbound":
        return
    if limits.call_opening_required and not _greeting_length(engine, cfg):
        log.warning(
            "agent_publish_refused_engine_limit",
            extra={"agent_id": cfg.agent_id, "engine": engine.name, "reason": OPENING_REQUIRED},
        )
        raise ProblemError(
            kind="business_rule",
            code=OPENING_REQUIRED,
            title="This agent needs an opening line to make calls",
            detail=(
                "Every outgoing call starts with the agent's opening line, and this agent's "
                "script has none written."
            ),
            remediation=(
                "Write an opening line in the agent's script, or set the agent to answer "
                "incoming calls only, then publish again."
            ),
        )


class PromptTooLongError(ProblemError):
    """`engine_prompt_too_long`, carrying the measurement so a live-apply failure and a
    screen can say how far over and which parts are longest (counts only)."""

    def __init__(
        self, size: PromptSize, *, title: str | None = None, remediation: str | None = None
    ) -> None:
        self.size = size
        longest = ", ".join(f"{p.label.lower()} {p.chars:,}" for p in size.longest_script_parts())
        super().__init__(
            kind="business_rule",
            code=PROMPT_TOO_LONG,
            title=title or "This script is too long for the calling system",
            detail=too_long_sentence(size),
            remediation=remediation
            or (
                "Shorten the longest parts of your script"
                + (f" ({longest} characters)" if longest else "")
                + ", or move product and price details into Knowledge, which the agent "
                "searches. The rules Calevate adds cannot be shortened: they make the agent "
                "answer truthfully about being an AI and about recording."
            ),
        )


def too_long_sentence(size: PromptSize) -> str:
    """The one sentence every surface shows for a script over the box."""
    return too_long_message(size.over)


def too_long_message(over: int) -> str:
    return (
        f"Your script is {over:,} characters too long for the calling system; "
        "shorten it to put it live."
    )


def _check_prompt(engine: VoiceEngine, cfg: AgentConfig, cap: int) -> None:
    size = measure(cfg, cap)
    if size.fits:
        return
    log.warning(
        "agent_publish_refused_engine_limit",
        extra={
            "agent_id": cfg.agent_id,
            "engine": engine.name,
            "reason": PROMPT_TOO_LONG,
            "composed_chars": size.total,
            "cap_chars": cap,
        },
    )
    raise PromptTooLongError(size)


class OpeningTooLongError(ProblemError):
    """`engine_greeting_too_long` from the publish check, carrying the counts so a live-apply
    failure can say how far over the first words are (counts only, never the text)."""

    def __init__(self, *, length: int, cap: int, title: str, detail: str, remediation: str):
        self.length = length
        self.cap = cap
        super().__init__(
            kind="business_rule",
            code=OPENING_TOO_LONG,
            title=title,
            detail=detail,
            remediation=remediation,
        )


def opening_too_long_message(over: int) -> str:
    """What a live agent held back by a too-long opening tells its owner."""
    return (
        f"Your agent is still using its previous settings because what it says first is "
        f"{over:,} characters too long. Shorten the opening line to put it live."
    )


def _opening_too_long(
    engine: VoiceEngine, cfg: AgentConfig, *, length: int, cap: int, placed: bool = False
) -> ProblemError:
    log.warning(
        "agent_publish_refused_engine_limit",
        extra={"agent_id": cfg.agent_id, "engine": engine.name, "reason": OPENING_TOO_LONG},
    )
    introduced = introduces_itself(ai_notice=cfg.ai_notice, language=cfg.language_primary)
    which = "opening line for calls it places" if placed else "opening line"
    return OpeningTooLongError(
        length=length,
        cap=cap,
        title=f"This agent's {which} is too long to publish",
        detail=(
            f"What the agent says first{' when it calls' if placed else ''} (its {which} and "
            "any notices switched on"
            + (", its introduction with its own name among them" if introduced else "")
            + f") is {length:,} characters, and at most {cap:,} can be spoken there. Nothing "
            "was shortened and nothing was published."
        ),
        remediation=(
            f"Shorten the {which} in the agent's script by at least {length - cap:,} "
            "characters"
            + (", or give the agent a shorter name" if introduced else "")
            + ", then publish again."
        ),
    )


__all__ = [
    "MINUTE_UNPRICED",
    "NOTICE_NEEDS_ROOM",
    "OPENING_REQUIRED",
    "OPENING_TOO_LONG",
    "PROMPT_TOO_LONG",
    "FirstWordsOver",
    "GreetingBudget",
    "OpeningTooLongError",
    "PromptTooLongError",
    "first_words_over_limit",
    "greeting_budget",
    "greeting_chars",
    "greeting_limit",
    "opening_room",
    "opening_too_long_message",
    "refuse_notice_without_room",
    "refuse_opening_over_limit",
    "refuse_over_engine_limits",
    "refuse_unpriced_engine",
    "too_long_message",
    "too_long_sentence",
    "unsaid_posture",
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
