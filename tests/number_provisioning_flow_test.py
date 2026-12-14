"""Pointing a held number at an agent, and what refuses.

**Assignment is the activation gate.** An unverified holder's number cannot be bound to an
agent, and binding is what puts a number on a handset (D-420).

Run: uv run pytest -q tests/number_provisioning_flow_test.py
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from apps.api.billing.service import record_entry
from apps.api.campaigns import number_catalog, provisioning
from apps.api.campaigns.number_pricing import record_attested_price_inr
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.conftest import accept_agreements, create_org_with_receptionist

pytestmark = [pytest.mark.rls]


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


async def _tenant() -> dict[str, Any]:
    created = await create_org_with_receptionist(
        name="Number Clinic",
        slug=f"num-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id = uuid.UUID(str(created["id"]))
    # KYC is the subject here (it gates activation), so each test writes its own verified
    # record with `_verify_kyc` or leaves the tenant unverified on purpose.
    await accept_agreements(tenant_id, kyc_and_pledge=False)
    await _topup(tenant_id)
    return created


async def _member(tenant_id: uuid.UUID) -> uuid.UUID:
    user_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, created_at, updated_at) "
                "VALUES (:id, :email, now(), now())"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO memberships (id, tenant_id, user_id, role, created_at, updated_at) "
                "VALUES (:id, :tid, :uid, 'owner', now(), now())"
            ),
            {"id": uuid.uuid4(), "tid": tenant_id, "uid": user_id},
        )
    return user_id


async def _headers(org: dict[str, Any]) -> dict[str, str]:
    user_id = await _member(uuid.UUID(str(org["id"])))
    return {
        "Authorization": f"Bearer dev:client:{user_id}",
        "X-Org-Slug": str(org["slug"]),
    }


async def _admin_user() -> uuid.UUID:
    """An `admin_users` row the price attestation's FK can point at: an operator attests it.

    The attestation is written directly here rather than through the admin route because
    what is under test is the PRICE gate, not the console: the route has its own realm and
    its own permission, and borrowing them would make every money test depend on them.
    """
    user_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": user_id},
        )
    return user_id


async def _attest_price(amount: str = "999.00") -> Decimal:
    attested_by = await _admin_user()
    async with untenanted_session() as session:
        price = await record_attested_price_inr(
            session,
            inr_per_month=Decimal(amount),
            source="carrier order form, fixture",
            attested_by=attested_by,
        )
    return price.inr_per_month


async def _topup(tenant_id: uuid.UUID, amount: str = "5000.00") -> None:
    """Credit, so a purchase is not refused on the wallet it is not about.

    Supplied rather than assumed away: `assert_can_afford` refuses before the vendor is
    called, so a fixture without this reports `number_insufficient_credit` in place of the
    property under test.
    """
    async with tenant_session(tenant_id) as session:
        await record_entry(
            session,
            tenant_id=tenant_id,
            delta=Decimal(amount),
            reason="topup",
            ref=f"UTR-{uuid.uuid4().hex[:10]}",
        )


async def _held(tenant_id: uuid.UUID, *, direction: str = "inbound") -> uuid.UUID:
    """A number this client holds at a price, not activated and bound to nothing."""
    number_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, e164, series, direction, "
                "client_inr_per_month, monthly_rental_usd, created_at, updated_at) "
                "VALUES (:id, :tid, :e, 'standard', :dir, 999, 5, now(), now())"
            ),
            {
                "id": number_id,
                "tid": tenant_id,
                "e": f"+9180{uuid.uuid4().int % 100_000_000:08d}",
                "dir": direction,
            },
        )
    return number_id


async def _verify_kyc(tenant_id: uuid.UUID) -> None:
    """A verified KYC record, written the way the ops route writes one.

    Only the columns the `is_verified` predicate and the table's own CHECKs need: this
    file is about numbers, and `tests/kyc_gate_test.py` owns what a record must contain.
    """
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO kyc_records (id, tenant_id, status, entity_type, document_kind, "
                "document_ref, signatory_name, evidence_ref, verified_by_admin_id, "
                "submitted_at, verified_at, created_at, updated_at) VALUES (:id, :tid, "
                "'verified', 'private_limited', 'cin', 'U74999TG2026PTC123456', "
                "'A Signatory', 'ops-4471', :admin, now(), now(), now(), now())"
            ),
            {"id": uuid.uuid4(), "tid": tenant_id, "admin": admin_id},
        )


async def _agent(tenant_id: uuid.UUID, *, direction: str = "inbound") -> uuid.UUID:
    agent_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO agents (id, tenant_id, name, direction, status, language_primary, "
                "disclosure_line, ai_disclosure_line, recording_notice_line, "
                "caller_memory_notice_line, created_at, updated_at) VALUES (:id, :tid, "
                "'Reception', :dir, 'draft', 'te-IN', 'This is an AI assistant and this call "
                "is recorded.', 'This is an AI assistant and this call is recorded.', 'This "
                "call is being recorded.', 'I keep a short note of what you ask about.', "
                "now(), now())"
            ),
            {"id": agent_id, "tid": tenant_id, "dir": direction},
        )
    return agent_id


# -------------------------------------- assignment, and the activation gate


async def test_an_unverified_holders_number_cannot_be_given_to_an_agent() -> None:
    """KYC gates ACTIVATION, not the sale (the competitor's own sequencing, and safer for
    the same reason): the number is bought and held, and the one thing it cannot do is
    become the line an agent answers — which is the only way it could reach a handset
    (D-420). Its own rule name, so an operator can tell it from the dial gate's KYC
    blockers."""
    org = await _tenant()
    tenant_id = uuid.UUID(str(org["id"]))
    agent_id = await _agent(tenant_id)

    number_id = await _held(tenant_id)
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as raised:
            await number_catalog.assign_number_to_agent(
                session, tenant_id=tenant_id, number_id=number_id, agent_id=agent_id
            )
    assert raised.value.code == provisioning.NOT_ACTIVATED_RULE
    # An unattached number answers nobody, so the refusal may not promise that it does.
    assert "cannot answer or make calls" in raised.value.detail
    assert "unaffected" not in raised.value.detail
    assert "Verify your business" in (raised.value.remediation or "")

    async with tenant_session(tenant_id) as session:
        bound = (
            await session.execute(
                text("SELECT agent_id FROM phone_numbers WHERE id = :id"),
                {"id": number_id},
            )
        ).scalar()
    assert bound is None, "a refused assignment must leave the number unbound"


async def test_a_neighbours_agent_is_not_found_before_the_activation_gate_runs() -> None:
    """Naming another client's agent must answer 404 before the holder gate or the
    activation write runs, so it can neither reveal this account's verification state nor
    write on the neighbour's behalf (`db/ownership.assert_visible`: check before any write)."""
    org = await _tenant()
    tenant_id = uuid.UUID(str(org["id"]))
    neighbour = await _tenant()
    neighbours_agent = await _agent(uuid.UUID(str(neighbour["id"])))

    number_id = await _held(tenant_id)
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as raised:
            await number_catalog.assign_number_to_agent(
                session,
                tenant_id=tenant_id,
                number_id=number_id,
                agent_id=neighbours_agent,
            )
    assert raised.value.code == "not_found"


