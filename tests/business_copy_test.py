"""D-827: each client's AI-written examples and suggestions.

The shape and its text rules, the Gemini-only ladder, the job (inputs hash, allowance, trial
absorption, metering, failure), the row's tenancy and erasure, the starter lines that never
replace an owner's words, the routes and the wiring. The model is faked at `ask_json` or at
`chat.complete`; the database, the ledger and the outbox are real.
"""

from __future__ import annotations

import copy as copylib
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from apps.api.agents import starters
from apps.api.agents.trade_playbooks import NEXT_STEP_TITLE
from apps.api.billing import rates
from apps.api.billing.ai_quota import read_ai_quota
from apps.api.billing.models import (
    ABSORBED_ASSIST_FEATURES,
    ASSIST_FEATURE_BUSINESS_COPY,
    ASSIST_FEATURE_BUSINESS_COPY_ABSORBED,
)
from apps.api.core import provider_health
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import admin_session, tenant_session
from apps.api.main import app
from apps.api.tenancy import business_copy
from apps.api.tenancy.models import BUSINESS_COPY_STOP_REASONS, BUSINESS_COPY_TRIGGERS
from apps.workers import business_copy as worker
from apps.workers import chat, retention, script_assist
from apps.workers.extraction import GOOGLE_PROVIDER, AssistCapability, TenantModelLeg
from apps.workers.settings import CRON_JOBS, WorkerSettings
from calevate_shared.call_script import SOUNDS_LIKE_MAX, ConversationStage
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.api_security_test import _make_tenant
from tests.conftest import (
    create_org_with_receptionist,
    make_tenant_with_pip,
    turn_pip_on_for_tests,
)

MODEL = "gemini-3.1-flash-lite"
LEG = TenantModelLeg(model=MODEL, provider="google", serves_dashboard=True)


def _starter_count(job: str) -> int:
    return len(starters.CATALOGUE[(starters.NEUTRAL_VERTICAL, job)].steps)  # type: ignore[index]


#: The business profile's examples, no longer asked for (`RETIRED_PLACEHOLDERS`); a copy
#: stored before then has them.
RETIRED: dict[str, str] = {
    "branch_label": "Kukatpally shop",
    "service_name": "Cold-pressed groundnut oil (1 litre)",
    "service_price": "320",
    "service_note": "Fresh batch every Monday",
    "ask_on_arrival": "depends on the day's stock",
    "faq_question": "Do you deliver to Miyapur?",
    "staff_name": "Ramesh Rao",
    "staff_spoken": "RAA-mesh RAO",
    "staff_role": "Owner",
    "staff_why_it_matters": "regular customers ask for the owner by name",
    "booking_rules": "Orders before 6 pm are packed the same day. Never promise stock.",
    "contact_name": "Shop counter",
}

#: The keys prompt version 2 added; a copy stored under version 1 has none of them.
V2_PLACEHOLDERS: dict[str, str] = {
    "teach_note": "Groundnut oil is 320 rupees a litre. We deliver in Miyapur. No stock promises.",
    "business_line": "a cold-pressed oil shop in Kukatpally",
    "agent_role": "You answer the phone for the oil shop. You help callers choose and order.",
    "call_goal": "Answer their question and take the order with the delivery area.",
    "outbound_purpose": "Our fresh groundnut oil is in, so I am calling to tell you.",
    "call_ending": "Confirm the order and the delivery area, thank them and say goodbye.",
    "pronounce_word": "Kukatpally",
    "pronounce_say_as": "Koo-kut-pul-lee",
    "script_change": "When someone asks for a discount, offer free delivery instead",
    "script_change_idea": "Ask the delivery area before the order",
    "fact_question": "Do you deliver on Sundays?",
    "fact_answer": "No, we deliver Monday to Saturday.",
    "test_expectation": "Look up groundnut oil in our knowledge and give the price.",
    "campaign_name": "New batch reminder",
    "message_title": "Order ready",
    "message_body": "Your oil order is ready for pickup, {{1}}. Thank you.",
    "outcome_label": "Wants to order",
    "outcome_meaning": "The caller wants to order oil from us.",
}


def copy_dict() -> dict[str, Any]:
    """A valid answer for a neutral (non-clinic) account."""
    return {
        "placeholders": {
            "knowledge_title": "This week's oil prices",
            "knowledge_answer": "Free home delivery on orders above 500 rupees within 5 km.",
            "extraction_reason": "so we can pack the order before the customer arrives",
            "script_brief": "We sell cold-pressed oils in Hyderabad. Take the order.",
            "extraction_label": "Oil wanted",
            "extraction_options": "Pickup, Home delivery",
            "end_call_rules": "Never promise stock without checking.\nAlways offer a call back.",
            "lead_search": "groundnut oil for Saturday",
            "booking_job_title": "Take orders",
            "booking_job_line": "Your agent can check your calendar and book pickup times.",
            **V2_PLACEHOLDERS,
        },
        "steps": [
            {"name": "Find out what they need", "example_line": "Cheppandi andi, em kavali?"},
            {"name": "Take the order", "example_line": "Enni litres kavali andi?"},
            {"name": "Confirm and close", "example_line": "Sare andi, order ready chestham."},
        ],
        "starter_lines": {
            job: [f"Line {chr(65 + i)} andi" for i in range(_starter_count(job))]
            for job in starters.LINE_SETS
        },
        "caller_details": ["Oil wanted", "Quantity", "Delivery area"],
        "example_questions": [
            "Do you deliver on Sundays?",
            "Is the oil cold-pressed?",
            "Can I pay on delivery?",
        ],
        "screen_guide": {"suggested": False, "reason": ""},
        # Deep: a test that edits a judgement must not edit the next test's answer.
        **copylib.deepcopy(V4_PROFILE),
        # Prompt version 5 (G1-3): the ready-made agents' own words.
        "starter_words": {
            "answer_name": "Oil counter",
            "calling_name": "Customer follow-up",
            "topics": "the oils, prices, pickup or delivery",
            "capture": "the oil they want, how much, and pickup or delivery",
            "caution": "Never promise stock without checking.",
        },
    }


def _capability(applies: bool, reason: str) -> dict[str, Any]:
    return {"reason": reason, "applies": applies}


#: The fields prompt version 4 added; a copy stored under version 3 has none of them.
V4_PROFILE: dict[str, Any] = {
    "capabilities": {
        "takes_bookings": _capability(False, "Callers order oil; nobody books a time."),
        "takes_orders": _capability(True, "Callers order oil for pickup or delivery."),
        "quotes_prices": _capability(True, "The shop lists its oil prices."),
        "has_premises": _capability(True, "Callers can come to the shop in Kukatpally."),
        "sells": _capability(True, "It sells oil to its callers."),
        "health_business": _capability(False, "It is an oil shop."),
    },
    "objections": [
        {
            "caller_says": "Konchem ekkuva ga undi andi",
            "how_to_answer": "Say what makes the oil worth it, once, and offer the smaller pack.",
        }
    ],
    "caller_noun": "Customer",
    "pip_questions": ["Who asked for delivery this week?", "Which oil do callers ask about most?"],
}


def _not_selling() -> dict[str, Any]:
    """An answer for a free app's helpline: no bookings, no orders, nothing sold."""
    raw = copy_dict()
    caps = raw["capabilities"]
    caps["takes_bookings"] = _capability(False, "Users call for help with the app.")
    caps["takes_orders"] = _capability(False, "Nothing is ordered on these calls.")
    caps["quotes_prices"] = _capability(False, "The app is free.")
    caps["has_premises"] = _capability(False, "Users never visit an office.")
    caps["sells"] = _capability(False, "A free app helping its registered users.")
    raw["placeholders"]["booking_job_title"] = ""
    raw["placeholders"]["booking_job_line"] = ""
    raw["caller_noun"] = "farmer"
    raw["starter_words"] = {
        "answer_name": "Help desk",
        "calling_name": "User follow-up",
        "topics": "what you offer",
        "capture": "what they need",
        "caution": "Never promise anything your facts do not say; say the team will confirm.",
    }
    return raw


