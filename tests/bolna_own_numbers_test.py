"""A client buying its own number on Bolna (D-1097), under the client's own compliance
application: the screen, the gates and the money.

The vendor is `tests/engine_subjects/bolna.py`, checked against `bolna-findings/snapshots/
2026-12-02/pages/docs/api-reference/` (`phone-numbers/search.md`, `buy.md`, `get_all.md`,
`delete.md`, `compliance/list.md`).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
import pytest
from apps.api.billing.cost_attestations import AttestedCost
from apps.api.billing.number_rental import add_months, today_ist
from apps.api.campaigns import new_number_papers, number_supply
from apps.api.campaigns.engine_number_purchase import (
    PurchaseReadiness,
    purchase_engine_number,
    purchase_readiness,
    refresh_bolna_application,
)
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.workers import number_rental
from sqlalchemy import text
from tests.conftest import accept_agreements, create_org_with_receptionist
from tests.engine_subjects.bolna import BolnaDouble, over
from tests.numbers_support import attested_price as _attested
from tests.numbers_support import balance as _balance
from tests.numbers_support import buy_headers as _buy_headers
from tests.numbers_support import client_headers as _client_headers
from tests.numbers_support import http as _http

pytestmark = [pytest.mark.rls]

GSTIN = "29ABCDE1234F1Z5"
APPLICATION = "a3f1c2d4-5e6b-4c7d-8e9f-0a1b2c3d4e5f"
#: What no answer to a client may say (D-679).
VENDOR_WORDS = ("bolna", "Bolna", "plivo", "compliance", "$")


@pytest.fixture
def vendor(monkeypatch: pytest.MonkeyPatch) -> Iterator[BolnaDouble]:
    """Bolna in use, selling numbers, and our written permission to buy them recorded."""
    import apps.api.engine as engine_module

    cfg = get_settings()
    monkeypatch.setattr(cfg, "engine", "bolna")
    monkeypatch.setattr(cfg, "bolna_api_key", "bn-test")
    monkeypatch.setattr(cfg, "bolna_telephony_provider", "plivo")
    monkeypatch.setattr(cfg, "number_resale_authorization", "Reseller letter, test")
    double = BolnaDouble()
    # Fresh numbers each test: a number bought by an earlier test stays recorded.
    double.offers = [
        {"phone_number": _fresh("80"), "price": 5, "region": "Karnataka"},
        {"phone_number": _fresh("22"), "price": 5, "region": "Maharashtra", "provider": "plivo"},
    ]
    monkeypatch.setitem(engine_module._instances, "bolna", over(double))
    monkeypatch.setitem(engine_module._built_with, "bolna", "bn-test")
    yield double


def _fresh(region: str) -> str:
    return f"+91{region}{uuid.uuid4().int % 10**8:08d}"


def _offered(vendor: BolnaDouble) -> str:
    return str(vendor.offers[0]["phone_number"])


def _apply(vendor: BolnaDouble, status: str, *, gst: str = GSTIN, **extra: Any) -> None:
    vendor.applications.append(
        {
            "id": APPLICATION,
            "status": status,
            "company_name": "Own Numbers Clinic",
            "gst_number": gst,
            "created_at": "2026-12-07T09:15:42.123456",
            **extra,
        }
    )


async def _screen_readiness(tenant_id: UUID) -> PurchaseReadiness:
    """What a purchase screen shows: Bolna is asked again first, outside the screen's session."""
    read = await refresh_bolna_application(tenant_id)
    async with tenant_session(tenant_id) as session:
        return await purchase_readiness(session, tenant_id=tenant_id, application_read=read)


async def _client(*, verified: bool = True, gstin: str | None = GSTIN) -> UUID:
    created = await create_org_with_receptionist(
        name="Own Numbers Clinic",
        slug=f"bown-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id = UUID(str(created["id"]))
    await accept_agreements(tenant_id, kyc_and_pledge=verified)
    from apps.api.billing.service import record_entry

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE kyc_records SET gst_registered = :reg, gstin = :g WHERE tenant_id = :t"),
            {"reg": gstin is not None, "g": gstin, "t": tenant_id},
        )
        await record_entry(
            session,
            tenant_id=tenant_id,
            delta=Decimal("5000.00"),
            reason="topup",
            ref=f"UTR-{uuid.uuid4().hex[:10]}",
        )
    return tenant_id


