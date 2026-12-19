"""Payment, sub-account, papers, approval and the client's own number, on our own loop with Plivo
and with nobody in the middle (D-1134).

The engine is the real one and the phone company a stand-in that answers only what Plivo's pages
describe (`plivo_subaccount_fakes`, `number_papers_fakes`), plus its number search by page and
prefix (`numbers/phone-numbers.md`, read 19 Dec 2026)."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import carrier_routes
import httpx
import pytest
from apps.api.billing.first_payment import on_payment_credited
from apps.api.billing.service import record_entry
from apps.api.billing.trials import start_trial
from apps.api.campaigns import new_number_papers, number_supply, papers_by_itself
from apps.api.campaigns.engine_number_purchase import (
    PurchasedEngineNumber,
    purchase_engine_number,
    purchase_readiness,
    release_engine_number,
)
from apps.api.campaigns.new_numbers import read_journey, start, tell_client
from apps.api.compliance.kyc import read_kyc, record_kyc
from apps.api.compliance.kyc_documents import (
    accept_upload,
    new_document_id,
    record_document,
    seal_document,
)
from apps.api.compliance.kyc_review import decide_kyc_review
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import acting_on, engine_named
from apps.api.engine.carriers import PlivoCarrier, install_carrier
from apps.workers import carrier_accounts as account_jobs
from apps.workers import new_numbers as jobs
from arq import Retry
from main import app as voice_app
from sqlalchemy import text
from tests.conftest import accept_agreements, create_org_with_receptionist
from tests.decision_notices_test import Mailbox
from tests.new_number_test import PDF, PlivoWithSubaccounts
from tests.new_number_test import store as store
from tests.number_papers_fakes import PLIVO_AUTH
from tests.numbers_support import admin_headers, attested_price, buy_headers, client_headers, http
from tests.numbers_support import balance as balance_of
from tests.own_loop_fakes import LOOP_SETTINGS, plivo_holds_the_test_token, sign_as_plivo
from whyb_shared.engine import NumberSearch

pytestmark = [pytest.mark.rls, pytest.mark.asyncio]

NAME = "Chain Traders"
#: What no answer to a client may say (D-679).
VENDOR_WORDS = ("plivo", "Plivo", "bolna", "compliance", "$", '"2.4')


class Phones(PlivoWithSubaccounts):
    """Our Plivo account with numbers on sale in two cities."""

    def __init__(self) -> None:
        super().__init__()
        self.stock: dict[str, dict[str, Any]] = {}
        self.sell("80", "BENGALURU")
        self.sell("22", "MUMBAI")
        self.searched: list[dict[str, str]] = []
        self.bought: list[dict[str, Any]] = []
        #: The next purchases' answers: `lost`, `pending`, `refused`, `gone` (our sub-account).
        self.next_buys: list[str] = []
        self.filing_down = 0
        self.unrent_down = False
        self.search_down = False
        #: The longest `pattern` it answers.
        self.pattern_max = 10

    def sell(self, area: str, city: str, **more: Any) -> str:
        number = f"91{area}{uuid.uuid4().int % 10**8:08d}"
        self.stock[number] = {
            "number": number,
            "city": city,
            "type": "fixed",
            "sub_type": "local",
            "monthly_rental_rate": "2.40000",
            "voice_enabled": True,
            "restriction": None,
            **more,
        }
        return number

    def on_sale(self, city: str) -> str:
        return next(n for n, row in self.stock.items() if row["city"] == city)

    def answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix(f"/v1/Account/{PLIVO_AUTH}")
        posted = request.method == "POST"
        if path == "/PhoneNumber/" and not posted:
            return self._search(dict(request.url.params))
        if path == "/PhoneNumber/Compliance/" and posted and self.filing_down:
            self.filing_down -= 1
            return httpx.Response(503, json={"error": "try later"})
        if path.startswith("/Number/") and request.method == "DELETE" and self.unrent_down:
            return httpx.Response(500, json={"error": "try later"})
        if posted and path.startswith("/PhoneNumber/") and "Compliance" not in path:
            return self._buy(request, path.split("/")[2])
        return super().answer(request)

    def _search(self, asked: dict[str, str]) -> httpx.Response:
        self.searched.append(asked)
        assert (asked["country_iso"], asked["type"], asked["services"]) == ("IN", "local", "voice")
        assert int(asked["limit"]) <= 20, "Maximum 20"
        if self.search_down:
            return httpx.Response(500, json={"error": "try later"})
        start_at, starting = int(asked.get("offset", 0)), "91" + asked.get("pattern", "")
        rows = [
            r for n, r in self.stock.items() if n not in self.numbers and n.startswith(starting)
        ]
        if len(asked.get("pattern", "")) > self.pattern_max:
            rows = []
        page = rows[start_at : start_at + int(asked["limit"])]
        return httpx.Response(200, json={"meta": {"total_count": len(rows)}, "objects": page})

    def _buy(self, request: httpx.Request, number: str) -> httpx.Response:
        self.bought.append({"number": number, **json.loads(request.content)})
        how = self.next_buys.pop(0) if self.next_buys else ""
        if how == "refused":
            return httpx.Response(400, json={"error": "Number is not available."})
        if how == "gone":
            return httpx.Response(404, json={"error": "There is no subaccount with auth_id SA1"})
        answered = super().answer(request)
        if how == "lost":
            return httpx.Response(502, json={"error": "bad gateway"})
        if how == "pending":
            rows = [{"number": number, "status": "pending"}]
            return httpx.Response(201, json={"numbers": rows, "status": "pending"})
        return answered


@pytest.fixture
def phones(monkeypatch: pytest.MonkeyPatch, store: dict[str, bytes]) -> Any:
    cfg = get_settings()
    for name, value in {
        **LOOP_SETTINGS,
        "engine": "pipecat",
        "plivo_auth_id": PLIVO_AUTH,
        "number_resale_authorization": "Reseller letter, test",
    }.items():
        monkeypatch.setattr(cfg, name, value)
    there = Phones()
    install_carrier(PlivoCarrier(there.client()))
    yield there
    install_carrier(None)


@pytest.fixture
def mailbox(monkeypatch: pytest.MonkeyPatch) -> Mailbox:
    box = Mailbox()
    monkeypatch.setattr(jobs, "get_transport", lambda _purpose=None: box)
    return box


@pytest.fixture
def alarms(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    raised: list[str] = []
    monkeypatch.setattr(jobs, "alert", lambda _stage, code, **_kw: raised.append(code))
    return raised


@pytest.fixture
async def hooks(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    """Plivo's own signed requests, reaching voice-runtime, whose queued jobs run at once."""
    monkeypatch.setattr(carrier_routes, "plivo_tokens", plivo_holds_the_test_token)

    async def run_now(job: str, payload: dict[str, Any], *, job_id: str | None = None) -> str:
        assert job == "check_number_application_now"
        await jobs.check_number_application_now({}, payload)
        return str(job_id)

    monkeypatch.setattr(carrier_routes, "enqueue", run_now)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=voice_app),
        base_url="http://hooks",
        event_hooks={"request": [sign_as_plivo]},
    ) as client:
        yield client


