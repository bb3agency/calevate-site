"""The caller-data embedding sweep settles, and meters, one batch at a time.

`embed_caller_chunks` buys vectors from the provider in batches and records each purchase
on the platform ledger (`platform_ai_usage`, the only ceiling this job has). A purchase
that has been paid for must reach that ledger whatever happens to the NEXT one.

The scope is a stub `CallerProjection`: what is under test is the sweep's transaction
shape, not what a lead or a transcript projects into, and the real scopes' discovery is
exercised by their own suites.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from apps.api.billing.ai_quota import bump_platform_ai_spend, current_billing_month
from apps.api.billing.rates import LlmPriceAttestation, install_llm_price_attestations
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.retrieval.caller_projections import CallerProjection, ChunkKey, ProjectedChunk
from apps.api.retrieval.embedding import EMBEDDING_DIMS, EMBEDDING_MODEL
from apps.workers import caller_embeddings, gemini_native
from apps.workers.chat import ChatLeg, TokenUsage
from apps.workers.gemini_native import EmbeddingOutcome
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from tests.conftest import turn_pip_on_for_tests
from tests.kb_workflow_test import _tenant_with_published_agent

_LEG = ChatLeg(
    url="https://example.invalid/embeddings", api_key="k", wire_model="d", dialect="openai"
)


@pytest.fixture
def priced() -> Any:
    install_llm_price_attestations(
        lambda: {
            EMBEDDING_MODEL: LlmPriceAttestation(
                model=EMBEDDING_MODEL,
                input_usd_per_mtok=Decimal("0.02"),
                output_usd_per_mtok=Decimal("0.02"),
                read_on=date(2026, 9, 1),
                attested_by="test",
                source="fixture",
            )
        }
    )
    yield
    install_llm_price_attestations(None)


def _stub_scope(agent_id: uuid.UUID) -> tuple[CallerProjection, list[uuid.UUID]]:
    """A `lead`-kind scope with two subjects, each one chunk."""
    subjects = [uuid.uuid4(), uuid.uuid4()]
    bodies = {(sid, 0): f"Wants a site visit on Saturday ({n})." for n, sid in enumerate(subjects)}

    async def discover(_session: AsyncSession, _limit: int) -> Sequence[ProjectedChunk]:
        return [
            ProjectedChunk(
                subject_id=sid,
                idx=0,
                text=bodies[(sid, 0)],
                agent_id=agent_id,
                phone_e164=f"+9198{uuid.uuid4().int % 100000000:08d}",
                occurred_at=datetime.now(UTC),
            )
            for sid in subjects
        ]

    async def content_for(
        _session: AsyncSession, keys: Sequence[ChunkKey]
    ) -> Mapping[ChunkKey, str]:
        return {key: bodies[key] for key in keys if key in bodies}

    return CallerProjection(subject_kind="lead", discover=discover, content_for=content_for), (
        subjects
    )


async def _platform_rows() -> int:
    async with untenanted_session() as session:
        return int(
            (
                await session.execute(
                    text(
                        "SELECT count(*) FROM platform_ai_usage "
                        "WHERE meta->>'feature' = 'caller_embed'"
                    )
                )
            ).scalar_one()
        )


async def test_an_account_whose_owner_has_not_turned_pip_on_sends_nothing_to_the_provider(
    monkeypatch: pytest.MonkeyPatch, priced: Any
) -> None:
    """FAILS IF: a caller's words reach the embedding provider before the owner turned Pip on
    (the published sub-processor promise). Discovery still writes the keyword rows, which
    stay `pending` and are embedded once the owner turns Pip on."""
    tenant_id, agent_id = await _tenant_with_published_agent()
    tenant_id = uuid.UUID(str(tenant_id))
    scope, subjects = _stub_scope(uuid.UUID(str(agent_id)))

    async def _only_this_tenant() -> list[uuid.UUID]:
        return [tenant_id]

    monkeypatch.setattr(caller_embeddings, "registered_projections", lambda: (scope,))
    monkeypatch.setattr(caller_embeddings, "tenants_with_caller_data", _only_this_tenant)
    monkeypatch.setattr(caller_embeddings, "embedding_leg", lambda: _LEG)
    calls: list[int] = []

    async def _counting(leg: ChatLeg, inputs: Sequence[str], **_: Any) -> EmbeddingOutcome:
        calls.append(len(inputs))
        return EmbeddingOutcome(
            vectors=tuple(tuple(0.0 for _ in range(EMBEDDING_DIMS)) for _ in inputs),
            usage=TokenUsage(11 * len(inputs), 0),
        )

    monkeypatch.setattr(gemini_native, "embed", _counting)
    await caller_embeddings.embed_caller_chunks({})
    assert calls == []
    async with tenant_session(tenant_id) as session:
        pending = (
            await session.execute(
                text(
                    "SELECT count(*) FROM caller_chunks "
                    "WHERE subject_id = ANY(:ids) AND embed_state = 'pending'"
                ),
                {"ids": subjects},
            )
        ).scalar_one()
    assert int(pending) == len(subjects)

    await turn_pip_on_for_tests(tenant_id)
    await caller_embeddings.embed_caller_chunks({})
    assert sum(calls) == len(subjects)


async def test_a_later_batch_failing_does_not_unrecord_a_batch_already_paid_for(
    monkeypatch: pytest.MonkeyPatch, priced: Any
) -> None:
    """A tenant's batches used to share one transaction, so a transport failure on the
    second request rolled back the first batch's vectors, states AND its platform-ledger
    rows after it had been paid for — spend the platform brake never saw, bought again on
    the next tick."""
    tenant_id, agent_id = await _tenant_with_published_agent()
    tenant_id = uuid.UUID(str(tenant_id))
    await turn_pip_on_for_tests(tenant_id)
    scope, subjects = _stub_scope(uuid.UUID(str(agent_id)))

    async def _only_this_tenant() -> list[uuid.UUID]:
        return [tenant_id]

    monkeypatch.setattr(caller_embeddings, "registered_projections", lambda: (scope,))
    monkeypatch.setattr(caller_embeddings, "tenants_with_caller_data", _only_this_tenant)
    monkeypatch.setattr(caller_embeddings, "embedding_leg", lambda: _LEG)
    monkeypatch.setattr(caller_embeddings, "EMBED_BATCH", 1)
    calls: list[int] = []

    async def _second_fails(leg: ChatLeg, inputs: Sequence[str], **_: Any) -> EmbeddingOutcome:
        if calls:
            raise httpx.ConnectError("provider unavailable")
        calls.append(len(inputs))
        return EmbeddingOutcome(
            vectors=tuple(tuple(0.0 for _ in range(EMBEDDING_DIMS)) for _ in inputs),
            usage=TokenUsage(11 * len(inputs), 0),
        )

    monkeypatch.setattr(gemini_native, "embed", _second_fails)
    before = await _platform_rows()

    await caller_embeddings.embed_caller_chunks({})

    async with tenant_session(tenant_id) as session:
        states = sorted(
            (str(row[0]), bool(row[1]))
            for row in (
                await session.execute(
                    text(
                        "SELECT embed_state, embedding IS NOT NULL FROM caller_chunks "
                        "WHERE subject_id = ANY(:ids)"
                    ),
                    {"ids": subjects},
                )
            ).all()
        )
    assert states == [("pending", False), ("ready", True)], (
        "the paid batch is stored; the failed one is left for the next tick"
    )
    assert await _platform_rows() > before, "the batch that was paid for is on the ledger"


async def test_a_chunk_the_provider_refuses_does_not_hold_back_its_batch(
    monkeypatch: pytest.MonkeyPatch, priced: Any
) -> None:
    """A 400 for a batch is a verdict on something in it: the batch is asked one chunk at
    a time, the refused chunk is set aside, and the other is embedded — rather than both
    staying `pending` at the head of every claim.

    The month's single spend row is free at every request: a lock held from the chunk just
    stored would make everything else that meters wait for the provider."""
    tenant_id, agent_id = await _tenant_with_published_agent()
    tenant_id = uuid.UUID(str(tenant_id))
    await turn_pip_on_for_tests(tenant_id)
    scope, subjects = _stub_scope(uuid.UUID(str(agent_id)))

    async def _only_this_tenant() -> list[uuid.UUID]:
        return [tenant_id]

    monkeypatch.setattr(caller_embeddings, "registered_projections", lambda: (scope,))
    monkeypatch.setattr(caller_embeddings, "tenants_with_caller_data", _only_this_tenant)
    monkeypatch.setattr(caller_embeddings, "embedding_leg", lambda: _LEG)
    bought: list[int] = []

    spend_row_held: list[bool] = []

    async def _refuses_one(leg: ChatLeg, inputs: Sequence[str], **_: Any) -> EmbeddingOutcome:
        async with untenanted_session() as other:
            rows = "SELECT count(*) FROM platform_ai_spend"
            free = "SELECT 1 FROM platform_ai_spend FOR UPDATE SKIP LOCKED"
            total = int((await other.execute(text(rows))).scalar_one())
            spend_row_held.append(len((await other.execute(text(free))).all()) < total)
        if any("(0)" in item for item in inputs):
            request = httpx.Request("POST", "https://example.invalid/embeddings")
            raise httpx.HTTPStatusError(
                "refused", request=request, response=httpx.Response(400, request=request)
            )
        bought.append(len(inputs))
        return EmbeddingOutcome(
            vectors=tuple(tuple(0.0 for _ in range(EMBEDDING_DIMS)) for _ in inputs),
            usage=TokenUsage(11 * len(inputs), 0),
        )

    monkeypatch.setattr(gemini_native, "embed", _refuses_one)
    async with untenanted_session() as session:
        # The month's row exists before the sweep, so a lock on it can be seen.
        await bump_platform_ai_spend(session, month=current_billing_month(), amount=Decimal("0.01"))
    await caller_embeddings.embed_caller_chunks({})
    await caller_embeddings.embed_caller_chunks({})

    async with tenant_session(tenant_id) as session:
        states = sorted(
            (str(row[0]), bool(row[1]))
            for row in (
                await session.execute(
                    text(
                        "SELECT embed_state, embedding IS NOT NULL FROM caller_chunks "
                        "WHERE subject_id = ANY(:ids)"
                    ),
                    {"ids": subjects},
                )
            ).all()
        )
    assert states == [("pending", False), ("ready", True)]
    assert bought == [1]
    assert len(spend_row_held) >= 3
    assert not any(spend_row_held)