def _inputs(*, owner_words: str = "Business name: Green Oils") -> worker.Inputs:
    steps = {
        job: tuple(
            (s.title, s.instruction)
            for s in starters.CATALOGUE[(starters.NEUTRAL_VERTICAL, job)].steps  # type: ignore[index]
        )
        for job in starters.LINE_SETS
    }
    description = f"Business name: Green Oils\n{OWNER_SAYS}"
    return worker.Inputs(
        description=description,
        language="te-IN",
        vertical="retail",
        owner_words=owner_words,
        starter_steps=steps,
        inputs_hash="0" * 64,
        evidence=worker.evidence_of(description),
    )


#: What the test business says about itself, which a model's verdicts quote.
OWNER_SAYS = (
    "In the owner's words: we sell cold-pressed oils from our shop in Kukatpally and take "
    "orders for pickup or delivery"
)
#: The words of `OWNER_SAYS` `answer_dict` quotes for every verdict.
QUOTE = "cold-pressed oils"


async def owner_says(tenant_id: uuid.UUID, overview: str = OWNER_SAYS) -> None:
    """Give a test account the owner's overview `answer_dict`'s verdicts quote, so a run with
    a faked model stores them rather than keeping them unknown."""
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO company_trainings (id, tenant_id, overview) VALUES (:id, :tid, :o) "
                "ON CONFLICT (tenant_id) DO UPDATE SET overview = EXCLUDED.overview"
            ),
            {"id": uuid7(), "tid": tenant_id, "o": overview},
        )


def answer_dict(raw: dict[str, Any] | None = None, *, quote: str = QUOTE) -> dict[str, Any]:
    """`raw` (else `copy_dict()`) as the model answers it: every capability quoting the
    owner's words (prompt version 9). `copy_dict` is the stored shape, which has no quote."""
    answer = copylib.deepcopy(raw if raw is not None else copy_dict())
    answer["capabilities"] = {
        key: {"evidence": quote, **judged} for key, judged in answer["capabilities"].items()
    }
    return answer


# --- 1. the shape and its rules -----------------------------------------------------------


def test_a_valid_answer_parses() -> None:
    parsed = worker.parse_answer(copy_dict(), inputs=_inputs())
    assert parsed.placeholders.knowledge_title == "This week's oil prices"
    assert len(parsed.steps) == 3


def test_the_placeholder_keys_are_the_web_tables_keys_less_the_two_shown_before_an_account() -> (
    None
):
    """FAILS IF: the generated set drifts from `verticalExamples.ts`'s keys."""
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[1] / "apps/web/src/lib/verticalExamples.ts"
    ).read_text(encoding="utf-8")
    block = source.split("export interface VerticalExamples {", 1)[1].split("}", 1)[0]
    import re

    web_keys = re.findall(r"readonly (\w+):", block)
    snake = {re.sub(r"(?<!^)([A-Z])", r"_\1", k).lower() for k in web_keys}
    assert snake - {"org_name", "org_slug"} == set(business_copy.PLACEHOLDER_KEYS)


@pytest.mark.parametrize(
    ("path", "value", "rule"),
    [
        (("placeholders", "campaign_name"), "**Oil**", "no markdown"),
        (("placeholders", "knowledge_title"), "Prices from Gemini", "technology company"),
        (("placeholders", "lead_search"), "Doctor's desk", "medical words"),
        (("placeholders", "fact_question"), "Two\nlines", "one line"),
        (("placeholders", "end_call_rules"), "One\nTwo\nThree", "two rules"),
        (("caller_details", 0), "Area 🙂", "no emoji"),
        (("placeholders", "teach_note"), "We see patients every morning.", "medical words"),
        (("placeholders", "business_line"), "a shop run on **Claude**", "no markdown"),
        (("placeholders", "message_body"), "Your order is ready.", "exactly one {{1}}"),
        (("placeholders", "message_body"), "Hi {{1}}, {{2}} is ready.", "exactly one {{1}}"),
        (("placeholders", "message_body"), "{{1}}, your order is ready.", "inside the sentence"),
        (("placeholders", "message_body"), "Your order is ready, {{1}}.", "inside the sentence"),
        (("placeholders", "outbound_purpose"), "You enquired with us last week.", "enquired"),
        (("placeholders", "outbound_purpose"), "You had asked about our oil.", "enquired"),
    ],
)
def test_a_broken_rule_is_sent_back_by_path_never_by_text(
    path: tuple[Any, ...], value: str, rule: str
) -> None:
    raw = copy_dict()
    raw[path[0]][path[1]] = value
    with pytest.raises(script_assist.UnusableAnswerError) as unusable:
        worker.parse_answer(raw, inputs=_inputs())
    assert rule in unusable.value.problems
    assert value not in unusable.value.problems


def test_a_stored_reason_for_calling_that_claims_an_enquiry_is_not_shown() -> None:
    """FAILS IF: a copy written before the rule still teaches "you enquired with us" as the
    example reason for every call (audit 8 Nov 2026, D-01)."""
    from apps.api.tenancy.business_copy_routes import render

    raw = copy_dict()
    raw["placeholders"]["outbound_purpose"] = "You enquired with us last week, so I am calling."
    stored = business_copy.GeneratedCopy.model_validate(raw)
    state = business_copy.CopyState(
        copy=stored,
        language="te-IN",
        model=MODEL,
        generated_at=datetime.now(UTC),
        cost_inr=None,
        absorbed=False,
        running=False,
        last_trigger=None,
        last_attempt_at=None,
        stop_reason=None,
    )
    shown = render(state).placeholders
    assert shown is not None
    assert shown.outbound_purpose is None
    assert shown.knowledge_title == stored.placeholders.knowledge_title
    assert worker.PLACEHOLDER_MEANINGS["outbound_purpose"].count("never say") == 1


def test_a_spoken_line_says_numbers_in_words() -> None:
    raw = copy_dict()
    raw["steps"][0]["example_line"] = "Rs 120 andi"
    with pytest.raises(script_assist.UnusableAnswerError) as unusable:
        worker.parse_answer(raw, inputs=_inputs())
    assert "steps.0.example_line: numbers in words" in unusable.value.problems
    # The same digits are fine in an English placeholder.
    raw = copy_dict()
    raw["placeholders"]["lead_search"] = "2 litres on Saturday"
    worker.parse_answer(raw, inputs=_inputs())


def test_a_pharmacy_filed_under_retail_may_say_doctor() -> None:
    """FAILS IF: medical words are still decided by the type on file rather than by what the
    business is (a pharmacy filed under retail was refused "doctor")."""
    raw = answer_dict()
    raw["capabilities"]["health_business"] = {
        "evidence": QUOTE,
        **_capability(True, "It is a pharmacy."),
    }
    raw["placeholders"]["lead_search"] = "Doctor's slip for cough syrup"
    parsed = worker.parse_answer(raw, inputs=_inputs())
    assert parsed.placeholders.lead_search == "Doctor's slip for cough syrup"


def test_a_shop_may_not_say_doctor_unless_its_owner_did() -> None:
    """FAILS IF: a shop's copy may use medical words, or a word the owner's own description
    uses is refused (the `provider_problem(allowed=...)` rule, applied to medical words)."""
    raw = copy_dict()
    raw["placeholders"]["lead_search"] = "Doctor's desk"
    with pytest.raises(script_assist.UnusableAnswerError) as unusable:
        worker.parse_answer(raw, inputs=_inputs())
    assert "placeholders.lead_search: medical words" in unusable.value.problems
    owner = "Business name: Green Oils\nIn the owner's words: doctors recommend our oil"
    assert worker.parse_answer(raw, inputs=_inputs(owner_words=owner)).placeholders.lead_search
    # Only the word the owner used: "patients" is still the model's own.
    raw["placeholders"]["lead_search"] = "oil for patients"
    with pytest.raises(script_assist.UnusableAnswerError):
        worker.parse_answer(raw, inputs=_inputs(owner_words=owner))
    assert business_copy.health_words_problem("x", "Doctor", health=True) is None