# --- one client, through the doors it really comes through ------------------------------------


async def _client(*, trial: bool = False) -> UUID:
    created = await create_org_with_receptionist(
        name=NAME,
        slug=f"chain-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email="owner@example.com",
        language="te-IN",
        created_by=None,
    )
    tenant_id = UUID(str(created["id"]))
    await accept_agreements(tenant_id, kyc_and_pledge=False)
    if trial:
        async with tenant_session(tenant_id) as session:
            await start_trial(session, tenant_id=tenant_id, days=14, actor_user_id=None)
    return tenant_id


async def _pay(tenant_id: UUID) -> None:
    """A bank transfer credited to the wallet, as `credit_routes.record_topup` does it."""
    async with tenant_session(tenant_id) as session:
        await record_entry(
            session,
            tenant_id=tenant_id,
            delta=Decimal("5000.00"),
            reason="topup",
            ref=f"UTR-{uuid.uuid4().hex[:10]}",
        )
        await on_payment_credited(
            session, tenant_id=tenant_id, amount_inr=Decimal("5000.00"), via="manual_topup"
        )


async def _certificate(
    tenant_id: UUID, store: dict[str, bytes], kind: str = "udyam", slot: str = "business"
) -> None:
    from apps.workers.storage import kyc_document_key

    await client_headers(tenant_id)
    document = new_document_id()
    sealed = seal_document(tenant_id=tenant_id, document_id=document, data=PDF)
    key = kyc_document_key(tenant_id=tenant_id, document_id=document, suffix="pdf")
    store[key] = sealed.ciphertext
    async with tenant_session(tenant_id) as session:
        user = await session.scalar(text("SELECT user_id FROM memberships LIMIT 1"))
        await record_document(
            session,
            tenant_id=tenant_id,
            document_id=document,
            slot=slot,  # type: ignore[arg-type]
            kind=kind,
            object_key=key,
            accepted=accept_upload(filename="certificate.pdf", data=PDF),
            sealed=sealed,
            uploaded_by_user_id=UUID(str(user)),
        )


async def _submit(tenant_id: UUID, store: dict[str, bytes]) -> None:
    """Its details and one Udyam certificate, waiting for our review: no GST registration."""
    await _certificate(tenant_id, store)
    async with tenant_session(tenant_id) as session:
        await record_kyc(
            session,
            tenant_id=tenant_id,
            status="submitted",
            entity_type="sole_proprietorship",
            verification_source="aggregator",
            verification_provider="fake",
            verification_reference="run-1",
            verified_name="Asha Rao",
        )
        await session.execute(
            text(
                "UPDATE kyc_records SET legal_business_name = :n, gst_registered = false, "
                "signatory_name = 'Asha Rao'"
            ),
            {"n": NAME},
        )