def _white_label(body: Any) -> None:
    said = json.dumps(body)
    for word in VENDOR_WORDS:
        assert word not in said, f"a client answer names the platform or its price: {word}"


def _bought(vendor: BolnaDouble) -> list[Any]:
    return vendor.sent("POST", "/phone-numbers/buy")


async def _buy(tenant_id: UUID, number: str, **kwargs: Any) -> Any:
    return await purchase_engine_number(
        tenant_id=tenant_id,
        number=number,
        agent_id=None,
        direction=kwargs.pop("direction", "both"),
        idempotency_key=kwargs.pop("key", f"key-{uuid.uuid4().hex}"),
        requested_by="client",
        **kwargs,
    )


# --- the screen's walk -------------------------------------------------------------------


async def test_a_client_searches_buys_in_its_own_name_and_releases_on_bolna(
    vendor: BolnaDouble,
) -> None:
    price = await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    offered = _offered(vendor)
    before = await _balance(tenant_id)
    headers = await _client_headers(tenant_id)
    async with _http() as http:
        status = (await http.get("/v1/numbers/own/status", headers=headers)).json()
        assert (status["available"], status["step"]) == (True, "ready")
        assert status["business_status"] == "accepted"
        assert status["inr_per_month"] == str(price)
        _white_label(status)

        cities = (await http.get("/v1/numbers/own/cities", headers=headers)).json()
        assert cities == [
            {"name": "Karnataka", "available": 1},
            {"name": "Maharashtra", "available": 1},
        ]
        page = (await http.get("/v1/numbers/own/available?city=Karnataka", headers=headers)).json()
        assert page == {
            "numbers": [
                {
                    "number": offered[1:],
                    "e164": offered,
                    "city": "Karnataka",
                    "inr_per_month": str(price),
                }
            ]
        }
        none = (
            await http.get(
                f"/v1/numbers/own/available?city=Karnataka&pattern={offered[-5:]}",
                headers=headers,
            )
        ).json()
        assert [n["e164"] for n in none["numbers"]] == [offered], "digits anywhere in it"
        _white_label(page)

        body = {
            "number": offered[1:],
            "request_key": f"key-{uuid.uuid4().hex}",
            "inr_per_month": str(price),
        }
        bought = await http.post(
            "/v1/numbers/own/purchase", json=body, headers=_buy_headers(headers)
        )
        assert bought.status_code == 201, bought.text
        assert (bought.json()["first_period"], bought.json()["e164"]) == ("charged", offered)
        _white_label(bought.json())
        again = await http.post(
            "/v1/numbers/own/purchase", json=body, headers=_buy_headers(headers)
        )
        assert (again.json()["replayed"], again.json()["first_period"]) == (True, "replayed")

        (sent,) = _bought(vendor)
        assert sent["compliance_application_id"] == APPLICATION, "bought in the client's name"
        assert await _balance(tenant_id) == before - price, "our price, once"

        number_id = bought.json()["number_id"]
        listed = (await http.get("/v1/campaigns/numbers", headers=headers)).json()
        assert [n["releasable"] for n in listed if n["id"] == number_id] == [True]
        released = await http.post(
            f"/v1/numbers/own/{number_id}/release", json={"confirm": True}, headers=headers
        )
        assert released.json() == {"number_id": number_id, "released": True}
    assert [n["phone_number"] for n in vendor.numbers.values()] == ["+918035739222"]


