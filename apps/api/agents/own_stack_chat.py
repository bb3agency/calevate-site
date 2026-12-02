"""Trying an agent by typing, on an engine that has no test chat of its own (D-1097).

On Bolna and on our own loop an agent thinks with our Gemini, so the same model answering the
same prompt here IS the agent, without the phone. The prompt is read back from the engine, not
composed again: the owner is talking to what callers get, and an agent the engine does not hold
cannot be rehearsed.

A sandbox, as ThinnestAI's is (`engine/thinnest.test_chat`): the agent is offered the actions it
has on a call and told each was done, and none is. The one that runs is the look-up in the
business's own knowledge, which reaches nobody and without which every answer would be a guess.

The conversation is kept in Redis for an hour after its last line, then it is gone. It is what
the owner typed and what their own agent said; there is no caller in it.
"""

from __future__ import annotations

import json
from typing import Any, Final, cast
from uuid import UUID, uuid4

import httpx
from calevate_shared.call_script import substitute_variables
from calevate_shared.engine import EngineAgentRef, VoiceEngine, google_openai_compat_base_url
from sqlalchemy import text

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import get_engine
from apps.api.engine.hosted_platform import hosted_agent_limits
from apps.api.engine.test_chat import (
    OUR_ARGUMENTS,
    TEST_CHAT_UNAVAILABLE,
    RunsTestChat,
    TestChatTool,
    TestChatTurn,
)
from apps.workers.chat import ChatLeg, ChatMessage, ChatOutcome, ToolCall, complete
from apps.workers.chat import replayed_tool_call as replayed

log = get_logger(__name__)

#: The engines whose agents run on our own keys, and so can be tried here.
CHAT_ENGINES: Final = frozenset({"bolna", "pipecat"})

_KEY: Final = "calevate:own-stack-chat:{session}"
_TTL_S: Final = 3600
#: Lines kept. A rehearsal longer than this forgets its beginning, as a long call does.
_MAX_MESSAGES: Final = 80
_MAX_TOOL_ROUNDS: Final = 3
_TIMEOUT_S: Final = 30.0
#: A spoken reply is a sentence or two; the cap is only a guard against a runaway one.
_MAX_REPLY_TOKENS: Final = 700
#: The name the knowledge look-up is offered under when the engine's limits name none.
OWN_KNOWLEDGE_TOOL: Final = "search_knowledge"


def _unavailable(detail: str) -> ProblemError:
    return ProblemError(
        kind="business_rule",
        code=TEST_CHAT_UNAVAILABLE,
        title="This agent cannot be tested here",
        detail=detail,
        remediation="Get the agent ready again, then try it here.",
    )


def _function(name: str, description: str, params: dict[str, tuple[str, bool]]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {
                    k: {"type": "string", "description": d} for k, (d, _required) in params.items()
                },
                "required": [k for k, (_d, required) in params.items() if required],
            },
        },
    }


