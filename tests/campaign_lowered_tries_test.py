"""Tries lowered on a started campaign bind the people already waiting for a retry.

The tries can be changed on a running campaign (`controls.STARTED_EDITABLE`), and the
dispatcher reads the policy each tick. The claim never compared a contact's attempts with
the policy (only a failed try did), so a person already tried as often as the new policy
allows was claimed and rung once more. Those contacts now end as a spent ladder ends them,
with the escalation, and the campaign can complete.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from apps.api.campaigns import controls
from apps.api.db.session import tenant_session, untenanted_session
from apps.workers import campaign_dispatch
from apps.workers.whatsapp import ESCALATION_JOB_NAME
from sqlalchemy import text
from tests.campaign_escalation_test import _campaign, _tenant
from tests.campaign_escalation_test import (
    _settle_what_this_module_started as _settle_what_this_module_started,
)


@pytest.fixture(autouse=True)
def _daytime(monkeypatch: pytest.MonkeyPatch) -> None:
    fixed = datetime(2026, 8, 11, 5, 30, tzinfo=UTC) + timedelta(hours=5, minutes=30)
    monkeypatch.setattr("apps.api.compliance.service.ist_now", lambda: fixed)


async def _waiting_contact(prefix: str, *, attempts: int) -> tuple[UUID, UUID, UUID]:
    """(tenant, campaign, contact): a running campaign whose one person was tried
    `attempts` times and is due for the next try under a five-try policy."""
    tenant_id, agent_id = await _tenant(prefix)
    campaign_id = await _campaign(tenant_id, agent_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE campaigns SET retry_policy = CAST(:p AS jsonb) WHERE id = :c"),
            {
                "p": '{"max_attempts": 5, "backoff_minutes": [30, 30, 30, 30]}',
                "c": campaign_id,
            },
        )
        contact_id = (
            await session.execute(
                text(
                    "UPDATE campaign_contacts SET attempts = :n, "
                    "last_attempt_at = now() - interval '2 hours', "
                    "next_attempt_at = now() - interval '1 minute' "
                    "WHERE campaign_id = :c RETURNING id"
                ),
                {"n": attempts, "c": campaign_id},
            )
        ).scalar_one()
    return tenant_id, campaign_id, UUID(str(contact_id))


async def _lower_tries(tenant_id: UUID, campaign_id: UUID, max_attempts: int) -> dict[str, object]:
    """The owner lowers the tries on the running campaign, through the edit the route uses."""
    async with tenant_session(tenant_id) as session:
        await controls.update_draft(
            session,
            campaign_id=campaign_id,
            changes={
                "retry_policy": {
                    "max_attempts": max_attempts,
                    "backoff_minutes": [30] * (max_attempts - 1),
                }
            },
        )
        policy = (
            await session.execute(
                text("SELECT retry_policy FROM campaigns WHERE id = :c"), {"c": campaign_id}
            )
        ).scalar_one()
    return dict(policy)


async def _contact(tenant_id: UUID, contact_id: UUID) -> tuple[str, int, int]:
    """(status, attempts, escalations queued for it)."""
    async with tenant_session(tenant_id) as session:
        status, attempts = (
            await session.execute(
                text("SELECT status, attempts FROM campaign_contacts WHERE id = :id"),
                {"id": contact_id},
            )
        ).one()
    async with untenanted_session() as session:
        escalations = (
            await session.execute(
                text(
                    "SELECT count(*) FROM outbox_messages WHERE job = :job "
                    "AND payload->>'contact_id' = :cid"
                ),
                {"job": ESCALATION_JOB_NAME, "cid": str(contact_id)},
            )
        ).scalar_one()
    return str(status), int(attempts), int(escalations)


async def test_a_person_tried_as_often_as_the_lowered_policy_allows_is_not_rung_again() -> None:
    tenant_id, campaign_id, contact_id = await _waiting_contact("lowered", attempts=2)
    policy = await _lower_tries(tenant_id, campaign_id, 2)

    await campaign_dispatch._dispatch_for_campaign(tenant_id, campaign_id, 2, policy)

    status, attempts, escalations = await _contact(tenant_id, contact_id)
    assert (status, attempts) == ("failed", 2), "never claimed: the tries were already spent"
    assert escalations == 1, "the same ending as a spent ladder"
    async with tenant_session(tenant_id) as session:
        campaign_status = (
            await session.execute(
                text("SELECT status FROM campaigns WHERE id = :c"), {"c": campaign_id}
            )
        ).scalar_one()
    assert campaign_status == "completed", "nobody is left, so the campaign finishes"


async def test_outside_its_hours_the_spent_contact_is_still_ended() -> None:
    """A campaign closed for the night is still visited (`_settle_out_of_hours`); its spent
    contacts end there too, or it would wait until morning to complete."""
    tenant_id, campaign_id, contact_id = await _waiting_contact("lowered-night", attempts=3)
    policy = await _lower_tries(tenant_id, campaign_id, 2)

    await campaign_dispatch._settle_out_of_hours(tenant_id, campaign_id, policy)

    status, attempts, _escalations = await _contact(tenant_id, contact_id)
    assert (status, attempts) == ("failed", 3)


async def test_a_person_with_tries_left_still_waits_for_the_dial() -> None:
    """Only spent contacts are ended: under the lowered policy this one still has a try."""
    tenant_id, campaign_id, contact_id = await _waiting_contact("lowered-left", attempts=1)
    policy = await _lower_tries(tenant_id, campaign_id, 2)

    await campaign_dispatch._settle_out_of_hours(tenant_id, campaign_id, policy)

    status, attempts, escalations = await _contact(tenant_id, contact_id)
    assert (status, attempts, escalations) == ("pending", 1, 0)


async def test_spent_contacts_are_ended_a_bounded_number_per_visit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each one queues its escalation in the claiming transaction, so a long list spent at
    once is worked through over visits rather than in one."""
    tenant_id, campaign_id, first = await _waiting_contact("lowered-bound", attempts=3)
    async with tenant_session(tenant_id) as session:
        second = (
            await session.execute(
                text(
                    "INSERT INTO campaign_contacts (id, tenant_id, campaign_id, phone_e164, "
                    "status, attempts, created_at, updated_at) VALUES (gen_random_uuid(), :t, "
                    ":c, '+919000000043', 'pending', 3, now(), now()) RETURNING id"
                ),
                {"t": tenant_id, "c": campaign_id},
            )
        ).scalar_one()
    contacts = (first, UUID(str(second)))
    policy = await _lower_tries(tenant_id, campaign_id, 2)
    monkeypatch.setattr(campaign_dispatch, "SPENT_WAITING_PER_VISIT", 1)

    await campaign_dispatch._settle_out_of_hours(tenant_id, campaign_id, policy)
    after_one = sorted([(await _contact(tenant_id, c))[0] for c in contacts])
    await campaign_dispatch._settle_out_of_hours(tenant_id, campaign_id, policy)
    after_two = [(await _contact(tenant_id, c))[0] for c in contacts]

    assert after_one == ["failed", "pending"]
    assert after_two == ["failed", "failed"]
