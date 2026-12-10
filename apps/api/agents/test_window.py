"""Every typed test message to a live agent goes through here, so every test path (the agent
page's chat, a holder's rehearsal, the pre-launch test conversations) asks in one way.

The agent is tried on our own model (`agents/own_stack_chat.OwnStackChat`), which offers it the
actions it has on a call and answers each without running it: no caller, number or record is
touched by a test.
"""

from __future__ import annotations

from uuid import UUID

from apps.api.agents.own_stack_chat import OwnStackChat
from apps.api.engine.test_chat import TestChatTurn


async def send_test_message(
    engine: OwnStackChat,
    *,
    agent_id: UUID,
    engine_agent_ref: str,
    message: str,
    session: str | None = None,
) -> TestChatTurn:
    """One test message to the live agent `engine_agent_ref` (of our agent `agent_id`)."""
    del agent_id
    return await engine.test_chat(engine_agent_ref, message, session=session)


__all__ = ["send_test_message"]
