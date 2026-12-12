"""Handles a retired engine left in our rows (D-1124), and holders left on the engine an agent
moved off (D-1097), as the agents service meets them.

A handle naming no live engine reaches no vendor: whatever would ask one about it is skipped and
the record is kept or closed in ours. A holder on the engine its agent left is made again on the
engine in use, and the old one's deletion is owed through the outbox.

Over `engine_switch_test`'s two in-memory engines, `bolna` selected, so an unnamed handle is a
retired engine's (`engine_scope.is_retired_handle`) and not the fake's.

SHARED DATABASE DISCIPLINE: every organisation is minted here.
"""

from __future__ import annotations

import uuid
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents import paid_test_calls
from apps.api.agents import service as agents_service
from apps.api.agents.service import InboundRouting
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from apps.api.tenancy.closure import close_account
from apps.workers import moved_engine_agents as jobs
from sqlalchemy import text
from tests.agent_lifecycle_test import _move, _tenant
from tests.engine_switch_test import (  # noqa: F401  (pytest fixtures)
    Account,
    NamedEngine,
    _number_on,
    account,
    engines,
)

pytestmark = pytest.mark.rls


def _retired_ref(kind: str) -> str:
    """A handle as the retired engine wrote it: a bare id, no engine's name."""
    return f"{kind}{uuid.uuid4().hex[:12]}"


async def _exec(tenant_id: UUID, sql: str, **params: Any) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(text(sql), params)


async def _scalar(tenant_id: UUID, sql: str, **params: Any) -> Any:
    async with tenant_session(tenant_id) as session:
        return await session.scalar(text(sql), params)


async def _owed(tenant_id: UUID, ref: str) -> int:
    """Deletions owed of `ref` through the outbox."""
    return int(
        await _scalar(
            tenant_id,
            "SELECT count(*) FROM outbox_messages WHERE job = :job AND payload->>'old_ref' = :r",
            job=agents_service.RETIRE_MOVED_AGENT_JOB,
            r=ref,
        )
    )


async def _agent_on_retired_engine(account: Account) -> str:  # noqa: F811
    ref = _retired_ref("agent")
    await _exec(
        account.tenant_id,
        "UPDATE agents SET engine_agent_ref = :r WHERE id = :a",
        r=ref,
        a=account.agent_id,
    )
    return ref


# --- dialling ------------------------------------------------------------------------------


async def test_an_agent_still_on_the_retired_engine_is_refused_before_anything_rings(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
) -> None:
    await _agent_on_retired_engine(account)
    calls_before = await _scalar(
        account.tenant_id, "SELECT count(*) FROM calls WHERE agent_id = :a", a=account.agent_id
    )

    with pytest.raises(ProblemError) as refused:
        await account.dial(through_campaign=False)

    assert refused.value.code == agents_service.ENGINE_AGENT_RETIRED_RULE
    assert (
        await _scalar(
            account.tenant_id, "SELECT count(*) FROM calls WHERE agent_id = :a", a=account.agent_id
        )
        == calls_before
    ), "a refused dial wrote a call"


# --- archiving -----------------------------------------------------------------------------