async def test_assigning_binds_the_number_and_records_what_it_is_for() -> None:
    """The binding is what makes every downstream gate mean something (D-420): the
    outbound caller ID and the inbound answer are both resolved from
    `phone_numbers.agent_id`. The direction is recorded in the same act."""
    org = await _tenant()
    tenant_id = uuid.UUID(str(org["id"]))
    await _verify_kyc(tenant_id)
    agent_id = await _agent(tenant_id, direction="both")

    number_id = await _held(tenant_id)
    async with tenant_session(tenant_id) as session:
        await number_catalog.assign_number_to_agent(
            session,
            tenant_id=tenant_id,
            number_id=number_id,
            agent_id=agent_id,
            direction="both",
        )

    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT agent_id, direction, activated_at FROM phone_numbers WHERE id = :id"),
                {"id": number_id},
            )
        ).first()
    assert row is not None
    assert row[0] == agent_id
    assert row[1] == "both"
    assert row[2] is not None


async def test_a_verified_holder_activates_a_number_bought_before_verification() -> None:
    """The holder may be verified AFTER the purchase, and the number has to become usable
    without a second job somebody has to remember to run — the half-wired seam nobody
    comes back for. The assignment activates it."""
    org = await _tenant()
    tenant_id = uuid.UUID(str(org["id"]))
    agent_id = await _agent(tenant_id)

    number_id = await _held(tenant_id)
    await _verify_kyc(tenant_id)
    async with tenant_session(tenant_id) as session:
        await number_catalog.assign_number_to_agent(
            session, tenant_id=tenant_id, number_id=number_id, agent_id=agent_id
        )
        activated = (
            await session.execute(
                text("SELECT activated_at FROM phone_numbers WHERE id = :id"),
                {"id": number_id},
            )
        ).scalar()
    assert activated is not None