async def test_the_number_is_recorded_at_our_cost_and_its_rent_renews_through_the_rental_job(
    vendor: BolnaDouble, monkeypatch: pytest.MonkeyPatch
) -> None:
    price = await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    now = datetime.now(UTC)

    async def rent(*_a: object, **_kw: object) -> AttestedCost:
        return AttestedCost("bolna_number_month", Decimal("420"), now, now, "ops", "invoice")

    monkeypatch.setattr(number_supply, "attested_cost", rent)
    bought = await _buy(tenant_id, _offered(vendor))
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT provider, engine_owned, monthly_rental_usd, client_inr_per_month, "
                    "engine_number_ref FROM phone_numbers WHERE id = :id"
                ),
                {"id": bought.number_id},
            )
        ).one()
        cost = (
            await session.execute(
                text("SELECT unit_cost_paid FROM usage_events WHERE unit_type = 'number_rental'")
            )
        ).scalars()
        cost = [Decimal(str(value)) for value in cost]
    assert tuple(row[:4]) == ("bolna", True, Decimal("5.0000"), price)
    assert str(row[4]).startswith("bolna:")
    assert cost == [Decimal("420")], "this month's rent, as attested, metered at purchase"

    # The renewal tick runs on the number's next renewal date. Moving `created_at` back
    # instead would move the anchor, and early in a month the period then falls in the
    # month the purchase already paid for.
    next_renewal = add_months(today_ist(), 1)

    async def only_this_client() -> list[UUID]:
        return [tenant_id]

    monkeypatch.setattr(number_rental, "_directory", only_this_client)
    monkeypatch.setattr(number_rental, "today_ist", lambda: next_renewal)
    after_first = await _balance(tenant_id)
    assert "charged" in await number_rental.renew_number_rentals({})
    assert await _balance(tenant_id) == after_first - price
    await number_rental.renew_number_rentals({})
    assert await _balance(tenant_id) == after_first - price, "one charge per month"


# --- the gates ---------------------------------------------------------------------------


async def test_an_unverified_business_is_refused_and_bolna_is_not_asked(
    vendor: BolnaDouble,
) -> None:
    await _attested()
    tenant_id = await _client(verified=False)
    _apply(vendor, "accepted")
    readiness = await _screen_readiness(tenant_id)
    assert (readiness.step, readiness.business_status) == ("verify_business", None)
    with pytest.raises(ProblemError) as refused:
        await _buy(tenant_id, _offered(vendor))
    assert refused.value.code == "kyc_not_verified"
    assert _bought(vendor) == []
    assert vendor.sent("GET", "/compliance/list") == []


@pytest.mark.parametrize(
    ("applied", "status", "note"),
    [
        (None, "none", None),
        ({"status": "submitted"}, "submitted", None),
        (
            {"status": "rejected", "rejection_reason": "GST certificate unclear"},
            "rejected",
            "GST certificate unclear",
        ),
        ({"status": "accepted", "gst": "07ZZZZZ9999Z1Z9"}, "none", None),
    ],
)
async def test_the_approval_step_is_what_bolna_reports_for_this_business(
    vendor: BolnaDouble, applied: dict[str, str] | None, status: str, note: str | None
) -> None:
    await _attested()
    tenant_id = await _client()
    if applied is not None:
        _apply(vendor, applied.pop("status"), **applied)
    headers = await _client_headers(tenant_id)
    async with _http() as http:
        seen = (await http.get("/v1/numbers/own/status", headers=headers)).json()
        buy = await http.post(
            "/v1/numbers/own/purchase",
            json={"number": _offered(vendor)[1:], "request_key": f"key-{uuid.uuid4().hex}"},
            headers=_buy_headers(headers),
        )
    assert (seen["step"], seen["business_status"], seen["business_review_note"]) == (
        "business_details",
        status,
        note,
    )
    assert (seen["business_submitted_at"] is not None) == (status in ("submitted", "rejected"))
    assert buy.status_code == 422 and "business_details_not_approved" in buy.text
    assert _bought(vendor) == [], "another business's approval is never borrowed"


async def test_an_application_made_in_bolnas_console_is_recorded_once_and_never_filed_again(
    vendor: BolnaDouble,
) -> None:
    """Our team may have made it in Bolna's console: it is found by the GST number and kept as
    the one application New numbers reads, so nobody files it a second time."""
    await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    for _ in range(2):
        readiness = await _screen_readiness(tenant_id)
        assert (readiness.business_status, readiness.business_can_rent) == ("accepted", True)
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT account, status, vendor_ref, filed_by FROM number_applications")
            )
        ).one()
    assert tuple(row) == ("bolna", "accepted", APPLICATION, "hand")
    assert len(vendor.sent("GET", "/compliance/list")) == 1, "an accepted one is not asked again"
    assert vendor.sent("POST", "/compliance/create") == []


async def test_a_business_with_no_gst_registration_is_told_so(vendor: BolnaDouble) -> None:
    await _attested()
    tenant_id = await _client(gstin=None)
    readiness = await _screen_readiness(tenant_id)
    assert (readiness.step, readiness.business_status) == ("business_details", "needs_gst")


