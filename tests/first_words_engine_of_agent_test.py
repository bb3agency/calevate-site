"""The dial gate's notice check reads whether calls are recorded from the engine the agent
was published on, not from the engine selected for new work (D-1097)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from apps.api.compliance import service as compliance_service


def _agent(engine_ref: str | None) -> tuple[Any, ...]:
    return (
        "I am an AI assistant.",
        "ready",
        "inbound",
        engine_ref,
        True,
        True,
        "This call is recorded.",
        "en",
        {},
        "Acme",
    )


def _engine(records: bool) -> Any:
    return SimpleNamespace(capabilities=SimpleNamespace(records_audio=records))


@pytest.mark.parametrize(
    ("engine_ref", "expected"),
    [("bolna:agent-1", False), (None, True)],
)
def test_the_recording_question_goes_to_the_agents_own_engine(
    monkeypatch: pytest.MonkeyPatch, engine_ref: str | None, expected: bool
) -> None:
    asked: list[bool] = []
    real = compliance_service.notice_fields

    def spy(posture: Any, *, call_is_recorded: bool) -> Any:
        asked.append(call_is_recorded)
        return real(posture, call_is_recorded=call_is_recorded)

    monkeypatch.setattr(compliance_service, "notice_fields", spy)
    monkeypatch.setattr(compliance_service, "engine_for", lambda _ref: _engine(False))
    monkeypatch.setattr(
        compliance_service,
        "engine_capabilities",
        lambda engine=None: engine.capabilities if engine else _engine(True).capabilities,
    )
    compliance_service._first_words_disclose(_agent(engine_ref))
    assert asked == [expected]
