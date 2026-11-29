"""The owner's request of 29 Nov 2026 has more parts than the engine's 12 steps once each
phone gets its own path. An outline that kept every part left the phone split no room, and
"Add it to the phone" stayed one step with no actions for either phone. Code now joins the
part that has the person do nothing ("First entry") to the part after it, so every action
keeps its own turn, and the outline is told its room.
"""

from __future__ import annotations

import copy
from typing import Any
from uuid import uuid4

import pytest
import tests.script_owner_layout_2026_11_29b_test as layout
from apps.api.agents.owner_plan_shapes import device_split, fitted_split, join_name
from apps.api.agents.owner_plan_text import laid_out, owner_sections, owner_steps, part_for
from apps.api.agents.script_plan import PlanStep, ScriptPlan
from apps.workers import script_writer
from apps.workers.script_assist import ScriptBrief
from apps.workers.script_context import ScriptContext
from apps.workers.script_writer import outline_request, outline_room
from calevate_shared.call_script import MAX_SCRIPT_STAGES

SECTIONS = owner_sections(laid_out(layout.KEPT))


def _every_part_kept() -> dict[str, Any]:
    outline: dict[str, Any] = copy.deepcopy(layout._OUTLINE)
    steps: list[dict[str, Any]] = outline["steps"]
    at = next(i for i, s in enumerate(steps) if s["name"] == "First expense and sale")
    steps[at : at + 1] = [
        {"name": n, "does": f"Guide them to note {w}", "outcome": "Saved", "ways_out": []}
        for n, w in (("First expense", "an expense"), ("First sale", "a sale"))
    ]
    for step in steps[at : at + 2]:
        step["tasks"] = []
    return outline


def _context(instruction: str = layout.KEPT) -> ScriptContext:
    return ScriptContext(
        tenant_id=uuid4(),
        kind="campaign",
        holder_id=uuid4(),
        agent_id=uuid4(),
        brief=ScriptBrief(business_name="Rytu Khata", direction="outbound", language="te-IN"),
        main_task="Call farmers who registered for Rytu Khata to check whether they use it.",
        saved=None,
        asked_from=None,
        instruction=instruction,
    )


def test_a_name_for_two_whole_parts_reads_both_in_order() -> None:
    joined = part_for(SECTIONS, join_name("First entry", "Sign in"))
    entry, sign_in = part_for(SECTIONS, "First entry"), part_for(SECTIONS, "Sign in")
    assert joined == f"{entry}\n{sign_in}"
    assert [a.action for a in owner_steps(joined).actions][-1] == "Type the OTP from the message"
    # A name for one part and a word of another is read as before.
    both = part_for(SECTIONS, "First expense and sale")
    assert len(owner_steps(both).actions) == 10


def test_the_outline_is_told_its_room_after_the_phone_paths() -> None:
    room = outline_room(_context())
    assert "plan at most 10 steps" in room and '"ADD IT TO THE PHONE"' in room.upper()
    assert room in outline_request(_context(), None, ScriptPlan(steps=(), source="outline"))
    assert outline_room(_context("STEP 1: Greet them.\nSTEP 2: Book a visit.")) == ""


def test_a_plan_that_fits_is_left_as_the_split_makes_it() -> None:
    step = PlanStep(key="greet", name="Greet", intent="Greet them.", number=1)
    plan = ScriptPlan(steps=(step,), source="outline")
    text = "Farmers use Android phones and iPhones."
    assert fitted_split(plan, text, layout.KEPT) == device_split(plan, text, layout.KEPT)


async def test_every_part_kept_still_fits_with_each_phone_path_and_each_action(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(layout, "_OUTLINE", _every_part_kept())
    written: dict[str, Any] = {}
    real = script_writer.write_script

    async def keep(request: Any) -> Any:
        result = await real(request)
        written["script"] = result.script
        return result

    monkeypatch.setattr(layout, "write_script", keep)
    # The layout test's own checks name the steps the outline joined; only the script is read.
    with pytest.raises(AssertionError):
        await layout.test_the_whole_request_is_written_and_compiled_to_the_owners_layout(
            monkeypatch
        )
    script = written["script"]
    by_id = {s.id: s for s in script.stages}
    assert len(script.stages) == MAX_SCRIPT_STAGES
    # The owner's joined Android action ("Type rytukhata.com and open it") is laid as two.
    assert len(by_id["add-it-to-the-phone-android"].procedure) == 6
    assert len(by_id["add-it-to-the-phone-ios"].procedure) == 5
    joined = by_id["first-entry-and-sign-in"]
    assert [p.action for p in joined.procedure][-1] == "Type the OTP from the message"
    assert "first-entry-and-sign-in" in {b.target for b in by_id["why-not-yet"].branches}
    for own in ("language", "add-a-farm", "first-expense", "first-sale", "dashboard"):
        assert own in by_id, own
    assert len(by_id["first-expense"].procedure) == len(by_id["first-sale"].procedure) == 5


#: Another business's request, written the same way: nothing in the fit names a client.
GYM = laid_out("""WELCOME
Say hello and ask whether now is a good time.
INSTALL THE APP
Ask whether the phone is Android or iPhone.
Android:
1. Open "Play Store".
2. Search "FitDesk".
3. Tap "Install".
iPhone:
1. Open "App Store".
2. Search "FitDesk".
3. Tap "Get".
OPEN IT
Ask them to open the app and go on.
LOG IN
1. Tap "Log in". 2. Type the member ID. 3. Type the PIN.
PROFILE
1. Tap "Profile". 2. Type their name. 3. Tap "Save".
BOOK A CLASS
1. Tap "Classes". 2. Choose a class. 3. Tap "Book".
PAY FEES
1. Tap "Fees". 2. Choose the month. 3. Tap "Pay".
SET A REMINDER
1. Tap "Reminders". 2. Choose a time. 3. Tap "Save".
INVITE A FRIEND
1. Tap "Invite". 2. Type the friend's number. 3. Tap "Send".
SCHEDULE
1. Tap "Schedule". 2. Tap "This week".
GOODBYE
Thank them and say goodbye.""")


def test_another_business_request_fits_by_joining_its_own_do_nothing_part() -> None:
    names = [s.name for s in owner_sections(GYM)]
    plan = ScriptPlan(
        steps=tuple(
            PlanStep(
                key=name.casefold().replace(" ", "-"),
                name=name.title(),
                intent=f"Guide them through {name.casefold()}.",
                number=n,
            )
            for n, name in enumerate(names, 1)
        ),
        source="outline",
    )
    text = "Members use Android phones and iPhones."
    fitted = fitted_split(plan, text, GYM)
    keys = [s.key for s in fitted.steps]
    assert len(keys) == MAX_SCRIPT_STAGES
    assert any(k.endswith("android") for k in keys) and any(k.endswith("ios") for k in keys)
    assert "open-it-and-log-in" in keys
    for own in ("profile", "book-a-class", "pay-fees", "set-a-reminder", "invite-a-friend"):
        assert own in keys, own
