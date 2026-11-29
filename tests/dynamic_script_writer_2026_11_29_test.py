"""The script writer is driven by the business it writes for, not by one client's flow.

A step's request names the business type the owner picked and what the business does with
its callers, and it is told about screens, buttons and stores only when the business's own
words put the person on a screen. The business types are data (`calevate_shared/
verticals.json`), so a common kind of business gets its own starting details and words.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from apps.api.agents import starters
from apps.api.agents.business_fit import BusinessFit
from apps.api.agents.script_plan import PlanStep, ScriptPlan
from apps.workers.script_assist import ScriptBrief
from apps.workers.step_writer import (
    DEVICE_NOTE,
    SCREEN_NOTE,
    StepAsk,
    frame_request,
    screen_note,
    screen_step,
    step_request,
)
from calevate_shared import verticals
from calevate_shared.extraction import ExtractionField, is_phone_field

PLAN = ScriptPlan(
    steps=(
        PlanStep(key="need", name="Their need", intent="Ask what they are looking for.", number=1),
        PlanStep(key="slot", name="Pick a day", intent="Agree a day that suits them.", number=2),
        PlanStep(key="close", name="Close", intent="Thank them and say goodbye.", number=3),
    ),
    source="task",
)


def _ask(*, business_type: str = "custom", main_task: str = "", fit: BusinessFit | None = None):
    brief = ScriptBrief(
        business_name="Acme",
        business_type=business_type,
        language="en-IN",
        fit=fit or BusinessFit(),
    )
    return StepAsk(
        brief=brief,
        plan=PLAN,
        step=PLAN.steps[1],
        languages=("en-IN",),
        opening="Hello, this is Acme.",
        main_task=main_task,
    )


def test_a_step_request_names_the_type_the_owner_picked_and_what_the_business_does() -> None:
    fit = BusinessFit(takes_bookings=True, takes_orders=False, has_premises=True)
    text = step_request(_ask(business_type="hospitality", fit=fit))
    assert f"Business type: {verticals.label_of('hospitality')}" in text
    assert "callers book times with it" in text
    frame = frame_request(_ask(business_type="real_estate").brief, PLAN, "", "")
    assert f"Business type: {verticals.label_of('real_estate')}" in frame


def test_a_business_that_fits_no_type_is_described_by_its_own_words() -> None:
    assert ScriptBrief(business_type=verticals.CUSTOM).business_type_line() == ""
    assert ScriptBrief(business_type="a-type-nobody-wrote").business_type_line() == ""
    assert ScriptBrief(business_type="clinic").business_type_line() == (
        f"Business type: {verticals.label_of('clinic')}"
    )


@pytest.mark.parametrize(
    ("main_task", "on_screen"),
    [
        ("Ask what they need and book a day for a visit.", False),
        ("Take the order and the delivery area.", False),
        ("Help them install the app and log in with the OTP.", True),
        ("Walk them through the sign up form on our website.", True),
    ],
)
def test_screen_guidance_follows_the_business_own_task(main_task: str, on_screen: bool) -> None:
    ask = _ask(main_task=main_task)
    assert screen_step(ask) is on_screen
    assert (SCREEN_NOTE in step_request(ask)) is on_screen


def test_the_one_device_rule_is_given_where_the_business_names_devices() -> None:
    both = _ask(main_task="Help them install the app: on Android from Chrome, on iPhone Safari.")
    assert screen_note(both) == f"{SCREEN_NOTE} {DEVICE_NOTE}"
    assert screen_note(_ask(main_task="Help them log in on our website.")) == SCREEN_NOTE


def test_a_step_the_owner_gave_actions_is_written_for_a_screen() -> None:
    from apps.api.agents.owner_plan_text import OwnerAction

    ask = replace(_ask(), owner_actions=(OwnerAction(action="Open Settings", check=""),))
    assert screen_step(ask)


@pytest.mark.parametrize(
    "key", ["online_service", "hospitality", "finance", "professional_services", "fitness"]
)
def test_the_common_business_types_come_from_the_data_file(key: str) -> None:
    row = verticals.get(key)
    assert row is not None and not row.health
    fields = [ExtractionField.model_validate(f) for f in row.field_dicts()]
    assert fields and not any(is_phone_field(f) for f in fields)
    assert starters.TRADES[key].booking == row.starter["booking"]
    assert verticals.all_keys()[-1] == verticals.CUSTOM