async def _approve(tenant_id: UUID) -> None:
    """Our reviewer's approval (`/admin/kyc-reviews`)."""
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
        await decide_kyc_review(
            session,
            tenant_id=tenant_id,
            decision="approve",
            document_ref="UDYAM-TS-01-0000001",
            reason=None,
            pan_checked=False,
            admin_id=admin_id,
        )


_RUNS = {
    "create_carrier_account": account_jobs.create_carrier_account,
    "send_number_papers": jobs.send_number_papers,
    "notify_new_number": jobs.notify_new_number,
}


async def _run_owed(tenant_id: UUID) -> list[str]:
    """Run what the outbox holds for this client, as the worker would: `job=outcome` each."""
    async with untenanted_session() as session:
        owed = (
            await session.execute(
                text(
                    "UPDATE outbox_messages SET status = 'published', published_at = now() "
                    "WHERE job = ANY(:jobs) AND status = 'pending' "
                    "AND payload->>'tenant_id' = :t RETURNING id, job, payload"
                ),
                {"jobs": list(_RUNS), "t": str(tenant_id)},
            )
        ).all()
    return [
        f"{row.job}={await _RUNS[row.job]({}, dict(row.payload))}"
        for row in sorted(owed, key=lambda row: row.id)
    ]


async def _tell_decision(hooks: httpx.AsyncClient, phones: Phones, tenant_id: UUID) -> None:
    """Plivo calls the address this client's application was filed with, signed."""
    ref = (await _application(tenant_id)).vendor_ref
    told = urlsplit(phones.applications[str(ref)]["callback_url"])
    answered = await hooks.post(f"{told.path}?{told.query}", data={})
    assert answered.status_code == 200


async def _filed(tenant_id: UUID, store: dict[str, bytes]) -> None:
    """Paid and verified; its filing is owed and not run."""
    await _pay(tenant_id)
    await _submit(tenant_id, store)
    await _approve(tenant_id)


async def _ready(phones: Phones, store: dict[str, bytes]) -> UUID:
    """A client that has paid, is verified and whose papers were accepted."""
    tenant_id = await _client()
    await _filed(tenant_id, store)
    await _run_owed(tenant_id)
    phones.decide("accepted")
    await new_number_papers.check_papers(tenant_id, account="plivo")
    return tenant_id


async def _application(tenant_id: UUID) -> Any:
    async with tenant_session(tenant_id) as session:
        return (
            await session.execute(
                text("SELECT status, filed_by, vendor_ref, note FROM number_applications")
            )
        ).one()


async def _verdict(tenant_id: UUID) -> str:
    async with tenant_session(tenant_id) as session:
        return await papers_by_itself.read_verdict(session, tenant_id=tenant_id)


async def _press_send(tenant_id: UUID) -> Any:
    """An operator's press on New numbers."""
    admin = await admin_headers()
    async with http() as web:
        return await web.post(
            f"/v1/admin/new-numbers/{tenant_id}/application",
            json={"engine": "pipecat"},
            headers={**admin, "X-Confirm-Action": f"send_business_papers:{tenant_id}:pipecat"},
        )


def _key() -> str:
    return f"key-{uuid.uuid4().hex}"


async def _buy(tenant_id: UUID, number: str, *, key: str | None = None) -> PurchasedEngineNumber:
    return await purchase_engine_number(
        tenant_id=tenant_id,
        number=number,
        agent_id=None,
        direction="both",
        idempotency_key=key or _key(),
        requested_by="client",
    )


async def _numbers(tenant_id: UUID) -> list[Any]:
    async with tenant_session(tenant_id) as session:
        rows = await session.execute(
            text(
                "SELECT e164, provider, monthly_rental_usd, client_inr_per_month "
                "FROM phone_numbers WHERE released_at IS NULL"
            )
        )
        return list(rows.all())


def _white_label(body: Any) -> None:
    said = json.dumps(body)
    for word in VENDOR_WORDS:
        assert word not in said, f"a client answer names the phone company or its price: {word}"