async def test_a_price_changed_since_the_screen_loaded_is_refused(vendor: BolnaDouble) -> None:
    price = await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    with pytest.raises(ProblemError) as changed:
        await _buy(tenant_id, _offered(vendor), quoted_inr_per_month=price + 1)
    assert changed.value.code == "number_price_changed"
    assert _bought(vendor) == []


async def test_with_no_attested_price_nothing_is_on_sale(
    vendor: BolnaDouble, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.api.campaigns import engine_number_purchase

    async def unattested(_session: Any) -> None:
        return None

    monkeypatch.setattr(engine_number_purchase, "attested_price_inr", unattested)
    tenant_id = await _client()
    _apply(vendor, "accepted")
    readiness = await _screen_readiness(tenant_id)
    assert (readiness.step, readiness.client_inr_per_month) == ("price", None)
    with pytest.raises(ProblemError) as unpriced:
        await _buy(tenant_id, _offered(vendor))
    assert unpriced.value.code == "number_price_not_attested"
    assert _bought(vendor) == []


async def test_a_trial_account_buys_nothing(vendor: BolnaDouble) -> None:
    from apps.api.billing.trials import start_trial

    await _attested()
    created = await create_org_with_receptionist(
        name="Trial Clinic",
        slug=f"btrial-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id = UUID(str(created["id"]))
    async with tenant_session(tenant_id) as session:
        await start_trial(
            session, tenant_id=tenant_id, days=14, actor_user_id=None, free_minutes=30
        )
    readiness = await _screen_readiness(tenant_id)
    assert readiness.step == "add_credit"
    with pytest.raises(ProblemError):
        await _buy(tenant_id, _offered(vendor))
    assert _bought(vendor) == []


async def test_without_our_permission_to_buy_the_screen_says_contact_us(
    vendor: BolnaDouble, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "number_resale_authorization", None)
    tenant_id = await _client()
    headers = await _client_headers(tenant_id)
    async with _http() as http:
        status = (await http.get("/v1/numbers/own/status", headers=headers)).json()
        cities = await http.get("/v1/numbers/own/cities", headers=headers)
    assert status["available"] is False
    assert cities.status_code == 404
    assert vendor.requests == []


# --- one number per click ----------------------------------------------------------------


async def test_a_lost_answer_is_finished_by_reading_the_number_back_not_by_buying_again(
    vendor: BolnaDouble, monkeypatch: pytest.MonkeyPatch
) -> None:
    import apps.api.engine as engine_module

    price = await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    lost = [True]

    def answer(request: httpx.Request) -> httpx.Response:
        reply = vendor(request)
        if request.url.path == "/phone-numbers/buy" and lost:
            lost.clear()
            return httpx.Response(502, json={"error": 502, "message": "Bad gateway"})
        return reply

    monkeypatch.setitem(engine_module._instances, "bolna", over(answer))
    offered = _offered(vendor)
    before = await _balance(tenant_id)
    key = f"key-{uuid.uuid4().hex}"
    with pytest.raises(ProblemError) as unclear:
        await _buy(tenant_id, offered, key=key)
    assert unclear.value.code == "engine_number_purchase_unconfirmed"
    assert await _balance(tenant_id) == before, "nothing charged for a purchase not confirmed"

    finished = await _buy(tenant_id, offered, key=key)
    assert (finished.e164, finished.first_period) == (offered, "charged")
    assert len(_bought(vendor)) == 1, "read back, never bought twice"
    assert await _balance(tenant_id) == before - price


async def test_a_number_somebody_else_took_is_refused_with_nothing_charged(
    vendor: BolnaDouble,
) -> None:
    await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    before = await _balance(tenant_id)
    key = f"key-{uuid.uuid4().hex}"
    taken = _fresh("80")
    with pytest.raises(ProblemError) as gone:
        await _buy(tenant_id, taken, key=key)
    assert gone.value.code == "engine_number_unavailable"
    with pytest.raises(ProblemError) as again:
        await _buy(tenant_id, taken, key=key)
    assert again.value.code == "engine_number_unavailable", "the refusal is kept"
    assert _bought(vendor) == []
    assert await _balance(tenant_id) == before


async def test_a_refused_buy_settles_the_purchase_as_refused(vendor: BolnaDouble) -> None:
    await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    vendor.next_answers["/phone-numbers/buy"] = [
        httpx.Response(400, json={"error": 400, "message": "unexpected error"})
    ]
    key = f"key-{uuid.uuid4().hex}"
    with pytest.raises(ProblemError) as refused:
        await _buy(tenant_id, _offered(vendor), key=key)
    assert refused.value.code == "engine_number_purchase_refused"
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT status, engine FROM engine_number_purchases WHERE idempotency_key = :k"
                ),
                {"k": key},
            )
        ).one()
    assert tuple(row) == ("refused", "bolna")


