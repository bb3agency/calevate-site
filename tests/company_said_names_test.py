"""How every agent of a client says the business's names (D-1143).

One list per client, in the script of every agent beside what its own script teaches, which wins.
SHARED DATABASE DISCIPLINE: every organisation is minted here and read by its own id."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from apps.api.agents import company_training
from apps.api.agents.prompt_size import publish_config
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from apps.api.engine import get_engine
from sqlalchemy import text
from tests.company_training_routes_test import _call, _tenant
from tests.company_training_test import _cfg, _org
from whyb_shared.call_script import (
    BUSINESS_NAMES_HEADER,
    business_names_of,
    business_names_section,
    pronunciations_of,
)

pytestmark = pytest.mark.rls

OWN = '[SPEAKING STYLE]\nSay these names exactly like this: Kompally as "Kompalli"\n\n[GOAL]\nSell.'
NAMES = (("Asha Stores", "Aasha Stores"), ("kompally", "Kom pally"), ("Known as Asha", "So as it"))


def test_the_agents_own_way_of_saying_a_name_wins() -> None:
    cfg = company_training.with_said_names(_cfg(OWN), NAMES)
    assert cfg.system_prompt.startswith(BUSINESS_NAMES_HEADER) and cfg.system_prompt.endswith(OWN)
    assert business_names_of(cfg.system_prompt) == [NAMES[0], NAMES[2]]
    assert pronunciations_of(cfg.system_prompt) == [("Kompally", "Kompalli")]


def test_a_client_with_no_names_composes_exactly_as_before() -> None:
    cfg = _cfg(OWN)
    assert company_training.with_said_names(cfg, ()) is cfg
    assert company_training.with_said_names(cfg, [("Kompally", "x")]) is cfg
    assert business_names_section((), None) == "" and business_names_of(None) == []


async def test_a_saved_name_reaches_every_agent_and_no_other_client() -> None:
    (tenant, agent), (other, other_agent) = await _org(), await _org()
    async with tenant_session(tenant) as session:
        assert await company_training.save_said_names(session, tenant, NAMES[:1])
        cfg = await publish_config(session, tenant_id=tenant, agent_id=agent, engine=get_engine())
        runs = await _runs(session, tenant)
        assert not await company_training.save_said_names(session, tenant, NAMES[:1])
        assert await _runs(session, tenant) == runs, "the same list again queues nothing"
    assert business_names_of(cfg.system_prompt) == [NAMES[0]]
    assert any("said_names" in str(reasons) for reasons in runs)
    async with tenant_session(other) as session:
        assert await company_training.live_names(session) == ()
        theirs = await publish_config(
            session, tenant_id=other, agent_id=other_agent, engine=get_engine()
        )
    assert business_names_of(theirs.system_prompt) == []


async def _runs(session: Any, tenant: UUID) -> list[Any]:
    found = await session.execute(
        text("SELECT reasons FROM live_apply_runs WHERE tenant_id = :t AND scope = 'tenant'"),
        {"t": tenant},
    )
    return list(found.scalars().all())


@pytest.mark.parametrize(
    ("names", "code"),
    [
        ([("Asha", "Aasha"), ("ASHA", "Asha")], "said_name_twice"),
        ([('";', "x")], "said_name_invalid"),
        ([("n" * 61, "x")], "said_name_invalid"),
        ([(f"Name {n}", "x") for n in range(31)], "said_names_too_many"),
    ],
)
async def test_a_list_that_cannot_be_said_is_refused(
    names: list[tuple[str, str]], code: str
) -> None:
    tenant, _ = await _org()
    async with tenant_session(tenant) as session:
        with pytest.raises(ProblemError) as refused:
            await company_training.save_said_names(session, tenant, names)
    assert refused.value.code == code


async def test_the_owner_saves_the_names_on_the_screen() -> None:
    tenant, token = await _tenant("custom", "Asha Stores")
    code, before = await _call(token, "GET", "")
    assert (code, before["said_names"]) == (200, [])
    assert before["said_names_max"] == company_training.SAID_NAMES_MAX
    sent = [{"word": " Asha;  Stores ", "say_as": "Aasha Stores"}]
    for _ in range(2):
        code, saved = await _call(token, "PUT", "/names", json={"names": sent})
        assert code == 200, saved
    assert saved["said_names"] == [{"word": "Asha Stores", "say_as": "Aasha Stores"}]
    assert (saved["version"], saved["updated_at"]) == (0, None), "the training itself is untouched"
    async with tenant_session(tenant) as session:
        written = await session.execute(
            text("SELECT count(*) FROM audit_log WHERE action = 'company_training.names_saved'")
        )
        assert written.scalar_one() == 1
