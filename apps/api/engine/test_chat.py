"""One turn of a test conversation with an agent, run on our own keys: the pre-launch test
conversations (founder decision 11, 10 Oct 2026, `agents/test_conversations.py`,
`agents/own_stack_chat.py`).

One turn in, the reply and the tools the agent used out.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

#: The machine code for "this agent cannot be tested here right now".
TEST_CHAT_UNAVAILABLE: Final = "engine_test_chat_unavailable"

#: How a test turn was run: as the agent's chat, or with its call prompt, model and thinking
#: level (D-847). A reply in one mode is not comparable with a reply in the other.
TestChatMode = Literal["chat", "call"]


@dataclass(frozen=True, slots=True)
class TestChatTool:
    """One tool the agent used in a turn."""

    name: str
    #: False when the engine reported the tool failed.
    ok: bool = True
    #: The `status` word one of OUR actions answered with (`worker/engine_actions`), when the
    #: tool was ours and the engine passed our answer back; None otherwise.
    status: str | None = None
    #: What the agent passed one of OUR actions, for the parameters `OUR_ARGUMENTS` names
    #: only.
    arguments: tuple[tuple[str, str], ...] = ()


#: The parameters of our own actions a test turn reports back (`TestChatTool.arguments`):
#: the call-back's day and time (`reliability/engine_actions.definitions`,
#: `arrange_return_call`), which the rehearsal says as "Would book a call-back for 5 PM".
OUR_ARGUMENTS: Final = frozenset({"callback_date", "callback_time"})


@dataclass(frozen=True, slots=True)
class TestChatTurn:
    """What the agent answered to one message."""

    #: Pass back to continue the same conversation.
    session: str
    reply: str
    #: The tool names the agent used, in order, as the engine names them.
    tools: tuple[str, ...]
    #: The reply stopped part-way; `reply` holds what came before.
    failed_part_way: bool = False
    #: The same tools with what each answered, in order. Empty from an adapter that cannot
    #: say; `tools` is always filled.
    tool_results: tuple[TestChatTool, ...] = ()
    #: The mode the turn ran in, as the engine stated it, or as asked where asking for none
    #: means chat; None when call mode was asked for and the engine did not confirm it.
    mode: TestChatMode | None = "chat"


__all__ = [
    "OUR_ARGUMENTS",
    "TEST_CHAT_UNAVAILABLE",
    "TestChatMode",
    "TestChatTool",
    "TestChatTurn",
]
