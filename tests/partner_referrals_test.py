"""The partner programme (D-1055): partner link, signup attribution, reward on first payment.

Pins: a link's code is minted once and never changes; a signup carrying a partner's code is
attributed to that partner, an unknown or own code is refused with a field message; the first
payment of a referred account owes exactly one reward; the reward is a grant on the partner's
wallet under `referral-<referred id>`, credited once however often the job runs; with no
amount set nothing is credited and an operator is alerted; the public terms carry the amount
only once it is set.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from apps.api.billing import referrals
from apps.api.billing.first_payment import on_payment_credited
from apps.api.billing.referral_routes import public_router, router
from apps.api.core.alerting import alert_scope
from apps.api.core.errors import ProblemError, install_error_handlers
from apps.api.core.queue import WORKER_MAX_TRIES
from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from apps.api.tenancy.signup_routes import router as signup_router
from apps.workers import referral_rewards
from apps.workers.settings import WorkerSettings
from arq import Retry
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from tests.credit_grant_test import _tenant
from tests.signup_support import signup_terms_body


def _app() -> FastAPI:
    application = FastAPI()
    install_error_handlers(application)
    application.include_router(signup_router)
    application.include_router(router)
    application.include_router(public_router)
    return application


def _client() -> AsyncClient:
    address = f"198.51.100.{uuid.uuid4().int % 250 + 1}"
    return AsyncClient(
        transport=ASGITransport(app=_app(), client=(address, 12345)), base_url="http://api"
    )


async def _user() -> tuple[str, uuid.UUID]:
    user_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, email_verified_at, created_at, updated_at) "
                "VALUES (:i, :e, now(), now(), now())"
            ),
            {"i": user_id, "e": f"{user_id}@example.com"},
        )
    return f"dev:client:{user_id}", user_id


async def _member(tenant_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO memberships (id, tenant_id, user_id, role, created_at, updated_at) "
                "VALUES (:i, :t, :u, 'owner', now(), now())"
            ),
            {"i": uuid.uuid4(), "t": tenant_id, "u": user_id},
        )


async def _code(tenant_id: uuid.UUID) -> str:
    async with tenant_session(tenant_id) as session:
        code, _ = await referrals.ensure_partner_code(session, tenant_id=tenant_id)
    return code


async def _signup(token: str, **extra: Any) -> Any:
    body = {
        "business_name": "Ravi Motors",
        "slug": f"ravi-{uuid.uuid4().hex[:8]}",
        "vertical_template": "automobile",
        **signup_terms_body(),
        **extra,
    }
    async with _client() as http:
        return await http.post(
            "/v1/auth/signup", headers={"Authorization": f"Bearer {token}"}, json=body
        )


async def _referred_by(tenant_id: uuid.UUID) -> uuid.UUID | None:
    async with tenant_session(tenant_id) as session:
        value = (
            await session.execute(
                text("SELECT referred_by_tenant_id FROM organizations WHERE id = :t"),
                {"t": tenant_id},
            )
        ).scalar()
    return None if value is None else uuid.UUID(str(value))


async def _rewards_owed(referred: uuid.UUID) -> list[dict[str, Any]]:
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT payload FROM outbox_messages WHERE job = :job "
                    "AND payload->>'referred_tenant_id' = :t"
                ),
                {"job": referrals.REFERRAL_REWARD_JOB, "t": str(referred)},
            )
        ).scalars()
        return [dict(r) for r in rows]


async def _grants(tenant_id: uuid.UUID) -> list[tuple[Decimal, str]]:
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT delta, ref FROM credit_ledger WHERE tenant_id = :t AND reason = 'grant'"
                ),
                {"t": tenant_id},
            )
        ).all()
    return [(Decimal(str(r[0])), str(r[1])) for r in rows]


@pytest.fixture(autouse=True)
def _signup_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "self_serve_signup_enabled", True)
    monkeypatch.setattr(get_settings(), "partner_referral_reward_inr", None)


# --- the link -----------------------------------------------------------------------------


async def test_a_partner_code_is_minted_once_and_never_changes() -> None:
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        first, minted = await referrals.ensure_partner_code(session, tenant_id=tenant_id)
        again, minted_again = await referrals.ensure_partner_code(session, tenant_id=tenant_id)
    assert minted and not minted_again
    assert first == again
    assert len(first) == referrals.CODE_LENGTH
    assert set(first) <= set(referrals.CODE_ALPHABET)


# --- attribution at signup ----------------------------------------------------------------


async def test_a_code_another_account_holds_is_drawn_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    theirs, mine = await _tenant(), await _tenant()
    taken = await _code(theirs)
    fresh = referrals._mint()
    drawn = iter([taken, fresh])
    monkeypatch.setattr(referrals, "_mint", lambda: next(drawn))
    async with tenant_session(mine) as session:
        assert await referrals.ensure_partner_code(session, tenant_id=mine) == (fresh, True)

    # Never another's code, and never one the link could not carry, however the draws go.
    late = await _tenant()
    monkeypatch.setattr(referrals, "_mint", lambda: taken)
    async with tenant_session(late) as session:
        with pytest.raises(RuntimeError, match="no other account"):
            await referrals.ensure_partner_code(session, tenant_id=late)
        assert await referrals.read_partner_code(session, tenant_id=late) is None
    monkeypatch.setattr(referrals, "_mint", lambda: "Not A Code")
    async with tenant_session(late) as session:
        with pytest.raises(IntegrityError):
            await referrals.ensure_partner_code(session, tenant_id=late)


async def test_an_account_that_is_gone_gets_no_code() -> None:
    gone = uuid.uuid4()
    async with tenant_session(gone) as session:
        with pytest.raises(RuntimeError):
            await referrals.ensure_partner_code(session, tenant_id=gone)


async def test_a_code_of_the_wrong_shape_is_refused_without_a_lookup() -> None:
    async with untenanted_session() as session:
        with pytest.raises(ProblemError) as refused:
            await referrals.resolve_partner_code(session, raw="not-a-code!", user_id=uuid.uuid4())
    assert refused.value.code == "partner_code_unknown"


async def test_a_signup_with_a_partner_code_is_attributed_to_that_partner() -> None:
    partner = await _tenant()
    code = await _code(partner)
    token, _ = await _user()

    response = await _signup(token, partner_code=f"  {code.upper()} ")

    assert response.status_code == 201, response.text
    assert await _referred_by(uuid.UUID(response.json()["tenant_id"])) == partner


async def test_a_signup_without_a_code_is_attributed_to_nobody() -> None:
    token, _ = await _user()
    response = await _signup(token)
    assert response.status_code == 201, response.text
    assert await _referred_by(uuid.UUID(response.json()["tenant_id"])) is None


async def test_an_unknown_partner_code_is_refused_on_its_field() -> None:
    token, _ = await _user()
    response = await _signup(token, partner_code="zzzzzzzzzz")
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["type"].endswith("/partner_code_unknown")
    assert body["fields"][0]["field"] == "partner_code"


async def test_a_business_cannot_refer_itself() -> None:
    partner = await _tenant()
    code = await _code(partner)
    _token, user_id = await _user()
    await _member(partner, user_id)

    async with admin_session() as directory:
        with pytest.raises(ProblemError) as refused:
            await referrals.resolve_partner_code(directory, raw=code, user_id=user_id)
    assert refused.value.code == "partner_code_own_account"


# --- the reward ---------------------------------------------------------------------------


async def _referred_pair() -> tuple[uuid.UUID, uuid.UUID]:
    partner = await _tenant()
    referred = await _tenant()
    async with tenant_session(referred) as session:
        await referrals.attribute_referral(session, tenant_id=referred, referred_by=partner)
    return partner, referred


async def test_only_the_first_payment_of_a_referred_account_owes_a_reward() -> None:
    partner, referred = await _referred_pair()
    async with tenant_session(referred) as session:
        assert await on_payment_credited(
            session, tenant_id=referred, amount_inr=Decimal("500.00"), via="manual_topup"
        )
        assert not await on_payment_credited(
            session, tenant_id=referred, amount_inr=Decimal("500.00"), via="manual_topup"
        )
    owed = await _rewards_owed(referred)
    assert owed == [{"referred_tenant_id": str(referred), "partner_tenant_id": str(partner)}]


async def test_an_account_nobody_referred_owes_nothing() -> None:
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        assert await on_payment_credited(
            session, tenant_id=tenant_id, amount_inr=Decimal("500.00"), via="manual_topup"
        )
    assert await _rewards_owed(tenant_id) == []


async def test_the_reward_is_credited_once_as_a_grant_on_the_partner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "partner_referral_reward_inr", Decimal("250"))
    partner, referred = await _referred_pair()
    payload = {"referred_tenant_id": str(referred), "partner_tenant_id": str(partner)}

    assert await referral_rewards.credit_referral_reward({}, payload) == "credited"
    assert await referral_rewards.credit_referral_reward({}, payload) == "already_granted"

    assert await _grants(partner) == [(Decimal("250.0000"), f"grant:referral-{referred}")]
    assert await _grants(referred) == []


async def test_with_no_amount_set_nothing_is_credited_and_an_operator_is_told() -> None:
    partner, referred = await _referred_pair()
    payload = {"referred_tenant_id": str(referred), "partner_tenant_id": str(partner)}
    with alert_scope() as raised:
        assert await referral_rewards.credit_referral_reward({}, payload) == "unpriced"
    assert raised == ["partner_reward_unpriced"]
    assert await _grants(partner) == []


async def test_a_reward_met_by_a_passing_failure_is_tried_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """arq finishes a job that raises anything else, and the outbox row is already spent."""
    monkeypatch.setattr(get_settings(), "partner_referral_reward_inr", Decimal("250"))
    partner, referred = await _referred_pair()
    payload = {"referred_tenant_id": str(referred), "partner_tenant_id": str(partner)}
    real = referral_rewards.record_grant

    async def down(*_a: Any, **_kw: Any) -> Any:
        raise ConnectionError("database went away")

    monkeypatch.setattr(referral_rewards, "record_grant", down)
    with pytest.raises(Retry):
        await referral_rewards.credit_referral_reward({"job_try": 1}, payload)
    with pytest.raises(ConnectionError):
        await referral_rewards.credit_referral_reward({"job_try": WORKER_MAX_TRIES}, payload)
    monkeypatch.setattr(referral_rewards, "record_grant", real)
    assert await referral_rewards.credit_referral_reward({"job_try": 2}, payload) == "credited"


def test_the_reward_job_is_registered() -> None:
    names = {getattr(f, "name", None) or f.__name__ for f in WorkerSettings.functions}  # type: ignore[union-attr]
    assert referrals.REFERRAL_REWARD_JOB in names


# --- the routes ---------------------------------------------------------------------------


async def test_the_public_terms_carry_no_amount_until_one_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _client() as http:
        unset = (await http.get("/v1/public/partner-terms")).json()
        monkeypatch.setattr(get_settings(), "partner_referral_reward_inr", Decimal("300"))
        set_ = (await http.get("/v1/public/partner-terms")).json()
    assert unset["reward_inr"] is None
    assert set_["reward_inr"] == "300.00"
    assert Decimal(set_["min_first_payment_inr"]) > 0


async def test_the_owner_makes_the_link_and_reads_it_back() -> None:
    tenant_id = await _tenant()
    _, user_id = await _user()
    await _member(tenant_id, user_id)
    async with tenant_session(tenant_id) as session:
        slug = (
            await session.execute(
                text("SELECT slug FROM organizations WHERE id = :t"), {"t": tenant_id}
            )
        ).scalar_one()
    headers = {"Authorization": f"Bearer dev:client:{user_id}", "X-Org-Slug": str(slug)}
    async with _client() as http:
        before = await http.get("/v1/billing/partner-link", headers=headers)
        made = await http.post("/v1/billing/partner-link", headers=headers)
        again = await http.post("/v1/billing/partner-link", headers=headers)
    assert before.status_code == 200, before.text
    assert before.json()["code"] is None
    assert made.status_code == 200, made.text
    assert made.json()["code"] == again.json()["code"] is not None
