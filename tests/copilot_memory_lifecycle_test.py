"""The three things that must be true of a memory row AFTER it is written.

1. **Retention.** A row past the tenant's `copilot_memory` policy is swept, on the same
   nightly mechanism as every other category — and a tenant with memories and no published
   agent is REACHED by it, which is the D-368 hole this table would otherwise have
   re-opened.
2. **Erasure.** Tenant offboarding destroys every memory row, and the certificate says so.
   This is the arm that makes the store lawful to have at all: `redact()` keeps identifiers
   out, but it cannot recognise a proper noun, so "the account's memories are destroyed
   with the account" is doing real work rather than tidying up.
3. **Distillation.** The worker is idempotent, bounded, produces semantic rows, and never
   runs in a live turn.

The provider is stubbed. This suite asserts the JOB's contract — what it reads, what it
writes, what it refuses, what it spends — not what a model says; a test that needed a live
Azure key would assert nothing on any machine that has none.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from apps.api.compliance import tenant_erasure
from apps.api.copilot import memory
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.workers import chat, copilot_memory, retention
from sqlalchemy import text
from tests.conftest import _owner_of, create_org_with_receptionist, turn_pip_on_for_tests


async def _tenant_with_user() -> tuple[uuid.UUID, uuid.UUID]:
    created = await create_org_with_receptionist(
        name="Lifecycle Clinic",
        slug=f"mlc-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id = uuid.UUID(str(created["id"]))
    user_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, created_at, updated_at) "
                "VALUES (:id, :email, now(), now())"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
    # Episodes exist only for an account whose owner turned Pip on.
    await turn_pip_on_for_tests(tenant_id)
    return tenant_id, user_id


async def _write(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    content: str,
    *,
    kind: str = memory.KIND_EPISODIC,
    age_days: float = 0.0,
    age_minutes: float = 0.0,
    route: str | None = "/agents",
) -> uuid.UUID:
    memory_id = uuid.uuid4()
    when = datetime.now(UTC) - timedelta(days=age_days, minutes=age_minutes)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO copilot_memories "
                "(id, tenant_id, user_id, kind, content, screen_route, created_at, updated_at) "
                "VALUES (:id, :tid, :uid, :kind, :content, :route, :at, :at)"
            ),
            {
                "id": memory_id,
                "tid": tenant_id,
                "uid": user_id,
                "kind": kind,
                "content": content,
                "route": None if kind == memory.KIND_SEMANTIC else route,
                "at": when,
            },
        )
    return memory_id


async def _count(tenant_id: uuid.UUID, *, kind: str | None = None) -> int:
    sql = "SELECT count(*) FROM copilot_memories"
    params: dict[str, Any] = {}
    if kind is not None:
        sql += " WHERE kind = :kind"
        params["kind"] = kind
    async with tenant_session(tenant_id) as session:
        return int((await session.execute(text(sql), params)).scalar_one())


# --- 1. retention -------------------------------------------------------------------


async def test_a_memory_past_its_policy_is_swept_and_a_fresh_one_is_not() -> None:
    tenant_id, user_id = await _tenant_with_user()
    async with tenant_session(tenant_id) as session:
        ttl = (
            await session.execute(
                text(
                    "SELECT ttl_days FROM retention_policies WHERE data_category = 'copilot_memory'"
                )
            )
        ).scalar_one()
    assert int(ttl) == 180, "every tenant gets the seeded policy at creation"

    expired = await _write(tenant_id, user_id, "Asked: an old question", age_days=int(ttl) + 5)
    # A DISTILLED FACT PAST THE SAME CLOCK. It is derived from episodes that are
    # themselves expiring, so keeping it would be the retelling outliving the thing it
    # retold — the D-126 shape on a new table.
    old_fact = await _write(
        tenant_id,
        user_id,
        "The clinic is closed on Sunday.",
        kind=memory.KIND_SEMANTIC,
        age_days=int(ttl) + 5,
    )
    kept = await _write(tenant_id, user_id, "Asked: a question from today")

    counts = await retention.sweep_tenant(tenant_id)
    assert counts["copilot_memories"] == 2

    async with tenant_session(tenant_id) as session:
        surviving = {
            uuid.UUID(str(row))
            for row in (await session.execute(text("SELECT id FROM copilot_memories")))
            .scalars()
            .all()
        }
    assert surviving == {kept}
    assert expired not in surviving
    assert old_fact not in surviving


async def _work(tenant_id: uuid.UUID, user_id: uuid.UUID, *, age_days: int, status: str) -> None:
    """One row of each thing Pip keeps about what it did, `age_days` old. `status` is the
    task's and the plan's."""
    when = datetime.now(UTC) - timedelta(days=age_days)
    job_id, routine_id = uuid7(), uuid7()
    base = {"t": tenant_id, "u": user_id, "at": when, "s": status}
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO copilot_jobs (id, tenant_id, user_id, status, goal, screen_route, "
                "created_at, updated_at) VALUES (:i, :t, :u, :s, 'tidy Lakshmi', '/leads', :at, "
                ":at)"
            ),
            {**base, "i": job_id},
        )
        await session.execute(
            text(
                "INSERT INTO copilot_actions (id, tenant_id, actor_user_id, job_id, tool, tier, "
                "status, source, object_type, summary, created_at, updated_at) VALUES (:i, :t, "
                ":u, :j, 'lead_rename', 'immediate', 'done', 'job', 'lead', 'Renamed Lakshmi', "
                ":at, :at)"
            ),
            {**base, "i": uuid7(), "j": job_id},
        )
        await session.execute(
            text(
                "INSERT INTO copilot_plans (id, tenant_id, user_id, origin, tool, target_type, "
                "args, title, why, lens_text, target_count, excluded_count, exclusions, "
                "estimate_note, plan_hash, status, approved_at, expires_at, created_at, "
                "updated_at) VALUES (:i, :t, :u, 'pip', 'x', 'lead', '{}'::jsonb, 'c', 'w', 'l', "
                "1, 0, '{}'::jsonb, '', 'h', :s, :at, :at, :at, :at)"
            ),
            {**base, "i": uuid7()},
        )
        await session.execute(
            text(
                "INSERT INTO copilot_routines (id, tenant_id, user_id, name, instruction, days, "
                "at_minute, enabled, created_at, updated_at) VALUES (:i, :t, :u, 'r', 'tidy', 1, "
                "60, false, :at, :at)"
            ),
            {**base, "i": routine_id},
        )
        await session.execute(
            text(
                "INSERT INTO copilot_routine_runs (id, tenant_id, routine_id, slot_at, trigger, "
                "status, reason, created_at, updated_at) VALUES (:i, :t, :r, :at, 'schedule', "
                "'skipped', 'late', :at, :at)"
            ),
            {**base, "i": uuid7(), "r": routine_id},
        )


async def _work_left(tenant_id: uuid.UUID) -> dict[str, int]:
    tables = ("jobs", "actions", "plans", "routine_runs", "routines")
    async with tenant_session(tenant_id) as session:
        return {
            table: int(
                (await session.execute(text(f"SELECT count(*) FROM copilot_{table}"))).scalar_one()
            )
            for table in tables
        }


async def test_what_pip_did_is_swept_on_the_same_clock_and_unfinished_work_is_not() -> None:
    """The activity log, tasks, routine runs and plans hold callers' names, which no erasure
    by number can find. FAILS IF: they have no clock, or a task still running is taken away.
    A routine is a standing instruction, so it stays until its owner deletes it."""
    tenant_id, user_id = await _tenant_with_user()
    await _work(tenant_id, user_id, age_days=185, status="done")
    assert (await retention.sweep_tenant(tenant_id))["copilot_work"] == 4
    assert await _work_left(tenant_id) == {
        "jobs": 0,
        "actions": 0,
        "plans": 0,
        "routine_runs": 0,
        "routines": 1,
    }

    await _work(tenant_id, user_id, age_days=185, status="running")
    await _work(tenant_id, user_id, age_days=1, status="done")
    assert (await retention.sweep_tenant(tenant_id))["copilot_work"] == 2
    left = await _work_left(tenant_id)
    assert (left["jobs"], left["plans"], left["actions"], left["routine_runs"]) == (2, 2, 1, 1)


async def _operator_notes(viewing: uuid.UUID | None, *, age_days: int = 0) -> uuid.UUID:
    """What the console's assistant keeps after an operator asked it about an account."""
    operator = uuid.uuid4()
    when = datetime.now(UTC) - timedelta(days=age_days)
    params = {"a": operator, "v": viewing, "at": when}
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) VALUES (:a, "
                "'Ops', 'superadmin', now(), now())"
            ),
            {"a": operator},
        )
        await session.execute(
            text(
                "INSERT INTO admin_copilot_memories (id, admin_user_id, viewing_tenant_id, kind, "
                "content, created_at, updated_at) VALUES (:i, :a, :v, 'episodic', "
                "'Lakshmi asked for a refund', :at, :at)"
            ),
            {**params, "i": uuid7()},
        )
        await session.execute(
            text(
                "INSERT INTO admin_copilot_conversation_turns (id, admin_user_id, "
                "viewing_tenant_id, run_started_at, role, content, screen_route, created_at, "
                "updated_at) VALUES (:i, :a, :v, :at, 'assistant', 'Lakshmi asked', '/t', :at, "
                ":at)"
            ),
            {**params, "i": uuid7()},
        )
        await session.execute(
            text(
                "INSERT INTO admin_copilot_actions (id, admin_user_id, viewing_tenant_id, tool, "
                "tier, status, source, object_type, summary, prior_state, created_at, updated_at) "
                "VALUES (:i, :a, :v, 'x', 'confirm', 'done', 'interactive', 'organization', "
                "'Changed Lakshmi', '{\"name\": \"Lakshmi\"}'::jsonb, :at, :at)"
            ),
            {**params, "i": uuid7()},
        )
    return operator


