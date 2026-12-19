"""Trying an agent by typing, on an engine that has no test chat of its own (D-1097).

On Bolna and on our own loop an agent thinks with our Gemini, so the same model answering the
same prompt here IS the agent, without the phone. The prompt is read back from the engine, not
composed again: the owner is talking to what callers get, and an agent the engine does not hold
cannot be rehearsed.

On our own loop the model's words are not yet what a caller hears. So a reply here goes through what
the loop puts it through: repeats and next steps stopped (`whyb_shared.speech_stops`), the model
asked once more when nothing is left, and the rest made fit to be said (`whyb_shared.said_aloud`).
The agent may hang up, and its replies are as long as they may be on a call. Not here: what the loop
does with sound, and an action's own questions, because no action is run.

A sandbox: the agent is offered the actions the engine holds for it, the business's own among
them, and a hand-over while somebody is on duty. It is told each was done, and none is. The one
that runs is the look-up in the business's own knowledge, which reaches nobody and without which
every answer would be a guess; it is the search a call makes, not the dashboard's.

The conversation is kept in Redis for an hour after its last line, then it is gone. It is what
the owner typed and what their own agent said; there is no caller in it.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any, Final, cast
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel
from sqlalchemy import text
from whyb_shared.call_script import substitute_variables
from whyb_shared.config import OWN_KEY_ENGINES, EngineName
from whyb_shared.engine import (
    CallContext,
    EngineAgentRef,
    VoiceEngine,
    call_temperature,
    google_openai_compat_base_url,
)
from whyb_shared.events import Speaker
from whyb_shared.said_aloud import Wording
from whyb_shared.speech_stops import SpeechRules, SpeechWatch, Spoken
from whyb_shared.turn_checks import looks_something_up, sentences
from whyb_shared.voice_session import (
    END_CALL,
    END_CALL_ASK,
    END_CALL_NO_GOODBYE,
    HAND_OVER,
    HAND_OVER_REASON,
    HAND_OVER_REASON_ASK,
)

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import get_engine
from apps.api.engine import voice_records as records
from apps.api.engine.hosted_platform import hosted_agent_limits
from apps.api.engine.in_call_client import in_call_client
from apps.api.engine.own_stack import call_variables
from apps.api.engine.test_chat import (
    OUR_ARGUMENTS,
    TEST_CHAT_UNAVAILABLE,
    TestChatTool,
    TestChatTurn,
)
from apps.api.engine.voice_sessions import said_names, speech_rules
from apps.workers.chat import ChatLeg, ChatMessage, ChatOutcome, ToolCall, complete
from apps.workers.chat import replayed_tool_call as replayed

log = get_logger(__name__)

_KEY: Final = "whyb:own-stack-chat:{session}"
_TTL_S: Final = 3600
#: Lines kept. A rehearsal longer than this forgets its beginning, as a long call does.
_MAX_MESSAGES: Final = 80
_MAX_TOOL_ROUNDS: Final = 3
_TIMEOUT_S: Final = 30.0
#: The cap on an engine that does not say what its agents' calls have.
_MAX_REPLY_TOKENS: Final = 700
#: What every action answers here. It was not run, so anything it would have found is missing.
_DONE_SAY: Final = "Done. Carry on with the call. It gave back no details, so do not make any up."
#: The name the knowledge look-up is offered under when the engine's limits name none.
OWN_KNOWLEDGE_TOOL: Final = "search_knowledge"


class _OnOurLoop(BaseModel):
    """What our own loop would run this agent's replies on, kept with the conversation."""

    language: str
    other_languages: list[str]
    #: (name, how it is said), as a call is given them.
    names: list[tuple[str, str]]
    max_tokens: int
    temperature: float
    hangs_up: bool
    rules: SpeechRules
    can_search: bool


async def _on_our_loop(engine: str, ref: str, prompt: str) -> _OnOurLoop | None:
    """None on an engine that puts the model's words to the voice as they come."""
    if engine != records.ENGINE:
        return None
    agent = await records.read_agent(ref)
    cfg = agent.config
    return _OnOurLoop(
        language=cfg.language_primary,
        other_languages=list(cfg.languages_extra),
        names=said_names(cfg),
        max_tokens=cfg.max_reply_tokens,
        temperature=call_temperature(cfg),
        hangs_up=agent.override is not None or cfg.end_call_on_finish,
        rules=speech_rules(prompt),
        can_search=any(t["enabled"] and looks_something_up(str(t["name"])) for t in agent.tools),
    )


