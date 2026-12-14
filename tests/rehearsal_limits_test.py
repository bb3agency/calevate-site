"""Rehearsing a guided call (D-904): a paying owner's test call from their own number runs as
long as the agent's own cap (at most 15 minutes), and a saved test may hold 20 caller lines."""

from __future__ import annotations

import pytest
from apps.api.agents.paid_test_calls import own_number_call_seconds
from apps.api.core.settings import get_settings
from apps.api.teach.models import MAX_CASE_LINES


def test_an_own_number_test_call_follows_the_agents_cap_up_to_fifteen_minutes() -> None:
    shared = get_settings().trial_call_max_seconds
    assert get_settings().own_number_test_max_seconds == 900
    assert own_number_call_seconds(600) == 600
    assert own_number_call_seconds(1200) == 900
    assert own_number_call_seconds(60) == shared, "never shorter than the shared line's"
    assert own_number_call_seconds(None) >= shared


def test_the_own_number_ceiling_is_the_console_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "own_number_test_max_seconds", 600)
    assert own_number_call_seconds(1200) == 600
    # Never below the shared line's, even when the ceiling is set under it.
    monkeypatch.setattr(settings, "own_number_test_max_seconds", 60)
    assert own_number_call_seconds(1200) == settings.trial_call_max_seconds


def test_a_saved_test_holds_twenty_lines() -> None:
    assert MAX_CASE_LINES == 20