async def _operator_left(operator: uuid.UUID) -> dict[str, list[str]]:
    async with untenanted_session() as session:
        return {
            table: [
                str(row[0])
                for row in (
                    await session.execute(
                        text(
                            f"SELECT to_jsonb(x)::text FROM admin_copilot_{table} x "
                            "WHERE admin_user_id = :a"
                        ),
                        {"a": operator},
                    )
                ).all()
            ]
            for table in ("memories", "conversation_turns", "actions")
        }


async def test_the_consoles_own_notes_and_activity_expire() -> None:
    from apps.workers.copilot_quality import ADMIN_NOTES_KEEP, alarm_copilot_quality

    old = await _operator_notes(None, age_days=ADMIN_NOTES_KEEP.days + 1)
    fresh = await _operator_notes(None)
    await alarm_copilot_quality({})
    left = await _operator_left(old)
    assert left["memories"] == [] and left["actions"] == []
    kept = await _operator_left(fresh)
    assert len(kept["memories"]) == len(kept["actions"]) == 1


async def test_the_nightly_sweep_reaches_a_tenant_that_only_has_memories() -> None:
    """The D-368 hole, closed for this table. A tenant whose agent was never published has
    no `engine_agent_routes` row, so without the worklist trigger its memories would never
    expire — a legal obligation switched off by an unrelated fact about their onboarding."""
    tenant_id, user_id = await _tenant_with_user()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("DELETE FROM engine_agent_routes WHERE tenant_id = :tid"), {"tid": tenant_id}
        )
    await _write(tenant_id, user_id, "Asked: something, before publishing anything")

    due = await retention._due_tenants()
    assert tenant_id in due