def _spoken(messages: list[dict[str, Any]]) -> list[Spoken]:
    """The conversation as the stops read it (`ledger.CallLedger.conversation` on a call)."""
    lines: list[Spoken] = []
    for message in messages:
        if message["role"] == "tool":
            lines.append(Spoken("tool", ""))
        elif message["role"] in ("user", "assistant") and message.get("content"):
            speaker: Speaker = "caller" if message["role"] == "user" else "agent"
            lines.append(Spoken(speaker, str(message["content"])))
    return lines


class _Reply:
    """One reply of the model's, as a caller on our loop would hear it."""

    def __init__(self, loop: _OnOurLoop, messages: list[dict[str, Any]]) -> None:
        self._wording = Wording(loop.language, loop.other_languages, loop.names)
        before = _spoken(messages)
        watch = SpeechWatch(
            loop.rules,
            language=loop.language,
            given=str(messages[0]["content"]),
            can_search=loop.can_search,
        )
        watch.catch_up(before)
        self.note = watch.note(before)
        self._gate = watch.reply(before)

    def _sayable(self, text: str) -> list[str]:
        lines = (self._wording.reply(line) for line in sentences(text))
        return [line for line in lines if line]

    async def said(
        self, outcome: ChatOutcome, ask_again: Callable[[str], Awaitable[ChatOutcome]]
    ) -> str:
        gate = self._gate
        said = [line for text in self._sayable(outcome.content) for line in gate.offer(text)]
        if outcome.tool_calls:
            return " ".join([*said, *gate.tool_called()])
        if gate.needs_another or gate.only_reacted:
            second = gate.second()
            again = (await ask_again(gate.again_note())).content
            other = [line for text in self._sayable(again) for line in second.offer(text)]
            if second.spoke:
                gate.answered_again()
                return " ".join([*said, *other, *second.close()])
        return " ".join([*said, *gate.close()])


#: What hanging up answers.
_ENDING: Final = {"status": "ending"}


def _unavailable(detail: str) -> ProblemError:
    return ProblemError(
        kind="business_rule",
        code=TEST_CHAT_UNAVAILABLE,
        title="This agent cannot be tested here",
        detail=detail,
        remediation="Get the agent ready again, then try it here.",
    )


def _function(name: str, description: str, params: dict[str, tuple[str, bool]]) -> dict[str, Any]:
    function: dict[str, Any] = {"name": name, "description": description}
    if params:
        # Google refuses a whole request over one action declared with an empty object
        # (`voice_worker/gemini_turns`).
        function["parameters"] = {
            "type": "object",
            "properties": {
                k: {"type": "string", "description": d} for k, (d, _required) in params.items()
            },
            "required": [k for k, (_d, required) in params.items() if required],
        }
    return {"type": "function", "function": function}