# --- the whole way -----------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["paid", "verified"])
async def test_a_client_pays_is_verified_and_buys_its_own_number_with_nobody_in_the_middle(
    phones: Phones,
    store: dict[str, bytes],
    mailbox: Mailbox,
    hooks: httpx.AsyncClient,
    first: str,
) -> None:
    price = await attested_price()
    tenant_id = await _client(trial=True)
    await _submit(tenant_id, store)
    if first == "paid":
        await _pay(tenant_id)
        ran = await _run_owed(tenant_id)
        assert ran == ["create_carrier_account=kept", "send_number_papers=not_verified"]
        assert phones.filed == []
        await _approve(tenant_id)
        assert await _run_owed(tenant_id) == ["send_number_papers=send"]
    else:
        await _approve(tenant_id)
        # A trial has no account of its own and files nothing.
        assert await _run_owed(tenant_id) == ["send_number_papers=not_paid"]
        assert phones.subaccounts == {} and phones.filed == []
        await _pay(tenant_id)
        ran = await _run_owed(tenant_id)
        assert ran == ["create_carrier_account=kept", "send_number_papers=send"]

    (sub,) = phones.subaccounts
    (filed,) = phones.applications.values()
    assert (filed["subaccount"], filed["name"]) == (sub, NAME)
    assert phones.filed == [{"documents[0].file": ("certificate.pdf", PDF)}]
    assert tuple(await _application(tenant_id))[:2] == ("submitted", "itself")
    async with tenant_session(tenant_id) as session:
        audited = (
            await session.execute(
                text(
                    "SELECT actor_type, action FROM audit_log "
                    "WHERE tenant_id = :t AND action LIKE 'new_number.papers%' "
                    "ORDER BY action DESC"
                ),
                {"t": tenant_id},
            )
        ).all()
    assert [tuple(row) for row in audited] == [
        ("system", "new_number.papers_sent"),
        ("system", "new_number.papers_send_requested"),
    ]

    headers = await client_headers(tenant_id)
    async with http() as web:
        waiting = (await web.get("/v1/numbers/own/status", headers=headers)).json()
        assert (waiting["step"], waiting["business_status"]) == ("business_details", "submitted")
        assert waiting["business_review_takes"] == "minutes"

        phones.decide("accepted")
        await _tell_decision(hooks, phones, tenant_id)
        assert await _run_owed(tenant_id) == ["notify_new_number=sent"]
        assert mailbox.sent[-1]["subject"] == "Choose your phone number"
        assert (await web.get("/v1/new-number", headers=headers)).json()["step"] == "choose"
        assert (await web.get("/v1/go-live", headers=headers)).json()["number"] == "choose"

        status = (await web.get("/v1/numbers/own/status", headers=headers)).json()
        assert (status["available"], status["step"]) == (True, "ready")
        cities = (await web.get("/v1/numbers/own/cities", headers=headers)).json()
        assert cities == [
            {"name": "Bengaluru", "available": 1},
            {"name": "Mumbai", "available": 1},
        ]
        page = (await web.get("/v1/numbers/own/available?city=Mumbai", headers=headers)).json()
        chosen = phones.on_sale("MUMBAI")
        assert [n["e164"] for n in page["numbers"]] == [f"+{chosen}"]
        before = await balance_of(tenant_id)
        body = {
            "number": chosen,
            "request_key": _key(),
            "inr_per_month": page["numbers"][0]["inr_per_month"],
        }
        bought = await web.post("/v1/numbers/own/purchase", json=body, headers=buy_headers(headers))
        assert bought.status_code == 201, bought.text
        again = await web.post("/v1/numbers/own/purchase", json=body, headers=buy_headers(headers))
        assert again.json()["replayed"] is True
        for said in (waiting, status, cities, page["numbers"][0]["city"]):
            _white_label(said)

        (asked,) = phones.bought
        assert (asked["subaccount"], asked["compliance_application_id"]) == (
            sub,
            filed["compliance_id"],
        )
        assert phones.numbers[chosen]["subaccount"] == sub
        app = phones.answering_of(chosen)
        assert (app["subaccount"], app["app_name"]) == (sub, "calevate-calls")
        assert await balance_of(tenant_id) == before - price, "the first month, once"
        (kept,) = await _numbers(tenant_id)
        assert tuple(kept) == (f"+{chosen}", "pipecat", None, price), "no rupee rent as dollars"

        # It gives its number up itself, as it bought it.
        listed = (await web.get("/v1/campaigns/numbers", headers=headers)).json()
        assert [row["releasable"] for row in listed] == [True]
        released = await web.post(
            f"/v1/numbers/own/{bought.json()['number_id']}/release",
            json={"confirm": True},
            headers=headers,
        )
        assert released.json()["released"] is True
    assert chosen not in phones.numbers


# --- what never files by itself ----------------------------------------------------------------