def test_the_key_set_is_closed_and_the_lengths_are_capped() -> None:
    extra = copy_dict()
    extra["placeholders"]["org_name"] = "Green Oils"
    long = copy_dict()
    long["caller_details"] = ["x" * (business_copy.CHIP_MAX + 1), "a", "b"]
    for raw in (extra, long):
        with pytest.raises(script_assist.UnusableAnswerError):
            worker.parse_answer(raw, inputs=_inputs())


def test_starter_lines_must_be_one_per_step() -> None:
    raw = copy_dict()
    raw["starter_lines"]["answer_calls"] = raw["starter_lines"]["answer_calls"][:2]
    with pytest.raises(script_assist.UnusableAnswerError) as unusable:
        worker.parse_answer(raw, inputs=_inputs())
    assert "starter_lines.answer_calls: exactly" in unusable.value.problems


def test_a_new_answer_must_fill_every_placeholder() -> None:
    """FAILS IF: a key added after version 1 may be left out of a new answer."""
    raw = copy_dict()
    del raw["placeholders"]["teach_note"]
    with pytest.raises(script_assist.UnusableAnswerError) as unusable:
        worker.parse_answer(raw, inputs=_inputs())
    assert "placeholders.teach_note: missing" in unusable.value.problems


def test_a_copy_stored_before_version_two_still_reads() -> None:
    """FAILS IF: a stored copy without the version-2 keys stops reading, which would drop
    every placeholder the account already had back to the per-trade table."""
    raw = copy_dict()
    for key in V2_PLACEHOLDERS:
        del raw["placeholders"][key]
    raw["placeholders"].update(RETIRED)
    stored = business_copy.parse_stored(raw)
    assert stored is not None
    assert stored.placeholders.knowledge_title == "This week's oil prices"
    assert stored.placeholders.teach_note is None
    assert business_copy.copy_problems(stored, health=False, language="te-IN") == []
    assert set(business_copy.missing_placeholders(stored.placeholders)) == set(V2_PLACEHOLDERS)


def test_a_new_answer_must_judge_whether_callers_use_a_screen() -> None:
    """FAILS IF: an answer may skip the screen question, or suggest the switch without saying
    why, or give a reason while not suggesting it."""
    raw = copy_dict()
    del raw["screen_guide"]
    with pytest.raises(script_assist.UnusableAnswerError) as unusable:
        worker.parse_answer(raw, inputs=_inputs())
    assert "screen_guide: missing" in unusable.value.problems

    raw["screen_guide"] = {"suggested": True, "reason": ""}
    with pytest.raises(script_assist.UnusableAnswerError) as unusable:
        worker.parse_answer(raw, inputs=_inputs())
    assert "screen_guide.reason: one sentence when suggested" in unusable.value.problems

    raw["screen_guide"] = {"suggested": False, "reason": "Callers install the app."}
    with pytest.raises(script_assist.UnusableAnswerError) as unusable:
        worker.parse_answer(raw, inputs=_inputs())
    assert "screen_guide.reason: empty when not suggested" in unusable.value.problems

    raw["screen_guide"] = {
        "suggested": True,
        "reason": "Your callers install your app and sign up while on the phone.",
    }
    parsed = worker.parse_answer(raw, inputs=_inputs())
    assert parsed.screen_guide is not None and parsed.screen_guide.suggested


def test_each_capability_is_judged_with_a_reason() -> None:
    """FAILS IF: a new answer may leave out the profile or a verdict's reason, or a null
    (nothing the owner says shows it) is refused instead of kept as unknown."""
    parsed = worker.parse_answer(answer_dict(), inputs=_inputs())
    assert parsed.capabilities is not None and parsed.capabilities.judged
    assert parsed.capabilities.takes_orders.applies is True
    assert parsed.capabilities.takes_bookings.applies is False
    raw = answer_dict()
    del raw["capabilities"]
    with pytest.raises(script_assist.UnusableAnswerError) as unusable:
        worker.parse_answer(raw, inputs=_inputs())
    assert "capabilities: missing" in unusable.value.problems
    raw = answer_dict()
    raw["capabilities"]["sells"] = {"evidence": QUOTE, "reason": "", "applies": True}
    with pytest.raises(script_assist.UnusableAnswerError) as unusable:
        worker.parse_answer(raw, inputs=_inputs())
    assert "capabilities.sells.reason: one short line" in unusable.value.problems
    raw = answer_dict()
    raw["capabilities"]["quotes_prices"] = {"evidence": "", "reason": "", "applies": None}
    unknown = worker.parse_answer(raw, inputs=_inputs()).capabilities
    assert unknown is not None and unknown.quotes_prices.applies is None
    raw = answer_dict()
    raw["capabilities"]["sells"]["applies"] = "yes"
    with pytest.raises(script_assist.UnusableAnswerError):
        worker.parse_answer(raw, inputs=_inputs())
    raw = answer_dict()
    raw["capabilities"]["sells"]["reason"] = "x" * (business_copy.LINE_MAX + 1)
    with pytest.raises(script_assist.UnusableAnswerError):
        worker.parse_answer(raw, inputs=_inputs())


def test_objections_caller_noun_and_pip_questions_parse_and_are_bounded() -> None:
    """FAILS IF: the version-4 lists are unbounded, may be left out, or the caller noun is
    not one to three plain words (a screen puts it inside a sentence)."""
    parsed = worker.parse_answer(copy_dict(), inputs=_inputs())
    assert parsed.caller_noun == "customer"
    assert parsed.objections is not None and parsed.objections[0].how_to_answer
    assert parsed.pip_questions == list(V4_PROFILE["pip_questions"])
    empty = copy_dict()
    empty["objections"] = []
    empty["pip_questions"] = []
    assert worker.parse_answer(empty, inputs=_inputs()).objections == []
    for key in ("objections", "caller_noun", "pip_questions"):
        raw = copy_dict()
        del raw[key]
        with pytest.raises(script_assist.UnusableAnswerError) as unusable:
            worker.parse_answer(raw, inputs=_inputs())
        assert f"{key}: missing" in unusable.value.problems
    too_many = copy_dict()
    too_many["objections"] = too_many["objections"] * (business_copy.MAX_OBJECTIONS + 1)
    too_many_questions = copy_dict()
    too_many_questions["pip_questions"] = ["Who called?"] * (business_copy.MAX_PIP_QUESTIONS + 1)
    # A closing mark alone is tidied away ("customer!" is "customer"), so it is not here.
    for noun in ("the customers of the shop", "రైతు", ""):
        bad = copy_dict()
        bad["caller_noun"] = noun
        with pytest.raises(script_assist.UnusableAnswerError):
            worker.parse_answer(bad, inputs=_inputs())
    for raw in (too_many, too_many_questions):
        with pytest.raises(script_assist.UnusableAnswerError):
            worker.parse_answer(raw, inputs=_inputs())


def test_an_objection_is_spoken_with_numbers_in_words() -> None:
    raw = copy_dict()
    raw["objections"][0]["caller_says"] = "Rs 500 ekkuva andi"
    with pytest.raises(script_assist.UnusableAnswerError) as unusable:
        worker.parse_answer(raw, inputs=_inputs())
    assert "objections.0.caller_says: numbers in words" in unusable.value.problems