class OwnStackChat:
    """Typed test turns for an agent on an engine that runs our own keys."""

    def __init__(self, engine: VoiceEngine) -> None:
        self._engine = engine
        self._knowledge_tool = hosted_agent_limits(engine).knowledge_tool or OWN_KNOWLEDGE_TOOL

    async def _owner(self, ref: str) -> tuple[UUID, UUID] | None:
        """(tenant, agent) of `ref`; None for one no agent of ours holds any more."""
        async with untenanted_session() as session:
            row = (
                await session.execute(
                    text(
                        "SELECT tenant_id, agent_id FROM engine_agent_routes "
                        "WHERE engine = :engine AND engine_agent_ref = :ref"
                    ),
                    {"engine": self._engine.name, "ref": ref},
                )
            ).first()
        return None if row is None else (UUID(str(row[0])), UUID(str(row[1])))

    async def _tools(self, ref: str) -> list[dict[str, Any]]:
        """What the agent is offered on a call, read from the engine that holds it: an action
        the account may not use (a call-back on a trial) or the owner switched off is not
        there, and the business's own are."""
        held = await in_call_client(cast("EngineName", self._engine.name)).list_actions(ref)
        offered = [
            _function(
                a.name, a.description, {p.name: (p.description, p.required) for p in a.parameters}
            )
            for a in held
            if a.enabled
        ]
        owner = await self._owner(ref)
        trigger = await self._hand_over_trigger(*owner) if owner is not None else None
        if trigger is not None:
            asks = {HAND_OVER_REASON: (HAND_OVER_REASON_ASK, False)}
            offered.append(_function(HAND_OVER, trigger, asks))
        return offered

    async def _hand_over_trigger(self, tenant_id: UUID, agent_id: UUID) -> str | None:
        """When the agent would put a caller through now; None while nobody would take them."""
        # Imported here: `agents/service` reaches this module's callers.
        from apps.api.agents.handoff import spec_for
        from apps.api.agents.service import _load_agent

        async with tenant_session(tenant_id) as session:
            agent = await _load_agent(session, tenant_id, agent_id)
            spec, _duty = await spec_for(session, dict(agent))
        return None if spec is None else spec.trigger

    async def _begin(self, ref: str) -> dict[str, Any]:
        """A new conversation's state: whose it is, the model and actions of the agent's calls,
        and the instructions and opening it begins on."""
        held = await self._engine.get_agent(ref)
        if not held.system_prompt:
            raise _unavailable("The calling system does not hold this agent's script.")
        # Today's date is filled as on a call; nobody is on the line, so the rest is blank.
        values: dict[str, str | None] = {**call_variables("", CallContext(), opening="")}
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": substitute_variables(held.system_prompt, values)}
        ]
        if held.greeting and held.greeting.strip():
            # What the caller has already heard when they first speak.
            messages.append(
                {"role": "assistant", "content": substitute_variables(held.greeting, values)}
            )
        loop = await _on_our_loop(self._engine.name, ref, str(messages[0]["content"]))
        tools = await self._tools(ref)
        if loop is not None and loop.hangs_up:
            tools.append(_function(END_CALL, END_CALL_ASK, {}))
        return {
            "ref": ref,
            "loop": None if loop is None else loop.model_dump(mode="json"),
            "model": held.engine_own_model or get_settings().in_call_model_default,
            "tools": tools,
            "messages": messages,
        }

    async def _look_up(self, ref: str, call: ToolCall) -> dict[str, str]:
        from apps.api.worker.in_call_knowledge import NOT_FOUND_SAY, search_knowledge

        try:
            given = json.loads(call.arguments or "{}")
            question = str(given.get("question") or "")
            said = str(given.get("caller_words") or "")
        except (ValueError, AttributeError):
            question = said = ""
        owner = await self._owner(ref)
        if owner is None:
            return {"status": "nothing_found", "say": NOT_FOUND_SAY}
        return await search_knowledge(tenant_id=owner[0], question=question, caller_words=said)

    async def _answer(self, ref: str, call: ToolCall) -> tuple[str, TestChatTool]:
        if call.name == self._knowledge_tool:
            found = await self._look_up(ref, call)
            return (
                json.dumps(found, ensure_ascii=False),
                TestChatTool(name=call.name, status=found["status"]),
            )
        try:
            given = json.loads(call.arguments or "{}")
        except ValueError:
            given = {}
        arguments = tuple(
            (key, str(value))
            for key, value in (given.items() if isinstance(given, dict) else ())
            if key in OUR_ARGUMENTS
        )
        return (
            json.dumps({"status": "done", "say": _DONE_SAY}),
            TestChatTool(name=call.name, status="done", arguments=arguments),
        )

    async def _ask(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        model: str,
        loop: _OnOurLoop | None,
        told: str | None = None,
    ) -> ChatOutcome:
        """`told`: a line for the model about this reply alone, which is kept nowhere."""
        if told is not None:
            messages = [*messages, {"role": "user", "content": told}]
        cfg = get_settings()
        key = (cfg.gemini_api_key or "").strip()
        if not key:
            raise _unavailable("Our own language model is not set up, so nothing can answer.")
        leg = ChatLeg(
            url=f"{google_openai_compat_base_url()}/chat/completions",
            api_key=key,
            wire_model=model,
            dialect="google",
        )
        try:
            return await complete(
                leg,
                cast("list[ChatMessage]", messages),
                timeout_s=_TIMEOUT_S,
                temperature=loop.temperature if loop else cfg.call_temperature_tenths / 10,
                tools=tools or None,
                max_tokens=loop.max_tokens if loop else _MAX_REPLY_TOKENS,
                # As on the call: a spoken reply is never made to wait for a think.
                reasoning_effort="off",
            )
        except httpx.HTTPError as exc:
            log.warning("own_stack_chat_unanswered", extra={"error": type(exc).__name__})
            raise ProblemError(
                kind="dependency",
                code="test_chat_not_answered",
                title="The agent did not answer",
                detail="The model that speaks for your agent did not answer just now.",
                remediation="Send the message again in a minute.",
            ) from exc

    async def test_chat(
        self,
        ref: EngineAgentRef,
        message: str,
        *,
        session: str | None = None,
    ) -> TestChatTurn:
        """One line of a rehearsal, on the call's own prompt and model."""
        redis = get_redis()
        kept = await redis.get(_KEY.format(session=session)) if session else None
        state = json.loads(kept) if kept else None
        if state is None or state["ref"] != ref or "loop" not in state:
            # A new chat, one gone quiet for an hour, a session of another agent, or one an
            # earlier release kept without what our loop runs it on.
            session, state = uuid4().hex, await self._begin(ref)
        messages = state["messages"]
        messages.append({"role": "user", "content": message[:4000]})
        tools, model = state["tools"], state["model"]
        loop = _OnOurLoop.model_validate(state["loop"]) if state["loop"] else None
        used: list[TestChatTool] = []
        said: list[str] = []
        for round_no in range(_MAX_TOOL_ROUNDS + 1):
            spoken = _Reply(loop, messages) if loop is not None else None
            note = spoken.note if spoken is not None else None
            offered = tools if round_no < _MAX_TOOL_ROUNDS else []
            outcome = await self._ask(
                messages, offered, model=model, loop=loop, told=note.text if note else None
            )
            reply = outcome.content.strip()
            if spoken is not None:

                async def ask_again(why: str) -> ChatOutcome:
                    return await self._ask(messages, [], model=model, loop=loop, told=why)

                reply = await spoken.said(outcome, ask_again)
            said += [reply] if reply else []
            if not outcome.tool_calls:
                messages.append({"role": "assistant", "content": reply})
                break
            messages.append(
                {
                    "role": "assistant",
                    "content": reply or None,
                    "tool_calls": [replayed(c) for c in outcome.tool_calls],
                }
            )
            over = False
            for call in outcome.tool_calls:
                if call.name == END_CALL:
                    over = bool(reply)
                    say = _ENDING if over else {**_ENDING, "say": END_CALL_NO_GOODBYE}
                    answer, tool = json.dumps(say), TestChatTool(name=END_CALL, status="ending")
                else:
                    answer, tool = await self._answer(ref, call)
                used.append(tool)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": answer})
            if over:
                break
        # On a call everything said before and after an action is one turn of the agent's.
        reply = " ".join(said) if loop is not None else reply
        await redis.set(
            _KEY.format(session=session),
            json.dumps({**state, "messages": _recent(messages)}, ensure_ascii=False),
            ex=_TTL_S,
        )
        return TestChatTurn(
            session=str(session),
            reply=reply,
            tools=tuple(tool.name for tool in used),
            failed_part_way=not reply,
            tool_results=tuple(used),
            mode="call",
        )


def _recent(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The prompt and the last lines, cut only where a person speaks: a tool's answer without
    the request it answers is refused by the model."""
    if len(messages) <= _MAX_MESSAGES:
        return messages
    tail = messages[-(_MAX_MESSAGES - 1) :]
    start = next((i for i, m in enumerate(tail) if m["role"] == "user"), 0)
    return [messages[0], *tail[start:]]


def chat_engine(engine: VoiceEngine | None = None) -> OwnStackChat | None:
    """What an agent on `engine` (the one in use by default) is tried on by typing: our own
    model where the agent runs on it, None on an engine that runs no call (the fake)."""
    held = engine or get_engine()
    return OwnStackChat(held) if held.name in OWN_KEY_ENGINES else None


__all__ = ["OWN_KNOWLEDGE_TOOL", "OwnStackChat", "chat_engine"]