async def test_a_trial_never_files_and_neither_does_anything_when_switched_off(
    phones: Phones, store: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id = await _client(trial=True)
    await _submit(tenant_id, store)
    await _approve(tenant_id)
    assert await _run_owed(tenant_id) == ["send_number_papers=not_paid"]

    await _pay(tenant_id)
    monkeypatch.setattr(get_settings(), "number_papers_auto_send", False)
    # Promised before it was switched off: read again, and nothing sent.
    assert "send_number_papers=switched_off" in await _run_owed(tenant_id)
    async with tenant_session(tenant_id) as session:
        await papers_by_itself.owe_papers(session, tenant_id=tenant_id)
        assert not await papers_by_itself.owe_missed_papers(session, tenant_id=tenant_id)
    assert await _run_owed(tenant_id) == [] and phones.filed == []

    # An operator's press still sends, and is recorded as one.
    sent = await _press_send(tenant_id)
    assert sent.status_code == 200, sent.text
    assert sent.json()["application"]["by_itself"] is False
    assert len(phones.filed) == 1


async def test_each_missing_condition_is_named_and_files_nothing(
    phones: Phones, store: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id = await _client()
    assert await _verdict(tenant_id) == "not_paid"
    await _pay(tenant_id)
    assert await _verdict(tenant_id) == "not_verified"
    await _submit(tenant_id, store)
    await _approve(tenant_id)
    assert await _verdict(tenant_id) == "send"
    async with tenant_session(tenant_id) as session:
        await session.execute(text("UPDATE kyc_records SET legal_business_name = NULL"))
        assert not await papers_by_itself.owe_missed_papers(session, tenant_id=tenant_id)
    assert await _verdict(tenant_id) == "no_certificate"
    async with tenant_session(tenant_id) as session:
        await session.execute(text("UPDATE kyc_records SET legal_business_name = :n"), {"n": NAME})
    async with tenant_session(tenant_id) as session:
        # An operator asked for another certificate first: the papers wait for it.
        await tell_client(session, tenant_id=tenant_id, engine="pipecat", certificate="gst")
    assert await _verdict(tenant_id) == "certificate_asked_for"
    await _certificate(tenant_id, store, kind="gst", slot="business_second")
    assert await _verdict(tenant_id) == "send"

    monkeypatch.setattr(get_settings(), "carrier", "exotel")
    assert await _verdict(tenant_id) == "switched_off"
    monkeypatch.setattr(get_settings(), "carrier", "plivo")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET closed_at = now(), status = 'churned' WHERE id = :t"),
            {"t": tenant_id},
        )
    assert await _verdict(tenant_id) == "account_closed"
    assert phones.filed == []


async def test_a_client_planned_on_another_platform_is_left_to_its_operator(
    phones: Phones, store: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "bolna_api_key", "bn-test")
    tenant_id = await _client()
    await _filed(tenant_id, store)
    async with tenant_session(tenant_id) as session:
        await start(session, tenant_id=tenant_id, engine="bolna")
    assert "send_number_papers=planned_elsewhere" in await _run_owed(tenant_id)
    assert phones.filed == []


# --- turned down, and put right ----------------------------------------------------------------


async def test_papers_turned_down_ask_the_client_and_only_a_new_certificate_goes_back(
    phones: Phones,
    store: dict[str, bytes],
    mailbox: Mailbox,
    hooks: httpx.AsyncClient,
    alarms: list[str],
) -> None:
    await attested_price()
    tenant_id = await _client()
    await _filed(tenant_id, store)
    await _run_owed(tenant_id)
    phones.decide("rejected", reason="Plivo: the certificate is blurred")
    await _tell_decision(hooks, phones, tenant_id)
    assert alarms == ["number_application_turned_down"]
    assert await _run_owed(tenant_id) == ["notify_new_number=sent"]
    assert "was not accepted" in mailbox.sent[-1]["body"]
    assert "Plivo" not in mailbox.sent[-1]["body"]

    headers = await client_headers(tenant_id)
    async with http() as web:
        asked = (await web.get("/v1/new-number", headers=headers)).json()
        assert (asked["step"], asked["certificate"]) == ("certificate", "registration")
        status = (await web.get("/v1/numbers/own/status", headers=headers)).json()
        assert (status["business_status"], status["business_review_note"]) == ("rejected", None)
        _white_label(status)

        # The same papers never go again by themselves, whoever promises it.
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text(
                    "UPDATE new_number_tasks SET certificate_wanted = NULL, "
                    "certificate_asked_at = NULL"
                )
            )
            await papers_by_itself.owe_papers(session, tenant_id=tenant_id)
        assert await _run_owed(tenant_id) == ["send_number_papers=same_papers"]
        assert len(phones.filed) == 1
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text(
                    "UPDATE new_number_tasks SET certificate_wanted = 'registration', "
                    "certificate_asked_at = now()"
                )
            )

        sent = await web.post(
            "/v1/compliance/kyc/documents",
            data={"slot": "business_second", "kind": "udyam"},
            files={"file": ("again.pdf", PDF, "application/pdf")},
            headers=headers,
        )
        assert sent.status_code == 201, sent.text
    assert await _run_owed(tenant_id) == ["send_number_papers=send"]
    (application,) = phones.applications.values()
    assert application["status"] == "submitted", "the same application, corrected"
    assert phones.filed[-1] == {"documents[0].file": ("again.pdf", PDF)}


