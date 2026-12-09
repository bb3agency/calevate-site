"""Someone ringing Calevate's test numbers back on Bolna hears what they are (D-1097).

On ThinnestAI the shared trial number keeps a never-answering line agent that plays our message
(`engine_numbers.converge_trial_line`). Bolna has no such agent: a number is answered by an agent
mapped to it or by nothing, and its documents do not say what a caller to an unmapped number
hears (`bolna-findings/snapshots/2026-12-02/pages/docs/api-reference/inbound/agent.md`,
`inbound/receiving-calls.md`). So while the console switch `bolna_trial_line_answers` is on, a
small agent of ours is mapped to every platform line our Bolna account holds. It says a fixed
line and the call ends; it carries the same composed prompt as every agent, so a caller who
asks is told truthfully that it is an AI and that the call is recorded.

Off by default because an answered call is paid for by us: Bolna bills a flat per-minute fee on
top of the phone line (`pricing/call-pricing.md`, "Bolna platform fee"), and the agent hears,
thinks and speaks on our keys.

The agent belongs to no client. It is found by its fixed name, never recorded in `agents`, and
the post-call pipeline skips its calls (`answered_by_platform_line`), so no client is billed and
no call is filed against one.

Bolna documents no setting that hangs up straight after the opening on an ordinary agent (only a
graph agent's static node, `graph-agent/static-nodes.md`, which takes no question). The call is
ended by the three clocks `outbound/hangup-calls.md` lists: the prompt-based hang-up once the line
is said, the silence timer, and the hard call limit, which "always triggers at set time".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal, Protocol, runtime_checkable
from uuid import UUID

from calevate_shared import spoken_lines
from calevate_shared.engine import AgentConfig, ProvisionedNumber, VoiceEngine

from apps.api.agents.languages import FALLBACK_REPLY_LANGUAGE, every_client_language_tags
from apps.api.campaigns.engine_numbers import PLATFORM_LINE_KEYS, platform_lines
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.platform_config import committed_value
from apps.api.db.session import untenanted_session
from apps.api.engine import known_engine
from apps.api.engine.sarvam_voices import every_language_voice
from apps.api.engine.thinnest_numbers import digits

log = get_logger(__name__)

#: The console switch.
SWITCH_KEY: Final = "bolna_trial_line_answers"
#: Saving any of these changes which numbers the agent answers, or whether it exists, so the save
#: queues a convergence (`ops/config_service.CONVERGE_LINE_ANSWER_JOB`).
CONVERGE_ON_KEYS: Final = frozenset({SWITCH_KEY, *PLATFORM_LINE_KEYS})

#: The only engine with this agent: ThinnestAI has its own line agent, and our own loop refuses
#: a call to a platform line itself (`worker/voice_service`).
_ENGINE: Final = "bolna"

#: The engine agent's name on Bolna. Its tag is derived from the fixed identity below, so it is
#: found again rather than made twice.
AGENT_NAME: Final = "Calevate test number (automated reply)"
_NO_ONE: Final = str(UUID(int=0))
_HOLDER: Final = "platform-line-answer"

#: The fixed line, by language (`spoken_lines.json`).
LINE_ENTRY: Final = "platform_line.callback"

#: What the agent is told after its opening. It never asks or offers anything; the composer adds
#: the truthful answers and the confidentiality rule around it.
_SCRIPT: Final = (
    "You answer a phone number that only places automated test calls for businesses trying "
    "Calevate. Nobody can take a call on this number. You have already told the caller so. If "
    "the caller says anything, say once more, in a short sentence in their language, that this "
    "number cannot take calls, then say goodbye. Do not ask questions and do not offer anything."
)
#: The hard ceiling on a call: the opening in every language, one short answer, the goodbye.
MAX_CALL_SECONDS: Final = 60
#: Silence after the last sound on the line that ends the call (`agent-setup/engine-tab.md`
#: recommends 6 to 10 seconds).
SILENCE_SECONDS: Final = 6


@runtime_checkable
class AnswersPlatformLines(Protocol):
    """An engine whose numbers answer only with an agent, which keeps ours on Calevate's test
    numbers."""

    async def read_platform_line_answerer(self, cfg: AgentConfig) -> str | None: ...

    async def converge_platform_line_answerer(self, cfg: AgentConfig) -> str: ...


def line_languages() -> tuple[str, ...]:
    """The languages the line is said in: every language clients are offered that has a live
    line, in the platform's order. A language without one is skipped, never invented."""
    written = spoken_lines.lines(LINE_ENTRY)
    said = tuple(tag for tag in every_client_language_tags() if tag in written)
    # English is always written, and is the language a caller nobody planned for understands.
    return said or (FALLBACK_REPLY_LANGUAGE,)


def line_message() -> str:
    """The whole opening: the line in each language, one after the other."""
    written = spoken_lines.lines(LINE_ENTRY)
    return " ".join(written[tag] for tag in line_languages())