def test_the_booking_job_is_optional_and_agrees_with_the_capabilities() -> None:
    """FAILS IF: a business that neither books nor takes orders must still be given a
    booking job, or one that does may be left without it, or an empty one is stored as text."""
    parsed = worker.parse_answer(answer_dict(_not_selling()), inputs=_inputs())
    assert parsed.placeholders.booking_job_title is None
    assert parsed.placeholders.booking_job_line is None
    assert parsed.caller_noun == "farmer"
    assert "booking_job_title" not in business_copy.missing_placeholders(parsed.placeholders)

    given = answer_dict(_not_selling())
    given["placeholders"]["booking_job_title"] = "Take bookings"
    with pytest.raises(script_assist.UnusableAnswerError) as unusable:
        worker.parse_answer(given, inputs=_inputs())
    assert "placeholders.booking_job_title: empty string" in unusable.value.problems

    needed = answer_dict()
    needed["placeholders"]["booking_job_line"] = ""
    with pytest.raises(script_assist.UnusableAnswerError) as unusable:
        worker.parse_answer(needed, inputs=_inputs())
    assert "placeholders.booking_job_line: needed" in unusable.value.problems


def test_a_teach_note_without_a_price_is_asked_for() -> None:
    """FAILS IF: the instruction still asks every business for a price in its teach note."""
    meaning = worker.PLACEHOLDER_MEANINGS["teach_note"]
    assert "a price only if" in meaning


def test_the_instruction_and_schema_ask_for_the_profile_reason_first() -> None:
    schema = worker.answer_schema(_inputs().starter_counts)
    props = schema["json_schema"]["schema"]["properties"]  # type: ignore[index]
    caps = props["capabilities"]
    assert caps["required"] == list(business_copy.CAPABILITY_KEYS)
    assert list(caps["properties"]["sells"]["properties"]) == ["evidence", "reason", "applies"]
    assert caps["properties"]["sells"]["properties"]["applies"]["type"] == ["boolean", "null"]
    assert props["objections"]["maxItems"] == business_copy.MAX_OBJECTIONS
    assert props["pip_questions"]["maxItems"] == business_copy.MAX_PIP_QUESTIONS
    said = worker.instruction_for(_inputs())
    for key in (*business_copy.CAPABILITY_KEYS, "objections:", "caller_noun:", "pip_questions:"):
        assert key in said


def test_a_copy_stored_before_the_profile_reads_as_unknown() -> None:
    """FAILS IF: a version-3 copy stops reading, or reads as a judged profile."""
    raw = copy_dict()
    for key in V4_PROFILE:
        del raw[key]
    stored = business_copy.parse_stored(raw)
    assert stored is not None and stored.capabilities is None and stored.caller_noun is None
    unknown = business_copy.Capabilities.unknown()
    assert not unknown.judged
    assert all(getattr(unknown, k).applies is None for k in business_copy.CAPABILITY_KEYS)


def test_a_copy_stored_before_the_screen_question_still_reads() -> None:
    """FAILS IF: a copy written before the screen question stops reading."""
    raw = copy_dict()
    del raw["screen_guide"]
    stored = business_copy.parse_stored(raw)
    assert stored is not None and stored.screen_guide is None
    assert business_copy.copy_problems(stored, health=False, language="te-IN") == []


def test_the_instruction_and_schema_ask_the_screen_question() -> None:
    schema = worker.answer_schema(_inputs().starter_counts)
    props = schema["json_schema"]["schema"]["properties"]  # type: ignore[index]
    assert "screen_guide" in props
    assert "screen_guide:" in worker.instruction_for(_inputs())


def test_a_copy_with_the_profiles_retired_examples_still_reads_and_none_is_asked_for() -> None:
    """FAILS IF: a copy written while the profile's examples were asked for stops reading, or
    a new answer must fill them again."""
    raw = copy_dict()
    raw["placeholders"].update(RETIRED)
    stored = business_copy.parse_stored(raw)
    assert stored is not None and stored.placeholders.service_price == "320"
    assert worker.parse_answer(copy_dict(), inputs=_inputs()).placeholders.service_name is None


def test_the_instruction_explains_every_placeholder_key() -> None:
    """FAILS IF: a key reaches the strict schema without the instruction saying what it is,
    so the model guesses."""
    assert tuple(worker.PLACEHOLDER_MEANINGS) == business_copy.PLACEHOLDER_KEYS


def test_a_payment_name_is_not_a_provider_and_google_alone_still_is() -> None:
    """FAILS IF: "we take Google Pay" is refused as naming a technology company, or "Google"
    on its own stops being one."""
    assert business_copy.provider_words("Pay by UPI, Google Pay, GPay or G Pay.") == frozenset()
    assert business_copy.provider_words("Ask Google about us.") == {"google"}
    assert business_copy.provider_words("Google Pay works; so does Gemini.") == {"gemini"}


def test_the_closed_sets_agree_with_the_table_and_every_stop_has_words() -> None:
    from typing import get_args

    assert get_args(business_copy.Trigger) == BUSINESS_COPY_TRIGGERS
    assert get_args(business_copy.StopReason) == BUSINESS_COPY_STOP_REASONS
    assert set(business_copy.STOP_MESSAGES) == set(BUSINESS_COPY_STOP_REASONS)
    for words in business_copy.STOP_MESSAGES.values():
        assert not business_copy.VENDOR_WORDS.search(words)


def test_the_instruction_names_the_call_language_and_the_starters() -> None:
    said = worker.instruction_for(_inputs())
    assert "Main call language: Telugu" in said
    assert "Find out what they need" in said
    # Named once, in the rule that forbids them, and nowhere that would lead a model to them.
    assert said.count(worker.MEDICAL_WORDS_RULE) == 1
    assert not business_copy.CLINIC_WORDS.search(said.replace(worker.MEDICAL_WORDS_RULE, ""))


def test_the_strict_schema_is_closed_and_counts_the_starter_lines() -> None:
    schema = worker.answer_schema({"answer_calls": 6, "call_leads": 6})
    body = schema["json_schema"]["schema"]  # type: ignore[index]
    assert body["additionalProperties"] is False
    placeholders = body["properties"]["placeholders"]
    assert set(placeholders["required"]) == set(business_copy.PLACEHOLDER_KEYS)
    lines = body["properties"]["starter_lines"]["properties"]["answer_calls"]
    assert lines["minItems"] == lines["maxItems"] == 6


# --- 2. the Gemini-only ladder ------------------------------------------------------------