# --- 2. erasure ---------------------------------------------------------------------


async def test_tenant_erasure_destroys_every_memory_and_says_so() -> None:
    """Through the REAL deletion path — the worker, not a hand-written DELETE."""
    tenant_id, user_id = await _tenant_with_user()
    await _write(tenant_id, user_id, "Asked: what did the enquiry from Lakshmi say")
    await _write(tenant_id, user_id, "The clinic is closed on Sunday.", kind=memory.KIND_SEMANTIC)
    assert await _count(tenant_id) == 2
    await _work(tenant_id, user_id, age_days=0, status="done")
    looked_here, looked_elsewhere = await _operator_notes(tenant_id), await _operator_notes(None)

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

    assert await _count(tenant_id) == 0, "a memory row surviving an erasure is a DPDP defect"
    assert set((await _work_left(tenant_id)).values()) == {0}
    # What our operators' assistant kept from looking at this account goes with it; that an
    # operator acted on it stays, without the account's values.
    here = await _operator_left(looked_here)
    assert here["memories"] == [] and here["conversation_turns"] == []
    assert len(here["actions"]) == 1 and "Lakshmi" not in here["actions"][0]
    assert all(len(rows) == 1 for rows in (await _operator_left(looked_elsewhere)).values())

    async with tenant_session(tenant_id) as session:
        proof = (
            await session.execute(
                text("SELECT proof FROM tenant_erasure_requests WHERE id = :r"), {"r": request_id}
            )
        ).scalar()
    assert dict(proof)["scope"]["copilot_memories_erased"] == 2  # type: ignore[index]
    # The certificate a client reads must NAME what was destroyed, not imply it from a
    # number nobody renders.
    rendered = tenant_erasure.certificate(dict(proof))
    assert "assistant memor" in str(rendered).lower()


# --- 3. distillation ----------------------------------------------------------------


class _StubProvider:
    """Every `chat.complete` the tick makes, with the prompt it sent.

    COUNTED BY MARKER, NOT IN TOTAL, and that is not fussiness: this suite runs against a
    shared Postgres beside its siblings, `distil_copilot_memories` sweeps EVERY tenant on
    the worklist, and a bare `len(self.calls) == 1` would be an assertion about whichever
    other tests happened to leave undistilled rows behind. Each case marks its own
    episodes and asks only about calls whose prompt carries that marker.
    """

    def __init__(
        self,
        facts: list[str],
        *,
        usage: chat.TokenUsage | None = None,
        outdated: list[int] | None = None,
    ) -> None:
        self.facts = facts
        self.outdated = outdated
        self.calls: list[str] = []
        self.usage = usage or chat.TokenUsage(prompt_tokens=400, output_tokens=40)
        self.max_tokens: list[int | None] = []

    async def complete(self, leg: Any, messages: Any, **kwargs: Any) -> chat.ChatOutcome:
        self.calls.append("\n".join(str(message.get("content", "")) for message in messages))
        self.max_tokens.append(kwargs.get("max_tokens"))
        import json

        answer: dict[str, Any] = {"facts": self.facts}
        if self.outdated is not None:
            answer["outdated"] = self.outdated
        return chat.ChatOutcome(
            content=json.dumps(answer),
            finish_reason="stop",
            usage=self.usage,
        )

    def calls_for(self, marker: str) -> int:
        return sum(1 for prompt in self.calls if marker in prompt)


