"""A step list the person wrote reaches the script writer in their words, not the model's."""

from __future__ import annotations

import json
from pathlib import Path

from apps.api.agents.owner_plan import owner_plan
from apps.api.agents.owner_plan_text import laid_out
from apps.api.copilot.script_actions import (
    _as_main_task,
    _DraftArgs,
    _from_the_latest,
    _with_owners_steps,
    _with_owners_words,
)

CASE = Path(__file__).resolve().parents[3] / (
    "tests/fixtures/script_writer_cases/cases/rytu_khata_owner_steps.json"
)
STEPS = json.loads(CASE.read_text(encoding="utf-8"))["instruction"]
#: Their words with their line breaks kept, as `laid_out` keeps a request.
KEPT = laid_out(STEPS)

# What the model passed on, 25 Nov 2026 22:56 IST, for that list.
SUMMARY = (
    "Rewrite the introduction part of the script in Telugu. Right after the opening, state who "
    "is calling and from Rytu Khata. Only include this introduction step."
)


def test_the_persons_step_list_replaces_the_models_summary_of_it() -> None:
    ask = _with_owners_steps({"tone": "warm", "instruction": SUMMARY}, (STEPS,))
    assert ask == {"tone": "warm", "instruction": KEPT}
    assert owner_plan(ask["instruction"]) is not None


def test_a_short_go_ahead_after_the_list_still_sends_the_list() -> None:
    ask = _with_owners_steps({"instruction": SUMMARY}, (STEPS, "yes, do it"))
    assert ask["instruction"] == KEPT


def test_an_older_list_never_overrides_a_later_different_request() -> None:
    later = "Make the closing line warmer and mention they can call us any time with a doubt."
    ask = _with_owners_steps({"instruction": later}, (STEPS, "ok", later))
    assert ask["instruction"] == later


def test_a_request_with_no_step_list_is_passed_on_as_the_model_wrote_it() -> None:
    ask = _with_owners_steps({"instruction": SUMMARY}, ("Please make the intro warmer.",))
    assert ask["instruction"] == SUMMARY
    assert _with_owners_steps({}, ()) == {}


def test_a_model_request_that_already_keeps_the_plan_is_left_alone() -> None:
    ask = _with_owners_steps({"instruction": KEPT}, ("unrelated",))
    assert ask["instruction"] == KEPT


def test_a_short_new_request_does_not_bring_back_the_list_before_it() -> None:
    """FAILS IF: "Make the greeting shorter" after an answered step list sends that list to
    the writer again as the request."""
    short = "Make the greeting shorter."
    ask = _with_owners_steps({"instruction": short}, (STEPS, short))
    assert ask["instruction"] == short
    assert "owner_words" not in _with_owners_words(ask, (STEPS, short))


def test_an_older_topic_is_not_passed_on_as_a_new_request() -> None:
    older = "Tell callers the users log in with a password instead of an OTP."
    latest = (
        "People call this number for help with the app. Greet them, ask what they need, "
        "and help them install it."
    )
    stale = {"instruction": "Users log in with a password instead of an OTP."}
    assert _from_the_latest(stale, (older, latest)) == {"instruction": latest}
    fresh = {"instruction": "Greet them and help them install the app."}
    assert _from_the_latest(fresh, (older, latest)) == fresh
    # A short message may refer back, so the model's reading of it stands.
    assert _from_the_latest(stale, (older, "Do what I said about signing in.")) == stale


def test_a_short_answer_in_another_language_is_never_lost_from_the_main_task() -> None:
    said = ("Write the script for this line.", "యాప్ వాడటంలో సహాయం చేయండి")
    task = _as_main_task(_DraftArgs(), {"instruction": "Help callers install it"}, said)
    assert task == "\n".join(said)
