"""What an owner reads about a call says only what the call did.

Two offline golden sets in `tests/fixtures/call_reading_golden.json`, scored by the shipped
code, never a model:

* `reading`: summaries, headlines and next steps as a model wrote them, against what the
  platform holds about the call (a booked call back, a hand-over that connected, an in-call
  action that completed). A claim the facts do not hold is corrected; a true sentence comes
  back byte for byte. Precision and recall over the set are both pinned at 1.0, because the
  checks are deterministic: a regression in either direction is a red test, not a drift.
* `translation`: a redacted call line and a candidate English rendering, with the numbers
  and placeholders the English lost.

Every gate here is shown to gate (`test_the_golden_set_catches_a_checker_that_lets_claims_
through`, `..._a_checker_that_trusts_every_translation`), the practice
`tests/eval_quality_test.py` set for the extraction set.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from apps.api.db.session import tenant_session
from apps.workers import call_language, chat, pipeline, reading_truth
from apps.workers.reading_truth import BookedFacts
from sqlalchemy import text
from tests.pipeline_audit_test import _completed_call, _run_pipeline, _scalar
from tests.pipeline_audit_test import _stub_storage as _stub_storage

GOLDEN = json.loads(
    (Path(__file__).parent / "fixtures" / "call_reading_golden.json").read_text(encoding="utf-8")
)


def _facts(raw: dict[str, Any]) -> BookedFacts:
    at = raw.get("callback_at")
    return BookedFacts(
        callback_at=datetime.fromisoformat(at) if at else None,
        callback_booked=bool(at),
        handed_over=bool(raw.get("handed_over")),
        acted=bool(raw.get("acted")),
    )


def _stored(case: dict[str, Any]) -> str | None:
    """What the pipeline would store for the case's field."""
    facts = _facts(case["facts"])
    if case["field"] == "summary":
        return reading_truth.checked(case["text"], facts)
    if case["field"] == "headline":
        return reading_truth.checked_headline(case["text"], facts)
    return reading_truth.checked_next_step(case["text"], facts)


def _misses(case: dict[str, Any], stored: str | None) -> list[str]:
    """How the stored text falls short of the case, empty when it passes."""
    out = stored or ""
    wrong: list[str] = []
    changed = out != case["text"]
    if changed != case["changed"]:
        wrong.append(f"changed={changed}, expected {case['changed']}")
    if "equals" in case and out != case["equals"]:
        wrong.append(f"stored {out!r}")
    wrong += [f"lost {word!r}" for word in case.get("kept", []) if word not in out]
    wrong += [f"still says {word!r}" for word in case.get("gone", []) if word in out]
    if case["field"] != "next_step" and reading_truth.unsupported(out, _facts(case["facts"])):
        wrong.append("still claims what the facts do not hold")
    return wrong


def _score(stored_of: Callable[[dict[str, Any]], str | None]) -> dict[str, list[str]]:
    return {
        case["id"]: misses
        for case in GOLDEN["reading"]
        if (misses := _misses(case, stored_of(case)))
    }


def test_every_reading_case_is_stored_true_to_the_call() -> None:
    """FAILS IF: a summary, headline or next step keeps a booking, a call back or a
    hand-over the platform does not hold, loses the day, time or detail beside it, or a
    true sentence is rewritten."""
    assert _score(_stored) == {}


def test_reading_checks_have_full_precision_and_recall_on_the_golden_set() -> None:
    """The confusion matrix of "corrected or not" over the set. Precision is the owner's
    trust (a true sentence never rewritten); recall is the claim never repeated as fact."""
    tp = fp = fn = 0
    for case in GOLDEN["reading"]:
        changed = (_stored(case) or "") != case["text"]
        tp += changed and case["changed"]
        fp += changed and not case["changed"]
        fn += case["changed"] and not changed
    assert tp > 0
    assert tp / (tp + fp) == 1.0, "precision"
    assert tp / (tp + fn) == 1.0, "recall"
    # The set carries both kinds, so neither number is vacuous.
    assert sum(not case["changed"] for case in GOLDEN["reading"]) >= 10