def answerer_config(*, call_is_recorded: bool) -> AgentConfig:
    """The agent, in our terms. Spoken first in the opening's first language; every other
    language clients are offered is heard and answered too."""
    said = line_languages()
    heard = [tag for tag in every_client_language_tags() if tag not in said]
    return AgentConfig(
        tenant_id=_NO_ONE,
        agent_id=_NO_ONE,
        holder=_HOLDER,
        name=AGENT_NAME,
        direction="inbound",
        language_primary=said[0],
        languages_extra=[*said[1:], *heard],
        system_prompt=_SCRIPT,
        opening_line=line_message(),
        engine_voice_id=every_language_voice(),
        call_is_recorded=call_is_recorded,
        max_call_duration_s=MAX_CALL_SECONDS,
        end_call_on_finish=True,
        end_after_silence_seconds=SILENCE_SECONDS,
        nudge_count=0,
        callbacks_offered=False,
        detect_machines=False,
    )


def _engine() -> VoiceEngine | None:
    engine = known_engine(_ENGINE)
    if engine is None or not engine.holds_credentials():
        return None
    return engine if isinstance(engine, AnswersPlatformLines) else None


def _config(engine: VoiceEngine) -> AgentConfig:
    return answerer_config(call_is_recorded=engine.capabilities.records_audio)


#: Every handle of the agent this process has made or found. A call keeps its agent's handle
#: after the agent is removed, so one listed late is still recognised.
_KNOWN: set[str] = set()


@dataclass(frozen=True, slots=True)
class LineAnswer:
    """What a convergence did."""

    state: Literal["answering", "removed", "off", "not_configured"]
    agent_ref: str | None = None
    #: Platform lines now answered by the agent.
    answered: int = 0
    #: Numbers taken off the agent because they are no longer platform lines.
    released: int = 0


async def _wanted() -> tuple[bool, frozenset[str]]:
    """The switch and the platform lines, as committed: the save that queued this may have been
    made on another process a moment ago."""
    async with untenanted_session() as glob:
        on = bool(await committed_value(glob, SWITCH_KEY))
        lines = await platform_lines(glob)
    return on, lines


async def converge_platform_line_answer() -> LineAnswer:
    """Make Bolna hold what the console says: with the switch on, our agent on every platform line
    our account holds there and on nothing else; with it off, or with no platform line held
    there, no agent at all. Idempotent."""
    engine = _engine()
    if engine is None:
        return LineAnswer(state="not_configured")
    on, lines = await _wanted()
    numbers = list(await engine.list_engine_numbers())
    wanted = [n for n in numbers if digits(n.e164) in lines]
    cfg = _config(engine)
    if not (on and wanted):
        return await _remove(engine, numbers, cfg, on=on)
    assert isinstance(engine, AnswersPlatformLines)
    ref = await engine.converge_platform_line_answerer(cfg)
    _KNOWN.add(ref)
    answered = 0
    for number in wanted:
        if number.answering_agent_ref != ref:
            if number.answering_agent_ref is not None:
                log.warning("platform_line_answerer_replaced", extra={"engine": engine.name})
            await engine.bind_inbound_number(ref, number)
        answered += 1
    others = [n for n in numbers if digits(n.e164) not in lines]
    released = await _release(engine, others, ref)
    log.info(
        "platform_line_answer_converged",
        extra={"engine": engine.name, "answered": answered, "released": released},
    )
    return LineAnswer(state="answering", agent_ref=ref, answered=answered, released=released)


async def _release(engine: VoiceEngine, numbers: list[ProvisionedNumber], ref: str) -> int:
    released = 0
    for number in numbers:
        if number.answering_agent_ref == ref:
            await engine.unbind_inbound_number(number)
            released += 1
    return released


async def _remove(
    engine: VoiceEngine, numbers: list[ProvisionedNumber], cfg: AgentConfig, *, on: bool
) -> LineAnswer:
    assert isinstance(engine, AnswersPlatformLines)
    ref = await engine.read_platform_line_answerer(cfg)
    if ref is None:
        return LineAnswer(state="off")
    _KNOWN.add(ref)
    # Unmapped first: an agent deleted while a number still points at it is a number Bolna
    # answers in a way nothing documents.
    released = await _release(engine, numbers, ref)
    await engine.delete_agent(ref)
    log.info(
        "platform_line_answer_removed",
        extra={"engine": engine.name, "released": released, "switch_on": on},
    )
    return LineAnswer(state="removed", agent_ref=ref, released=released)


async def answered_by_platform_line(engine_name: str, agent_ref: str | None) -> bool:
    """Was this call answered by our agent on a platform line? Asked by the post-call pipeline of
    a call whose agent no client holds, so it costs a vendor read only on that path."""
    if engine_name != _ENGINE or not agent_ref:
        return False
    if agent_ref in _KNOWN:
        return True
    engine = _engine()
    if engine is None:
        return False
    assert isinstance(engine, AnswersPlatformLines)
    try:
        ref = await engine.read_platform_line_answerer(_config(engine))
    except ProblemError as exc:
        log.warning("platform_line_answerer_unread", extra={"reason": exc.code})
        return False
    if ref is not None:
        _KNOWN.add(ref)
    return ref == agent_ref


__all__ = [
    "AGENT_NAME",
    "CONVERGE_ON_KEYS",
    "LINE_ENTRY",
    "MAX_CALL_SECONDS",
    "SWITCH_KEY",
    "AnswersPlatformLines",
    "LineAnswer",
    "answered_by_platform_line",
    "answerer_config",
    "converge_platform_line_answer",
    "line_languages",
    "line_message",
]