async def test_papers_the_phone_company_will_not_take_are_kept_for_a_person_and_not_retried(
    phones: Phones, store: dict[str, bytes], alarms: list[str]
) -> None:
    phones.also_wants = [
        {"document_type_id": str(uuid.uuid4()), "name": "Director Photo", "proof_required": True}
    ]
    tenant_id = await _client()
    await _filed(tenant_id, store)
    ran = await _run_owed(tenant_id)
    assert "send_number_papers=refused" in ran and alarms == ["number_papers_not_taken"]
    kept = await _application(tenant_id)
    assert (kept.status, kept.filed_by, kept.vendor_ref) == ("rejected", "itself", None)
    assert "Director Photo" in kept.note

    phones.also_wants = []
    async with tenant_session(tenant_id) as session:
        assert not await papers_by_itself.owe_missed_papers(session, tenant_id=tenant_id)
        journey = await read_journey(session, tenant_id=tenant_id)
        seen = await purchase_readiness(session, tenant_id=tenant_id)
    assert (journey.step, journey.turn) == ("fix", "operator")
    assert seen.business_status == "none", "nothing was filed, so nothing was turned down"
    sent = await _press_send(tenant_id)
    assert sent.status_code == 200, sent.text
    # Already with the phone company: a late refusal does not write over it.
    await new_number_papers.record_refusal(tenant_id, account="plivo", note="late")
    assert (await _application(tenant_id)).status == "submitted"


# --- an answer that did not come ----------------------------------------------------------------


async def _age_filing(tenant_id: UUID) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE number_applications SET sent_at = sent_at - CAST(:by AS interval)"),
            {"by": timedelta(minutes=20)},
        )


async def test_a_filing_that_does_not_get_through_is_retried_then_alarmed(
    phones: Phones, store: dict[str, bytes], alarms: list[str]
) -> None:
    tenant_id = await _client()
    await _filed(tenant_id, store)
    payload = {"tenant_id": str(tenant_id)}
    phones.filing_down = 99
    with pytest.raises(Retry):
        await jobs.send_number_papers({"job_try": 1}, payload)
    # Too soon to say it never arrived: looked for, and waited on.
    with pytest.raises(Retry):
        await jobs.send_number_papers({"job_try": 2}, payload)
    assert await jobs.send_number_papers({"job_try": 3}, payload) == "unanswered"
    await _age_filing(tenant_id)
    assert await jobs.send_number_papers({"job_try": 3}, payload) == "failed"
    assert alarms == ["number_papers_not_sent"]

    # It never arrived, so the walk promises it once more, and it goes.
    phones.filing_down = 0
    await _age_filing(tenant_id)
    await new_number_papers.check_papers(tenant_id, account="plivo")
    async with tenant_session(tenant_id) as session:
        assert await papers_by_itself.owe_missed_papers(session, tenant_id=tenant_id)
        assert not await papers_by_itself.owe_missed_papers(session, tenant_id=tenant_id)
    assert "send_number_papers=send" in await _run_owed(tenant_id)
    assert len(phones.applications) == 1


async def test_an_error_of_our_own_is_retried_like_no_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(_tenant_id: UUID) -> Any:
        raise RuntimeError("the database went away")

    monkeypatch.setattr(jobs, "file_by_itself", broken)
    with pytest.raises(Retry):
        await jobs.send_number_papers({"job_try": 1}, {"tenant_id": str(uuid.uuid4())})


