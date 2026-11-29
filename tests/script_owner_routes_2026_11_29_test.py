"""Where an owner's laid-out request sends the call, and what code could not lay of it.

The owner of 29 Nov 2026 wrote "If they are not signed in, start from set-up step 1;
otherwise start from set-up step 4": a route as a sentence, to a sub-step named by number,
which no reader took, so a person already signed in was walked through sign-in, language and
farm again. Routes to "step 2", "skip to", "start from" were lost the same way on any
business's request. And where a limit cut the owner's words (15 actions, 10 answers, 6 ways
on, 12 steps), nothing told the owner. Each is run on the real request and on another
business's.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
import tests.script_owner_layout_2026_11_29b_test as layout
from apps.api.agents.owner_plan_shapes import (
    WHY_KEY,
    _lightest_join,
    adoption_framed,
    device_split,
    join_name,
    with_owner_routes,
)
from apps.api.agents.owner_plan_text import (
    action_parts,
    laid_out,
    owner_routes,
    owner_sections,
    owner_steps,
    part_for,
    route_target,
    routes_only,
)
from apps.api.agents.script_plan import PlanStep, ScriptPlan, WayOut
from apps.workers import script_writer
from apps.workers.script_assist import ScriptBrief
from apps.workers.script_context import ScriptContext
from apps.workers.script_writer import (
    ACTIONS_LEFT_RULE,
    PART_LEFT_RULE,
    PHONES_LEFT_RULE,
    owner_parts_left,
)
from calevate_shared.call_script import MAX_PROCEDURE_STEPS, MAX_STAGE_BRANCHES, STAGE_TITLE_MAX

KEPT = layout.KEPT
SECTIONS = owner_sections(KEPT)

#: Another business's request with its routes written every common way.
SALON = laid_out("""STEP 1 - CHECK THE APP
Ask whether they have started using the BrightCuts app.
If they already use it, go to step 4.
If they have not started, skip to "Why they haven't started".
WHY THEY HAVEN'T STARTED
Ask why they have not started.
- Forgot -> remind them it books a haircut in one minute.
- No time -> offer to start with one small step now.
Then ask whether the app is on their phone. Yes -> start from step 3. No -> go to step 2.
If it is not on the home screen, go to Settings and tap "Apps".
STEP 2 - GET THE APP
Ask whether the phone is Android or iPhone.
Android: 1. Open "Play Store". 2. Search "BrightCuts". 3. Tap "Install".
iPhone: 1. Open "App Store". 2. Search "BrightCuts". 3. Tap "Get".
STEP 3 - BOOK A HAIRCUT
1. Tap "Book". 2. Choose a stylist. 3. Choose a time. 4. Tap "Confirm".
STEP 4 - HOW IT IS GOING
Ask how it is going.
STEP 5:
Thank them and say goodbye.""")
SALON_SECTIONS = owner_sections(SALON)


def _step(key: str, name: str, number: int, **kw: Any) -> PlanStep:
    return PlanStep(key=key, name=name, intent=f"Do {name}.", number=number, **kw)


def _salon_plan() -> ScriptPlan:
    return ScriptPlan(
        steps=(
            _step("check-the-app", "Check the app", 1),
            _step("why-they-havent-started", "Why they haven't started", 2),
            _step("get-the-app", "Get the app", 3),
            _step("book-a-haircut", "Book a haircut", 4),
            _step("how-it-is-going", "How it is going", 5),
            _step("goodbye", "Goodbye", 6),
        ),
        source="outline",
    )


# --- routes as the owner writes them ----------------------------------------------------------


def test_a_sentence_route_to_a_numbered_sub_step_is_read() -> None:
    routes = owner_routes(part_for(SECTIONS, "First entry"), SECTIONS)
    assert routes == (
        ("they are not signed in", "Sign in"),
        ("Otherwise (not: they are not signed in)", "First expense"),
    )


def test_the_first_entry_step_gets_both_ways_the_owner_wrote() -> None:
    plan = ScriptPlan(
        steps=(
            _step("check-usage", "Check usage", 1),
            _step(WHY_KEY, "Why not yet", 2),
            _step("first-entry", "First entry", 3),
            _step("sign-in", "Sign in", 4),
            _step("language", "Language", 5),
            _step("first-expense-and-sale", "First expense and sale", 6),
            _step("dashboard", "Dashboard", 7),
        ),
        source="outline",
    )
    entry = with_owner_routes(plan, KEPT).step("first-entry")
    assert entry is not None
    assert [w.to for w in entry.ways_out] == ["sign-in", "first-expense-and-sale"]


def test_routes_by_number_skip_and_start_from_on_another_business() -> None:
    assert route_target(SALON_SECTIONS, "step 4") == "HOW IT IS GOING"
    assert route_target(SALON_SECTIONS, "step 5") == "STEP 5"
    check = owner_routes(part_for(SALON_SECTIONS, "Check the app", number=1), SALON_SECTIONS)
    assert check == (
        ("they already use it", "HOW IT IS GOING"),
        ("they have not started", "Why they haven't started"),
    )
    why = owner_routes(part_for(SALON_SECTIONS, "Why they haven't started"), SALON_SECTIONS)
    # "go to Settings" is a tap on the phone, not a part of the call.
    assert [to for _w, to in why] == ["BOOK A HAIRCUT", "GET THE APP"]
    routed = with_owner_routes(_salon_plan(), SALON)
    by_key = {s.key: [w.to for w in s.ways_out] for s in routed.steps}
    assert by_key["check-the-app"] == ["how-it-is-going", "why-they-havent-started"]
    assert by_key["why-they-havent-started"] == ["book-a-haircut", "get-the-app"]


def test_a_part_with_no_number_between_numbered_parts_gets_its_own_words() -> None:
    why = part_for(SALON_SECTIONS, "Why they haven't started", number=2)
    assert why.startswith("Ask why they have not started.")
    get = part_for(SALON_SECTIONS, "Get the app", number=3)
    assert get.startswith("Ask whether the phone is Android or iPhone.")
    # A step named for nothing in the request still gets its own number's part.
    assert part_for(SALON_SECTIONS, "Greeting", number=1).startswith("Ask whether they have")


def test_a_route_to_a_step_with_no_title_goes_to_that_numbered_step() -> None:
    text = laid_out("STEP 1:\nAsk whether they paid. Yes -> go to step 3.\nSTEP 2:\nAsk why.\n"
                    "STEP 3:\nThank them.")  # fmt: skip
    plan = ScriptPlan(
        steps=(_step("paid", "Paid", 1), _step("why", "Why", 2), _step("thanks", "Thanks", 3)),
        source="outline",
    )
    sections = owner_sections(text)
    routes = owner_routes(sections[0].body, sections)
    assert routes == (("Yes (asked whether they paid)", "STEP 3"),)
    # The last step is the close and the route leaves the first, so it is laid.
    first = with_owner_routes(plan, text).step("paid")
    assert first is not None and [w.to for w in first.ways_out] == ["thanks"]


def test_a_case_named_before_a_colon_that_only_routes_is_read() -> None:
    text = laid_out(
        "STEP 1 - FEES\nAsk whether they have paid this term's fees.\n"
        '- Paid: go to "Thank them"\n- Not paid: skip to "Why not paid"\n'
        'Android: go to "Settings" and tap "Apps".\n'
        "WHY NOT PAID\nAsk why.\nTHANK THEM\nThank them and say goodbye."
    )
    sections = owner_sections(text)
    assert owner_routes(sections[0].body, sections) == (
        ("Paid", "Thank them"),
        ("Not paid", "Why not paid"),
    )


def test_new_route_words_mark_a_case_as_a_route_and_answers_stay_answers() -> None:
    assert routes_only("start from step 3") and routes_only("skip ahead to the booking")
    assert not routes_only("offer to start with one small step now")
    assert not routes_only('take them back to "Profile" and change it')


# --- adoption shape over the owner's parts ----------------------------------------------------


def test_an_owner_why_step_with_no_shape_key_is_not_asked_twice() -> None:
    plan = ScriptPlan(
        steps=tuple(s for s in _salon_plan().steps if s.key != "how-it-is-going"),
        source="outline",
    )
    framed = adoption_framed(plan, owners_parts=True)
    names = [s.name for s in framed.steps]
    assert "Why not yet" not in names and names.count("Why they haven't started") == 1
    # Without the owner's parts the plan is the model's own, and the shape lays its steps.
    assert "Why not yet" in [s.name for s in adoption_framed(plan).steps]


# --- names --------------------------------------------------------------------------------------


def test_a_long_step_split_per_phone_keeps_each_phone_in_its_name() -> None:
    long = PlanStep(
        key="add",
        name="Add the BrightCuts booking app to the home screen of the phone they use daily",
        intent="Guide them to install it on the phone",
        number=2,
    )
    plan = ScriptPlan(steps=(_step("hi", "Hi", 1), long, _step("bye", "Bye", 3)), source="outline")
    sides = [s for s in device_split(plan, "Android phones and iPhones").steps if s.side]
    assert len({s.name for s in sides}) == 2
    assert all(len(s.name) <= STAGE_TITLE_MAX for s in sides)
    assert " on Android" in sides[0].name and sides[1].name.endswith(" on iPhone")


def test_two_parts_whose_joined_name_is_cut_are_never_joined() -> None:
    text = laid_out(
        "HELLO:\nSay hello.\n"
        'CHOOSE THE MEMBERSHIP PLAN FOR FAMILIES:\n1. Tap "Plans". 2. Tap "Family".\n'
        'REGISTER EVERY ADDITIONAL HOUSEHOLD MEMBER ONLINE:\n1. Tap "Members". 2. Tap "Add".\n'
        "BYE:\nThank them."
    )
    names = [s.name for s in owner_sections(text)]
    plan = ScriptPlan(
        steps=tuple(_step(f"s{n}", name.title(), n) for n, name in enumerate(names, 1)),
        source="outline",
    )
    assert len(join_name(names[1].title(), names[2].title())) > STAGE_TITLE_MAX
    assert _lightest_join(plan, owner_sections(text), frozenset()) is None


# --- what the owner is told was left out ------------------------------------------------------


def _context(instruction: str) -> ScriptContext:
    return ScriptContext(
        tenant_id=uuid4(),
        kind="campaign",
        holder_id=uuid4(),
        agent_id=uuid4(),
        brief=ScriptBrief(business_name="BrightCuts", direction="outbound", language="en-IN"),
        main_task="Call members to check whether they use the app.",
        saved=None,
        asked_from=None,
        instruction=instruction,
    )


def test_a_part_no_step_holds_and_a_per_phone_part_unsplit_are_warned() -> None:
    plan = ScriptPlan(
        steps=tuple(s for s in _salon_plan().steps if s.key != "book-a-haircut"),
        source="outline",
    )
    rules = {(w.part, w.rule) for w in owner_parts_left(_context(SALON), plan)}
    assert ("stages", PART_LEFT_RULE.format(name="STEP 3 BOOK A HAIRCUT")) in rules
    assert ("stages.get-the-app", PHONES_LEFT_RULE) in rules
    # Split per phone, every part held: nothing to tell.
    split = device_split(_salon_plan(), "Android phones and iPhones", SALON)
    routed = with_owner_routes(split, SALON)
    assert owner_parts_left(_context(SALON), routed) == []
    # "go to Settings and tap" is a tap on the phone, so the why part has one.
    assert {p.name for p in action_parts(SALON_SECTIONS)} == {
        "WHY THEY HAVEN'T STARTED",
        "STEP 2 GET THE APP",
        "STEP 3 BOOK A HAIRCUT",
    }
    # Its ways on are not taps: "If they already use it, go to step 4" lays no action.
    assert owner_steps(part_for(SALON_SECTIONS, "Check the app", number=1)).actions == ()


def test_actions_past_the_limit_and_a_route_with_no_room_are_warned() -> None:
    taps = " ".join(f'{n}. Tap "Item {n}".' for n in range(1, MAX_PROCEDURE_STEPS + 3))
    text = laid_out(f"CHECK:\nAsk whether it is set up. Yes -> go to \"Order\".\nORDER:\n{taps}\n"
                    "BYE:\nThank them.")  # fmt: skip
    full = tuple(WayOut(f"Case {n}", "bye") for n in range(MAX_STAGE_BRANCHES))
    plan = ScriptPlan(
        steps=(
            _step("check", "Check", 1, ways_out=full),
            _step("order", "Order", 2),
            _step("bye", "Bye", 3),
        ),
        source="outline",
    )
    left = owner_parts_left(_context(text), plan)
    by_part = {w.part: w.rule for w in left}
    assert by_part["stages.order"] == ACTIONS_LEFT_RULE.format(
        limit=MAX_PROCEDURE_STEPS, count=2, first=f'Tap "Item {MAX_PROCEDURE_STEPS + 1}"'
    )
    assert '"Order"' in by_part["stages.check"] and "no room" in by_part["stages.check"]
    assert all(w.unfixed for w in left)


async def test_the_owners_whole_request_reaches_every_step_with_nothing_left(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    written: dict[str, Any] = {}
    real = script_writer.write_script

    async def keep(request: Any) -> Any:
        result = await real(request)
        written["result"] = result
        return result

    monkeypatch.setattr(layout, "write_script", keep)
    await layout.test_the_whole_request_is_written_and_compiled_to_the_owners_layout(monkeypatch)
    result = written["result"]
    owners = [w for w in result.left_out if w.rule.startswith("Your request")]
    assert owners == [], owners
    entry = {s.id: s for s in result.script.stages}["first-entry"]
    assert {b.target for b in entry.branches} >= {"sign-in", "first-expense-and-sale"}