async def test_only_a_number_the_client_bought_is_its_to_release(vendor: BolnaDouble) -> None:
    from apps.api.campaigns.engine_number_purchase import release_engine_number

    tenant_id = await _client()
    async with tenant_session(tenant_id) as session:
        given = (
            await session.execute(
                text(
                    "INSERT INTO phone_numbers (id, tenant_id, e164, series, provider, direction, "
                    "dlt_status, engine_number_ref, engine_owned, created_at, updated_at) VALUES "
                    "(gen_random_uuid(), :t, :e, 'standard', 'bolna', 'both', "
                    "'pending', :ref, true, now(), now()) RETURNING id"
                ),
                {"t": tenant_id, "e": _fresh("80"), "ref": f"bolna:{vendor.number}"},
            )
        ).scalar_one()
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as refused:
            await release_engine_number(session, tenant_id=tenant_id, number_id=given)
    assert refused.value.code == "not_found"
    assert vendor.number in vendor.numbers, "an operator's number stays with the operator"


# --- the edges ---------------------------------------------------------------------------


async def test_an_unreadable_bolna_reads_as_unclear_not_as_approved(vendor: BolnaDouble) -> None:
    await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    vendor.next_answers["/compliance/list"] = [
        httpx.Response(500, json={"error": 500, "message": "unexpected error"})
    ]
    readiness = await _screen_readiness(tenant_id)
    assert (readiness.step, readiness.business_status) == ("business_details", "unknown")


async def test_a_number_in_no_region_is_listed_and_found_without_a_city(
    vendor: BolnaDouble,
) -> None:
    from apps.api.campaigns import bolna_own_numbers

    loose = _fresh("80")
    vendor.offers.append({"phone_number": loose, "price": 5})
    cities = await bolna_own_numbers.available_cities()
    page = await bolna_own_numbers.search_available(city=None, pattern=None)
    assert {c.name for c in cities} == {"Karnataka", "Maharashtra", "Other areas"}
    assert [n.city for n in page.numbers if n.e164 == loose] == ["Other areas"]
    assert len(page.numbers) == 3


async def test_a_number_our_own_rules_refuse_is_never_bought(vendor: BolnaDouble) -> None:
    await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    promotional = f"+91140{uuid.uuid4().int % 10**7:07d}"
    vendor.offers.append({"phone_number": promotional, "price": 5, "region": "Karnataka"})
    with pytest.raises(ProblemError) as refused:
        await _buy(tenant_id, promotional)
    assert refused.value.code == "number_series_not_purchasable"
    assert _bought(vendor) == []


async def test_releasing_a_number_twice_changes_nothing_the_second_time(
    vendor: BolnaDouble,
) -> None:
    from apps.api.campaigns.engine_number_purchase import release_engine_number

    await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    bought = await _buy(tenant_id, _offered(vendor))
    outcomes = []
    for _ in range(2):
        async with tenant_session(tenant_id) as session:
            outcomes.append(
                await release_engine_number(
                    session, tenant_id=tenant_id, number_id=bought.number_id
                )
            )
    assert outcomes == [True, False]


async def _two_businesses(vendor: BolnaDouble) -> tuple[UUID, UUID, str]:
    await _attested()
    first = await _client()
    _apply(vendor, "accepted")
    other_gst = "07ZZZZZ9999Z1Z9"
    second = await _client(gstin=other_gst)
    other_application = str(uuid.uuid4())
    _apply(vendor, "accepted", gst=other_gst, id=other_application)
    return first, second, other_application


async def _numbers_of(tenant_id: UUID, e164: str) -> int:
    async with tenant_session(tenant_id) as session:
        return int(
            (
                await session.execute(
                    text("SELECT count(*) FROM phone_numbers WHERE e164 = :e"), {"e": e164}
                )
            ).scalar_one()
        )