async def test_an_operators_press_that_got_there_first_is_left_alone(
    phones: Phones, store: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id = await _client()
    await _filed(tenant_id, store)
    await _run_owed(tenant_id)

    async def still_to_send(_tenant_id: UUID) -> str:
        return "send"

    monkeypatch.setattr(papers_by_itself, "_verdict", still_to_send)
    assert await jobs.send_number_papers({}, {"tenant_id": str(tenant_id)}) == "already_filed"
    assert len(phones.filed) == 1


async def test_the_quarter_hourly_walk_files_a_client_that_was_ready_before_this_existed(
    phones: Phones, store: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id = await _client()
    monkeypatch.setattr(get_settings(), "number_papers_auto_send", False)
    await _filed(tenant_id, store)
    await _run_owed(tenant_id)
    monkeypatch.setattr(get_settings(), "number_papers_auto_send", True)
    real_walk = jobs.resumed_walk

    def this_one(name: str, tenants: Any, budget: Any) -> Any:
        return real_walk(name, [t for t in tenants if t == tenant_id], budget)

    monkeypatch.setattr(jobs, "resumed_walk", this_one)
    await jobs.check_number_applications({})
    await jobs.check_number_applications({})
    assert await _run_owed(tenant_id) == ["send_number_papers=send"]
    await jobs.check_number_applications({})
    assert await _run_owed(tenant_id) == []


# --- buying ------------------------------------------------------------------------------------


async def test_a_double_press_and_a_lost_answer_buy_one_number(
    phones: Phones, store: dict[str, bytes]
) -> None:
    price = await attested_price()
    tenant_id = await _ready(phones, store)
    wanted, key = phones.on_sale("BENGALURU"), _key()
    before = await balance_of(tenant_id)
    phones.next_buys = ["lost"]
    with pytest.raises(ProblemError) as unclear:
        await _buy(tenant_id, wanted, key=key)
    assert unclear.value.code == "engine_number_purchase_unconfirmed"
    assert await balance_of(tenant_id) == before

    finished = await _buy(tenant_id, wanted, key=key)
    assert (finished.e164, finished.first_period) == (f"+{wanted}", "charged")
    assert (await _buy(tenant_id, wanted, key=key)).replayed
    assert len(phones.bought) == 1, "read back, never bought twice"
    assert await balance_of(tenant_id) == before - price
    (kept,) = await _numbers(tenant_id)
    assert kept.monthly_rental_usd is None


@pytest.mark.parametrize(
    ("confirmed", "kept_rent"), [(None, None), ("INR", None), ("USD", Decimal("2.4"))]
)
async def test_plivos_rent_is_kept_as_dollars_only_once_confirmed_and_the_client_pays_our_price(
    phones: Phones,
    store: dict[str, bytes],
    monkeypatch: pytest.MonkeyPatch,
    confirmed: str | None,
    kept_rent: Decimal | None,
) -> None:
    """Plivo says 2.40 and names no unit for our account (D-1138)."""
    monkeypatch.setattr(get_settings(), "plivo_price_list_currency", confirmed)
    price = await attested_price()
    tenant_id = await _ready(phones, store)
    before = await balance_of(tenant_id)
    bought = await _buy(tenant_id, phones.on_sale("BENGALURU"))
    assert bought.client_inr_per_month == price
    assert await balance_of(tenant_id) == before - price
    (kept,) = await _numbers(tenant_id)
    assert (kept.monthly_rental_usd, kept.client_inr_per_month) == (kept_rent, price)


@pytest.mark.parametrize("how", ["refused", "gone", "pending"])
async def test_a_purchase_the_phone_company_does_not_complete_charges_nothing(
    phones: Phones, store: dict[str, bytes], how: str
) -> None:
    await attested_price()
    tenant_id = await _ready(phones, store)
    wanted, key = phones.on_sale("BENGALURU"), _key()
    before = await balance_of(tenant_id)
    phones.next_buys = [how]
    for _ in range(2):
        with pytest.raises(ProblemError) as refused:
            await _buy(tenant_id, wanted, key=key)
        assert refused.value.code == "engine_number_purchase_refused"
        _white_label([refused.value.detail, refused.value.remediation])
    assert await balance_of(tenant_id) == before and await _numbers(tenant_id) == []
    assert wanted not in phones.numbers, "one not switched on is given back"
    assert len(phones.bought) == 1


async def test_a_number_not_switched_on_is_never_recorded_even_when_it_cannot_be_given_back(
    phones: Phones, store: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.api.engine import carriers

    raised: list[tuple[str, str]] = []
    monkeypatch.setattr(
        carriers, "alert", lambda _s, code, **kw: raised.append((code, kw["given_back"]))
    )
    await attested_price()
    tenant_id = await _ready(phones, store)
    wanted, key = phones.on_sale("MUMBAI"), _key()
    phones.next_buys, phones.unrent_down = ["pending"], True
    for _ in range(2):
        with pytest.raises(ProblemError):
            await _buy(tenant_id, wanted, key=key)
    assert raised == [("number_rented_not_usable", "False")]
    assert await _numbers(tenant_id) == []


async def test_a_number_is_found_where_it_was_picked_when_a_whole_number_is_no_pattern(
    phones: Phones, store: dict[str, bytes]
) -> None:
    await attested_price()
    tenant_id = await _ready(phones, store)
    phones.pattern_max = 4
    wanted = phones.on_sale("MUMBAI")
    assert (await _buy(tenant_id, wanted)).e164 == f"+{wanted}"


async def test_another_clients_held_number_is_never_adopted(
    phones: Phones, store: dict[str, bytes]
) -> None:
    await attested_price()
    first = await _ready(phones, store)
    second = await _ready(phones, store)
    wanted = phones.on_sale("BENGALURU")
    phones.next_buys = ["lost"]
    first_key, second_key = _key(), _key()
    with pytest.raises(ProblemError):
        await _buy(first, wanted, key=first_key)

    before = await balance_of(second)
    with pytest.raises(ProblemError) as gone:
        await _buy(second, wanted, key=second_key)
    assert gone.value.code == "engine_number_unavailable"
    # Nor when this purchase had asked for it: it is in the other client's sub-account.
    async with tenant_session(second) as session:
        await session.execute(
            text("UPDATE engine_number_purchases SET status = 'renting', buy_sent_at = now()")
        )
    with pytest.raises(ProblemError) as theirs:
        await _buy(second, wanted, key=second_key)
    assert theirs.value.code == "engine_number_unavailable"
    assert await _numbers(second) == [] and await balance_of(second) == before
    assert (await _buy(first, wanted, key=first_key)).e164 == f"+{wanted}"


async def test_nothing_is_bought_before_approval_or_for_a_number_not_on_sale(
    phones: Phones, store: dict[str, bytes]
) -> None:
    await attested_price()
    tenant_id = await _client()
    await _filed(tenant_id, store)
    with pytest.raises(ProblemError) as early:
        await _buy(tenant_id, phones.on_sale("MUMBAI"))
    assert early.value.code == "business_details_not_approved"
    await _run_owed(tenant_id)
    phones.decide("accepted")
    await new_number_papers.check_papers(tenant_id, account="plivo")
    with pytest.raises(ProblemError) as gone:
        await _buy(tenant_id, "918099999999")
    assert gone.value.code == "engine_number_unavailable"
    assert phones.bought == []


async def test_an_unfinished_purchase_is_refused_once_the_papers_are_no_longer_accepted(
    phones: Phones, store: dict[str, bytes]
) -> None:
    await attested_price()
    tenant_id = await _ready(phones, store)
    wanted, key = phones.on_sale("MUMBAI"), _key()
    phones.search_down = True
    with pytest.raises(ProblemError) as unclear:
        await _buy(tenant_id, wanted, key=key)
    assert unclear.value.code == "engine_number_purchase_unconfirmed"
    phones.search_down = False
    phones.decide("suspended")
    await new_number_papers.check_papers(tenant_id, account="plivo")
    with pytest.raises(ProblemError) as refused:
        await _buy(tenant_id, wanted, key=key)
    assert refused.value.code == "business_details_not_approved"
    assert phones.bought == []


async def test_its_number_stays_the_clients_to_give_up_after_an_engine_switch(
    phones: Phones, store: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    await attested_price()
    tenant_id = await _ready(phones, store)
    bought = await _buy(tenant_id, phones.on_sale("MUMBAI"))
    monkeypatch.setattr(get_settings(), "engine", "fake")
    async with tenant_session(tenant_id) as session:
        assert await release_engine_number(session, tenant_id=tenant_id, number_id=bought.number_id)
    assert phones.numbers == {}


# --- told once, and whose turn it is ------------------------------------------------------------


async def test_an_approved_client_is_told_once_that_it_can_choose(
    phones: Phones, store: dict[str, bytes], mailbox: Mailbox
) -> None:
    await attested_price()
    tenant_id = await _ready(phones, store)
    assert await _run_owed(tenant_id) == ["notify_new_number=sent"]
    for status in ("suspended", "accepted"):
        phones.decide(status)
        await new_number_papers.check_papers(tenant_id, account="plivo")
    assert await _run_owed(tenant_id) == [], "told once"
    async with tenant_session(tenant_id) as session:
        journey = await read_journey(session, tenant_id=tenant_id)
    assert (journey.step, journey.turn) == ("number", "client")


async def test_without_a_price_the_number_is_the_operators_to_give(
    phones: Phones, store: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.api.campaigns import new_numbers

    async def unpriced(_session: Any) -> None:
        return None

    monkeypatch.setattr(new_numbers, "attested_price_inr", unpriced)
    tenant_id = await _ready(phones, store)
    assert await _run_owed(tenant_id) == []
    async with tenant_session(tenant_id) as session:
        journey = await read_journey(session, tenant_id=tenant_id)
        kyc = await read_kyc(session, tenant_id=tenant_id)
    assert (journey.step, journey.turn) == ("number", "operator") and kyc.is_verified


# --- the search --------------------------------------------------------------------------------


async def test_the_search_reads_every_page_and_finds_digits_by_prefix(phones: Phones) -> None:
    for _ in range(45):
        phones.sell("80", "BENGALURU")
    far = phones.sell("40", "HYDERABAD")
    phones.sell("44", "CHENNAI", restriction="country-address")
    own_loop = engine_named("pipecat")
    every = await own_loop.search_numbers(NumberSearch(most=200))
    few = await own_loop.search_numbers(NumberSearch())
    assert len(every) == 48, "the one under a restriction is not offered"
    assert len(few) == 20
    assert [int(one["offset"]) for one in phones.searched] == [0, 20, 40, 0]
    exact = await number_supply.search_numbers(
        own_loop, country="IN", pattern=far[2:], provider=None
    )
    assert [offer.e164 for offer in exact] == [f"+{far}"]


async def test_a_client_finds_a_number_by_digits_anywhere_in_it(phones: Phones) -> None:
    from apps.api.campaigns import own_numbers

    wanted = phones.on_sale("BENGALURU")
    ending = await own_numbers.search_available(city="Bengaluru", pattern=wanted[-6:])
    assert wanted in [n.number for n in ending.numbers]
    starting = await own_numbers.search_available(city=None, pattern="80")
    assert [n.number for n in starting.numbers].count(wanted) == 1
    with acting_on("fake"), pytest.raises(ProblemError):
        await own_numbers.available_cities()