@pytest.fixture
def stub_provider(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Azure 'configured', and `chat.complete` replaced. Returns a factory so a test can
    choose what the model says."""

    def install(
        facts: list[str],
        *,
        usage: chat.TokenUsage | None = None,
        outdated: list[int] | None = None,
    ) -> _StubProvider:
        provider = _StubProvider(facts, usage=usage, outdated=outdated)
        monkeypatch.setattr(
            copilot_memory, "azure_credentials", lambda: ("res", "key", "gpt-4o-mini-dep")
        )
        monkeypatch.setattr(copilot_memory.chat, "complete", provider.complete)
        return provider

    return install


async def _quiet_conversation(
    tenant_id: uuid.UUID, user_id: uuid.UUID, turns: int = 3, *, marker: str = ""
) -> str:
    """`turns` episodes on one screen, all older than the idle window — i.e. a finished
    conversation as the job defines one. Returns the marker the prompt will carry."""
    marker = marker or f"mk{uuid.uuid4().hex[:10]}"
    for index in range(turns):
        await _write(
            tenant_id,
            user_id,
            f"Asked: turn {index} about opening hours {marker}",
            age_minutes=copilot_memory.IDLE_WINDOW_MINUTES + 10 + index,
        )
    return marker


async def test_the_job_writes_semantic_rows_and_marks_the_episodes(stub_provider: Any) -> None:
    tenant_id, user_id = await _tenant_with_user()
    marker = await _quiet_conversation(tenant_id, user_id)
    provider = stub_provider(["The clinic opens at nine.", "The owner writes in Telugu."])

    await copilot_memory.distil_copilot_memories({})

    assert provider.calls_for(marker) == 1
    assert set(provider.max_tokens) == {copilot_memory.DISTILL_MAX_TOKENS}, "the valve is set"
    assert await _count(tenant_id, kind=memory.KIND_SEMANTIC) == 2
    async with tenant_session(tenant_id) as session:
        undistilled = (
            await session.execute(
                text(
                    "SELECT count(*) FROM copilot_memories "
                    "WHERE kind = 'episodic' AND distilled_at IS NULL"
                )
            )
        ).scalar_one()
    assert int(undistilled) == 0, "the stamp IS the idempotency; it must land with the facts"


async def test_conversations_are_not_read_back_after_the_owner_turns_pip_off(
    stub_provider: Any,
) -> None:
    """FAILS IF: the distiller sends an account's past Pip conversations to a language-model
    provider after its owner turned Pip off. The episodes wait, undistilled, and are read
    on the first run after Pip is on again."""
    from apps.api.copilot.consent import withdraw_consent

    tenant_id, user_id = await _tenant_with_user()
    marker = await _quiet_conversation(tenant_id, user_id)
    owner = await _owner_of(tenant_id)
    async with tenant_session(tenant_id) as session:
        await withdraw_consent(session, tenant_id=tenant_id, user_id=owner, ip=None)
    provider = stub_provider(["The clinic opens at nine."])

    await copilot_memory.distil_copilot_memories({})
    assert provider.calls_for(marker) == 0
    assert await _count(tenant_id, kind=memory.KIND_SEMANTIC) == 0

    await turn_pip_on_for_tests(tenant_id)
    await copilot_memory.distil_copilot_memories({})
    assert provider.calls_for(marker) == 1


async def test_a_second_tick_neither_pays_again_nor_duplicates(stub_provider: Any) -> None:
    """Idempotency, asserted on the two things it protects: the bill and the row count."""
    tenant_id, user_id = await _tenant_with_user()
    marker = await _quiet_conversation(tenant_id, user_id)
    provider = stub_provider(["The clinic opens at nine."])

    await copilot_memory.distil_copilot_memories({})
    await copilot_memory.distil_copilot_memories({})

    assert provider.calls_for(marker) == 1, "a re-run must not re-read the same conversation"
    assert await _count(tenant_id, kind=memory.KIND_SEMANTIC) == 1


async def test_a_fact_learned_twice_is_stored_once(stub_provider: Any) -> None:
    """The second-order duplicate: the same fact out of two different conversations. The
    `NOT EXISTS` makes the semantic set converge instead of growing every hour."""
    tenant_id, user_id = await _tenant_with_user()
    await _quiet_conversation(tenant_id, user_id)
    stub_provider(["The clinic opens at nine."])
    await copilot_memory.distil_copilot_memories({})

    await _quiet_conversation(tenant_id, user_id)
    stub_provider(["The clinic opens at nine."])
    await copilot_memory.distil_copilot_memories({})

    assert await _count(tenant_id, kind=memory.KIND_SEMANTIC) == 1


async def _semantic_rows(tenant_id: uuid.UUID) -> list[str]:
    async with tenant_session(tenant_id) as session:
        rows = await session.execute(
            text("SELECT content FROM copilot_memories WHERE kind = 'semantic' ORDER BY content")
        )
        return [str(row) for row in rows.scalars().all()]


async def test_a_fact_the_owner_says_has_changed_is_replaced_not_kept_beside(
    stub_provider: Any,
) -> None:
    """FAILS IF: an old remembered fact survives the conversation that changed it, so Pip
    is shown both and may repeat the wrong one (D-1075)."""
    tenant_id, user_id = await _tenant_with_user()
    await _write(
        tenant_id, user_id, "The business opens at nine.", kind=memory.KIND_SEMANTIC, age_days=9
    )
    await _write(
        tenant_id, user_id, "The owner writes in Telugu.", kind=memory.KIND_SEMANTIC, age_days=8
    )
    marker = await _quiet_conversation(tenant_id, user_id)
    provider = stub_provider(["The business opens at ten."], outdated=[2, 7, 0])

    await copilot_memory.distil_copilot_memories({})

    prompt = next(call for call in provider.calls if marker in call)
    # Newest first, numbered as the model is asked to name them.
    assert "1. The owner writes in Telugu.\n2. The business opens at nine." in prompt
    assert await _semantic_rows(tenant_id) == [
        "The business opens at ten.",
        "The owner writes in Telugu.",
    ]


async def test_no_remembered_fact_is_retired_without_being_named(stub_provider: Any) -> None:
    tenant_id, user_id = await _tenant_with_user()
    await _write(
        tenant_id, user_id, "The business opens at nine.", kind=memory.KIND_SEMANTIC, age_days=9
    )
    await _quiet_conversation(tenant_id, user_id)
    stub_provider(["Deliveries go out twice a day."])

    await copilot_memory.distil_copilot_memories({})

    assert await _semantic_rows(tenant_id) == [
        "Deliveries go out twice a day.",
        "The business opens at nine.",
    ]


@pytest.mark.parametrize(
    ("answer", "known", "expected"),
    [
        ('{"facts": [], "outdated": [1, 3]}', 3, [0, 2]),
        ('{"facts": [], "outdated": [0, 4, -1, true, "2", 2.0, 2]}', 3, [1]),
        ('{"facts": []}', 3, []),
        ('{"facts": [], "outdated": [1]}', 0, []),
        ("not json", 3, []),
        ('["outdated"]', 3, []),
    ],
)
def test_only_a_named_fact_in_range_is_retired(
    answer: str, known: int, expected: list[int]
) -> None:
    assert copilot_memory._outdated_of(answer, known) == expected


def test_the_distiller_takes_facts_from_the_owner_not_from_the_assistant() -> None:
    prompt = copilot_memory._SYSTEM_PROMPT
    assert "Take facts only from what the owner said" in prompt
    assert "never as the source of a fact" in prompt


async def test_a_live_conversation_is_left_alone(stub_provider: Any) -> None:
    """ "After a conversation ends" is the idle window, and a person still typing has not
    ended one. Distilling here would be paying for a conversation that is still going."""
    tenant_id, user_id = await _tenant_with_user()
    marker = f"mk{uuid.uuid4().hex[:10]}"
    for index in range(3):
        await _write(tenant_id, user_id, f"Asked: turn {index} {marker}", age_minutes=1)
    provider = stub_provider(["something"])

    await copilot_memory.distil_copilot_memories({})
    assert provider.calls_for(marker) == 0
    assert await _count(tenant_id, kind=memory.KIND_SEMANTIC) == 0


async def test_a_tripped_platform_brake_buys_no_model_call(
    stub_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: the daily distillation keeps spending on our key after the platform AI
    brake has paused dashboard AI for every account."""
    tenant_id, user_id = await _tenant_with_user()
    marker = await _quiet_conversation(tenant_id, user_id)
    provider = stub_provider(["something"])

    async def _tripped(_session: Any, **_kw: Any) -> bool:
        return True

    monkeypatch.setattr(copilot_memory, "platform_brake_tripped", _tripped)
    assert await copilot_memory.distil_copilot_memories({}) == "brake_tripped"
    assert provider.calls_for(marker) == 0
    assert await _count(tenant_id, kind=memory.KIND_SEMANTIC) == 0


async def test_a_single_exchange_does_not_buy_a_model_call(stub_provider: Any) -> None:
    tenant_id, user_id = await _tenant_with_user()
    marker = await _quiet_conversation(tenant_id, user_id, turns=1)
    provider = stub_provider(["something"])
    await copilot_memory.distil_copilot_memories({})
    assert provider.calls_for(marker) == 0


async def test_the_output_is_bounded_in_count_length_and_content(stub_provider: Any) -> None:
    """Every bound is enforced HERE and not trusted to the prompt — a model that ignores
    all three instructions is an ordinary Tuesday (`copilot/service.validate_fill`'s
    argument, citing OWASP LLM01 #4)."""
    tenant_id, user_id = await _tenant_with_user()
    await _quiet_conversation(tenant_id, user_id)
    stub_provider(
        [f"Fact number {index} " + ("z" * 900) for index in range(20)]
        + ["Ring the owner on +91 98765 43210."]
    )

    await copilot_memory.distil_copilot_memories({})

    async with tenant_session(tenant_id) as session:
        rows = (
            (
                await session.execute(
                    text("SELECT content FROM copilot_memories WHERE kind = 'semantic'")
                )
            )
            .scalars()
            .all()
        )
    assert len(rows) <= copilot_memory.MAX_FACTS_PER_GROUP
    assert all(len(str(row)) <= copilot_memory.MAX_FACT_CHARS for row in rows)
    assert all("98765" not in str(row) for row in rows)


async def test_a_tenant_with_no_language_credential_is_a_no_op(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tolerant boot: a deployment with no credential runs every other queue and says so
    at `/healthz/ready`, rather than crash-looping or alerting daily."""
    monkeypatch.setattr(copilot_memory, "azure_credentials", lambda: None)
    assert await copilot_memory.distil_copilot_memories({}) == "no_provider"


async def test_gemini_distils_first_and_azure_is_not_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gemini is the main model (D-899): when its leg serves the dashboard the job runs on
    it with no Azure configured, asks it for the schema-shaped answer, and meters the
    Gemini model rather than the Azure setting."""
    from apps.api.agents import assist_leg
    from apps.api.core.settings import get_settings
    from apps.workers.extraction import GOOGLE_PROVIDER, TenantModelLeg

    tenant_id, user_id = await _tenant_with_user()
    marker = await _quiet_conversation(tenant_id, user_id)
    serving = TenantModelLeg(
        model="gemini-test-flash",
        provider=GOOGLE_PROVIDER,
        serves_dashboard=True,
        blocked_reason=None,
        account_chose_model=False,
    )
    monkeypatch.setattr(assist_leg, "google_assist_leg", lambda: serving)
    monkeypatch.setattr(get_settings(), "gemini_api_key", "test-gemini-key")
    monkeypatch.setattr(copilot_memory, "azure_credentials", lambda: None)
    seen: list[tuple[Any, Any]] = []
    provider = _StubProvider(["The clinic opens at nine."])

    async def complete(leg: Any, messages: Any, **kwargs: Any) -> chat.ChatOutcome:
        seen.append((leg, kwargs.get("response_format")))
        return await provider.complete(leg, messages, **kwargs)

    metered: list[str] = []

    async def meter(*_: Any, **kwargs: Any) -> None:
        metered.append(str(kwargs["model"]))

    monkeypatch.setattr(copilot_memory.chat, "complete", complete)
    monkeypatch.setattr(copilot_memory, "record_ai_assist_usage", meter)

    assert await copilot_memory.distil_copilot_memories({}) != "no_provider"

    assert provider.calls_for(marker) == 1
    legs = [leg for leg, _format in seen]
    assert all(leg.dialect == "google" and leg.wire_model == "gemini-test-flash" for leg in legs)
    assert all(fmt["type"] == "json_schema" for _leg, fmt in seen)
    assert set(metered) == {"gemini-test-flash"}
    assert await _count(tenant_id, kind=memory.KIND_SEMANTIC) == 1


async def _another_user() -> uuid.UUID:
    user_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, created_at, updated_at) "
                "VALUES (:id, :email, now(), now())"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
    return user_id


async def _settle(tenant_id: uuid.UUID) -> None:
    """Stamp whatever a case left undistilled: the run sweeps every tenant on the worklist,
    and a person left behind would spend the next case's budget."""
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE copilot_memories SET distilled_at = now() "
                "WHERE kind = 'episodic' AND distilled_at IS NULL"
            )
        )