async def test_a_number_another_business_bought_is_never_recorded_for_this_one(
    vendor: BolnaDouble, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Our one Bolna account holds every client's numbers: that it holds a number is not
    that this purchase bought it."""
    import apps.api.engine as engine_module

    first, second, _ = await _two_businesses(vendor)
    offered = _offered(vendor)
    lost = [True]

    def answer(request: httpx.Request) -> httpx.Response:
        reply = vendor(request)
        if request.url.path == "/phone-numbers/buy" and lost:
            lost.clear()
            return httpx.Response(502, json={"error": 502, "message": "Bad gateway"})
        return reply

    monkeypatch.setitem(engine_module._instances, "bolna", over(answer))
    first_key = f"key-{uuid.uuid4().hex}"
    with pytest.raises(ProblemError):
        await _buy(first, offered, key=first_key)
    # The second business's search still lists it.
    vendor.offers.append({"phone_number": offered, "price": 5, "region": "Karnataka"})
    before = await _balance(second)
    second_key = f"key-{uuid.uuid4().hex}"
    for _ in range(2):
        with pytest.raises(ProblemError) as refused:
            await _buy(second, offered, key=second_key)
        assert refused.value.code == "engine_number_unavailable"
    assert await _numbers_of(second, offered) == 0
    assert await _balance(second) == before

    finished = await _buy(first, offered, key=first_key)
    assert finished.e164 == offered and len(_bought(vendor)) == 1


async def test_a_number_taken_while_this_buy_was_sent_is_refused_not_adopted(
    vendor: BolnaDouble, monkeypatch: pytest.MonkeyPatch
) -> None:
    import apps.api.engine as engine_module

    _, second, application = await _two_businesses(vendor)
    offered = _offered(vendor)

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        if request.url.path == "/phone-numbers/buy" and (
            body.get("compliance_application_id") == application
        ):
            # Another purchase got there first; Bolna refuses this one.
            vendor.numbers["taken"] = {
                "id": str(uuid.uuid4()),
                "phone_number": offered,
                "agent_id": None,
                "price": "$5.0",
                "telephony_provider": None,
            }
            return httpx.Response(400, json={"error": 400, "message": "Number not available"})
        return vendor(request)

    monkeypatch.setitem(engine_module._instances, "bolna", over(answer))
    key = f"key-{uuid.uuid4().hex}"
    for _ in range(2):
        with pytest.raises(ProblemError) as refused:
            await _buy(second, offered, key=key)
        assert refused.value.code == "engine_number_purchase_refused"
    assert await _numbers_of(second, offered) == 0


async def test_a_resumed_purchase_of_a_number_another_business_recorded_is_refused(
    vendor: BolnaDouble, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A press that never reached Bolna, resumed after another business bought the number,
    is told it is gone rather than "press Buy again" for ever."""
    first, second, _ = await _two_businesses(vendor)
    offered = _offered(vendor)
    key = f"key-{uuid.uuid4().hex}"
    vendor.next_answers["/phone-numbers/search"] = [
        httpx.Response(500, json={"error": 500, "message": "unexpected error"})
    ]
    with pytest.raises(ProblemError) as unclear:
        await _buy(second, offered, key=key)
    assert unclear.value.code == "engine_number_purchase_unconfirmed"
    await _buy(first, offered)
    with pytest.raises(ProblemError) as gone:
        await _buy(second, offered, key=key)
    assert gone.value.code == "engine_number_unavailable"
    assert await _numbers_of(first, offered) == 1


async def test_a_number_is_never_bought_under_another_business_s_application(
    vendor: BolnaDouble,
) -> None:
    """Any buy on Bolna (an operator's too) names the client's own accepted application, and
    is refused when it has none, never borrowing the first accepted one on the account."""
    from apps.api.campaigns import number_supply
    from apps.api.engine import acting_on, engine_named

    await _attested()
    _apply(vendor, "accepted")  # another business's papers
    tenant_id = await _client(gstin="07ZZZZZ9999Z1Z9")
    with acting_on("bolna"):
        async with tenant_session(tenant_id) as session:
            with pytest.raises(ProblemError) as refused:
                await number_supply.buy_number(
                    session,
                    engine_named("bolna"),
                    tenant_id=tenant_id,
                    e164=_offered(vendor),
                    country="IN",
                    provider=None,
                    monthly_rental_usd=Decimal("5"),
                    agent_id=None,
                    purpose=None,
                )
    assert refused.value.code == "number_application_not_accepted"
    assert _bought(vendor) == []

    own = str(uuid.uuid4())
    _apply(vendor, "accepted", gst="07ZZZZZ9999Z1Z9", id=own)
    # As every buyer does, Bolna is asked again before the buy's own session opens.
    await new_number_papers.refresh_unaccepted(tenant_id, engine="bolna")
    with acting_on("bolna"):
        async with tenant_session(tenant_id) as session:
            await number_supply.buy_number(
                session,
                engine_named("bolna"),
                tenant_id=tenant_id,
                e164=_offered(vendor),
                country="IN",
                provider=None,
                monthly_rental_usd=Decimal("5"),
                agent_id=None,
                purpose=None,
            )
    assert [b["compliance_application_id"] for b in _bought(vendor)] == [own]


async def test_the_engine_refuses_an_indian_number_with_no_application_named(
    vendor: BolnaDouble,
) -> None:
    from apps.api.engine import engine_named
    from calevate_shared.engine import NumberSpec

    _apply(vendor, "accepted")
    with pytest.raises(ProblemError) as refused:
        await engine_named("bolna").provision_number(
            NumberSpec(series="standard", country="IN", e164=_offered(vendor))
        )
    assert refused.value.code == "number_application_not_accepted"
    assert _bought(vendor) == []


async def test_a_purchase_that_never_asked_bolna_does_not_take_a_number_another_bought(
    vendor: BolnaDouble, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second business's first press failed before it asked Bolna; the first business's
    buy then lost its answer. The number the account now holds is the first business's."""
    import apps.api.engine as engine_module

    first, second, _ = await _two_businesses(vendor)
    offered = _offered(vendor)
    second_key = f"key-{uuid.uuid4().hex}"
    vendor.next_answers["/phone-numbers/search"] = [
        httpx.Response(500, json={"error": 500, "message": "unexpected error"})
    ]
    with pytest.raises(ProblemError):
        await _buy(second, offered, key=second_key)

    lost = [True]

    def answer(request: httpx.Request) -> httpx.Response:
        reply = vendor(request)
        if request.url.path == "/phone-numbers/buy" and lost:
            lost.clear()
            return httpx.Response(502, json={"error": 502, "message": "Bad gateway"})
        return reply

    monkeypatch.setitem(engine_module._instances, "bolna", over(answer))
    first_key = f"key-{uuid.uuid4().hex}"
    with pytest.raises(ProblemError):
        await _buy(first, offered, key=first_key)
    before = await _balance(second)
    with pytest.raises(ProblemError) as gone:
        await _buy(second, offered, key=second_key)
    assert gone.value.code == "engine_number_unavailable"
    assert await _numbers_of(second, offered) == 0
    assert await _balance(second) == before
    assert (await _buy(first, offered, key=first_key)).e164 == offered


async def test_two_presses_of_one_resumed_purchase_both_get_the_number(
    vendor: BolnaDouble, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import apps.api.engine as engine_module

    price = await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    offered = _offered(vendor)
    lost = [True]

    def answer(request: httpx.Request) -> httpx.Response:
        reply = vendor(request)
        if request.url.path == "/phone-numbers/buy" and lost:
            lost.clear()
            return httpx.Response(502, json={"error": 502, "message": "Bad gateway"})
        return reply

    monkeypatch.setitem(engine_module._instances, "bolna", over(answer))
    key = f"key-{uuid.uuid4().hex}"
    with pytest.raises(ProblemError):
        await _buy(tenant_id, offered, key=key)
    before = await _balance(tenant_id)
    one, two = await asyncio.gather(
        _buy(tenant_id, offered, key=key), _buy(tenant_id, offered, key=key)
    )
    assert one.number_id == two.number_id
    assert sorted([one.replayed, two.replayed]) == [False, True]
    assert await _balance(tenant_id) == before - price, "charged once"


async def test_an_unreadable_approval_at_purchase_says_try_again(vendor: BolnaDouble) -> None:
    await _attested()
    tenant_id = await _client()
    _apply(vendor, "accepted")
    vendor.next_answers["/compliance/list"] = [
        httpx.Response(500, json={"error": 500, "message": "unexpected error"})
    ]
    with pytest.raises(ProblemError) as unread:
        await _buy(tenant_id, _offered(vendor))
    assert unread.value.code == "number_application_unread"
    assert _bought(vendor) == []