def test_the_golden_set_catches_a_checker_that_lets_claims_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The gate gates: with the claim reader switched off, the set goes red on exactly the
    cases that carry an unsupported claim, and on no true one."""
    monkeypatch.setattr(reading_truth, "claims", lambda clause, facts: frozenset())
    failed = _score(_stored)
    claim_cases = {
        case["id"]
        for case in GOLDEN["reading"]
        if case["changed"] and not ("equals" in case and case["field"] == "next_step")
    }
    assert claim_cases and claim_cases <= set(failed)
    assert not {case["id"] for case in GOLDEN["reading"] if not case["changed"]} & set(failed)


def test_every_translation_case_reports_what_the_english_lost() -> None:
    """FAILS IF: an English line that changed or dropped an amount, a time, a count or a
    placeholder reads as faithful, or a faithful one (another form of the same time, Telugu
    digits, a number the line said in words) is refused."""
    wrong = {
        case["id"]: got
        for case in GOLDEN["translation"]
        if (got := call_language.unfaithful(case["source"], case["english"])) != case["lost"]
    }
    assert wrong == {}


def test_the_golden_set_catches_a_checker_that_trusts_every_translation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(call_language, "must_keep", lambda source: {})
    lost_cases = [case for case in GOLDEN["translation"] if case["lost"]]
    assert lost_cases
    assert all(
        call_language.unfaithful(case["source"], case["english"]) == [] for case in lost_cases
    )


# --- the language pass: one repair round, then nothing rather than a wrong figure ---------


def _source_line(case_id: str) -> str:
    return next(case["source"] for case in GOLDEN["translation"] if case["id"] == case_id)


def _english(case_id: str) -> str:
    return next(case["english"] for case in GOLDEN["translation"] if case["id"] == case_id)


async def test_a_line_that_lost_its_amount_is_asked_again_and_kept_once_faithful(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: an English line that turned "1,500" into words is stored, or the repair
    round asks again for lines that were already right."""
    prompts: list[str] = []

    async def _complete(leg: chat.ChatLeg, messages: Any, **kw: Any) -> chat.ChatOutcome:
        prompt = str(messages[0]["content"])
        prompts.append(prompt)
        if len(prompts) == 1:
            body = {
                "turns": [
                    {"i": 0, "en": _english("te_amount_turned_into_words")},
                    {"i": 1, "en": _english("te_time_written_another_way")},
                ]
            }
        else:
            body = {"turns": [{"i": 0, "en": _english("te_amount_kept_as_digits")}]}
        return chat.ChatOutcome(content=json.dumps(body), finish_reason="stop", usage=None)

    monkeypatch.setattr(chat, "complete", _complete)
    done = await call_language.run_language_pass(
        api_key="k",
        language="te-IN",
        turns=[
            (0, _source_line("te_amount_kept_as_digits")),
            (1, _source_line("te_time_written_another_way")),
        ],
        summary_en="",
        summary_local="",
    )

    assert done.turns_en == {
        0: _english("te_amount_kept_as_digits"),
        1: _english("te_time_written_another_way"),
    }
    assert done.unfaithful == 0 and done.failed is False
    assert len(prompts) == 2
    repair = prompts[1]
    assert '"keep": ["1,500"]' in repair
    rows = [json.loads(r) for r in repair.split("one JSON object per line):\n")[1].split("\n") if r]
    assert [row["i"] for row in rows] == [0], "only the line that was wrong is asked again"


