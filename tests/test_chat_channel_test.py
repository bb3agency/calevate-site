"""A rehearsal's results are filed under the mode its turns ran in (D-847).

Our own harness answers in call mode (the agent's call prompt, model and thinking level); a
result filed under one mode is never compared with a result filed under the other.
"""

from __future__ import annotations

import uuid
from typing import Any

from apps.api.agents import test_conversations, trial_results
from apps.api.engine.test_chat import TestChatTurn
from apps.workers import agent_test_conversations as worker


class _ModeChat:
    def __init__(self, mode: str | None) -> None:
        self.mode = mode

    async def test_chat(
        self, ref: str, message: str, *, session: str | None = None
    ) -> TestChatTurn:
        return TestChatTurn(session="vr_1", reply="ok", tools=(), mode=self.mode)  # type: ignore[arg-type]


async def test_a_run_files_its_results_under_the_mode_its_turns_ran_in() -> None:
    async def _no_pause() -> None:
        return None

    scenario = test_conversations.Scenario(
        key="k", title="T", category="business", turns=("hi",), expect="E"
    )
    run_id = uuid.uuid4()
    for mode, channel in (
        ("call", "test_chat_call"),
        ("chat", "test_chat"),
        (None, "test_chat_call"),
    ):
        modes: set[Any] = set()
        await worker.talk(
            _ModeChat(mode),  # type: ignore[arg-type]
            agent_id=uuid.uuid4(),
            engine_agent_ref="ag_9",
            scenarios=[scenario],
            pause=_no_pause,
            modes=modes,
        )
        assert worker.run_channel(modes, run_id=run_id) == channel


def test_results_of_the_two_modes_are_never_compared() -> None:
    def result(channel: str | None, verdict: str) -> dict[str, Any]:
        row: dict[str, Any] = {
            "key": "k",
            "verdict": verdict,
            "owner": "script" if verdict == "failed" else None,
            "fix": "script_step" if verdict == "failed" else None,
            "passes": 1 if verdict == "passed" else 0,
            "judged_tries": 1,
        }
        return row if channel is None else {**row, "channel": channel}

    before = [result(None, "passed")]
    assert trial_results.compare(before, [result("test_chat", "failed")]).changes == {"k": "broken"}
    assert trial_results.compare(before, [result("test_chat_call", "failed")]).changes == {
        "k": "new"
    }
    assert test_conversations.result_channel({"channel": "test_chat_call"}) == "test_chat_call"
    assert test_conversations.result_channel({}) == "test_chat"