async def test_detaching_is_never_blocked_by_activation() -> None:
    """Taking a number OFF an agent is the safe direction and the recovery path from a
    wrong assignment. Refusing it would trap a client whose verification lapsed with a
    live binding they cannot remove."""
    org = await _tenant()
    tenant_id = uuid.UUID(str(org["id"]))
    number_id = await _held(tenant_id)
    async with tenant_session(tenant_id) as session:
        # No raise: the unactivated number can still be detached.
        await number_catalog.assign_number_to_agent(
            session, tenant_id=tenant_id, number_id=number_id, agent_id=None
        )


async def test_a_first_month_the_wallet_cannot_cover_is_refused() -> None:
    """Asked before the phone company is, so nothing is bought for a client who cannot pay
    for it. A managed account is invoiced and has no wallet to ask."""
    org = await _tenant()
    tenant_id = uuid.UUID(str(org["id"]))
    async with tenant_session(tenant_id) as session:
        await number_catalog.assert_can_afford(
            session, tenant_id=tenant_id, amount=Decimal("5000.00")
        )
        with pytest.raises(ProblemError) as raised:
            await number_catalog.assert_can_afford(
                session, tenant_id=tenant_id, amount=Decimal("5000.01")
            )
        assert raised.value.code == number_catalog.NO_CREDIT_RULE
        await session.execute(
            text("UPDATE organizations SET plan_tier = 'managed' WHERE id = :t"), {"t": tenant_id}
        )
        await number_catalog.assert_can_afford(
            session, tenant_id=tenant_id, amount=Decimal("5000.01")
        )


async def test_the_numbers_list_says_who_answers_each_one_and_whether_it_is_usable() -> None:
    """`GET /v1/campaigns/numbers` carries the binding, the direction and the activation.

    Without them the console's assignment panel can only report its own last action: it
    cannot say which agent is on a number, which is the binding every downstream gate
    depends on (D-420), nor whether the number is usable at all.

    NO PRICE FIELD, and that is deliberate: what a number costs is on the offer list where
    a client is choosing what to buy, and publishing a figure on the numbers they already
    hold would take a pricing decision nobody has taken (OPERATIONS §2 gate 26).
    """
    org = await _tenant()
    tenant_id = uuid.UUID(str(org["id"]))
    await _verify_kyc(tenant_id)
    agent_id = await _agent(tenant_id, direction="both")

    number_id = await _held(tenant_id, direction="both")
    async with tenant_session(tenant_id) as session:
        await number_catalog.assign_number_to_agent(
            session, tenant_id=tenant_id, number_id=number_id, agent_id=agent_id
        )

    async with _client() as http:
        response = await http.get("/v1/campaigns/numbers", headers=await _headers(org))
    assert response.status_code == 200, response.text
    rows = {row["id"]: row for row in response.json()}
    row = rows[str(number_id)]
    assert row["agent_id"] == str(agent_id)
    assert row["direction"] == "both"
    assert row["activated"] is True
    # OUR cost stays off a client screen (gate 26: whether it is absorbed, passed
    # through or an add-on is an untaken pricing decision, and publishing it would
    # take that decision). What THIS client agreed to pay for THIS number is not
    # that, and a recurring charge invisible on the thing it is charged for is the
    # opposite defect.
    assert "monthly_rental_usd" not in row
    assert row["inr_per_month"] is not None
