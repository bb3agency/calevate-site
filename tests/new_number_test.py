"""A client's way to its new phone number (D-1117): its papers, the phone company's answer, the
number in its own name, its callers, and the old number only after them.

The phone companies are stand-ins that answer what their pages describe and nothing else
(`number_papers_fakes`)."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
import pytest
from apps.api.billing import number_rental
from apps.api.billing.number_rental import covered_by_old_number, invoice_number_rental
from apps.api.campaigns import new_number_papers, new_numbers, number_accounts
from apps.api.campaigns.last_number import LAST_NUMBER_CODE, left_without, refuse_last_number
from apps.api.campaigns.number_pricing import AttestedNumberPrice
from apps.api.compliance.autodialer import (
    DECLARATION_TEXT_SHA256,
    DECLARATION_VERSION,
    record_declaration,
    tenant_rented_numbers,
)
from apps.api.compliance.processor_erasure import quotable_ref
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.engine.bolna import BolnaEngine
from apps.api.engine.carriers import PlivoCarrier, install_carrier, number_handle
from apps.api.engine.number_papers import (
    BolnaPapers,
    BusinessPapers,
    Paper,
    PlivoPapers,
    install_number_papers,
    number_papers,
    papers_account,
)
from apps.api.forwarding import service as forwarding
from apps.api.main import app
from apps.workers import new_numbers as jobs
from calevate_shared.engine import AvailableNumber, NumberSpec, ProvisionedNumber
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from tests.conftest import verify_kyc_and_pledge_for_tests
from tests.decision_notices_test import Mailbox
from tests.engine_switch_test import Account, NamedEngine, _number_on, _select
from tests.engine_switch_test import account as account
from tests.engine_switch_test import engines as engines
from tests.number_accounts_test import _e164, _headers, _hold
from tests.number_papers_fakes import PLIVO_AUTH, BolnaCompliance, PlivoAccount, parts
from tests.plivo_subaccount_fakes import SubaccountRoutes

pytestmark = [pytest.mark.rls, pytest.mark.asyncio]

PDF = b"%PDF-1.7 a certificate"
NAME = "Walk Traders Private Limited"
BOARD = "/v1/admin/new-numbers"


def _http(headers: dict[str, str] | None = None) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers=headers)


class PlivoWithSubaccounts(SubaccountRoutes, PlivoAccount):
    """Our Plivo account as a reseller's (D-1126): each client's papers filed for, and its
    numbers bought into, its own sub-account."""

    def __init__(self) -> None:
        PlivoAccount.__init__(self)
        self._init_subaccounts()

    def answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix(f"/v1/Account/{PLIVO_AUTH}")
        if (routed := self.route(request, path)) is not None:
            return routed
        posted = request.method == "POST"
        if posted and path == "/PhoneNumber/Compliance/":
            owner = json.loads(parts(request)["data"][1]).get("subaccount")
            if owner is not None and owner not in self.subaccounts:
                return httpx.Response(
                    404, json={"error": f"There is no subaccount with auth_id {owner}"}
                )
            before = set(self.applications)
            answered = PlivoAccount.answer(self, request)
            for ref in set(self.applications) - before:
                self.applications[ref]["subaccount"] = owner
            return answered
        if posted and path == "/PhoneNumber/Compliance/Link/":
            for wanted in json.loads(request.content)["numbers"]:
                number = wanted["number"].removeprefix("+")
                refused = self.link_refusal(number, wanted["compliance_application_id"])
                if refused is not None:
                    report = [{"number": wanted["number"], "status": "failed", "remarks": refused}]
                    return httpx.Response(200, json={"total_count": 1, "report": report})
        elif posted and path.startswith("/PhoneNumber/") and "Compliance" not in path:
            number, body = path.split("/")[2], json.loads(request.content)
            if (refused := self.rent_into(number, body)) is not None:
                return refused
            answered = PlivoAccount.answer(self, request)
            if answered.status_code == 201:
                self.placed(number, body)
            return answered
        return PlivoAccount.answer(self, request)


@pytest.fixture
def plivo(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Our Plivo account, and a certificate store in memory."""
    there = PlivoWithSubaccounts()
    monkeypatch.setattr(get_settings(), "plivo_auth_id", PLIVO_AUTH)
    monkeypatch.setattr(get_settings(), "plivo_auth_token", "token")
    monkeypatch.setattr(get_settings(), "carrier", "plivo")
    install_carrier(PlivoCarrier(there.client()))
    yield there
    install_carrier(None)