@pytest.fixture
def keyed(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", "g-test", raising=False)
    monkeypatch.setattr(settings, "sarvam_api_key", "sk-test", raising=False)
    monkeypatch.setattr(settings, "azure_openai_resource", "res", raising=False)
    monkeypatch.setattr(settings, "azure_openai_api_key", "az", raising=False)
    monkeypatch.setattr(settings, "azure_openai_deployment", "dep", raising=False)

    async def _quiet(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(provider_health, "note_failure", _quiet)
    monkeypatch.setattr(provider_health, "note_success", _quiet)


def _ok(raw: dict[str, Any]) -> bool:
    if not raw.get("ok"):
        raise script_assist.UnusableAnswerError("ok: must be true")
    return True


async def test_gemini_only_never_reaches_the_standby_or_azure(
    keyed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: a Gemini failure on this job falls to Sarvam (ToS s.17.5) or Azure."""
    dialects: list[str] = []

    async def _complete(leg: chat.ChatLeg, messages: Sequence[Any], **kw: Any) -> Any:
        dialects.append(leg.dialect)
        return chat.ChatOutcome(
            content='{"ok": false}',
            finish_reason="stop",
            usage=chat.TokenUsage(prompt_tokens=10, output_tokens=5),
        )

    monkeypatch.setattr(chat, "complete", _complete)
    with pytest.raises(ProblemError) as refused:
        await script_assist.ask_json(
            "d", "i", task="business_copy", parse=_ok, tenant_leg=LEG, gemini_only=True
        )
    assert dialects == ["google", "google"]
    assert refused.value.code == script_assist.ANSWER_UNUSABLE_CODE
    # Both billed attempts travel with the refusal to the meter.
    assert len(getattr(refused.value, "earlier", ())) == 1


async def test_gemini_only_refuses_when_the_gemini_leg_cannot_serve(
    keyed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    called: list[str] = []

    async def _complete(leg: chat.ChatLeg, messages: Sequence[Any], **kw: Any) -> Any:
        called.append(leg.dialect)
        raise AssertionError("no leg may be asked")

    monkeypatch.setattr(chat, "complete", _complete)
    blocked = TenantModelLeg(
        model=MODEL, provider="google", serves_dashboard=False, blocked_reason="unpriced"
    )
    with pytest.raises(ProblemError):
        await script_assist.ask_json(
            "d", "i", task="business_copy", parse=_ok, tenant_leg=blocked, gemini_only=True
        )
    assert called == []


async def test_gemini_only_answers_on_gemini(keyed: None, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _complete(leg: chat.ChatLeg, messages: Sequence[Any], **kw: Any) -> Any:
        return chat.ChatOutcome(
            content='{"ok": true}',
            finish_reason="stop",
            usage=chat.TokenUsage(prompt_tokens=10, output_tokens=5),
        )

    monkeypatch.setattr(chat, "complete", _complete)
    answer = await script_assist.ask_json(
        "d", "i", task="business_copy", parse=_ok, tenant_leg=LEG, gemini_only=True
    )
    assert answer.value is True and answer.model == MODEL
    assert answer.capability.provider == GOOGLE_PROVIDER


# --- 3. the job ---------------------------------------------------------------------------


@pytest.fixture
def priced() -> Iterator[None]:
    rates.install_llm_price_attestations(
        lambda: {
            MODEL: rates.LlmPriceAttestation(
                model=MODEL,
                input_usd_per_mtok=Decimal("0.25"),
                output_usd_per_mtok=Decimal("1.50"),
                read_on=date(2026, 10, 18),
                attested_by="founder",
                source="ai.google.dev/gemini-api/docs/pricing, read 18 Oct 2026",
                cached_input_usd_per_mtok=Decimal("0.025"),
            )
        }
    )
    yield
    rates.install_llm_price_attestations(None)


class FakeModel:
    """`ask_json` as the job calls it: records each call, answers with `copy_dict()`."""

    def __init__(self, *, fail: ProblemError | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail = fail
        self.answer = copy_dict()

    async def __call__(self, description: str, instruction: str, **kw: Any) -> Any:
        self.calls.append({"description": description, **kw})
        if self.fail is not None:
            raise self.fail
        return script_assist.JsonAnswer(
            value=kw["parse"](copylib.deepcopy(self.answer)),
            capability=AssistCapability(available=True, provider=GOOGLE_PROVIDER),
            usage=chat.TokenUsage(
                prompt_tokens=16_000,
                output_tokens=1_000,
                cached_prompt_tokens=12_000,
                cached_reported=True,
            ),
            model=MODEL,
            service_tier="flex" if kw.get("flex") is not None else "standard",
        )


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch, priced: None) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setattr(worker, "ask_json", fake)
    monkeypatch.setattr(worker, "google_assist_leg", lambda: LEG)
    return fake


@pytest.fixture
def alarms(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, str]]]:
    raised: list[tuple[str, dict[str, str]]] = []

    def _alert(stage: str, code: str, **kw: Any) -> None:
        raised.append((code, kw))

    monkeypatch.setattr(worker, "alert", _alert)
    return raised


def _trial(monkeypatch: pytest.MonkeyPatch, on: bool) -> None:
    async def _active(session: Any, *, tenant_id: Any, at: Any = None) -> bool:
        return on

    monkeypatch.setattr(worker, "trial_billing_active", _active)


async def _row(tenant_id: uuid.UUID) -> Any:
    async with tenant_session(tenant_id) as session:
        return (
            await session.execute(
                text(
                    "SELECT generated, inputs_hash, cost_inr, absorbed, stop_reason, "
                    "running_since, last_trigger, generated_at FROM business_copies"
                )
            )
        ).first()


async def _ledger(tenant_id: uuid.UUID) -> list[tuple[str, str]]:
    async with tenant_session(tenant_id) as session:
        return [
            (str(r[0]), str(r[1]))
            for r in (
                await session.execute(
                    text(
                        "SELECT unit_type, meta->>'feature' FROM usage_events "
                        "WHERE tenant_id = :t AND unit_type LIKE 'ai_assist%' ORDER BY unit_type"
                    ),
                    {"t": tenant_id},
                )
            ).all()
        ]


async def _run(tenant_id: uuid.UUID, trigger: str) -> str:
    return await worker.generate_business_copy(
        {}, {"tenant_id": str(tenant_id), "trigger": trigger}
    )


async def test_a_refresh_stores_the_copy_and_meters_the_tokens_on_the_allowance(
    model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: the run is charged a flat fee, skips the cached-input split, or does not
    count against the allowance."""
    _trial(monkeypatch, False)
    tenant_id, _slug, _token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        before = await read_ai_quota(session, tenant_id=tenant_id)
    assert await _run(tenant_id, "refresh") == "stored"
    row = await _row(tenant_id)
    assert row is not None and row[0]["placeholders"]["knowledge_title"] == "This week's oil prices"
    assert row[3] is False and row[4] is None and row[5] is None and row[6] == "refresh"
    # 16 x 0.0238 (16k in, 12k of it cached: 4k full + 1.2 x the 10k rung) + 1 x 0.1425
    assert row[2] == Decimal("0.0952") + Decimal("0.02856") + Decimal("0.1425")
    assert await _ledger(tenant_id) == [
        ("ai_assist_10ktok_cached_in", ASSIST_FEATURE_BUSINESS_COPY),
        ("ai_assist_ktok_in", ASSIST_FEATURE_BUSINESS_COPY),
        ("ai_assist_ktok_out", ASSIST_FEATURE_BUSINESS_COPY),
    ]
    async with tenant_session(tenant_id) as session:
        after = await read_ai_quota(session, tenant_id=tenant_id)
    assert after.used_inr - before.used_inr == row[2]
    # The model was told the business, redacted, and asked on Gemini alone.
    assert model.calls[0]["gemini_only"] is True
    assert model.calls[0]["tenant_leg"] == LEG


async def test_a_trials_first_generation_is_ours(
    model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    _trial(monkeypatch, True)
    tenant_id, _slug, _token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        before = await read_ai_quota(session, tenant_id=tenant_id)
    assert await _run(tenant_id, "signup") == "stored"
    row = await _row(tenant_id)
    assert row[3] is True
    assert {feature for _, feature in await _ledger(tenant_id)} == {
        ASSIST_FEATURE_BUSINESS_COPY_ABSORBED
    }
    assert ASSIST_FEATURE_BUSINESS_COPY_ABSORBED in ABSORBED_ASSIST_FEATURES
    assert ASSIST_FEATURE_BUSINESS_COPY not in ABSORBED_ASSIST_FEATURES
    async with tenant_session(tenant_id) as session:
        after = await read_ai_quota(session, tenant_id=tenant_id)
    assert after.used_inr == before.used_inr


async def test_a_paying_accounts_first_generation_is_on_its_allowance(
    model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    _trial(monkeypatch, False)
    tenant_id, _slug, _token = await _make_tenant()
    assert await _run(tenant_id, "signup") == "stored"
    assert (await _row(tenant_id))[3] is False


async def test_the_scheduled_check_skips_unchanged_inputs_and_runs_on_a_change(
    model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    _trial(monkeypatch, False)
    tenant_id, _slug, _token = await _make_tenant()
    assert await _run(tenant_id, "scheduled") == "stored"
    first = await _row(tenant_id)
    assert await _run(tenant_id, "scheduled") == "inputs_unchanged"
    assert len(model.calls) == 1
    kept = await _row(tenant_id)
    assert kept[0] == first[0] and kept[4] == "inputs_unchanged" and kept[7] == first[7]
    # "Refresh now" always runs, changed or not.
    assert await _run(tenant_id, "refresh") == "stored"
    assert len(model.calls) == 2
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET name = 'Green Oils Kukatpally' WHERE id = :t"),
            {"t": tenant_id},
        )
    assert await _run(tenant_id, "scheduled") == "stored"
    assert (await _row(tenant_id))[1] != first[1]


async def test_only_the_daily_check_asks_on_flex_and_its_cost_stays_at_the_standard_rate(
    model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-930. FAILS IF: a run somebody asked for waits on Flex, or a Flex answer is recorded
    below the attested rate while no Flex rate can be attested (hard rule 7)."""
    _trial(monkeypatch, False)
    asked, _slug, _token = await _make_tenant()
    assert await _run(asked, "refresh") == "stored"
    assert model.calls[-1]["flex"] is None
    scheduled, _slug, _token = await _make_tenant()
    assert await _run(scheduled, "scheduled") == "stored"
    assert model.calls[-1]["flex"].call == "business_copy_scheduled"

    assert (await _row(scheduled))[2] == (await _row(asked))[2]

    async def _meta(tenant_id: uuid.UUID) -> set[tuple[str | None, str | None]]:
        async with tenant_session(tenant_id) as session:
            rows = await session.execute(
                text(
                    "SELECT meta->>'service_tier', meta->>'priced_at' FROM usage_events "
                    "WHERE tenant_id = :t AND unit_type LIKE 'ai_assist%'"
                ),
                {"t": tenant_id},
            )
            return {(r[0], r[1]) for r in rows}

    assert await _meta(scheduled) == {("flex", "standard")}
    assert await _meta(asked) == {(None, None)}


async def test_a_used_up_allowance_skips_the_run_and_keeps_the_copy(
    model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    _trial(monkeypatch, False)
    tenant_id, _slug, _token = await _make_tenant()
    assert await _run(tenant_id, "refresh") == "stored"
    kept = (await _row(tenant_id))[0]

    async def _ceiling(session: Any, *, tenant_id: Any) -> None:
        raise ProblemError.business_rule("ai_quota_exceeded", "used up")

    monkeypatch.setattr(worker, "require_ai_assist", _ceiling)
    assert await _run(tenant_id, "refresh") == "allowance_used_up"
    row = await _row(tenant_id)
    assert row[0] == kept and row[4] == "allowance_used_up" and row[5] is None
    assert len(model.calls) == 1


async def test_a_gemini_failure_keeps_the_copy_and_raises_the_alarm(
    model: FakeModel,
    monkeypatch: pytest.MonkeyPatch,
    alarms: list[tuple[str, dict[str, str]]],
) -> None:
    _trial(monkeypatch, False)
    tenant_id, _slug, _token = await _make_tenant()
    assert await _run(tenant_id, "refresh") == "stored"
    kept = (await _row(tenant_id))[0]
    model.fail = ProblemError.business_rule("assist_provider_unavailable", "down")
    assert await _run(tenant_id, "refresh") == "provider_unavailable"
    model.fail = ProblemError.business_rule(script_assist.ANSWER_UNUSABLE_CODE, "shape")
    assert await _run(tenant_id, "refresh") == "answer_unusable"
    assert (await _row(tenant_id))[0] == kept
    assert [(code, kw["reason"]) for code, kw in alarms] == [
        ("business_copy_unavailable", "provider_unavailable"),
        ("business_copy_unavailable", "answer_unusable"),
    ]


async def test_an_unofferable_gemini_leg_stops_before_any_spend(
    model: FakeModel,
    monkeypatch: pytest.MonkeyPatch,
    alarms: list[tuple[str, dict[str, str]]],
) -> None:
    _trial(monkeypatch, False)
    monkeypatch.setattr(
        worker,
        "google_assist_leg",
        lambda: TenantModelLeg(model=MODEL, provider="google", serves_dashboard=False),
    )
    tenant_id, _slug, _token = await _make_tenant()
    assert await _run(tenant_id, "refresh") == "provider_unavailable"
    assert model.calls == [] and await _ledger(tenant_id) == []
    assert alarms and alarms[0][0] == "business_copy_unavailable"


async def test_a_held_row_is_not_run_twice(
    model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    _trial(monkeypatch, False)
    tenant_id, _slug, _token = await _make_tenant()
    held = await worker.claim(tenant_id, "refresh")
    assert held is not None
    assert await _run(tenant_id, "refresh") == "busy"
    # A claim past its lifetime belongs to a run that died.
    stale = datetime.now(UTC) - business_copy.CLAIM_TTL - timedelta(minutes=1)
    async with tenant_session(tenant_id) as session:
        await session.execute(text("UPDATE business_copies SET running_since = :s"), {"s": stale})
    assert await _run(tenant_id, "refresh") == "stored"


async def test_the_inputs_include_real_gaps_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, _slug, _token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        agent_id = (await session.execute(text("SELECT id FROM agents LIMIT 1"))).scalar_one()
        await session.execute(
            text(
                "INSERT INTO knowledge_gaps (id, tenant_id, agent_id, topic_key, topic_label, "
                "status, occurrence_count, call_count, example_question_redacted, "
                "example_answer_redacted, top_signal, first_seen_at, last_seen_at, created_at, "
                "updated_at) VALUES (:id, :t, :a, 'delivery', 'Delivery', 'open', 1, 1, "
                "'Do you deliver to 9876543210 area?', 'not sure', 'dont_know', now(), now(), "
                "now(), now())"
            ),
            {"id": uuid7(), "t": tenant_id, "a": agent_id},
        )
    inputs = await worker.gather_inputs(tenant_id)
    assert "Do you deliver" in inputs.description
    assert "9876543210" not in inputs.description
    again = await worker.gather_inputs(tenant_id)
    assert again.inputs_hash == inputs.inputs_hash


# --- 4. tenancy and erasure ---------------------------------------------------------------


async def _seed_row(tenant_id: uuid.UUID) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO business_copies (id, tenant_id, generated, language, generated_at) "
                "VALUES (:id, :t, CAST(:g AS jsonb), 'te-IN', now())"
            ),
            {"id": uuid7(), "t": tenant_id, "g": __import__("json").dumps(copy_dict())},
        )


@pytest.mark.rls
async def test_another_tenant_reads_zero_rows() -> None:
    mine, _s, _t = await _make_tenant()
    theirs, _s2, _t2 = await _make_tenant()
    await _seed_row(mine)
    async with tenant_session(theirs) as session:
        assert (await session.execute(text("SELECT count(*) FROM business_copies"))).scalar() == 0
        assert await business_copy.read_state(session) is None
    async with tenant_session(mine) as session:
        state = await business_copy.read_state(session)
    assert state is not None and state.copy is not None


@pytest.mark.rls
async def test_another_tenant_cannot_write_into_my_row() -> None:
    mine, _s, _t = await _make_tenant()
    theirs, _s2, _t2 = await _make_tenant()
    with pytest.raises(Exception, match="row-level security"):
        async with tenant_session(theirs) as session:
            await session.execute(
                text("INSERT INTO business_copies (id, tenant_id) VALUES (:id, :t)"),
                {"id": uuid7(), "t": mine},
            )


async def test_the_account_erasure_deletes_the_copy() -> None:
    tenant_id, _s, _t = await _make_tenant()
    await _seed_row(tenant_id)
    request_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET status = 'churned', updated_at = now() WHERE id = :t"),
            {"t": tenant_id},
        )
        await session.execute(
            text(
                "INSERT INTO tenant_erasure_requests (id, tenant_id, reason, requested_at, "
                "created_at) VALUES (:id, :t, 'engagement ended', now(), now())"
            ),
            {"id": request_id, "t": tenant_id},
        )
    result = await retention.execute_tenant_erasure(
        {}, {"tenant_id": str(tenant_id), "request_id": str(request_id)}
    )
    assert result != "not_found"
    async with tenant_session(tenant_id) as session:
        assert (await session.execute(text("SELECT count(*) FROM business_copies"))).scalar() == 0


# --- 5. starter lines never replace an owner's words --------------------------------------


def _script() -> Any:
    return starters.CATALOGUE[(starters.NEUTRAL_VERTICAL, "answer_calls")].call_script(  # type: ignore[index]
        business="Green Oils"
    )


def test_starter_lines_fill_only_empty_example_lines() -> None:
    script = _script()
    typed = ConversationStage.model_validate(
        {**script.stages[0].model_dump(), "sounds_like": "Owner's own words"}
    )
    script = script.model_copy(update={"stages": [typed, *script.stages[1:]]})
    lines = [f"Line {i} andi" for i in range(len(script.stages))]
    filled = starters.with_example_lines(script, lines)
    assert filled.stages[0].sounds_like == "Owner's own words"
    # The step that agrees the next step has no line of the business's (D-962).
    assert [s.sounds_like for s in filled.stages[1:]] == [
        "" if stage.name == NEXT_STEP_TITLE else line
        for stage, line in zip(script.stages[1:], lines[1:], strict=True)
    ]


def test_lines_for_another_number_of_steps_or_too_long_are_not_used() -> None:
    script = _script()
    assert starters.with_example_lines(script, ["one"]) == script
    long = ["x" * SOUNDS_LIKE_MAX] * len(script.stages)
    # Each instruction plus a full-length line still fits, or the line is left out: a stage
    # never fails validation because of it.
    for stage in starters.with_example_lines(script, long).stages:
        ConversationStage.model_validate(stage.model_dump())


async def test_a_new_agent_from_a_starter_gets_the_lines_in_its_language() -> None:
    tenant_id, _s, _t = await _make_tenant()
    await _seed_row(tenant_id)
    async with tenant_session(tenant_id) as session:
        agent_id = (await session.execute(text("SELECT id FROM agents LIMIT 1"))).scalar_one()
        await starters.apply_starter(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            job="answer_calls",
            vertical_template=None,
            business="Green Oils",
            created_by=None,
            language="te-IN",
        )
        stored = (
            await session.execute(
                text(
                    "SELECT pv.structured_script FROM agents a JOIN prompt_versions pv "
                    "ON pv.id = a.system_prompt_id WHERE a.id = :a"
                ),
                {"a": agent_id},
            )
        ).scalar_one()
    assert stored["stages"][1]["sounds_like"] == "Line B andi"


# --- 6. the routes ------------------------------------------------------------------------


async def _get(path: str, headers: dict[str, str]) -> Any:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        return await http.get(path, headers=headers)


async def test_the_screens_read_nothing_until_the_first_copy_lands() -> None:
    tenant_id, slug, token = await _make_tenant(role="staff")
    headers = {"Authorization": f"Bearer {token}", "X-Org-Slug": slug}
    empty = await _get("/v1/business-copy", headers)
    assert empty.status_code == 200, empty.text
    assert empty.json()["placeholders"] is None and empty.json()["steps"] == []
    await _seed_row(tenant_id)
    landed = (await _get("/v1/business-copy", headers)).json()
    assert landed["placeholders"]["knowledge_title"] == "This week's oil prices"
    assert landed["language"] == "te-IN" and "starter_lines" not in landed


async def _superadmin() -> dict[str, str]:
    admin_id = uuid.uuid4()
    async with admin_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops Lead', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    return {"Authorization": f"Bearer dev:admin:{admin_id}"}


async def test_an_operator_sees_the_cost_and_refreshes_at_our_cost() -> None:
    tenant_id, _slug, _token = await _make_tenant()
    await _seed_row(tenant_id)
    headers = await _superadmin()
    path = f"/v1/admin/tenants/{tenant_id}/business-copy"
    read = await _get(path, headers)
    assert read.status_code == 200, read.text
    assert read.json()["absorbed"] is False
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        queued = await http.post(f"{path}/refresh", headers=headers)
    assert queued.status_code == 202, queued.text
    assert queued.json()["refreshing"] is True
    async with tenant_session(tenant_id) as session:
        payloads = (
            (
                await session.execute(
                    text(
                        "SELECT payload FROM outbox_messages WHERE job = :job "
                        "AND payload->>'tenant_id' = :t"
                    ),
                    {"job": business_copy.JOB, "t": str(tenant_id)},
                )
            )
            .scalars()
            .all()
        )
    assert payloads == [{"tenant_id": str(tenant_id), "trigger": "operator"}]
    missing = await _get(f"/v1/admin/tenants/{uuid.uuid4()}/business-copy", headers)
    assert missing.status_code == 404


# --- 7. wiring ----------------------------------------------------------------------------


def test_the_job_and_the_daily_check_are_registered() -> None:
    assert worker.JOB_NAME == business_copy.JOB
    names = {getattr(f, "name", getattr(f, "__name__", "")) for f in WorkerSettings.functions}
    assert business_copy.JOB in names or any(
        getattr(f, "coroutine", None) is worker.generate_business_copy
        for f in WorkerSettings.functions
    )
    assert any("sweep_business_copies" in job.name for job in CRON_JOBS)


async def test_a_new_account_queues_its_first_generation() -> None:
    created = await create_org_with_receptionist(
        name="Green Oils",
        slug=f"green-{uuid.uuid4().hex[:8]}",
        vertical_template="retail",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    async with tenant_session(created["id"]) as session:
        payloads = (
            (
                await session.execute(
                    text("SELECT payload FROM outbox_messages WHERE job = :job"),
                    {"job": business_copy.JOB},
                )
            )
            .scalars()
            .all()
        )
    assert {"tenant_id": str(created["id"]), "trigger": "signup"} in payloads


async def test_the_daily_check_queues_only_accounts_due_and_never_a_trial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    due, _s, _t = await make_tenant_with_pip()
    recent, _s2, _t2 = await _make_tenant()
    async with tenant_session(recent) as session:
        await session.execute(
            text(
                "INSERT INTO business_copies (id, tenant_id, last_attempt_at) VALUES (:id, :t, :at)"
            ),
            {"id": uuid7(), "t": recent, "at": now - timedelta(days=3)},
        )
    _trial(monkeypatch, False)
    assert await worker._due(due, now=now) is True
    assert await worker._due(recent, now=now) is False
    # Idempotent per day: a retried tick queues nothing twice.
    assert await worker._due(due, now=now) is True
    _trial(monkeypatch, True)
    trial, _s3, _t3 = await _make_tenant()
    assert await worker._due(trial, now=now) is False
    async with tenant_session(due) as session:
        count = (
            await session.execute(
                text(
                    "SELECT count(*) FROM outbox_messages WHERE job = :job "
                    "AND payload->>'tenant_id' = :t"
                ),
                {"job": business_copy.JOB, "t": str(due)},
            )
        ).scalar()
    assert count == 1


async def test_the_daily_check_waits_for_the_owner_to_turn_pip_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: the scheduled refresh sends an account's business details and callers'
    questions to a language-model provider before its owner turned Pip on. A copy still
    missing because signup's first run failed on our side is finished regardless."""
    now = datetime.now(UTC)
    _trial(monkeypatch, False)
    stale, _s, _t = await _make_tenant()
    missing, _s2, _t2 = await _make_tenant()
    for tenant_id, generated in ((stale, _json(copy_dict())), (missing, None)):
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text(
                    "INSERT INTO business_copies (id, tenant_id, generated, prompt_version, "
                    "last_attempt_at, stop_reason) VALUES (:id, :t, CAST(:g AS jsonb), :v, "
                    ":at, :stop)"
                ),
                {
                    "id": uuid7(),
                    "t": tenant_id,
                    "g": generated,
                    "v": worker.PROMPT_VERSION if generated else None,
                    "at": now - timedelta(days=20),
                    "stop": None if generated else "answer_unusable",
                },
            )
    assert await worker._due(stale, now=now) is False
    assert await worker._due(missing, now=now) is True
    await turn_pip_on_for_tests(stale)
    assert await worker._due(stale, now=now) is True


# --- 8. the capability profile: reading it, and re-judging after a prompt change ------------


def _json(value: Any) -> str:
    import json

    return json.dumps(value)


async def test_the_accessor_is_unknown_until_a_profile_is_judged() -> None:
    """FAILS IF: an account with no copy, or a copy from before the profile, reads as a
    judged profile (consumers would withdraw behaviour nobody judged), or a judged one is
    not returned."""
    tenant_id, _slug, _token = await _make_tenant()
    async with tenant_session(tenant_id) as session:
        none_yet = await business_copy.capabilities_for(session, tenant_id)
    assert none_yet == business_copy.Capabilities.unknown() and not none_yet.judged
    old = copy_dict()
    for key in V4_PROFILE:
        del old[key]
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO business_copies (id, tenant_id, generated) "
                "VALUES (:id, :t, CAST(:g AS jsonb))"
            ),
            {"id": uuid7(), "t": tenant_id, "g": _json(old)},
        )
        assert not (await business_copy.capabilities_for(session, tenant_id)).judged
        await session.execute(
            text("UPDATE business_copies SET generated = CAST(:g AS jsonb)"),
            {"g": _json(copy_dict())},
        )
        judged = await business_copy.capabilities_for(session, tenant_id)
    assert judged.judged and judged.takes_orders.applies is True
    assert judged.health_business.applies is False


async def test_the_screens_read_the_profile_and_unknown_before_it() -> None:
    tenant_id, slug, token = await _make_tenant(role="staff")
    headers = {"Authorization": f"Bearer {token}", "X-Org-Slug": slug}
    before = (await _get("/v1/business-copy", headers)).json()
    assert {v["applies"] for v in before["capabilities"].values()} == {None}
    assert before["objections"] == [] and before["caller_noun"] is None
    assert before["pip_questions"] == []
    await _seed_row(tenant_id)
    after = (await _get("/v1/business-copy", headers)).json()
    assert after["capabilities"]["takes_orders"] == {
        "reason": "Callers order oil for pickup or delivery.",
        "applies": True,
    }
    assert after["caller_noun"] == "customer"
    assert after["objections"][0]["caller_says"] == "Konchem ekkuva ga undi andi"
    assert after["pip_questions"] == V4_PROFILE["pip_questions"]


async def test_a_copy_behind_the_prompt_is_due_at_once_even_on_a_trial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: a prompt-version bump waits up to 15 days to re-judge an account, skips a
    trial, or re-queues an account whose copy is current."""
    now = datetime.now(UTC)
    _trial(monkeypatch, True)
    behind, _s, _t = await make_tenant_with_pip()
    current, _s2, _t2 = await make_tenant_with_pip()
    for tenant_id, version in ((behind, None), (current, worker.PROMPT_VERSION)):
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text(
                    "INSERT INTO business_copies (id, tenant_id, generated, prompt_version, "
                    "last_attempt_at) VALUES (:id, :t, CAST(:g AS jsonb), :v, :at)"
                ),
                {
                    "id": uuid7(),
                    "t": tenant_id,
                    "g": _json(copy_dict()),
                    "v": version,
                    "at": now - timedelta(days=1),
                },
            )
    assert await worker._due(behind, now=now) is True
    assert await worker._due(current, now=now) is False
    _trial(monkeypatch, False)
    assert await worker._due(current, now=now) is False


async def test_the_rewrite_of_a_copy_behind_the_prompt_is_ours_and_records_the_version(
    model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: our prompt change is charged to the client's allowance, or the new copy
    does not record the version it was written under (it would be re-queued every day)."""
    _trial(monkeypatch, False)
    tenant_id, _slug, _token = await _make_tenant()
    await _seed_row(tenant_id)
    assert await _run(tenant_id, "scheduled") == "stored"
    assert {feature for _, feature in await _ledger(tenant_id)} == {
        ASSIST_FEATURE_BUSINESS_COPY_ABSORBED
    }
    async with tenant_session(tenant_id) as session:
        version = (
            await session.execute(text("SELECT prompt_version FROM business_copies"))
        ).scalar()
    assert version == worker.PROMPT_VERSION
    # Current now: the next scheduled check is the client's again and skips unchanged inputs.
    assert await _run(tenant_id, "scheduled") == "inputs_unchanged"


async def test_worker_start_queues_the_upgrade_walk_once_per_version() -> None:
    """FAILS IF: a deploy that bumps the prompt leaves accounts to the 15-day check, or
    every worker restart walks the fleet again."""
    key = f"business-copy-upgrade:v{worker.PROMPT_VERSION}"
    await worker.queue_upgrade_on_start()
    await worker.queue_upgrade_on_start()
    async with admin_session() as session:
        rows = (
            await session.execute(
                text("SELECT job, payload FROM outbox_messages WHERE dedupe_key = :k"),
                {"k": key},
            )
        ).all()
    assert [(r[0], r[1]) for r in rows] == [
        (worker.UPGRADE_JOB, {"prompt_version": worker.PROMPT_VERSION})
    ]
    names = {getattr(f, "name", getattr(f, "__name__", "")) for f in WorkerSettings.functions}
    assert worker.UPGRADE_JOB in names or any(
        getattr(f, "coroutine", None) is worker.upgrade_business_copies
        for f in WorkerSettings.functions
    )


# --- 9. an operator's correction of the capability profile (A7-08) -----------------------


async def test_an_operator_corrects_a_capability_and_a_refresh_keeps_it(
    model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: a profile the AI judged wrongly can only be regenerated, a regeneration
    reverts the correction, or clearing it does not bring the AI's verdict back."""
    from apps.api.admin.capability_overrides import OVERRIDE_REASON

    _trial(monkeypatch, False)
    tenant_id, _slug, _token = await _make_tenant()
    await _seed_row(tenant_id)
    async with tenant_session(tenant_id) as session:
        ai_verdict = (await business_copy.capabilities_for(session, tenant_id)).sells
    wanted = not ai_verdict.applies
    headers = await _superadmin()
    path = f"/v1/admin/tenants/{tenant_id}/business-copy/capabilities/sells"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        decided = await http.put(path, headers=headers, json={"applies": wanted})
    assert decided.status_code == 200, decided.text
    assert decided.json()["capability_overrides"] == {"sells": wanted}
    async with tenant_session(tenant_id) as session:
        now = (await business_copy.capabilities_for(session, tenant_id)).sells
    assert now.applies is wanted and now.reason == OVERRIDE_REASON

    assert await _run(tenant_id, "refresh") == "stored"
    async with tenant_session(tenant_id) as session:
        kept = (await business_copy.capabilities_for(session, tenant_id)).sells
    assert kept.applies is wanted, "a regeneration reverted the correction"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        cleared = await http.put(path, headers=headers, json={"applies": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["capability_overrides"] == {}
    async with tenant_session(tenant_id) as session:
        back = (await business_copy.capabilities_for(session, tenant_id)).sells
    assert back.reason != OVERRIDE_REASON


async def test_an_unknown_capability_is_refused() -> None:
    tenant_id, _slug, _token = await _make_tenant()
    headers = await _superadmin()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        refused = await http.put(
            f"/v1/admin/tenants/{tenant_id}/business-copy/capabilities/grows_crops",
            headers=headers,
            json={"applies": True},
        )
    assert refused.status_code == 404, refused.text