async def test_a_line_still_wrong_after_the_repair_is_left_without_english(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: the pass stores an English line with a changed figure, or asks more than
    once more (the round is bounded)."""
    asked = 0

    async def _complete(leg: chat.ChatLeg, messages: Any, **kw: Any) -> chat.ChatOutcome:
        nonlocal asked
        asked += 1
        body = {"turns": [{"i": 0, "en": _english("hi_count_changed")}]}
        return chat.ChatOutcome(content=json.dumps(body), finish_reason="stop", usage=None)

    monkeypatch.setattr(chat, "complete", _complete)
    done = await call_language.run_language_pass(
        api_key="k",
        language="hi-IN",
        turns=[(0, _source_line("hi_count_changed"))],
        summary_en="",
        summary_local="",
    )

    assert asked == 2
    assert done.turns_en == {}
    assert done.unfaithful == 1
    assert done.failed is False, "the provider answered; nothing for a retry to change"


async def test_a_summary_that_changed_a_figure_is_repaired_or_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: an English summary written from the call-language one keeps a changed
    amount; the repaired one is stored."""
    local = _source_line("te_lakh_kept")
    answers = iter(
        [
            {"turns": [], "summary_en": "The caller's budget is 4,500,000."},
            {"turns": [], "summary_en": "The caller's budget is 45 lakh."},
        ]
    )

    async def _complete(leg: chat.ChatLeg, messages: Any, **kw: Any) -> chat.ChatOutcome:
        return chat.ChatOutcome(content=json.dumps(next(answers)), finish_reason="stop", usage=None)

    monkeypatch.setattr(chat, "complete", _complete)
    done = await call_language.run_language_pass(
        api_key="k", language="te-IN", turns=[], summary_en="", summary_local=local
    )

    assert done.summary_en == "The caller's budget is 45 lakh."
    assert done.unfaithful == 0


def test_the_prompt_asks_for_the_same_digits_and_the_speaker_s_register() -> None:
    """The prompt names what the check holds it to, so a faithful first answer is the
    usual case and the repair round the exception."""
    prompt = call_language._prompt(
        language="Telugu",
        tag="te-IN",
        turns=[(0, "line")],
        summary_en="",
        summary_local="",
        want_summaries=False,
    )
    assert "same digits as the line" in prompt
    assert "polite or casual" in prompt
    assert "in English letters as they sound" in prompt


# --- the pipeline's summary precedence -----------------------------------------------------


def test_an_engine_summary_claiming_a_booking_gives_way_to_ours() -> None:
    """FAILS IF: the engine's "booked" stands beside a model summary that states the call
    truly; with no summary of ours, the engine's stands corrected."""
    claim = "The agent booked a site visit for Saturday at 5 pm."
    ours = "The caller agreed to visit the site on Saturday at 5 pm."
    english, _local, source, _ = pipeline._settle_summaries(
        engine_summary=claim,
        model_summary=ours,
        stored_local="",
        language="en-IN",
        booked=BookedFacts(),
    )
    assert (english, source) == (ours, "extraction")

    english, _local, source, _ = pipeline._settle_summaries(
        engine_summary=claim,
        model_summary="",
        stored_local="",
        language="en-IN",
        booked=BookedFacts(),
    )
    assert source == "engine"
    assert english == "The agent agreed a site visit for Saturday at 5 pm."

    # A real booking leaves the engine's words alone.
    english, _local, source, _ = pipeline._settle_summaries(
        engine_summary=claim,
        model_summary=ours,
        stored_local="",
        language="en-IN",
        booked=BookedFacts(acted=True),
    )
    assert (english, source) == (claim, "engine")


# --- end to end: the facts are read from the call's own rows -------------------------------


async def _call_agent(tenant_id: uuid.UUID, call_id: uuid.UUID) -> uuid.UUID:
    return uuid.UUID(
        str(await _scalar(tenant_id, "SELECT agent_id FROM calls WHERE id = :c", c=call_id))
    )


async def test_the_pipeline_stores_the_booked_call_back_and_softens_an_unheld_booking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End to end at STEP 3d: a call back booked on the call (a `scheduled_callbacks` row)
    is the next step at its own time, and the engine summary's "booked a site visit", with no
    action behind it, is stored as agreed."""
    original = pipeline.post_call_truth
    claim = (
        "The caller wants a two-bedroom flat. The agent booked a site visit for Saturday "
        "at 5 pm, and a call back was scheduled for the evening."
    )

    async def _engine_summary(*args: Any, **kwargs: Any) -> Any:
        snapshot = await original(*args, **kwargs)
        return snapshot.model_copy(update={"engine_summary": claim})

    monkeypatch.setattr(pipeline, "post_call_truth", _engine_summary)
    tenant_id, execution_id, call_id = await _completed_call("booked_reading")
    promised = datetime(2026, 11, 30, 12, 30, tzinfo=UTC)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO scheduled_callbacks (id, tenant_id, agent_id, source_call_id, "
                "source_execution_id, phone_e164, requested_at, booked_at) "
                "VALUES (:id, :t, :a, :c, :ex, '+919800000001', :at, now())"
            ),
            {
                "id": uuid.uuid4(),
                "t": tenant_id,
                "a": await _call_agent(tenant_id, call_id),
                "c": call_id,
                "ex": execution_id,
                "at": promised,
            },
        )
        facts = await reading_truth.load_booked_facts(session, tenant_id, call_id)
    assert facts == BookedFacts(callback_at=promised, callback_booked=True)

    await _run_pipeline(tenant_id, call_id, execution_id)

    summary = await _scalar(tenant_id, "SELECT summary FROM calls WHERE id = :c", c=call_id)
    next_step = await _scalar(tenant_id, "SELECT next_step FROM calls WHERE id = :c", c=call_id)
    assert "agreed a site visit for Saturday at 5 pm" in summary
    assert "a call back was scheduled for the evening" in summary, "the booked one stands"
    assert next_step == "Call back booked for Mon 30 Nov, 6:00 pm."


async def test_a_hand_over_that_connected_is_read_from_the_call() -> None:
    tenant_id, execution_id, call_id = await _completed_call("handed_reading")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO handoff_attempts (id, tenant_id, agent_id, source_execution_id, "
                "source_call_id, destination_e164, started_at, reason, summary, outcome, "
                "settled_at, leg_duration_s, created_at, updated_at) "
                "VALUES (:i, :t, :a, :ex, :c, '+919000011111', now(), 'Asked for a person', "
                "'Wants the manager', 'connected', now(), 42, now(), now())"
            ),
            {
                "i": uuid.uuid4(),
                "t": tenant_id,
                "a": await _call_agent(tenant_id, call_id),
                "ex": execution_id,
                "c": call_id,
            },
        )
        facts = await reading_truth.load_booked_facts(session, tenant_id, call_id)
    assert facts == BookedFacts(handed_over=True)