async def test_a_run_is_bounded_per_account(
    stub_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`MAX_PEOPLE_PER_TENANT` is what stops one busy account owning the whole budget."""
    monkeypatch.setattr(copilot_memory, "MAX_PEOPLE_PER_TENANT", 2)
    tenant_id, user_id = await _tenant_with_user()
    marker = f"mk{uuid.uuid4().hex[:10]}"
    for person in [user_id, *[await _another_user() for _ in range(3)]]:
        await _quiet_conversation(
            tenant_id, person, turns=copilot_memory.MIN_EPISODES, marker=marker
        )
    provider = stub_provider(["A fact."])

    await copilot_memory.distil_copilot_memories({})
    assert provider.calls_for(marker) == 2
    await _settle(tenant_id)


async def test_one_call_reads_a_persons_conversations_on_every_screen(stub_provider: Any) -> None:
    """D-982: one model call per person a day, not one per (person, screen)."""
    tenant_id, user_id = await _tenant_with_user()
    marker = f"mk{uuid.uuid4().hex[:10]}"
    for route in ("/first", "/second"):
        for turn in range(copilot_memory.MIN_EPISODES):
            await _write(
                tenant_id,
                user_id,
                f"Asked: {route} turn {turn} {marker}",
                route=route,
                age_minutes=copilot_memory.IDLE_WINDOW_MINUTES + 5 + turn,
            )
    provider = stub_provider(["A fact."])

    await copilot_memory.distil_copilot_memories({})

    assert provider.calls_for(marker) == 1
    prompt = next(p for p in provider.calls if marker in p)
    assert "/first turn" in prompt and "/second turn" in prompt
    async with tenant_session(tenant_id) as session:
        left = (
            await session.execute(
                text(
                    "SELECT count(*) FROM copilot_memories "
                    "WHERE kind = 'episodic' AND distilled_at IS NULL"
                )
            )
        ).scalar_one()
    assert int(left) == 0


async def test_a_long_day_reads_the_most_recent_episodes_and_lets_the_older_go(
    stub_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The prompt is bounded, and the older episodes of that day are stamped with it rather
    than buying a second call tomorrow."""
    monkeypatch.setattr(copilot_memory, "MAX_EPISODES_PER_PERSON", 3)
    tenant_id, user_id = await _tenant_with_user()
    marker = f"mk{uuid.uuid4().hex[:10]}"
    for turn in range(5):
        await _write(
            tenant_id,
            user_id,
            f"Asked: number {turn} {marker}",
            age_minutes=copilot_memory.IDLE_WINDOW_MINUTES + 50 - turn,
        )
    provider = stub_provider(["A fact."])

    await copilot_memory.distil_copilot_memories({})
    await copilot_memory.distil_copilot_memories({})

    assert provider.calls_for(marker) == 1
    prompt = next(p for p in provider.calls if marker in p)
    assert [f"number {n} " in prompt for n in range(5)] == [False, False, True, True, True]
    assert prompt.index("number 2 ") < prompt.index("number 4 "), "read in the order said"
    async with tenant_session(tenant_id) as session:
        left = (
            await session.execute(
                text(
                    "SELECT count(*) FROM copilot_memories "
                    "WHERE kind = 'episodic' AND distilled_at IS NULL"
                )
            )
        ).scalar_one()
    assert int(left) == 0


async def test_the_spend_is_ours_and_never_draws_on_the_allowance(stub_provider: Any) -> None:
    """D-982: metered (hard rule 7), and absorbed like every other background spend."""
    from apps.api.billing.ai_quota import read_ai_usage_between
    from apps.api.billing.models import ABSORBED_ASSIST_FEATURES
    from apps.api.crm.assist import ASSIST_FEATURE_COPILOT_MEMORY

    assert ASSIST_FEATURE_COPILOT_MEMORY in ABSORBED_ASSIST_FEATURES
    tenant_id, user_id = await _tenant_with_user()
    await _quiet_conversation(tenant_id, user_id)
    stub_provider(["The clinic opens at nine."])

    await copilot_memory.distil_copilot_memories({})

    window = {"start": datetime.now(UTC) - timedelta(days=1), "end": datetime.now(UTC)}
    async with tenant_session(tenant_id) as session:
        metered = await read_ai_usage_between(
            session, tenant_id=tenant_id, include_free=True, **window
        )
        allowance = await read_ai_usage_between(
            session, tenant_id=tenant_id, include_free=False, **window
        )
    assert metered.requests == 1
    assert allowance.requests == 0 and allowance.used_inr == 0


def test_a_number_across_the_length_cut_is_masked_not_left_in_part() -> None:
    """FAILS IF: a fact is cut to length before it is redacted. Cut first, eight of the
    number's ten digits survive the cut and are too few to read as a phone, so they were
    stored in a 180-day row."""
    lead_in = "a" * (copilot_memory.MAX_FACT_CHARS - 9)
    answer = json.dumps({"facts": [f"{lead_in} 9876543210 is the owner's own number."]})
    facts = copilot_memory._facts_of(answer)
    assert facts
    assert all("98765432" not in fact for fact in facts)
    assert all(len(fact) <= copilot_memory.MAX_FACT_CHARS for fact in facts)


def test_the_run_is_registered_once_a_day_at_a_quiet_ist_hour() -> None:
    from apps.workers.settings import CRON_JOBS, CRON_TIMEZONE

    job = next(j for j in CRON_JOBS if j.name.endswith("distil_copilot_memories"))
    assert (job.hour, job.minute) == (
        {copilot_memory.DISTILL_HOUR},
        {copilot_memory.DISTILL_MINUTE},
    )
    assert (copilot_memory.DISTILL_HOUR, copilot_memory.DISTILL_MINUTE) == (3, 25)
    assert str(CRON_TIMEZONE) == "Asia/Kolkata"


async def test_a_later_group_failing_does_not_unrecord_a_group_already_paid_for(
    stub_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hard rule 7, and the idempotency stamp, per PERSON rather than per tenant.

    A tenant's conversations used to share ONE transaction, so a provider error on the
    second rolled back the first one's facts, its `distilled_at` stamp AND its
    `usage_events` rows — after its model call had been paid for. The next run paid for
    the same conversation again.
    """
    import httpx

    tenant_id, user_id = await _tenant_with_user()
    other = await _another_user()
    paid = f"mk{uuid.uuid4().hex[:10]}"
    refused = f"mk{uuid.uuid4().hex[:10]}"
    for turn in range(copilot_memory.MIN_EPISODES):
        await _write(
            tenant_id,
            user_id,
            f"Asked: turn {turn} {paid}",
            route="/first",
            age_minutes=copilot_memory.IDLE_WINDOW_MINUTES + 60,
        )
        await _write(
            tenant_id,
            other,
            f"Asked: turn {turn} {refused}",
            route="/second",
            age_minutes=copilot_memory.IDLE_WINDOW_MINUTES + 5,
        )
    provider = stub_provider(["The clinic opens at nine."])
    succeed = provider.complete

    async def complete(leg: Any, messages: Any, **kwargs: Any) -> chat.ChatOutcome:
        if any(refused in str(message.get("content", "")) for message in messages):
            raise httpx.ConnectError("provider unavailable")
        return await succeed(leg, messages, **kwargs)

    monkeypatch.setattr(copilot_memory.chat, "complete", complete)

    await copilot_memory.distil_copilot_memories({})

    assert provider.calls_for(paid) == 1
    async with tenant_session(tenant_id) as session:
        stamped = (
            await session.execute(
                text(
                    "SELECT user_id, count(*) FILTER (WHERE distilled_at IS NOT NULL) "
                    "FROM copilot_memories WHERE kind = 'episodic' GROUP BY user_id"
                )
            )
        ).all()
        metered = (
            await session.execute(
                text(
                    "SELECT count(*) FROM usage_events WHERE unit_type LIKE 'ai_assist_ktok%' "
                    "AND meta ->> 'feature' = 'copilot_memory_distillation'"
                )
            )
        ).scalar_one()
    assert {str(r[0]): int(r[1]) for r in stamped} == {
        str(user_id): copilot_memory.MIN_EPISODES,
        str(other): 0,
    }, "the paid person is done; the failed one is left for the next run"
    assert await _count(tenant_id, kind=memory.KIND_SEMANTIC) == 1
    assert int(metered) > 0, "the model call that was paid for is on the ledger"
    await _settle(tenant_id)


async def test_the_job_meters_what_it_spent(stub_provider: Any) -> None:
    """Hard rule 7. A model call that spent our credential is recorded, even though no
    client asked for it — and under its OWN feature name, so an operator can separate
    background spend from what a client triggered."""
    tenant_id, user_id = await _tenant_with_user()
    await _quiet_conversation(tenant_id, user_id)
    stub_provider(["The clinic opens at nine."])

    await copilot_memory.distil_copilot_memories({})

    async with tenant_session(tenant_id) as session:
        features = (
            (
                await session.execute(
                    text(
                        "SELECT meta ->> 'feature' FROM usage_events "
                        "WHERE unit_type LIKE 'ai_assist_ktok%'"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert "copilot_memory_distillation" in [str(f) for f in features]


async def test_a_conversation_the_provider_refuses_is_set_aside_not_retried_first(
    stub_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """People are read oldest first. A provider 400 is a verdict on those conversations, so
    they are set aside rather than heading every run and ending the tenant's loop there."""
    import httpx

    tenant_id, user_id = await _tenant_with_user()
    other = await _another_user()
    refused = f"mk{uuid.uuid4().hex[:10]}"
    later = f"mk{uuid.uuid4().hex[:10]}"
    for turn in range(copilot_memory.MIN_EPISODES):
        await _write(
            tenant_id,
            user_id,
            f"Asked: turn {turn} {refused}",
            route="/first",
            age_minutes=copilot_memory.IDLE_WINDOW_MINUTES + 60,
        )
        await _write(
            tenant_id,
            other,
            f"Asked: turn {turn} {later}",
            route="/second",
            age_minutes=copilot_memory.IDLE_WINDOW_MINUTES + 5,
        )
    provider = stub_provider(["The clinic opens at nine."])
    succeed = provider.complete

    async def complete(leg: Any, messages: Any, **kwargs: Any) -> chat.ChatOutcome:
        if any(refused in str(message.get("content", "")) for message in messages):
            request = httpx.Request("POST", "https://provider.test/chat/completions")
            raise httpx.HTTPStatusError(
                "refused", request=request, response=httpx.Response(400, request=request)
            )
        return await succeed(leg, messages, **kwargs)

    monkeypatch.setattr(copilot_memory.chat, "complete", complete)
    monkeypatch.setattr(copilot_memory, "MAX_PEOPLE_PER_TENANT", 1)

    await copilot_memory.distil_copilot_memories({})
    await copilot_memory.distil_copilot_memories({})

    assert provider.calls_for(later) == 1, "the person behind the refused one is read"
    await _settle(tenant_id)
