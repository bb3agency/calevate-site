"""The founder's second laid-out request (29 Nov 2026), exactly as pasted to Pip: headings
with no colon ("OPENING", and "STEP 1", an en dash, then its title), arrow cases, numbered
phone paths, and 5,325 characters. The live draft from it kept none of it: Pip passed on its
own summary, because its hand-off recognised only a numbered list, folded the text onto one
line and capped it at 4,000 characters, and the reasons were read from Step 1's ways out."""

from __future__ import annotations

from pathlib import Path

from apps.api.agents.owner_plan_shapes import owner_reason_answers, owner_reasons
from apps.api.agents.owner_plan_text import (
    device_ways,
    laid_out,
    noted_details,
    owner_answers,
    owner_cases,
    owner_sections,
    says_first,
    section_for,
)
from apps.api.copilot.script_actions import _ask, _DraftArgs, _with_owners_steps
from apps.workers.campaign_script_ask import INSTRUCTION_MAX

PASTED = (
    Path(__file__).parent / "fixtures" / "owner_layouts" / "rytu_khata_2026_11_29.txt"
).read_text(encoding="utf-8")
KEPT = laid_out(PASTED)


def test_headings_with_no_colon_are_read_as_parts() -> None:
    names = [s.name for s in owner_sections(KEPT)]
    assert names[:4] == [
        "WHO WE CALL AND WHY",
        "LANGUAGE AND STYLE",
        "OPENING",
        "STEP 1 THE REASON FOR THE CALL",
    ]
    assert {"WHY NOT YET", "ADD IT TO THE PHONE", "NEVER", "DETAILS TO NOTE"} <= set(names)
    step_one = section_for(owner_sections(KEPT), "Check usage", "ask", number=1)
    assert step_one is not None and step_one.name.startswith("STEP 1")


def test_a_line_that_is_not_a_heading_is_left_alone() -> None:
    assert laid_out('Android:\n1. Open  "Chrome".\n\n  iPhone: open Safari') == (
        'Android:\n1. Open "Chrome".\niPhone: open Safari'
    )


def test_pip_passes_on_the_owners_own_request_whole() -> None:
    summary = "Rewrite the script: check usage, explain benefits, install, set up."
    ask = _with_owners_steps(_ask(_DraftArgs(instruction=summary)), (PASTED,))
    assert ask["instruction"] == KEPT
    assert len(KEPT) <= INSTRUCTION_MAX
    # A short go-ahead after it still means that request.
    ask = _with_owners_steps(_ask(_DraftArgs(instruction=summary)), (PASTED, "yes, do it"))
    assert ask["instruction"] == KEPT


def test_a_plain_request_keeps_pips_wording() -> None:
    ask = _with_owners_steps(_ask(_DraftArgs(instruction="Make it warmer.")), ("warmer please",))
    assert ask["instruction"] == "Make it warmer."


def test_the_reason_is_what_follows_the_colon() -> None:
    step_one = section_for(owner_sections(KEPT), "Check usage", "ask", number=1)
    assert step_one is not None
    assert says_first(step_one.body) == (
        "we are checking whether they have started using Rytu Khata"
    )


def test_the_reasons_come_from_the_why_part_not_step_ones_ways_out() -> None:
    reasons = owner_reasons(KEPT)
    assert reasons[0] == "They forgot about it"
    assert reasons[-1] == (
        "They looked for it in the Play Store or App Store and could not find it"
    )
    assert len(reasons) == 4
    answers = dict(owner_reason_answers(KEPT))
    assert answers[reasons[-1]].startswith("say it is not in the store")


def test_each_phone_path_runs_to_its_end() -> None:
    phone = next(s for s in owner_sections(KEPT) if s.name == "ADD IT TO THE PHONE")
    ways = device_ways(phone.body)
    assert '"Install app"' in ways["android"] and "Safari" not in ways["android"]
    assert 'tap "Add"' in ways["ios"] and "Chrome" not in ways["ios"]


def test_the_answers_and_details_read_clean() -> None:
    answers = dict(owner_answers(KEPT))
    assert answers["Do I have to pay? or Is it free?"] == "Rytu Khata is free for farmers"
    assert answers["Is my data safe?"].startswith("say you will find out")
    details = noted_details(KEPT)
    assert [d.label for d in details] == ["Why not using yet", "Which phone", "How far they got"]
    assert details[1].choices == ("Android", "iPhone")


def test_a_case_that_only_moves_the_call_on_is_not_an_answer() -> None:
    step_one = section_for(owner_sections(KEPT), "Check usage", "ask", number=1)
    assert step_one is not None
    assert all("go to" in said or "end the call" in said for _w, said in owner_cases(step_one.body))