@pytest.fixture(autouse=True)
def _only_this_tests_business(account: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    """The application check walks every business in the database, and ones other files left
    hold applications on accounts this file's stand-in engines do not answer for."""
    real_walk = jobs.resumed_walk

    def walk(name: str, tenants: Any, budget: Any) -> Any:
        return real_walk(name, [t for t in tenants if t == account.tenant_id], budget)

    monkeypatch.setattr(jobs, "resumed_walk", walk)


@pytest.fixture(autouse=True)
def store(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    from apps.workers import storage

    kept: dict[str, bytes] = {}

    async def put(*, key: str, data: bytes, content_type: str) -> str:
        kept[key] = data
        return key

    async def read(key: str) -> bytes | None:
        return kept.get(key)

    monkeypatch.setattr(storage, "store_kyc_document", put)
    monkeypatch.setattr(storage, "read_kb_object", read)
    return kept


async def _owner(account: Account) -> dict[str, str]:
    async with tenant_session(account.tenant_id) as session:
        user = await session.scalar(
            text("SELECT user_id FROM memberships WHERE tenant_id = :t AND role = 'owner'"),
            {"t": account.tenant_id},
        )
        slug = await session.scalar(
            text("SELECT slug FROM organizations WHERE id = :t"), {"t": account.tenant_id}
        )
    return {"Authorization": f"Bearer dev:client:{user}", "X-Org-Slug": str(slug)}


async def _old_only(account: Account, *, priced: bool = True) -> UUID:
    """The account as it is today: one number, on the platform being left, and nothing checked."""
    async with tenant_session(account.tenant_id) as session:
        await session.execute(text("DELETE FROM kyc_records"))
        await session.execute(text("DELETE FROM phone_numbers WHERE provider = 'pipecat'"))
        number = await session.scalar(
            text(
                "UPDATE phone_numbers SET engine_owned = true, client_inr_per_month = :inr, "
                "inbound_line_id = :line, agent_id = :agent RETURNING id"
            ),
            {
                "inr": Decimal("499") if priced else None,
                "line": account.line_id,
                "agent": account.agent_id,
            },
        )
        return UUID(str(number))


async def _verify(account: Account, *, certificate: str = "gst") -> None:
    """A verified business with one certificate on file, sealed as an upload seals it."""
    from apps.api.compliance.kyc_documents import (
        accept_upload,
        new_document_id,
        record_document,
        seal_document,
    )
    from apps.workers.storage import kyc_document_key, store_kyc_document

    await verify_kyc_and_pledge_for_tests(account.tenant_id)
    document = new_document_id()
    sealed = seal_document(tenant_id=account.tenant_id, document_id=document, data=PDF)
    key = kyc_document_key(tenant_id=account.tenant_id, document_id=document, suffix="pdf")
    await store_kyc_document(key=key, data=sealed.ciphertext, content_type="x")
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text(
                "UPDATE kyc_records SET legal_business_name = :name, gst_registered = true, "
                "gstin = '36ABCDE1234F1Z5', signatory_name = 'Asha Rao'"
            ),
            {"name": NAME},
        )
        user = await session.scalar(text("SELECT user_id FROM memberships LIMIT 1"))
        await record_document(
            session,
            tenant_id=account.tenant_id,
            document_id=document,
            slot="business",
            kind=certificate,
            object_key=key,
            accepted=accept_upload(filename="certificate.pdf", data=PDF),
            sealed=sealed,
            uploaded_by_user_id=UUID(str(user)),
        )


async def _confirm_numbers(account: Account) -> None:
    async with tenant_session(account.tenant_id) as session:
        await record_declaration(
            session,
            tenant_id=account.tenant_id,
            notified_on=date(2026, 10, 1),
            recorded_by=UUID(str(await session.scalar(text("SELECT user_id FROM memberships")))),
            attestation_version=DECLARATION_VERSION,
            attestation_sha256=DECLARATION_TEXT_SHA256,
            declared_clis=await tenant_rented_numbers(session),
        )


async def _journey(account: Account) -> new_numbers.Journey:
    async with tenant_session(account.tenant_id) as session:
        return await new_numbers.read_journey(session, tenant_id=account.tenant_id)


async def _on_board(http: AsyncClient, account: Account) -> dict[str, Any]:
    board = await http.get(BOARD, params={"engine": "pipecat", "limit": 500})
    assert board.status_code == 200, board.text
    rows = [c for c in board.json()["clients"] if c["tenant_id"] == str(account.tenant_id)]
    assert len(rows) == 1
    return dict(rows[0])


async def _send(http: AsyncClient, account: Account) -> Any:
    return await http.post(
        f"{BOARD}/{account.tenant_id}/application",
        json={"engine": "pipecat"},
        headers={"X-Confirm-Action": f"send_business_papers:{account.tenant_id}:pipecat"},
    )


def _sells(monkeypatch: pytest.MonkeyPatch, engine: NamedEngine, plivo: PlivoAccount) -> None:
    """`engine`'s numbers are bought on our Plivo account, as our own loop's are."""
    carrier = PlivoCarrier(plivo.client())

    async def buy(spec: NumberSpec) -> ProvisionedNumber:
        bought = await carrier.buy(spec)
        return bought.model_copy(update={"engine_number_ref": f"{engine.name}:{spec.e164}"})

    async def search(_query: Any) -> Sequence[AvailableNumber]:
        return await carrier.search(_query)

    monkeypatch.setattr(engine, "provision_number", buy)
    monkeypatch.setattr(engine, "search_numbers", search)
    monkeypatch.setattr(get_settings(), "number_resale_authorization", "VNO-1")


def _priced(monkeypatch: pytest.MonkeyPatch) -> None:
    async def price(_session: AsyncSession) -> AttestedNumberPrice:
        return AttestedNumberPrice(
            id=uuid.uuid4(),
            inr_per_month=Decimal("499"),
            source="test",
            attested_at=datetime.now(UTC),
        )

    monkeypatch.setattr(number_accounts, "attested_price_inr", price)


async def test_the_whole_way_from_no_papers_to_one_new_number(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoAccount,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old = await _old_only(account)
    _priced(monkeypatch)
    mailbox = Mailbox()
    monkeypatch.setattr(jobs, "get_transport", lambda _purpose=None: mailbox)
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET billing_email = 'accounts@example.com'")
        )
    async with _http(await _headers()) as ops, _http(await _owner(account)) as owner:
        # Nobody has asked this client for anything yet, so it has no task.
        assert (await owner.get("/v1/new-number")).json()["step"] == "not_started"
        row = await _on_board(ops, account)
        assert (row["step"], row["turn"], row["account"]) == ("business", "client", "plivo")
        assert [n["id"] for n in row["old_numbers"]] == [str(old)]

        told = await ops.post(
            f"{BOARD}/tell", json={"tenant_ids": [str(account.tenant_id)], "engine": "pipecat"}
        )
        assert told.json() == {"told": 1, "passed_over": 0}
        payload = {"tenant_id": str(account.tenant_id), "step": "business"}
        assert await jobs.notify_new_number({}, payload) == "sent"
        assert mailbox.sent[0]["subject"] == "Your business needs a new phone number"
        assert "keeps working" in mailbox.sent[0]["body"]
        assert (await owner.get("/v1/new-number")).json()["step"] == "business"

        await _verify(account)
        assert await jobs.notify_new_number({}, payload) == "superseded"
        row = await _on_board(ops, account)
        assert (row["step"], row["turn"], row["sends"]) == ("send", "operator", True)
        detail = (await ops.get(f"{BOARD}/{account.tenant_id}")).json()
        assert detail["legal_name"] == NAME
        assert [(w["certificate"], w["on_file"]) for w in detail["wanted"]] == [
            ("registration", False),
            ("gst", True),
        ]

        # The one press that sends documents out, confirmed and once.
        bare = await ops.post(
            f"{BOARD}/{account.tenant_id}/application", json={"engine": "pipecat"}
        )
        assert bare.status_code in (401, 403, 409, 422) and plivo.filed == []
        sent = await _send(ops, account)
        assert sent.status_code == 200, sent.text
        assert sent.json()["step"] == "approval"
        assert plivo.filed == [{"documents[0].file": ("certificate.pdf", PDF)}]
        again = await _send(ops, account)
        assert again.json()["type"].endswith("number_papers_not_sendable")
        assert len(plivo.filed) == 1
        assert (await owner.get("/v1/new-number")).json()["step"] == "waiting"

        # Nothing is rented in a name that has not been accepted.
        _sells(monkeypatch, engines["pipecat"], plivo)
        (offer,) = (await ops.get("/v1/admin/numbers/available?engine=pipecat")).json()
        wanted = {
            "e164": offer["e164"],
            "engine": "pipecat",
            "monthly_price_usd": offer["monthly_price_usd"],
            "direction": "both",
        }
        buy = {"X-Confirm-Action": f"buy_number:{account.tenant_id}"}
        path = f"/v1/admin/numbers/tenants/{account.tenant_id}/buy"
        early = await ops.post(path, json=wanted, headers=buy)
        assert early.json()["type"].endswith("number_application_not_accepted")
        assert plivo.numbers == {}

        plivo.decide("accepted")
        await jobs.check_number_applications({})
        assert (await _on_board(ops, account))["step"] == "number"
        bought = await ops.post(path, json=wanted, headers=buy)
        assert bought.status_code == 201, bought.text
        rented = plivo.numbers[offer["e164"][1:]]
        assert plivo.applications[rented["compliance_application_id"]]["name"] == NAME

        # It is confirmed before the switch, because from then on an unconfirmed one cannot call.
        seen = (await owner.get("/v1/new-number")).json()
        assert (seen["step"], seen["e164"]) == ("confirm", offer["e164"])
        await _confirm_numbers(account)
        assert (await _on_board(ops, account))["step"] == "switch"
        waiting = (await owner.get("/v1/new-number")).json()
        assert waiting["step"] == "waiting" and waiting["old_numbers"]

        # The old one cannot go while it is the only one that answers.
        release = f"{BOARD}/{account.tenant_id}/numbers/{old}/release"
        sure = {"X-Confirm-Action": f"release_number:{account.tenant_id}:{old}"}
        refused = await ops.post(release, headers=sure)
        assert refused.json()["type"].endswith(LAST_NUMBER_CODE)
        early_word = await owner.post("/v1/new-number/callers-told")
        assert early_word.json()["type"].endswith("new_number_not_there_yet")

        _select(monkeypatch, "pipecat")
        await account.move("pipecat")
        assert (await owner.get("/v1/new-number")).json()["step"] == "callers"
        assert (await owner.post("/v1/new-number/callers-told")).json()["step"] == "done"
        assert (await _on_board(ops, account))["step"] == "release"
        gone = await ops.post(release, headers=sure)
        assert gone.status_code == 200, gone.text
        assert gone.json()["step"] == "done"
    async with tenant_session(account.tenant_id) as session:
        left = (
            await session.execute(
                text("SELECT e164, replaces_number_id FROM phone_numbers WHERE released_at IS NULL")
            )
        ).all()
    assert [tuple(row) for row in left] == [(offer["e164"], old)]


async def test_a_lost_answer_is_finished_and_never_filed_twice(
    account: Account, engines: dict[str, NamedEngine], plivo: PlivoAccount
) -> None:
    await _old_only(account)
    await _verify(account)
    plivo.lose_next_answer = True
    async with _http(await _headers()) as ops:
        lost = await _send(ops, account)
        assert lost.status_code >= 500
        row = await _on_board(ops, account)
        assert (row["step"], row["application"]["status"]) == ("approval", "sending")
        # The press may still be sending it, so the walk does not read it as never arrived.
        held, plivo.applications = plivo.applications, {}
        await jobs.check_number_applications({})
        row = await _on_board(ops, account)
        assert row["application"]["status"] == "sending"
        plivo.applications = held
        found = await ops.post(f"{BOARD}/{account.tenant_id}/application/check")
        assert found.json()["application"]["status"] == "submitted"
        assert found.json()["application"]["reference"] in plivo.applications
    assert len(plivo.applications) == 1


async def test_a_reading_begun_before_the_answer_never_replaces_it(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoAccount,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The quarter-hourly reading meets a filing on its way: what it did not find yet is not an
    application that is gone, and what it read is older than the answer that came meanwhile."""
    await _old_only(account)
    await _verify(account)
    async with _http(await _headers()) as ops:
        await _send(ops, account)
        filed = (await _journey(account)).application
        assert filed is not None and filed.ref is not None

        async def as_sent(minutes: int) -> None:
            async with tenant_session(account.tenant_id) as session:
                await session.execute(
                    text(
                        "UPDATE number_applications SET status = 'sending', vendor_ref = NULL, "
                        "sent_at = now() - make_interval(mins => :m)"
                    ),
                    {"m": minutes},
                )

        async def answer_lands_first(*_a: Any, **_kw: Any) -> None:
            async with tenant_session(account.tenant_id) as session:
                await session.execute(
                    text("UPDATE number_applications SET status = 'submitted', vendor_ref = :r"),
                    {"r": filed.ref},
                )

        async def not_there(*_a: Any, **_kw: Any) -> None:
            return None

        with monkeypatch.context() as patched:
            patched.setattr(PlivoPapers, "find", not_there)
            await as_sent(0)
            assert await new_number_papers.check_papers(account.tenant_id, account="plivo") is None
            now = (await _journey(account)).application
            assert now is not None and now.status == "sending"

            patched.setattr(PlivoPapers, "find", answer_lands_first)
            await as_sent(30)
            assert await new_number_papers.check_papers(account.tenant_id, account="plivo") is None
            now = (await _journey(account)).application
            assert now is not None and (now.status, now.ref) == ("submitted", filed.ref)

            # It never arrived: it may be sent again.
            patched.setattr(PlivoPapers, "find", not_there)
            await as_sent(30)
            gone = await new_number_papers.check_papers(account.tenant_id, account="plivo")
            assert gone is not None and gone.status == "expired"


async def test_a_rejection_asks_the_client_for_the_paper_and_corrects_the_same_application(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoAccount,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _old_only(account)
    await _verify(account)
    alarms: list[str] = []

    def alarm(_stage: str, code: str, **context: str) -> None:
        if context.get("tenant_id") == str(account.tenant_id):
            alarms.append(code)

    monkeypatch.setattr(jobs, "alert", alarm)
    async with _http(await _headers()) as ops, _http(await _owner(account)) as owner:
        await _send(ops, account)
        plivo.decide("rejected", "Plivo needs your registration certificate")
        await jobs.check_number_applications({})
        assert alarms == ["number_application_turned_down"]
        row = await _on_board(ops, account)
        assert (row["step"], row["application"]["reason"]) == (
            "fix",
            "Plivo needs your registration certificate",
        )
        # Nobody asked, so nothing more is taken from a verified business.
        early = await _upload(owner, "incorporation")
        assert early.json()["type"].endswith("new_number_certificate_not_asked")

        one = {"tenant_ids": [str(account.tenant_id)], "certificate": "registration"}
        await ops.post(f"{BOARD}/tell", json={**one, "note": "The one from the ministry."})
        seen = (await owner.get("/v1/new-number")).json()
        assert (seen["step"], seen["certificate"], seen["note"]) == (
            "certificate",
            "registration",
            "The one from the ministry.",
        )
        # The phone company's own words, which name it, never reach the client (D-679).
        assert "Plivo" not in str(seen)
        wrong = await _upload(owner, "gst")
        assert wrong.json()["type"].endswith("new_number_other_certificate")
        taken = await _upload(owner, "incorporation")
        assert taken.status_code == 201, taken.text

        row = await _on_board(ops, account)
        assert (row["step"], row["certificate_came"]) == ("fix", True)
        resent = await _send(ops, account)
        assert resent.json()["step"] == "approval", resent.text
    assert len(plivo.applications) == 1
    assert sorted(plivo.filed[-1]) == ["documents[0].file", "documents[1].file"]


async def _upload(owner: AsyncClient, kind: str) -> Any:
    return await owner.post(
        "/v1/compliance/kyc/documents",
        data={"slot": "business_second", "kind": kind},
        files={"file": ("second.pdf", PDF, "application/pdf")},
    )


async def test_a_lapsed_application_is_replaced_and_a_suspended_one_is_not(
    account: Account, engines: dict[str, NamedEngine], plivo: PlivoAccount
) -> None:
    await _old_only(account)
    await _verify(account)
    async with _http(await _headers()) as ops:
        await _send(ops, account)
        plivo.decide("suspended")
        await ops.post(f"{BOARD}/{account.tenant_id}/application/check")
        assert (await _send(ops, account)).json()["type"].endswith("number_papers_not_sendable")
        plivo.decide("expired")
        await ops.post(f"{BOARD}/{account.tenant_id}/application/check")
        renewed = await _send(ops, account)
        assert renewed.json()["application"]["status"] == "submitted"
    assert len({row["alias"] for row in plivo.applications.values()}) == 2


async def test_plivos_word_that_an_application_changed_reads_that_client_at_once(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoAccount,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The quarter-hourly walk reads an accepted application once a day; Plivo's callback names
    the application in the address we gave it, and that client is read at once."""
    alarms: list[str] = []
    monkeypatch.setattr(jobs, "alert", lambda _stage, code, **_kw: alarms.append(code))
    monkeypatch.setattr(get_settings(), "webhook_base_url", "https://hooks.example.test")
    await _old_only(account)
    await _verify(account)
    async with _http(await _headers()) as ops:
        await _send(ops, account)
        (filed,) = plivo.applications.values()
        told = urlsplit(filed["callback_url"])
        marker = parse_qs(told.query)["application"][0]
        assert told.path.endswith("/plivo/papers") and marker == filed["alias"]
        assert new_number_papers.marked_tenant(marker) == account.tenant_id

        plivo.decide("accepted")
        await jobs.check_number_applications({})
        plivo.decide("suspended")
        walked = json.loads(await jobs.check_number_applications({}))
        assert walked["read"] == 0
        assert (await _on_board(ops, account))["application"]["status"] == "accepted"

        now = json.loads(await jobs.check_number_application_now({}, {"application": marker}))
        assert (now["read"], now["moved"]) == (1, 1)
        assert (await _on_board(ops, account))["application"]["status"] == "suspended"
        assert alarms == ["number_application_turned_down"]
        # Not one of ours: every application due is read, as the walk reads them.
        anyone = await jobs.check_number_application_now({}, {"application": "x-1"})
        assert json.loads(anyone)["read"] == 0


async def test_only_an_alias_of_ours_names_a_client() -> None:
    tenant = uuid.uuid4()
    assert new_number_papers.marked_tenant(f"calevate-{tenant}-3") == tenant
    for other in ("", f"calevate-{tenant}", f"other-{tenant}-1", "calevate-nope-1"):
        assert new_number_papers.marked_tenant(other) is None


async def test_what_plivo_newly_asks_for_is_said_and_nothing_is_filed(
    account: Account, engines: dict[str, NamedEngine], plivo: PlivoAccount
) -> None:
    await _old_only(account)
    await _verify(account)
    plivo.also_wants = [
        {"document_type_id": "x", "name": "Letter of Authorisation", "proof_required": True}
    ]
    async with _http(await _headers()) as ops:
        refused = await _send(ops, account)
        assert refused.json()["type"].endswith("number_papers_refused")
        assert "Letter of Authorisation" in refused.json()["detail"]
        # Back where it was, and recorded by hand instead.
        plivo.also_wants = []
        assert (await _on_board(ops, account))["step"] == "send"
        path = f"{BOARD}/{account.tenant_id}/application"
        blind = await ops.put(path, json={"engine": "pipecat", "status": "accepted"})
        assert blind.json()["type"].endswith("number_papers_reference_needed")
        by_hand = await ops.put(
            path, json={"engine": "pipecat", "status": "accepted", "reference": "a1b2"}
        )
        assert (by_hand.json()["step"], by_hand.json()["application"]["by_hand"]) == (
            "number",
            True,
        )


async def test_a_number_we_hold_is_put_in_the_clients_name_when_given(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoAccount,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _old_only(account)
    await _verify(account)
    number = _e164()
    plivo.numbers[number[1:]] = {"number": number[1:], "voice_enabled": True}
    _hold(monkeypatch, engines["pipecat"], number)
    give = {"X-Confirm-Action": f"provision_number:{account.tenant_id}"}
    async with _http(await _headers()) as ops:
        await _send(ops, account)
        plivo.decide("accepted")
        await ops.post(f"{BOARD}/{account.tenant_id}/application/check")
        given = await ops.post(
            f"/v1/admin/tenants/{account.tenant_id}/numbers",
            json={
                "e164": number,
                "series": "standard",
                "provider": "pipecat",
                "direction": "both",
            },
            headers=give,
        )
        assert given.status_code == 201, given.text
        assert (await _on_board(ops, account))["in_own_name"] is True
    assert plivo.numbers[number[1:]]["compliance_application_id"] in plivo.applications


async def test_a_number_given_before_its_papers_is_put_in_its_name_once_they_are_accepted(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoAccount,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _old_only(account)
    await _verify(account)
    number = _e164()
    _hold(monkeypatch, engines["pipecat"], number)
    async with tenant_session(account.tenant_id) as session:
        await number_accounts.record_held_number(
            session,
            tenant_id=account.tenant_id,
            provider="pipecat",
            e164=number,
            series="standard",
            direction="inbound",
            agent_id=None,
            purpose=None,
        )
    async with _http(await _headers()) as ops:
        row = await _on_board(ops, account)
        assert (row["step"], row["can_send"], row["in_own_name"]) == ("switch", True, False)
        await _send(ops, account)
        plivo.decide("accepted")
        # Plivo does not hold it: nothing is called the client's own, and the next reading tries.
        check = f"{BOARD}/{account.tenant_id}/application/check"
        failed = await ops.post(check)
        assert failed.json()["type"].endswith("number_papers_refused")
        assert (await _on_board(ops, account))["in_own_name"] is False
        plivo.numbers[number[1:]] = {"number": number[1:], "voice_enabled": True}
        assert (await ops.post(check)).json()["in_own_name"] is True
    assert plivo.numbers[number[1:]]["compliance_application_id"] in plivo.applications


async def test_a_number_another_carrier_holds_does_not_stop_the_papers_being_accepted(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoAccount,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A client's number stays on the carrier that rents it when the carrier setting changes.
    Plivo cannot link Exotel's number, and refusing over it left the application unaccepted here
    for good, so the client could never be given a number on Plivo."""
    await _old_only(account)
    await _verify(account)
    elsewhere = _e164()
    handle = number_handle("exotel", f"SID{uuid.uuid4().hex[:8]}")

    async def listed() -> list[ProvisionedNumber]:
        return [ProvisionedNumber(e164=elsewhere, provider="exotel", engine_number_ref=handle)]

    async def give() -> None:
        async with tenant_session(account.tenant_id) as session:
            await number_accounts.record_held_number(
                session,
                tenant_id=account.tenant_id,
                provider="pipecat",
                e164=elsewhere,
                series="standard",
                direction="inbound",
                agent_id=None,
                purpose=None,
            )

    monkeypatch.setattr(engines["pipecat"], "list_engine_numbers", listed)
    await give()
    async with _http(await _headers()) as ops:
        await _send(ops, account)
        plivo.decide("accepted")
        checked = await ops.post(f"{BOARD}/{account.tenant_id}/application/check")
        assert checked.status_code == 200, checked.text
        assert checked.json()["application"]["status"] == "accepted"
    # Nor does it stop the number being recorded once the papers are accepted.
    async with tenant_session(account.tenant_id) as session:
        await session.execute(text("DELETE FROM phone_numbers WHERE e164 = :e"), {"e": elsewhere})
    await give()


async def test_one_rent_is_paid_while_a_client_has_both_numbers(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    old = await _old_only(account)
    _priced(monkeypatch)
    new = _e164()
    _hold(monkeypatch, engines["pipecat"], new)
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE phone_numbers SET created_at = '2026-11-20 06:00+00' WHERE id = :id"),
            {"id": old},
        )
        given = (
            await number_accounts.record_held_number(
                session,
                tenant_id=account.tenant_id,
                provider="pipecat",
                e164=new,
                series="standard",
                direction="both",
                agent_id=None,
                purpose=None,
            )
        ).number_id
        charged = await session.scalar(
            text("SELECT count(*) FROM credit_ledger WHERE meta->>'number_id' = :id"),
            {"id": str(given)},
        )
        assert charged == 0
        covered = [
            await covered_by_old_number(session, number_id=given, period_start=day)
            for day in (date(2026, 12, 5), date(2027, 3, 5))
        ]
        assert covered == [True, True]
        # Given up on 22 Dec, inside the month paid from 20 Dec to 20 Jan.
        assert await invoice_number_rental(
            session,
            tenant_id=account.tenant_id,
            number_id=old,
            period_start=date(2026, 12, 20),
            inr_per_month=Decimal("499"),
        )
        await session.execute(
            text("UPDATE phone_numbers SET released_at = '2026-12-22 06:00+00' WHERE id = :id"),
            {"id": old},
        )
        after = [
            await covered_by_old_number(session, number_id=given, period_start=day)
            for day in (date(2027, 1, 5), date(2027, 1, 19), date(2027, 1, 20), date(2027, 2, 5))
        ]
    assert after == [True, True, False, False]


async def test_an_old_number_given_up_on_its_renewal_day_before_it_renewed_covers_nothing_more(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its month from 20 Nov was paid. It was given up at 01:00 IST on 20 Dec, before that day's
    renewal collected the month from 20 Dec, so that month was paid by nobody and cannot cover
    the new number's rent from 5 Jan."""
    old = await _old_only(account)
    _priced(monkeypatch)
    new = _e164()
    _hold(monkeypatch, engines["pipecat"], new)
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE phone_numbers SET created_at = '2026-11-20 06:00+00' WHERE id = :id"),
            {"id": old},
        )
        given = (
            await number_accounts.record_held_number(
                session,
                tenant_id=account.tenant_id,
                provider="pipecat",
                e164=new,
                series="standard",
                direction="both",
                agent_id=None,
                purpose=None,
            )
        ).number_id
        assert await invoice_number_rental(
            session,
            tenant_id=account.tenant_id,
            number_id=old,
            period_start=date(2026, 11, 20),
            inr_per_month=Decimal("499"),
        )
        await session.execute(
            text("UPDATE phone_numbers SET released_at = '2026-12-19 19:30+00' WHERE id = :id"),
            {"id": old},
        )
        covered = [
            await covered_by_old_number(session, number_id=given, period_start=day)
            for day in (date(2026, 12, 5), date(2027, 1, 5))
        ]
    assert covered == [True, False]


async def test_rent_already_paid_for_the_old_number_still_counts_once_its_platform_is_gone(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The day an engine's key is removed every client holding both numbers is asked for rent.
    The old number's month, 20 Nov to 20 Dec, was paid, so the new one's from 5 Dec is not owed
    on top of it; the next one is."""
    old = await _old_only(account)
    _priced(monkeypatch)
    new = _e164()
    _hold(monkeypatch, engines["pipecat"], new)
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE phone_numbers SET created_at = '2026-11-20 06:00+00' WHERE id = :id"),
            {"id": old},
        )
        given = (
            await number_accounts.record_held_number(
                session,
                tenant_id=account.tenant_id,
                provider="pipecat",
                e164=new,
                series="standard",
                direction="both",
                agent_id=None,
                purpose=None,
            )
        ).number_id
        assert await invoice_number_rental(
            session,
            tenant_id=account.tenant_id,
            number_id=old,
            period_start=date(2026, 11, 20),
            inr_per_month=Decimal("500"),
        )
        monkeypatch.setattr(number_rental, "number_holder_in_reach", lambda _provider: False)
        owed_nothing = [
            await covered_by_old_number(session, number_id=given, period_start=day)
            for day in (date(2026, 11, 1), date(2026, 12, 5), date(2027, 1, 5))
        ]
    assert owed_nothing == [False, True, False]


async def test_an_old_number_given_up_after_its_platform_went_covers_no_unpaid_month(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The old number's month from 20 Nov was paid; the one from 20 Dec was not, because its
    platform was already out of reach. Giving it up on 2 Jan must not make that unpaid month
    cover the new number's rent from 5 Jan."""
    old = await _old_only(account)
    _priced(monkeypatch)
    new = _e164()
    _hold(monkeypatch, engines["pipecat"], new)
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE phone_numbers SET created_at = '2026-11-20 06:00+00' WHERE id = :id"),
            {"id": old},
        )
        given = (
            await number_accounts.record_held_number(
                session,
                tenant_id=account.tenant_id,
                provider="pipecat",
                e164=new,
                series="standard",
                direction="both",
                agent_id=None,
                purpose=None,
            )
        ).number_id
        assert await invoice_number_rental(
            session,
            tenant_id=account.tenant_id,
            number_id=old,
            period_start=date(2026, 11, 20),
            inr_per_month=Decimal("500"),
        )
        monkeypatch.setattr(number_rental, "number_holder_in_reach", lambda _provider: False)
        await session.execute(
            text("UPDATE phone_numbers SET released_at = '2027-01-02 06:00+00' WHERE id = :id"),
            {"id": old},
        )
        covered = [
            await covered_by_old_number(session, number_id=given, period_start=day)
            for day in (date(2026, 12, 5), date(2027, 1, 5))
        ]
    assert covered == [True, False]


async def test_callers_are_not_told_while_an_own_line_still_rings_the_old_number(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    old = await _old_only(account)
    new = _e164()
    _hold(monkeypatch, engines["pipecat"], new)
    async with tenant_session(account.tenant_id) as session:
        given = (
            await number_accounts.record_held_number(
                session,
                tenant_id=account.tenant_id,
                provider="pipecat",
                e164=new,
                series="standard",
                direction="inbound",
                agent_id=None,
                purpose=None,
            )
        ).number_id
        user = await session.scalar(text("SELECT user_id FROM memberships LIMIT 1"))
        await session.execute(
            text(
                "INSERT INTO forwarded_lines (id, tenant_id, e164, line_kind, carrier, mode, "
                "ring_seconds, calevate_number_id, status, attested_by, attested_at) VALUES "
                "(:id, :t, :e, 'mobile', 'airtel', 'all_calls', 0, :old, 'working', :u, now())"
            ),
            {
                "id": uuid.uuid4(),
                "t": account.tenant_id,
                "e": f"+9198{uuid.uuid4().int % 10**8:08d}",
                "old": old,
                "u": user,
            },
        )
    await number_accounts.put_on_first_line(
        tenant_id=account.tenant_id, number_id=given, engine="pipecat", direction="inbound"
    )
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    async with tenant_session(account.tenant_id) as session:
        # A line added now goes to the number that answers now.
        assert (await forwarding.calevate_numbers(session))[0].id == given
    async with _http(await _owner(account)) as owner:
        (line,) = (await owner.get("/v1/new-number")).json()["forwarded"]
        assert line["reaches_new"] is False
        refused = await owner.post("/v1/new-number/callers-told")
        assert refused.json()["type"].endswith("new_number_still_forwards")
        async with tenant_session(account.tenant_id) as session:
            await session.execute(
                text("UPDATE forwarded_lines SET calevate_number_id = :n"), {"n": given}
            )
        assert (await owner.post("/v1/new-number/callers-told")).json()["step"] == "done"


async def test_no_way_of_giving_a_number_up_leaves_callers_with_nobody(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One rule behind every button; an operator goes past it with its own confirmation, a client
    does not."""
    old = await _old_only(account)
    async with _http(await _headers()) as ops:
        path = f"/v1/admin/numbers/tenants/{account.tenant_id}/{old}/release"
        for keep in ("false", "true"):
            refused = await ops.post(
                f"{path}?keep={keep}",
                headers={"X-Confirm-Action": f"release_number:{account.tenant_id}:{old}"},
            )
            assert refused.json()["type"].endswith(LAST_NUMBER_CODE)
        # A second number that answers here: either may go, not both.
        await _number_on(account, "bolna", line=True)
        async with tenant_session(account.tenant_id) as session:
            both = set((await session.scalars(text("SELECT id FROM phone_numbers"))).all())
            assert len(both) == 2
            for one in both:
                assert not await left_without(session, tenant_id=account.tenant_id, giving_up={one})
            assert await left_without(session, tenant_id=account.tenant_id, giving_up=both)
            await session.execute(text("DELETE FROM phone_numbers WHERE id <> :old"), {"old": old})
        knowing = {"X-Confirm-Action": f"give_up_last_number:{account.tenant_id}:{old}"}
        assert (await ops.post(path, headers=knowing)).status_code == 204


async def test_two_numbers_given_up_at_once_do_not_leave_callers_with_nobody(
    account: Account, engines: dict[str, NamedEngine]
) -> None:
    """Each is refused while it is the last: asked side by side, neither is, so the second waits
    for what the first did."""
    old = await _old_only(account)
    await _number_on(account, "bolna", line=True)
    async with tenant_session(account.tenant_id) as first:
        other = await first.scalar(
            text("SELECT id FROM phone_numbers WHERE id <> :old"), {"old": old}
        )
        await refuse_last_number(first, tenant_id=account.tenant_id, number_id=old, knowingly=False)

        async def second() -> None:
            async with tenant_session(account.tenant_id) as session:
                await refuse_last_number(
                    session, tenant_id=account.tenant_id, number_id=other, knowingly=False
                )

        waiting = asyncio.create_task(second())
        await asyncio.sleep(0.5)
        await first.execute(
            text("UPDATE phone_numbers SET released_at = now() WHERE id = :old"), {"old": old}
        )
    with pytest.raises(ProblemError) as refused:
        await waiting
    assert refused.value.code == LAST_NUMBER_CODE


async def test_a_clients_word_is_about_the_number_it_had_then(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A business moved once and is moved again: the first "my callers have it" does not give up
    the number they ring now."""
    _select(monkeypatch, "pipecat")
    await account.move("pipecat")
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE phone_numbers SET inbound_line_id = :l, agent_id = :a"),
            {"l": account.line_id, "a": account.agent_id},
        )
        old = set(
            await session.scalars(text("SELECT id FROM phone_numbers WHERE provider = 'bolna'"))
        )
        await new_numbers.start(session, tenant_id=account.tenant_id, engine="pipecat")
        for said, alone in (("now() - interval '1 day'", True), ("now()", False)):
            await session.execute(text(f"UPDATE new_number_tasks SET callers_told_at = {said}"))
            assert alone == await left_without(session, tenant_id=account.tenant_id, giving_up=old)


async def test_one_press_writes_only_to_the_clients_named_and_whose_turn_it_is(
    account: Account, engines: dict[str, NamedEngine]
) -> None:
    await _old_only(account)
    async with _http(await _headers()) as ops:
        noted = await ops.post(
            f"{BOARD}/tell",
            json={"tenant_ids": [str(account.tenant_id), str(uuid.uuid4())], "note": "hello"},
        )
        assert noted.json()["type"].endswith("new_number_tell_one")
        absent = await ops.post(f"{BOARD}/tell", json={"tenant_ids": [str(uuid.uuid4())]})
        assert absent.status_code == 404
        await _verify(account)
        ours = await ops.post(
            f"{BOARD}/tell", json={"tenant_ids": [str(account.tenant_id)], "engine": "pipecat"}
        )
        assert ours.json()["type"].endswith("new_number_not_the_clients_turn")
    async with tenant_session(account.tenant_id) as session:
        queued = await session.scalar(
            text(
                "SELECT count(*) FROM outbox_messages WHERE job = 'notify_new_number' "
                "AND payload->>'tenant_id' = :t"
            ),
            {"t": str(account.tenant_id)},
        )
    assert queued == 0


async def test_writing_to_the_whole_list_leaves_a_client_on_the_platform_chosen_for_it(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    await _old_only(account)
    monkeypatch.setattr(
        new_numbers, "next_engine", lambda *wanted: next(filter(None, wanted), None)
    )
    async with tenant_session(account.tenant_id) as session:
        await new_numbers.start(session, tenant_id=account.tenant_id, engine="pipecat")
    async with _http(await _headers()) as ops:
        told = await ops.post(
            f"{BOARD}/tell", json={"tenant_ids": [str(account.tenant_id)], "engine": "bolna"}
        )
        assert told.status_code == 200, told.text
    async with tenant_session(account.tenant_id) as session:
        task = await new_numbers.read_task(session, tenant_id=account.tenant_id)
    assert task is not None and task.engine == "pipecat"


async def test_a_client_is_planned_elsewhere_only_while_nothing_is_filed(
    account: Account,
    engines: dict[str, NamedEngine],
    plivo: PlivoAccount,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _old_only(account)
    await _verify(account)
    monkeypatch.setattr(
        new_numbers, "next_engine", lambda *wanted: next(filter(None, wanted), None)
    )
    monkeypatch.setattr(new_numbers, "engine_choice", lambda name: name)
    address = f"{BOARD}/{account.tenant_id}/engine"
    async with _http(await _headers()) as ops:
        # Nothing was chosen for it yet, so there is nothing to change.
        early = await ops.put(address, json={"engine": "pipecat"})
        assert early.json()["type"].endswith("new_number_already_under_way")
        async with tenant_session(account.tenant_id) as session:
            await new_numbers.start(session, tenant_id=account.tenant_id, engine="bolna")
            # Its old number is on Bolna, which would read as the new one there.
            await session.execute(text("DELETE FROM phone_numbers"))
        moved = await ops.put(address, json={"engine": "pipecat"})
        assert moved.status_code == 200, moved.text
        assert (moved.json()["engine"], moved.json()["can_change_engine"]) == ("pipecat", True)
        assert (await _send(ops, account)).status_code == 200
        late = await ops.put(address, json={"engine": "bolna"})
        assert late.json()["type"].endswith("new_number_already_under_way")


async def test_another_clients_session_sees_none_of_it(
    account: Account, engines: dict[str, NamedEngine], plivo: PlivoAccount
) -> None:
    await _old_only(account)
    await _verify(account)
    async with _http(await _headers()) as ops:
        await _send(ops, account)
    for tenant_id, rows in ((account.tenant_id, (1, 1)), (uuid.uuid4(), (0, 0))):
        async with tenant_session(tenant_id) as session:
            seen = (
                await session.execute(
                    text(
                        "SELECT (SELECT count(*) FROM number_applications), "
                        "(SELECT count(*) FROM new_number_tasks)"
                    )
                )
            ).one()
        assert tuple(seen) == rows


async def test_the_whatsapp_message_waits_for_the_approved_template(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    await _old_only(account)
    mailbox = Mailbox()
    monkeypatch.setattr(jobs, "get_transport", lambda _purpose=None: mailbox)
    sent: list[Any] = []

    class Phone:
        async def send(self, message: Any) -> Any:
            sent.append(message)
            return SimpleNamespace(delivered=True)

    async def agreed(_session: Any, _tenant_id: UUID) -> Any:
        return SimpleNamespace(to_e164="+919800000001", opt_in_at=datetime.now(UTC))

    monkeypatch.setattr(jobs, "get_whatsapp_transport", Phone)
    monkeypatch.setattr(jobs, "resolve_destination", agreed)
    monkeypatch.setattr(get_settings(), "whatsapp_enabled", True)
    async with tenant_session(account.tenant_id) as session:
        await session.execute(text("UPDATE organizations SET billing_email = 'a@example.com'"))
        await new_numbers.tell_client(session, tenant_id=account.tenant_id, engine="pipecat")
    payload = {"tenant_id": str(account.tenant_id), "step": "business"}
    assert await jobs.notify_new_number({}, payload) == "sent" and sent == []
    monkeypatch.setattr(get_settings(), "whatsapp_template_new_number", "approved_v1")
    assert await jobs.notify_new_number({}, payload) == "sent"
    assert sent[0].template == "approved_v1" and sent[0].variables[1] == "Verify your business"
    assert "+91" not in "".join(sent[0].variables)


# --- Bolna's own numbers ---------------------------------------------------------------------


def _bolna(there: BolnaCompliance) -> BolnaPapers:
    return BolnaPapers(BolnaEngine(client=there.client()))


def _business(*papers: Paper, name: str = NAME, owner: str = "Asha Rao") -> BusinessPapers:
    return BusinessPapers(legal_name=name, owner_name=owner, gstin="36ABCDE1234F1Z5", papers=papers)


CIN = Paper("incorporation", "cin.pdf", "application/pdf", PDF)
GST = Paper("gst", "gst.pdf", "application/pdf", PDF)


async def test_bolna_is_sent_both_certificates_and_the_application_is_found_by_gst_number() -> None:
    there = BolnaCompliance()
    desk = _bolna(there)
    business = _business(CIN, GST)
    assert [(w.certificate, w.must) for w in await desk.wanted()] == [
        ("registration", True),
        ("gst", True),
    ]
    state = await desk.send(business, marker="m", rejected_ref=None)
    assert state.status == "submitted" and state.ref in there.rows
    assert there.filed[0]["first_name"][1] == b"Asha" and there.filed[0]["last_name"][1] == b"Rao"
    there.decide("rejected", "Unclear file")
    assert (await desk.read(str(state.ref))).note == "Unclear file"  # type: ignore[union-attr]
    # "Please delete the previous application and submit again."
    again = await desk.send(business, marker="m", rejected_ref=state.ref)
    assert again.ref != state.ref and len(there.rows) == 1
    assert await desk.read(str(state.ref)) is None


@pytest.mark.parametrize(
    ("business", "says"),
    [
        (_business(GST), "registered company"),
        (_business(Paper("udyam", "u.pdf", "application/pdf", PDF), GST), "registered company"),
        (_business(CIN, Paper("gst", "g.png", "image/png", b"\x89PNG")), "PDF"),
        (_business(CIN, GST, name="A" * 51), "50 characters"),
        (_business(CIN, GST, owner="Asha"), "first and last name"),
    ],
)
async def test_bolna_is_not_sent_what_its_page_says_it_refuses(
    business: BusinessPapers, says: str
) -> None:
    there = BolnaCompliance()
    with pytest.raises(ProblemError) as refused:
        await _bolna(there).send(business, marker="m", rejected_ref=None)
    assert refused.value.code == "number_papers_refused" and says in str(refused.value.detail)
    assert there.filed == []


async def test_documents_go_where_the_number_is_rented(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    for company, goes_to in (("plivo", "bolna"), ("exotel", "exotel"), ("trunk", "other")):
        monkeypatch.setattr(settings, "bolna_telephony_provider", company)
        assert papers_account("bolna") == goes_to
    for carrier in ("plivo", "exotel"):
        monkeypatch.setattr(settings, "carrier", carrier)
        assert papers_account("pipecat") == carrier
    # No request of Exotel's takes a client's documents, so a person files and records.
    assert number_papers("exotel") is None and number_papers("other") is None


async def test_exotel_is_recorded_by_hand_and_then_a_number_is_given(
    account: Account, engines: dict[str, NamedEngine], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "carrier", "exotel")
    await _old_only(account)
    await _verify(account)
    async with _http(await _headers()) as ops:
        row = await _on_board(ops, account)
        assert (row["step"], row["sends"], row["account_label"]) == ("send", False, "Exotel")
        refused = await _send(ops, account)
        assert refused.json()["type"].endswith("number_papers_by_hand")
        recorded = await ops.put(
            f"{BOARD}/{account.tenant_id}/application",
            json={"engine": "pipecat", "status": "accepted"},
        )
        assert recorded.json()["step"] == "number"
    async with tenant_session(account.tenant_id) as session:
        assert (
            await new_number_papers.application_for(
                session, tenant_id=account.tenant_id, engine="pipecat"
            )
            is None
        )


async def test_an_id_a_person_typed_is_quoted_only_when_it_is_one() -> None:
    install_number_papers(None)
    assert quotable_ref(str(uuid.uuid4()))
    assert not any(quotable_ref(ref) for ref in (None, "918047110001", "see mail/3 Dec"))


async def test_a_decided_application_is_read_again_a_day_later(
    account: Account, engines: dict[str, NamedEngine], plivo: PlivoAccount
) -> None:
    """An accepted one can be suspended later, and its number then stops calling."""
    await _old_only(account)
    await _verify(account)
    async with _http(await _headers()) as ops:
        await _send(ops, account)
    plivo.decide("accepted")
    await jobs.check_number_applications({})
    plivo.decide("suspended")
    await jobs.check_number_applications({})
    journey = await _journey(account)
    assert journey.application is not None and journey.application.status == "accepted"
    async with tenant_session(account.tenant_id) as session:
        await session.execute(
            text("UPDATE number_applications SET checked_at = :at"),
            {"at": datetime.now(UTC) - timedelta(hours=21)},
        )
    await jobs.check_number_applications({})
    journey = await _journey(account)
    assert journey.application is not None and journey.application.status == "suspended"


async def test_a_suspension_is_lifted_by_an_operator_and_never_by_the_daily_reading(
    account: Account, engines: dict[str, NamedEngine], plivo: PlivoAccount
) -> None:
    """A suspension holds the business's calls out (`engine/carrier_refusals`)."""
    from apps.api.core.alerting import alert_scope

    await _old_only(account)
    await _verify(account)
    async with _http(await _headers()) as ops:
        await _send(ops, account)
        plivo.decide("suspended")
        await ops.post(f"{BOARD}/{account.tenant_id}/application/check")
        plivo.decide("accepted")
        async with tenant_session(account.tenant_id) as session:
            await session.execute(
                text("UPDATE number_applications SET checked_at = :at"),
                {"at": datetime.now(UTC) - timedelta(hours=21)},
            )
        with alert_scope() as raised:
            await jobs.check_number_applications({})
        assert "number_application_suspension_lifted" in raised
        journey = await _journey(account)
        assert journey.application is not None and journey.application.status == "suspended"
        await ops.post(f"{BOARD}/{account.tenant_id}/application/check")
    journey = await _journey(account)
    assert journey.application is not None and journey.application.status == "accepted"


async def test_plivo_links_a_number_only_under_an_accepted_application(
    plivo: PlivoAccount,
) -> None:
    desk = number_papers("plivo")
    assert isinstance(desk, PlivoPapers)
    with pytest.raises(ProblemError) as refused:
        await desk.link("+918047110001", str(uuid.uuid4()))
    assert refused.value.code == "number_papers_refused"
