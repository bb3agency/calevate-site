"""Does Google take every request a call can make? Asked of the real model, with no voice, no
hearing and no call (`python -m voice_worker.measure --shapes`).

Google validates a whole request before it answers any of it, and one fault ends the call, so this
sends each shape once and says which were refused and in what words. The requests are the loop's
own: the tools of a session that holds every one an agent can have
(`apps/api/worker/voice_measure.py`), declared by `tools.offered`, and conversations as the ledger
leaves them, asked through the service a call asks through. No tool is run: what the model answers
is not read.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import asdict, dataclass
from typing import Any, Final

from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.processors.aggregators.llm_context import LLMContext
from whyb_shared.voice_session import HandOver, VoiceSession

from voice_worker.ledger import CallLedger
from voice_worker.providers import Thinking, build_thinking, told
from voice_worker.settings import WorkerSettings
from voice_worker.tools import offered

#: The least a session may ask for, so an answer costs next to nothing.
_ANSWER_TOKENS: Final = 50
_SHORT: Final = "This is a test of a request's shape. Answer with one word."
_REASON_CHARS: Final = 300


@dataclass(frozen=True, slots=True)
class Shape:
    name: str
    model: str
    accepted: bool
    #: Google's own words for a refusal.
    why: str = ""
    input_tokens: int = 0
    output_tokens: int = 0


def _every_tool(session: VoiceSession) -> VoiceSession:
    """The session with the loop's own three tools too, which a call has only some of."""
    return session.model_copy(
        update={
            "direction": "outbound",
            "manners": session.manners.model_copy(
                update={"end_when_finished": True, "leave_on_voicemail": True}
            ),
            "hand_over": HandOver(trigger="When they ask for a person.", say_before="One moment."),
        }
    )


def _called(name: str, answer: str) -> list[Any]:
    call = {"id": "1", "type": "function", "function": {"name": name, "arguments": "{}"}}
    return [
        {"role": "assistant", "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "1", "content": answer},
    ]


def conversations(session: VoiceSession, name: str) -> dict[str, list[Any]]:
    """Every order the turns of a call can stand in; `name` is a tool the agent holds."""
    opening = {"role": "assistant", "content": session.first_words or "Hello."}
    caller = {"role": "user", "content": "Hello."}
    agent = {"role": "assistant", "content": "One moment."}
    done = json.dumps({"status": "done", "say": "Say it is done."})
    return {
        "the opening, then the caller": [opening, caller],
        "two of the agent's lines running": [opening, agent, caller],
        "words, then a tool, then its answer": [opening, caller, agent, *_called(name, done)],
        "a tool the caller spoke over": [opening, caller, *_called(name, "CANCELLED"), caller],
        "a line about this turn at the end": [opening, caller, told("Answer in one word.")],
        "the agent's own words at the end": [opening, caller, agent],
    }


async def _taken(name: str, model: str, ask: Callable[[], Awaitable[AsyncIterator[Any]]]) -> Shape:
    usage: Any = None
    try:
        async for chunk in await ask():
            usage = chunk.usage_metadata or usage
    except Exception as exc:
        return Shape(name, model, False, f"{type(exc).__name__}: {exc}"[:_REASON_CHARS])
    asked = (usage.prompt_token_count or 0) if usage else 0
    answered = (usage.candidates_token_count or 0) if usage else 0
    return Shape(name, model, True, input_tokens=asked, output_tokens=answered)


def _thinking(cfg: WorkerSettings, session: VoiceSession, prompt: str) -> Thinking:
    asked = session.model_copy(
        update={
            "system_prompt": prompt,
            "thinking": session.thinking.model_copy(update={"max_tokens": _ANSWER_TOKENS}),
        }
    )
    return build_thinking(cfg, asked, CallLedger(LLMContext()))


def requests_made(session: VoiceSession) -> int:
    """How many requests `check_shapes` sends."""
    whole = _every_tool(session)
    models = 2 if session.thinking.second_model else 1
    shapes = 1 + len(offered(whole).standard_tools) + len(conversations(session, ""))
    return models * shapes + 1


async def check_shapes(cfg: WorkerSettings, session: VoiceSession) -> list[Shape]:
    whole = _every_tool(session)
    tools = offered(whole)
    hello: list[Any] = [{"role": "user", "content": "Hello."}]
    found: list[Shape] = []
    short = _thinking(cfg, whole, _SHORT)
    real = _thinking(cfg, whole, session.system_prompt)
    for model in filter(None, (session.thinking.model, session.thinking.second_model)):

        async def asked(
            name: str,
            messages: list[Any],
            held: ToolsSchema,
            by: Thinking = short,
            on: str = model,
        ) -> None:
            context = LLMContext(messages, held)
            found.append(await _taken(name, on, lambda: by.ask(context, on)))

        for tool in tools.standard_tools:
            await asked(f"tool {tool.name}", hello, ToolsSchema(standard_tools=[tool]))
        await asked("every tool and the whole instructions", hello, tools, real)
        for name, messages in conversations(session, tools.standard_tools[0].name).items():
            await asked(name, messages, tools)

    async def again() -> AsyncIterator[Any]:
        return short.answer_again(LLMContext(hello, tools), "Answer in one word.")

    # It gives back text and no count.
    found.append(await _second_answer(session.thinking.model, again))
    return found


async def _second_answer(model: str, again: Callable[[], Awaitable[AsyncIterator[str]]]) -> Shape:
    name = "another answer, with the tools declared and not to be called"
    try:
        async for _ in await again():
            pass
    except Exception as exc:
        return Shape(name, model, False, f"{type(exc).__name__}: {exc}"[:_REASON_CHARS])
    return Shape(name, model, True)


def shapes_report(found: list[Shape]) -> dict[str, Any]:
    return {
        "shapes": [asdict(shape) for shape in found],
        "refused": sum(not shape.accepted for shape in found),
        "input_tokens": sum(shape.input_tokens for shape in found),
        "output_tokens": sum(shape.output_tokens for shape in found),
    }


def shapes_table(report: dict[str, Any]) -> str:
    rows = [
        f"{'accepted' if row['accepted'] else 'REFUSED '}  {row['model']:24} {row['name']}"
        + (f"\n          {row['why']}" if row["why"] else "")
        for row in report["shapes"]
    ]
    count = len(report["shapes"])
    last = (
        f"{report['refused']} of {count} refused: a call that makes one of these ends there."
        if report["refused"]
        else f"All {count} accepted."
    )
    spent = f"Spent {report['input_tokens']:,} input and {report['output_tokens']:,} output tokens."
    return "\n".join([*rows, "", last, spent])


__all__ = [
    "Shape",
    "check_shapes",
    "conversations",
    "requests_made",
    "shapes_report",
    "shapes_table",
]