async def test_archiving_retires_in_call_actions_only_on_an_engine_that_holds_them(
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    retired_with: list[tuple[str, str | None]] = []

    async def retire(*, engine: str, engine_agent_ref: str | None) -> int:
        retired_with.append((engine, engine_agent_ref))
        return 1

    monkeypatch.setattr(agents_service, "retire_agent_actions", retire)

    async def archive(ref: str) -> None:
        tenant_id, agent_id, token = await _tenant()
        await _exec(
            tenant_id, "UPDATE agents SET engine_agent_ref = :r WHERE id = :a", r=ref, a=agent_id
        )
        code, body = await _move(token, agent_id, "archive")
        assert code == 200, body

    live_ref = f"bolna:{_retired_ref('agent')}"
    await archive(live_ref)
    await archive(_retired_ref("agent"))

    # The retired engine's agent is archived too; only the live engine is asked.
    assert retired_with == [("bolna", live_ref)]


# --- numbers -------------------------------------------------------------------------------


async def test_a_number_held_by_an_engine_that_cannot_route_numbers_is_counted_not_bound(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Counted, so the agent is not alarmed as answering no number."""
    holder = engines["pipecat"]
    monkeypatch.setattr(
        holder, "capabilities", holder.capabilities.model_copy(update={"inbound_binding": False})
    )
    ref = await _number_on(account, "pipecat", line=False)
    async with tenant_session(account.tenant_id) as session:
        number_id = await session.scalar(
            text("SELECT id FROM phone_numbers WHERE engine_number_ref = :r"), {"r": ref}
        )
        routed = await agents_service.route_number(session, number_id=number_id)

    assert routed == InboundRouting(bound=0, released=0, failed=0, unsupported=1)
    assert holder.inbound_agent_for(ref) is None


# --- the healer ----------------------------------------------------------------------------


async def test_a_held_line_forwards_its_live_engine_agents_and_skips_a_retired_one(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    line_ref = (await account.refs())["line"]
    retired = await _agent_on_retired_engine(account)
    forwarded: list[str] = []

    async def forward_line(ref: str, **_said: str) -> None:
        forwarded.append(ref)

    here = engines["bolna"]
    monkeypatch.setattr(here, "forward_line", forward_line, raising=False)
    async with tenant_session(account.tenant_id) as session:
        held = await agents_service.apply_healer_silence(
            session,
            here,
            tenant_id=account.tenant_id,
            agent_id=account.agent_id,
            forward_to="+919000000071",
        )

    assert held == "forwarded"
    assert forwarded == [line_ref], f"{retired} reaches no vendor and was asked to forward"


# --- test copies ---------------------------------------------------------------------------


async def test_a_retired_test_copy_is_kept_until_the_next_test_replaces_it(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
) -> None:
    old = _retired_ref("copy")
    await _exec(
        account.tenant_id,
        "INSERT INTO agent_test_copies (id, tenant_id, agent_id, engine_agent_ref, "
        "business_only, last_used_at) VALUES (gen_random_uuid(), :t, :a, :r, false, "
        "now() - interval '3 hours')",
        t=account.tenant_id,
        a=account.agent_id,
        r=old,
    )

    # The idle sweep has nothing at a vendor to give back.
    async with tenant_session(account.tenant_id) as session:
        given = await agents_service.retire_idle_client_test_copies(
            session, tenant_id=account.tenant_id, idle_seconds=3600
        )
        assert given == 0
        assert await agents_service.test_copy_ref(session, account.agent_id) == old

    # The next test call makes the copy on the engine in use and owes the old one's deletion,
    # which closes it in our records.
    new = await paid_test_calls.refresh_test_copy(
        tenant_id=account.tenant_id, agent_id=account.agent_id
    )
    assert new.startswith("bolna:") and new in engines["bolna"]._agents
    assert await _owed(account.tenant_id, old) == 1
    payload = {"tenant_id": str(account.tenant_id), "agent_id": str(account.agent_id)}
    assert (
        await jobs.retire_moved_engine_agent({"job_try": 1}, {**payload, "old_ref": old})
        == "engine_retired"
    )
    async with tenant_session(account.tenant_id) as session:
        assert await agents_service.test_copy_ref(session, account.agent_id) == new


# --- experiment arms -----------------------------------------------------------------------


async def test_a_running_arm_left_on_another_engine_is_made_again_here_and_the_old_retired(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
) -> None:
    old = f"pipecat:{_retired_ref('arm')}"
    experiment_id, variant_id = uuid.uuid4(), uuid.uuid4()
    async with tenant_session(account.tenant_id) as session:
        version_id = await session.scalar(
            text(
                "SELECT id FROM prompt_versions WHERE agent_id = :a ORDER BY version DESC LIMIT 1"
            ),
            {"a": account.agent_id},
        )
        await session.execute(
            text(
                "INSERT INTO prompt_experiments (id, tenant_id, agent_id, name, status, "
                "conversion_metric, started_at) VALUES (:i, :t, :a, 'moved arm', 'running', "
                "'call_outcome_resolved', now())"
            ),
            {"i": experiment_id, "t": account.tenant_id, "a": account.agent_id},
        )
        await session.execute(
            text(
                "INSERT INTO prompt_experiment_variants (id, tenant_id, experiment_id, label, "
                "prompt_version_id, disclosure_line, weight_bp, engine_agent_ref) VALUES "
                "(:i, :t, :e, 'B', :pv, 'This is an AI assistant.', 5000, :r)"
            ),
            {
                "i": variant_id,
                "t": account.tenant_id,
                "e": experiment_id,
                "pv": version_id,
                "r": old,
            },
        )
    async with tenant_session(account.tenant_id) as session:
        published = await agents_service.republish_running_variants(
            session, tenant_id=account.tenant_id, agent_id=account.agent_id
        )
    new = str(
        await _scalar(
            account.tenant_id,
            "SELECT engine_agent_ref FROM prompt_experiment_variants WHERE id = :v",
            v=variant_id,
        )
    )

    assert published == 1
    assert new.startswith("bolna:") and new in engines["bolna"]._agents
    assert old not in engines["pipecat"].deleted, "deleted before this transaction committed"
    assert await _owed(account.tenant_id, old) == 1


# --- closing an account --------------------------------------------------------------------


async def test_closing_an_account_owes_the_deletion_of_each_engine_agent_a_vendor_holds(
    account: Account,  # noqa: F811
    engines: dict[str, NamedEngine],  # noqa: F811
) -> None:
    refs = await account.refs()
    retired = _retired_ref("agent")
    await _exec(
        account.tenant_id,
        "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, active) "
        "VALUES ('thinnest', :r, :t, :a, true)",
        r=retired,
        t=account.tenant_id,
        a=account.agent_id,
    )

    async with tenant_session(account.tenant_id) as session:
        closed = await close_account(
            session, tenant_id=account.tenant_id, reason="Closing test", closed_by=None
        )

    assert closed.is_closed
    for ref in refs.values():
        assert await _owed(account.tenant_id, ref) == 1, ref
    assert await _owed(account.tenant_id, retired) == 0, "the retired engine's reaches no vendor"
