"""The promises FLOWS §7 makes: a step promised and not built is refused by name.

FLOWS §7 described the knowledge flow as "uploads doc / pastes text / submits URL →
parse+chunk → … → embeddings → T0 recompilation → regression smoke (3 canned questions
answered from new content) → live". A flow diagram naming a step nobody wrote reads to the
next person as a step somebody forgot to CALL, so the doc names each absence and what
closes it; the tests below are what stop the doc and the code drifting apart again
(the doctrine of `kb_tiers_test.py`).

Hard rule 6: knowledge sources here are invented clinic prices. No phone number appears
in a payload or an assertion message.
"""

from __future__ import annotations

import pytest
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from apps.api.kb import models as kb_models
from apps.api.kb import service as kb_service
from sqlalchemy import text
from tests.kb_workflow_test import _tenant_with_published_agent

# --- 1. a kind we cannot read is refused, not accepted and ignored -------------


@pytest.mark.parametrize("unsupported", ["url", "file"])
async def test_a_submission_we_cannot_read_is_refused_by_name(unsupported: str) -> None:
    """The endpoint used to answer 201 to a fetch it never performed.

    `kind="url"` with a `uri` was accepted, the `uri` was written to a column nothing
    reads, and the chunks came from whatever text the caller ALSO pasted. A client (or an
    integrator reading the OpenAPI schema) had every reason to believe the page had been
    fetched, and the only signal otherwise was that the agent answered from the wrong
    text — discovered on a call, by a caller.

    The refusal is a 422 with a remediation, because the caller CAN act on it: paste the
    words. A silent success is the one outcome they cannot act on.
    """
    tenant_id, agent_id = await _tenant_with_published_agent()

    with pytest.raises(ProblemError) as raised:
        async with tenant_session(tenant_id) as session:
            await kb_service.submit_source(
                session,
                tenant_id=tenant_id,
                name="Fees",
                body="A consultation costs 500 rupees and is payable at reception.",
                kind=unsupported,
                uri="https://example.test/fees",
            )

    assert raised.value.code == "kb_kind_unsupported"
    assert raised.value.status == 422
    assert raised.value.remediation, "a refusal an operator cannot act on is a dead end"

    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT count(*) FROM kb_sources WHERE tenant_id = "
                    "(SELECT tenant_id FROM agents WHERE id = :a)"
                ),
                {"a": agent_id},
            )
        ).scalar()
    assert rows == 0, "a refused submission must leave no row behind to be approved later"


async def test_text_is_still_accepted_and_still_chunks() -> None:
    """The other direction of the same guard. Without it the refusal above is satisfied
    by an endpoint that refuses everything, which is a different outage."""
    tenant_id, _agent_id = await _tenant_with_published_agent()
    async with tenant_session(tenant_id) as session:
        submitted = await kb_service.submit_source(
            session,
            tenant_id=tenant_id,
            name="Fees",
            body="A consultation costs 500 rupees and is payable at reception.",
        )
    assert submitted["chunks"] == 1
    assert submitted["status"] == "pending_approval"


def test_the_supported_kinds_are_a_subset_of_what_the_column_allows() -> None:
    """The refusal must be a NARROWING of the schema, never a second vocabulary.

    `kb_sources.kind` carries a CHECK constraint over `KB_KINDS`. A supported kind the
    column rejects would be a 500 from the database on a path that had just told the
    caller their submission was valid — and it is exactly the shape of drift D-103 found
    between `agents.ENGINES` and `SELECTABLE_ENGINES`, where a widened Literal met a
    constraint nobody widened with it.
    """
    assert set(kb_models.KB_KINDS) >= kb_service.SUPPORTED_SUBMISSION_KINDS
    assert kb_service.SUPPORTED_SUBMISSION_KINDS, "refusing every kind is not a narrowing"
