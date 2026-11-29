"""The business understanding's accuracy (map: docs/evidence/ai-accuracy-2026-11-29/
business-understanding.md).

1. A golden set (`tests/fixtures/business_understanding_golden.json`) of descriptions and
   the capability verdicts a model answered, scored offline against what must be stored:
   a verdict stands only on a quote of the owner's own words, so "unknown stays unknown".
2. The instruction asks for that, and no longer licenses "what such a business usually does".
3. Regeneration follows the inputs: a change to the type, the profile, the facts, the
   overview or the knowledge queues one settled run, and a run whose inputs are unchanged
   asks no model.
4. The company training is written from the type a person chose; the business-type
   suggestion is not asked about a business that says nothing but its name.

No model is called: the answers are recorded in the fixture or faked.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from apps.api.admin import business_type as admin_business_type
from apps.api.agents import company_training
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.tenancy import business_copy
from apps.api.tenancy.business_copy import CAPABILITY_KEYS
from apps.api.tenancy.profile_service import ProfilePatch, save_profile
from apps.workers import business_copy as worker
from apps.workers import business_type as type_worker
from apps.workers import lead_fields_draft
from sqlalchemy import text
from tests.api_security_test import _make_tenant
from tests.business_copy_test import _inputs, answer_dict
from tests.conftest import make_tenant_with_pip

GOLDEN = Path(__file__).parent / "fixtures" / "business_understanding_golden.json"


def _cases() -> list[dict[str, Any]]:
    data: dict[str, Any] = json.loads(GOLDEN.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = data["cases"]
    return cases


def _grounded(case: dict[str, Any]) -> dict[str, bool | None]:
    description = "\n".join(case["description"])
    answer = {
        "capabilities": {
            key: {
                **judged,
                "reason": "Shown by the details." if judged["applies"] is not None else "",
            }
            for key, judged in case["answer"].items()
        }
    }
    grounded, _unsupported = worker.ground_capabilities(answer, worker.evidence_of(description))
    return {key: grounded["capabilities"][key]["applies"] for key in CAPABILITY_KEYS}


# --- 1. the golden set ----------------------------------------------------------------------


def test_the_golden_set_covers_every_capability_and_both_failure_shapes() -> None:
    """FAILS IF: a case is missing a capability, or the set stops holding both a guess the
    code must turn back (a verdict expected unknown) and a verdict the code must keep."""
    cases = _cases()
    assert len(cases) >= 10
    for case in cases:
        assert set(case["answer"]) == set(CAPABILITY_KEYS), case["id"]
        assert set(case["expect"]) == set(CAPABILITY_KEYS), case["id"]
    turned_back = [
        (case["id"], key)
        for case in cases
        for key in CAPABILITY_KEYS
        if case["answer"][key]["applies"] is not None and case["expect"][key] is None
    ]
    kept = [
        (case["id"], key)
        for case in cases
        for key in CAPABILITY_KEYS
        if case["expect"][key] is not None
    ]
    assert len(turned_back) >= 10 and len(kept) >= 10


@pytest.mark.parametrize("case", _cases(), ids=lambda case: str(case["id"]))
def test_a_verdict_stands_only_on_the_owners_own_words(case: dict[str, Any]) -> None:
    """FAILS IF: a guessed verdict (from the business name, the type line, the agents' names,
    the lead details, a caller's question, a paraphrase or a scrap of a word) is stored as
    judged, or a verdict the owner's words show is lost."""
    assert _grounded(case) == case["expect"]


def test_the_golden_score_is_whole() -> None:
    """The set's score, every verdict across every case: printed for the map, pinned at 1."""
    right = total = 0
    for case in _cases():
        got = _grounded(case)
        for key in CAPABILITY_KEYS:
            total += 1
            right += got[key] == case["expect"][key]
    print(f"business understanding golden: {right}/{total} verdicts")
    assert right == total


def test_evidence_leaves_out_what_is_not_the_owners_word() -> None:
    description = "\n".join(
        [
            "Business name: Sri Sai Hospital Stores",
            "Business type: Something else",
            "Sells or offers: Steel utensils",
            "Details its agents write down: Preferred date",
            "Phone agent 'Front desk' answers calls",
            "Callers asked and the agent could not answer (prices): how much?",
            "A caller recently asked: do you deliver?",
        ]
    )
    assert worker.evidence_of(description).splitlines() == [
        "Business type: Something else",
        "Sells or offers: Steel utensils",
    ]


def test_an_ungrounded_verdict_is_recorded_for_the_operator_and_the_copy_is_kept() -> None:
    """FAILS IF: a guessed verdict throws the answer away (it is kept as unknown instead),
    or the operator cannot see which verdicts were kept unknown and why."""
    attempts = worker.Attempts()
    parse = worker._parser(_inputs(), attempts)
    answer = answer_dict()
    answer["capabilities"]["has_premises"]["evidence"] = "our big showroom"
    copy = parse(answer)
    assert copy.capabilities is not None
    assert copy.capabilities.has_premises.applies is None
    assert copy.capabilities.has_premises.reason == ""
    assert copy.capabilities.takes_orders.applies is True
    recorded = attempts.record()
    assert recorded == [
        f"{business_copy.LEFT_OUT}capabilities.has_premises.applies: {worker.UNGROUNDED_RULE}"
    ]
    assert business_copy.explain_problem(recorded[0]) == (
        f"Left out: What the business does, has premises ({worker.UNGROUNDED_RULE})"
    )


def test_a_guessed_health_verdict_cannot_license_medical_words() -> None:
    """FAILS IF: a health-business verdict nobody's words show lets the copy use medical
    words for a shop (it is kept unknown, and the words are then refused)."""
    answer = answer_dict()
    answer["capabilities"]["health_business"] = {
        "evidence": "a pharmacy nearby",
        "reason": "It gives health care.",
        "applies": True,
    }
    answer["placeholders"]["lead_search"] = "Doctor's slip for cough syrup"
    copy, problems = worker.answer_problems(
        worker.ground_capabilities(answer, _inputs().evidence)[0], inputs=_inputs()
    )
    assert copy is not None and copy.capabilities is not None
    assert copy.capabilities.health_business.applies is None
    assert any(p.startswith("placeholders.lead_search: medical words") for p in problems)


# --- 2. the instruction ---------------------------------------------------------------------


def test_the_instruction_asks_for_quotes_and_allows_unknown() -> None:
    said = worker.instruction_for(_inputs())
    assert "usually does and say so" not in said
    assert "copied exactly" in said
    assert "null with an empty evidence and reason" in said
    assert "the business name" in said and "what callers asked" in said
    assert "evidence for health_business alone" in said


# --- 3. regeneration follows the inputs -------------------------------------------------------


async def _copy_row(tenant_id: uuid.UUID, *, hash_: str | None = None) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO business_copies (id, tenant_id, inputs_hash, prompt_version) "
                "VALUES (:id, :t, :h, :v) ON CONFLICT (tenant_id) DO NOTHING"
            ),
            {"id": uuid7(), "t": tenant_id, "h": hash_, "v": worker.PROMPT_VERSION},
        )


