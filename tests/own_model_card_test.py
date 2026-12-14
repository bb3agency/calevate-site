"""D-839: the share of a call's input our model's cache served, on the admin Spend screen."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any
from uuid import UUID

from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.ops import own_model_cache
from sqlalchemy import text
from tests.publish_fixtures import _agent_with_script


async def _own_model_call(tenant_id: UUID, agent_id: UUID, meta: dict[str, Any]) -> UUID:
    call_id = uuid7()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, "
                "to_e164, status, created_at, updated_at) VALUES (:i, :t, :a, :e, "
                "'outbound', '+919876500002', 'completed', now(), now())"
            ),
            {"i": call_id, "t": tenant_id, "a": agent_id, "e": f"exec_{uuid.uuid4().hex}"},
        )
        await session.execute(
            text(
                "INSERT INTO usage_events (id, tenant_id, call_id, unit_type, qty, "
                "unit_cost_paid, occurred_at, meta, created_at) VALUES (:i, :t, :c, "
                "'llm_ktok_in', 1, NULL, now(), CAST(:m AS jsonb), now())"
            ),
            {"i": uuid7(), "t": tenant_id, "c": call_id, "m": json.dumps(meta)},
        )
    return call_id


async def test_each_own_model_calls_cache_share() -> None:
    """FAILS IF: a call's cached share is misread, a call without counts is counted as zero
    cached, or the fleet figure leaves out a tenant's calls."""
    tenant_id, agent_id = await _agent_with_script("[BUSINESS]\nOrganics\n\n[GOAL]\nBook.")
    model = "gemini-3.1-flash-lite"
    cached = await _own_model_call(
        tenant_id,
        agent_id,
        {"own_model": model, "llm_input_tokens": 10_000, "llm_cached_input_tokens": 6_200},
    )
    uncounted = await _own_model_call(tenant_id, agent_id, {"own_model": model})
    async with tenant_session(tenant_id) as session:
        shares = await own_model_cache.call_cache_shares(session, [cached, uncounted])
    assert set(shares) == {cached}
    assert shares[cached].share == Decimal("0.6200")
