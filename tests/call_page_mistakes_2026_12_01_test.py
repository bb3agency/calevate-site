"""What went wrong on a call, as the owner reads it (call of 1 Dec 2026: nine mistakes, each
followed by "Our team has been told").

A mistake a line of the call's script still causes is the owner's to fix and comes first; one
no line causes is ours, and the page says so once for the group. The page shows the few that
matter most (`call_mistakes_shown`) and the rest behind "Show all". Questions to answer leave
out a business-type fact the business cannot have (an app asked which places it serves).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from apps.api.agents import call_mistakes, turn_checks
from apps.api.agents.call_mistakes import call_rank
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.main import app
from apps.api.teach import questions
from apps.api.tenancy import business_profile as bp
from apps.api.tenancy.business_copy import CAPABILITY_KEYS, Capabilities
from calevate_shared import verticals
from calevate_shared.config import setting_default
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.a2p_declaration_test import _org_headers
from tests.script_heal_2026_11_24_test import _account, _line, _script

# --- ranking -------------------------------------------------------------------------------


def test_the_owners_fix_comes_first_then_a_failed_job_then_the_most_frequent() -> None:
    """FAILS IF: a note on how the agent sounded is listed above a mistake the owner can fix
    in their script, or above one that cost the call its job."""
    job = next(iter(sorted(turn_checks.JOB_KINDS - turn_checks.SOUND_KINDS)))
    sound = next(iter(sorted(turn_checks.SOUND_KINDS - turn_checks.JOB_KINDS)))
    rows = [
        ("sound_often", call_rank(sound, owner_fixes=False, calls=19, turn_idx=0)),
        ("job", call_rank(job, owner_fixes=False, calls=1, turn_idx=5)),
        ("owner", call_rank(sound, owner_fixes=True, calls=1, turn_idx=9)),
        ("sound_rare", call_rank(sound, owner_fixes=False, calls=2, turn_idx=1)),
    ]
    assert [name for name, _ in sorted(rows, key=lambda r: r[1])] == [
        "owner",
        "job",
        "sound_often",
        "sound_rare",
    ]


def test_how_many_are_shown_is_a_console_setting() -> None:
    assert setting_default("call_mistakes_shown") == 3


# --- the call page -------------------------------------------------------------------------


async def test_a_mistake_the_script_still_causes_is_the_owners_and_comes_first() -> None:
    """FAILS IF: a mistake a line of the call's script still causes reads as our team's
    ("told"), or a behaviour during the call no line causes is offered as a script fix."""
    tenant_id, agent_id = await _account("page-own", pip_on=False)
    line_id = await _line(tenant_id, agent_id, _script())
    started = datetime.now(UTC) - timedelta(minutes=5)
    call_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "started_at, inbound_line_id, created_at, updated_at) VALUES (:id, :t, :a, :e, "
                "'inbound', 'completed', :s, :l, now(), now())"
            ),
            {
                "id": call_id,
                "t": tenant_id,
                "a": agent_id,
                "e": f"x_{call_id.hex}",
                "s": started,
                "l": line_id,
            },
        )
    in_call = next(iter(sorted(turn_checks.IN_CALL_KINDS & set(call_mistakes.LESSONS))))
    await call_mistakes.record_call_mistakes(
        tenant_id=tenant_id,
        agent_id=agent_id,
        call_id=call_id,
        call_started_at=started,
        found={in_call: 0, "brackets": 3},
    )
    headers = await _org_headers(tenant_id)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        body = (await http.get(f"/v1/calls/{call_id}", headers=headers)).json()
    assert [(m["kind"], m["fix"]) for m in body["mistakes"]] == [
        ("brackets", "in_script"),
        (in_call, "told"),
    ]
    assert body["mistakes_script"] == {
        "kind": "inbound_line",
        "id": str(line_id),
        "name": "Front desk",
    }
    assert body["mistakes_shown"] == get_settings().call_mistakes_shown


# --- questions to answer -------------------------------------------------------------------


def test_every_fact_need_is_a_capability() -> None:
    """FAILS IF: a need names no capability, so `getattr` raises on the questions list."""
    for row in verticals.all_types():
        for slot in row.facts:
            assert set(slot.needs) <= set(CAPABILITY_KEYS), (row.key, slot.key)


def _caps(**judged: bool | None) -> Capabilities:
    return Capabilities.model_validate(
        {key: {"reason": "", "applies": judged.get(key)} for key in CAPABILITY_KEYS}
    )


async def _setup_keys(caps: Capabilities, monkeypatch: Any) -> set[str]:
    async def custom_slots(_session: Any, *, tenant_id: Any) -> tuple[verticals.FactSlot, ...]:
        return verticals.of(verticals.CUSTOM).facts

    monkeypatch.setattr(questions, "fact_slots", custom_slots)
    asked = await questions._slot_questions(
        None,  # type: ignore[arg-type]
        tenant_id=uuid.uuid4(),
        answered=bp.Profile(tenant_id=uuid.uuid4()),
        withheld=frozenset(),
        caps=caps,
    )
    return {q.key for q in asked}


async def test_an_app_with_no_premises_orders_or_visits_is_not_asked_where_it_serves(
    monkeypatch: Any,
) -> None:
    """FAILS IF: "Which places do you serve?" is asked of a business judged to have no
    premises, take no orders and book nothing, or left out of one not judged yet."""
    app_only = _caps(has_premises=False, takes_orders=False, takes_bookings=False)
    assert "fact.service_area" not in await _setup_keys(app_only, monkeypatch)
    assert "fact.website_or_app" in await _setup_keys(app_only, monkeypatch)
    assert "fact.service_area" in await _setup_keys(Capabilities.unknown(), monkeypatch)
    visits = _caps(has_premises=False, takes_orders=False, takes_bookings=True)
    assert "fact.service_area" in await _setup_keys(visits, monkeypatch)