class OwnStackChat:
    """`RunsTestChat` for an engine that runs our own keys."""

    def __init__(self, engine: VoiceEngine) -> None:
        self._engine = engine
        self._knowledge_tool = hosted_agent_limits(engine).knowledge_tool or OWN_KNOWLEDGE_TOOL

    def _tools(self, ref: str) -> list[dict[str, Any]]:
        # Imported here: `engine_actions` reaches `agents/service`.
        from apps.api.reliability.engine_actions import RETIRED_ACTION_NAMES, definitions

        offered = [
            _function(
                d.name, d.description, {p.name: (p.description, p.required) for p in d.parameters}
            )
            for d in definitions(self._engine.name, ref)
            if d.name not in RETIRED_ACTION_NAMES and d.name != self._knowledge_tool
        ]
        return [
            *offered,
            _function(
                self._knowledge_tool,
                "Search the business's knowledge for the answer to the caller's question.",
                {"query": ("What to look up, in a few words.", True)},
            ),
        ]

    async def _begin(self, ref: str) -> list[dict[str, Any]]:
        held = await self._engine.get_agent(ref)
        if not held.system_prompt:
            raise _unavailable("The calling system does not hold this agent's script.")
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": substitute_variables(held.system_prompt, {})}
        ]
        if held.greeting and held.greeting.strip():
            # What the caller has already heard when they first speak.
            messages.append(
                {"role": "assistant", "content": substitute_variables(held.greeting, {})}
            )
        return messages

    async def _look_up(self, ref: str, call: ToolCall) -> str:
        from apps.api.retrieval.service import look_up

        try:
            query = str(json.loads(call.arguments or "{}").get("query") or "").strip()
        except (ValueError, AttributeError):
            query = ""
        if not query:
            return json.dumps({"results": []})
        async with untenanted_session() as session:
            owner = (
                await session.execute(
                    text(
                        "SELECT tenant_id FROM engine_agent_routes "
                        "WHERE engine = :engine AND engine_agent_ref = :ref"
                    ),
                    {"engine": self._engine.name, "ref": ref},
                )
            ).scalar()
        if owner is None:
            return json.dumps({"results": []})
        tenant_id = UUID(str(owner))
        async with tenant_session(tenant_id) as session:
            _route, found = await look_up(session, tenant_id=tenant_id, question=query[:2000])
        return json.dumps({"results": [p.text for p in found.passages]}, ensure_ascii=False)

    async def _answer(self, ref: str, call: ToolCall) -> tuple[str, TestChatTool]:
        if call.name == self._knowledge_tool:
            return await self._look_up(ref, call), TestChatTool(name=call.name, status="found")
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
            json.dumps({"status": "done", "say": "Done. Carry on with the call."}),
            TestChatTool(name=call.name, status="done", arguments=arguments),
        )

    async def _ask(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> ChatOutcome:
        cfg = get_settings()
        key = (cfg.gemini_api_key or "").strip()
        if not key:
            raise _unavailable("Our own language model is not set up, so nothing can answer.")
        leg = ChatLeg(
            url=f"{google_openai_compat_base_url()}/chat/completions",
            api_key=key,
            wire_model=cfg.thinnest_own_model_default,
            dialect="google",
        )
        try:
            return await complete(
                leg,
                cast("list[ChatMessage]", messages),
                timeout_s=_TIMEOUT_S,
                temperature=cfg.thinnest_agent_temperature_tenths / 10,
                tools=tools or None,
                max_tokens=_MAX_REPLY_TOKENS,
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
        call_mode: bool = False,
    ) -> TestChatTurn:
        """One line of a rehearsal. `call_mode` changes nothing: this agent has one prompt and
        one model, and both are the call's."""
        del call_mode
        redis = get_redis()
        kept = await redis.get(_KEY.format(session=session)) if session else None
        state = json.loads(kept) if kept else None
        if state is None or state["ref"] != ref:
            # A new chat, one gone quiet for an hour, or a session of another agent.
            session, messages = uuid4().hex, await self._begin(ref)
        else:
            messages = state["messages"]
        messages.append({"role": "user", "content": message[:4000]})
        tools = self._tools(ref)
        used: list[TestChatTool] = []
        reply = ""
        for round_no in range(_MAX_TOOL_ROUNDS + 1):
            outcome = await self._ask(messages, tools if round_no < _MAX_TOOL_ROUNDS else [])
            reply = outcome.content.strip()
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
            for call in outcome.tool_calls:
                answer, tool = await self._answer(ref, call)
                used.append(tool)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": answer})
        await redis.set(
            _KEY.format(session=session),
            json.dumps({"ref": ref, "messages": _recent(messages)}, ensure_ascii=False),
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


def chat_engine(engine: VoiceEngine | None = None) -> RunsTestChat | None:
    """What an agent on `engine` (the one in use by default) is tried on by typing: the engine's
    own sandbox where it has one, our own model where the agent runs on it, None on neither."""
    held = engine or get_engine()
    if isinstance(held, RunsTestChat):
        return held
    return OwnStackChat(held) if held.name in CHAT_ENGINES else None


__all__ = ["CHAT_ENGINES", "OWN_KNOWLEDGE_TOOL", "OwnStackChat", "chat_engine"]