async def _changed_runs(tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    async with tenant_session(tenant_id) as session:
        rows = (
            (
                await session.execute(
                    text(
                        "SELECT payload FROM outbox_messages WHERE job = :job "
                        "AND payload->>'tenant_id' = :t AND payload->>'trigger' = 'changed'"
                    ),
                    {"job": business_copy.JOB, "t": str(tenant_id)},
                )
            )
            .scalars()
            .all()
        )
    return [dict(r) for r in rows]


def test_a_change_bucket_is_due_after_it_closes() -> None:
    at = datetime(2026, 11, 29, 10, 1, 10, tzinfo=UTC)
    index, due = business_copy.change_bucket(at)
    later_index, later_due = business_copy.change_bucket(at + timedelta(seconds=40))
    assert index == later_index and due == later_due
    assert due == datetime(2026, 11, 29, 10, 2, 0, tzinfo=UTC) + business_copy.CHANGE_GRACE
    next_index, next_due = business_copy.change_bucket(at + business_copy.CHANGE_SETTLE)
    assert next_index == index + 1 and next_due > due


async def test_a_change_queues_one_settled_run_per_bucket() -> None:
    """FAILS IF: a burst of edits queues a run each, or a change after a run read the inputs
    lands where no run will read it."""
    tenant_id, _slug, _token = await make_tenant_with_pip()
    await _copy_row(tenant_id)
    at = datetime(2026, 11, 29, 10, 1, 10, tzinfo=UTC)
    async with tenant_session(tenant_id) as session:
        assert await business_copy.queue_on_change(session, tenant_id=tenant_id, now=at)
        assert not await business_copy.queue_on_change(
            session, tenant_id=tenant_id, now=at + timedelta(seconds=30)
        )
        assert await business_copy.queue_on_change(
            session, tenant_id=tenant_id, now=at + business_copy.CHANGE_SETTLE
        )
    runs = await _changed_runs(tenant_id)
    assert len(runs) == 2
    assert all(datetime.fromisoformat(r["due_at"]) > at for r in runs)


async def test_no_change_run_without_a_copy_row_or_without_pip() -> None:
    """FAILS IF: a change queues a run nobody asked for on an account whose owner has not
    turned Pip on (its inputs include callers' questions), or before the signup run."""
    no_pip, _slug, _token = await _make_tenant()
    await _copy_row(no_pip)
    with_pip, _slug2, _token2 = await make_tenant_with_pip()
    async with tenant_session(no_pip) as session:
        assert not await business_copy.queue_on_change(session, tenant_id=no_pip)
    async with tenant_session(with_pip) as session:
        assert not await business_copy.queue_on_change(session, tenant_id=with_pip)
    assert await _changed_runs(no_pip) == [] and await _changed_runs(with_pip) == []


async def test_a_new_fact_the_overview_and_a_type_change_each_queue_a_run() -> None:
    """FAILS IF: the copy is not written again when the business's facts, its owner's
    overview or its type change, so its examples and profile describe the old business."""
    for change in ("fact", "overview", "type"):
        tenant_id, _slug, _token = await make_tenant_with_pip()
        await _copy_row(tenant_id)
        async with tenant_session(tenant_id) as session:
            if change == "fact":
                await save_profile(
                    session,
                    tenant_id=tenant_id,
                    patch=ProfilePatch.model_validate(
                        {"facts": [{"label": "Delivery", "value": "Free above 500 rupees"}]}
                    ),
                    user_id=None,
                )
            elif change == "overview":
                await company_training.save_overview(session, tenant_id, "We sell sarees.")
            else:
                await admin_business_type.confirm(
                    session, tenant_id=tenant_id, business_type="restaurant"
                )
        assert len(await _changed_runs(tenant_id)) == 1, change


async def test_reconfirming_the_same_type_queues_nothing_new(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, _slug, _token = await make_tenant_with_pip()
    async with tenant_session(tenant_id) as session:
        await admin_business_type.confirm(session, tenant_id=tenant_id, business_type="retail")
    asked: list[uuid.UUID] = []

    async def counted(_session: Any, *, tenant_id: uuid.UUID, now: Any = None) -> bool:
        asked.append(tenant_id)
        return True

    monkeypatch.setattr(business_copy, "queue_on_change", counted)
    async with tenant_session(tenant_id) as session:
        await admin_business_type.confirm(session, tenant_id=tenant_id, business_type="retail")
    assert asked == []
    async with tenant_session(tenant_id) as session:
        await admin_business_type.confirm(session, tenant_id=tenant_id, business_type="salon")
    assert asked == [tenant_id]


async def test_a_change_run_waits_out_its_settle(monkeypatch: pytest.MonkeyPatch) -> None:
    """FAILS IF: the outbox's immediate delivery runs the copy before the burst settles."""
    deferred: list[tuple[dict[str, Any], datetime]] = []

    async def waits(payload: dict[str, Any], due: datetime) -> None:
        deferred.append((payload, due))

    monkeypatch.setattr(worker, "_wait_until", waits)
    tenant_id = uuid.uuid4()
    due = datetime.now(UTC) + timedelta(minutes=2)
    payload = {"tenant_id": str(tenant_id), "trigger": "changed", "due_at": due.isoformat()}
    assert await worker.generate_business_copy({}, payload) == "waiting"
    assert deferred == [(payload, due)]


async def test_a_change_run_with_nothing_changed_asks_no_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: a change's run spends on a model when what it reads is the same as the copy
    in use was written from ("only then")."""
    tenant_id, _slug, _token = await make_tenant_with_pip()
    current = (await worker.gather_inputs(tenant_id)).inputs_hash
    await _copy_row(tenant_id, hash_=current)

    async def no_model(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("the model was asked")

    monkeypatch.setattr(worker, "ask_json", no_model)
    past = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    outcome = await worker.generate_business_copy(
        {}, {"tenant_id": str(tenant_id), "trigger": "changed", "due_at": past}
    )
    assert outcome == "inputs_unchanged"


async def test_the_overview_is_read_as_the_owners_words() -> None:
    """FAILS IF: the owner's "About the business" never reaches the copy, so it is written
    from less than the owner said."""
    tenant_id, _slug, _token = await make_tenant_with_pip()
    async with tenant_session(tenant_id) as session:
        await company_training.save_overview(
            session, tenant_id, "Customers visit our showroom to choose sarees."
        )
    inputs = await worker.gather_inputs(tenant_id)
    line = "About the business, in the owner's words: Customers visit our showroom"
    assert line in inputs.description
    assert line in inputs.evidence
    assert line in inputs.owner_words


# --- 4. the company training and the type suggestion ------------------------------------------


async def test_the_company_training_reads_the_chosen_type_but_not_the_agents_names() -> None:
    tenant_id, _slug, _token = await make_tenant_with_pip()
    async with tenant_session(tenant_id) as session:
        await admin_business_type.confirm(session, tenant_id=tenant_id, business_type="salon")
    described, vertical = await lead_fields_draft.business_context(tenant_id, include_agents=False)
    assert vertical is not None
    assert "Business type:" in described
    assert "Phone agent" not in described
    with_agents, _ = await lead_fields_draft.business_context(tenant_id)
    without_type, _ = await lead_fields_draft.business_context(tenant_id, include_type=False)
    assert "Business type:" not in without_type and "Phone agent" not in without_type
    assert with_agents.count("\n") >= described.count("\n")


def test_a_business_that_says_nothing_but_its_name_is_not_asked_its_type() -> None:
    assert not type_worker.has_material("Business name: Sri Sai Hospital")
    assert not type_worker.has_material("Business name: Sri Sai Hospital\n")
    assert type_worker.has_material("Business name: Sri Sai\nSells or offers: Steel utensils")
