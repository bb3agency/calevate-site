"""Complaints the phone company forwards about a client's calls (TRAI's UCC process).

1. The carrier's callback and listing read into our complaint; anything unusable is refused.
2. The proof window closes conservatively: seven calendar days, counted in IST.
3. A complaint lands on the business whose number or call it was, the complainant goes on that
   business's do-not-call list in the same transaction, the operator is paged and the owner told.
4. Unordered deliveries: a later state wins, an earlier one changes nothing.
5. Tenancy: another business reads zero rows and cannot write one; an untenanted session reads all.
6. voice-runtime admits only a signed complaint and queues one job per transition.
7. The daily sweep and the hourly deadline check.
8. The operator's screen: the queue, the consent we hold, the proof upload, the callback address;
   and the business's own list.
"""

from __future__ import annotations

import json
import random
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
import webhook_routes
from apps.api.admin import service as admin_service
from apps.api.compliance import carrier_complaint_routes as routes
from apps.api.compliance import carrier_complaints as complaints
from apps.api.core.alerting import alert_scope
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import carrier_complaints as desk
from apps.api.engine.carrier_complaints import (
    CarrierComplaint,
    PlivoComplaints,
    install_carrier_complaints,
    read_complaint_callback,
)
from apps.api.engine.carriers import PlivoCarrier
from apps.api.main import app
from apps.api.reliability import carrier_signing
from apps.api.reliability.call_claims import CARRIER_PATH
from apps.api.reliability.engine_intake_keys import engine_callback_secret, seal_delivery
from apps.workers import carrier_complaints as jobs
from httpx import ASGITransport, AsyncClient
from main import app as voice_app
from sqlalchemy import text
from tests.own_loop_fakes import LOOP_SETTINGS, plivo_headers
from whyb_shared.calling_window import IST

PDF = b"%PDF-1.7\n proof"


@dataclass
class Mailbox:
    sent: list[dict[str, str]] = field(default_factory=list)
    accept: bool = True

    def send(self, *, to: str, subject: str, body: str, html: str | None = None) -> bool:
        self.sent.append({"to": to, "subject": subject, "body": body})
        return self.accept


@pytest.fixture(autouse=True)
def _carrier(monkeypatch: pytest.MonkeyPatch) -> Any:
    for name, value in LOOP_SETTINGS.items():
        monkeypatch.setattr(get_settings(), name, value)
    yield
    install_carrier_complaints(None, installed=False)


@pytest.fixture
def mailbox(monkeypatch: pytest.MonkeyPatch) -> Mailbox:
    box = Mailbox()
    monkeypatch.setattr(jobs, "get_transport", lambda _purpose=None: box)
    return box


def _number() -> str:
    return "+9140" + "".join(random.choices("0123456789", k=8))


def _ref() -> str:
    return f"PUCC-2026-{random.randint(10**8, 10**9 - 1)}"


async def _tenant() -> uuid.UUID:
    created = await admin_service.create_organization(
        name="Sri Lakshmi Traders",
        slug=f"ucc-{uuid.uuid4().hex[:8]}",
        vertical_template="real_estate",
        billing_email="accounts@example.com",
        created_by=None,
    )
    return uuid.UUID(str(created["id"]))


async def _holding(tenant_id: uuid.UUID) -> str:
    e164 = _number()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, e164, series, created_at, updated_at) "
                "VALUES (:id, :t, :e, 'standard', now(), now())"
            ),
            {"id": uuid7(), "t": tenant_id, "e": e164},
        )
    return e164


def _complaint(
    from_e164: str,
    *,
    ref: str | None = None,
    status: str = "open",
    changed: datetime | None = None,
    registered: datetime | None = None,
    to_e164: str | None = None,
    call: str | None = None,
) -> CarrierComplaint:
    at = registered or datetime.now(UTC) - timedelta(hours=1)
    return CarrierComplaint(
        reference_id=ref or _ref(),
        status=status,  # type: ignore[arg-type]
        from_e164=from_e164,
        to_e164=to_e164 or _number(),
        call_date=date(2026, 12, 1),
        category="Received spam call",
        carrier_call_id=call,
        rejection_reason="Logo missing" if status == "rejected" else None,
        registered_at=at,
        changed_at=changed or at,
    )


async def _row(tenant_id: uuid.UUID, ref: str) -> Any:
    async with tenant_session(tenant_id) as session:
        return (
            await session.execute(
                text("SELECT * FROM carrier_complaints WHERE reference_id = :r"), {"r": ref}
            )
        ).one()


async def _suppressed(tenant_id: uuid.UUID | None, e164: str) -> str | None:
    async with untenanted_session() as session:
        await session.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"),
            {"t": str(tenant_id) if tenant_id else ""},
        )
        where = "tenant_id = :t" if tenant_id else "tenant_id IS NULL"
        return await session.scalar(
            text(f"SELECT source FROM dnc_list WHERE phone_e164 = :e AND {where}"),
            {"e": e164, "t": tenant_id},
        )


# --- 1. reading what the carrier says -------------------------------------------------------


def test_a_callback_reads_into_our_complaint() -> None:
    read = read_complaint_callback(
        {
            "Endpoint": "ucc",
            "Status": "rejected",
            "UCCReferenceID": "PUCC-2026-990000051",
            "FromNumber": "+911600123456",
            "ToNumber": "919876543210",
            "InitiationDate": "2026-07-03",
            "ComplaintCategory": "Received spam call",
            "CallUUID": "18830b47-ddda-41ba-b621-f4b4f5524264",
            "RejectionReason": "The consent date is older than 6 months",
            "ResourceCreationTime": "2026-07-09 08:04:16.720 +0000 UTC",
            "ResourceUpdatedTime": "2026-07-15 14:03:27.320 +0000 UTC",
        }
    )
    assert read is not None
    assert (read.status, read.from_e164, read.to_e164) == (
        "rejected",
        "+911600123456",
        "+919876543210",
    )
    assert read.call_date == date(2026, 7, 3)
    assert read.rejection_reason == "The consent date is older than 6 months"
    assert read.registered_at == datetime(2026, 7, 9, 8, 4, 16, 720000, tzinfo=UTC)
    assert read.changed_at == datetime(2026, 7, 15, 14, 3, 27, 320000, tzinfo=UTC)


@pytest.mark.parametrize(
    "change",
    [
        {"Endpoint": "call"},
        {"Status": "escalated"},
        {"UCCReferenceID": ""},
        {"ToNumber": ""},
    ],
)
def test_a_callback_that_is_not_a_usable_complaint_reads_as_none(change: dict[str, str]) -> None:
    fields = {
        "Endpoint": "ucc",
        "Status": "created",
        "UCCReferenceID": "PUCC-2026-1",
        "FromNumber": "+911600123456",
        "ToNumber": "+919876543210",
        **change,
    }
    assert read_complaint_callback(fields) is None


def test_odd_dates_and_times_read_as_unknown_and_a_reason_only_on_a_rejection() -> None:
    read = read_complaint_callback(
        {
            "Endpoint": "ucc",
            "Status": "created",
            "UCCReferenceID": "PUCC-2026-2",
            "FromNumber": "+911600123456",
            "ToNumber": "+919876543210",
            "InitiationDate": "yesterday",
            "RejectionReason": "stale",
            "ResourceCreationTime": "2026-07-09 08:04:16 +0000 UTC",
            "ResourceUpdatedTime": "soon",
        }
    )
    assert read is not None
    assert read.call_date is None and read.changed_at is None and read.rejection_reason is None
    assert read.registered_at == datetime(2026, 7, 9, 8, 4, 16, tzinfo=UTC)
    assert desk._instant("2026-07-09T08:04:16") == datetime(2026, 7, 9, 8, 4, 16, tzinfo=UTC)
    assert desk._instant("") is None


def _plivo(handler: Any) -> PlivoComplaints:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.plivo.com"
    )
    return PlivoComplaints(PlivoCarrier(client=client).request)


def _object(ref: str, status: str = "pending") -> dict[str, Any]:
    return {
        "reference_id": ref,
        "status": status,
        "from_number": "+911600123456",
        "to_number": _number(),
        "initiation_date": "2026-07-03",
        "created_at": "2026-07-09T08:04:16Z",
        "updated_at": "2026-07-09T08:04:16Z",
    }


async def test_the_listing_is_read_page_by_page_and_says_when_it_stopped_short() -> None:
    asked: list[httpx.QueryParams] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params)
        offset = int(request.url.params["offset"])
        rows = [_object(f"PUCC-2026-{offset + i}") for i in range(min(20, 45 - offset))]
        rows[0] = {"reference_id": "unreadable"}
        return httpx.Response(200, json={"meta": {"total_count": 45}, "objects": rows})

    plivo = _plivo(handler)
    since = datetime(2026, 7, 1, 6, 30, tzinfo=IST)
    found, cut = await plivo.listing(since=since, most=100)
    assert (len(found), cut) == (42, False)
    assert asked[0]["created_at__gte"] == "2026-07-01 01:00:00"
    assert [p["offset"] for p in asked] == ["0", "20", "40"]
    found, cut = await plivo.listing(since=since, most=20)
    assert (len(found), cut) == (19, True)


async def test_one_complaint_is_read_and_proof_is_sent_as_the_file_field() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=_object("PUCC-2026-7", "in_review"))
        return httpx.Response(201, json={"status": "in_review"})

    plivo = _plivo(handler)
    one = await plivo.one("PUCC-2026-7")
    assert one is not None and one.status == "proof_submitted"
    await plivo.send_proof(
        "PUCC-2026-7", file_name="proof.pdf", content=PDF, content_type="application/pdf"
    )
    assert (seen[-1].method, seen[-1].url.path) == ("POST", "/v1/Account/MATEST/Ucc/PUCC-2026-7/")
    body = seen[-1].content
    assert b'name="file"; filename="proof.pdf"' in body and PDF in body


async def test_a_client_sub_accounts_complaints_are_read_and_answered_as_that_sub_account() -> None:
    """D-1126: a complaint about a call from a client's number may be its sub-account's."""
    main_seen: list[httpx.Request] = []
    sub_seen: list[httpx.Request] = []

    def main(request: httpx.Request) -> httpx.Response:
        main_seen.append(request)
        if request.url.path.endswith("/Ucc/"):
            rows = [_object("PUCC-1")]
            return httpx.Response(200, json={"meta": {"total_count": 1}, "objects": rows})
        return httpx.Response(404, json={"error": "not found"})

    def sub(request: httpx.Request) -> httpx.Response:
        sub_seen.append(request)
        if request.method == "POST":
            return httpx.Response(201, json={"status": "in_review"})
        if request.url.path.endswith("/Ucc/"):
            rows = [_object("PUCC-1"), _object("PUCC-2")]
            return httpx.Response(200, json={"meta": {"total_count": 2}, "objects": rows})
        return httpx.Response(200, json=_object("PUCC-2"))

    sub_desk = _plivo(sub)

    async def subaccounts() -> list[Any]:
        return [sub_desk._request]

    plivo = PlivoComplaints(_plivo(main)._request, subaccounts)
    found, cut = await plivo.listing(since=datetime(2026, 7, 1, tzinfo=IST), most=100)
    assert sorted(c.reference_id for c in found) == ["PUCC-1", "PUCC-2"] and not cut
    one = await plivo.one("PUCC-2")
    assert one is not None and one.reference_id == "PUCC-2"
    assert await PlivoComplaints(_plivo(main)._request).one("PUCC-9") is None
    await plivo.send_proof(
        "PUCC-2", file_name="proof.pdf", content=PDF, content_type="application/pdf"
    )
    assert sub_seen[-1].method == "POST" and all(r.method == "GET" for r in main_seen)


def test_with_no_carrier_keys_there_is_no_desk(monkeypatch: pytest.MonkeyPatch) -> None:
    install_carrier_complaints(None, installed=False)
    monkeypatch.setattr(get_settings(), "plivo_auth_token", "")
    with pytest.raises(Exception, match="carrier"):
        desk.carrier_complaints()
    install_carrier_complaints(None)
    with pytest.raises(Exception, match="carrier"):
        desk.carrier_complaints()
    monkeypatch.setattr(get_settings(), "plivo_auth_token", "t" * 40)
    install_carrier_complaints(None, installed=False)
    assert isinstance(desk.carrier_complaints(), PlivoComplaints)


# --- 2. the window ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("registered", "due"),
    [
        # A Monday: day 7 is the next Monday, and the window closes as it begins.
        (datetime(2026, 12, 7, 10, 0, tzinfo=IST), datetime(2026, 12, 14, 0, 0, tzinfo=IST)),
        # A Saturday: calendar days, so the weekend counts.
        (datetime(2026, 12, 12, 10, 0, tzinfo=IST), datetime(2026, 12, 19, 0, 0, tzinfo=IST)),
        # A Sunday.
        (datetime(2026, 12, 13, 23, 0, tzinfo=IST), datetime(2026, 12, 20, 0, 0, tzinfo=IST)),
        # Friday 20:00 UTC is already Saturday in IST.
        (datetime(2026, 12, 11, 20, 0, tzinfo=UTC), datetime(2026, 12, 19, 0, 0, tzinfo=IST)),
    ],
)
def test_the_window_counts_calendar_days_in_ist(registered: datetime, due: datetime) -> None:
    assert complaints.proof_due_at(registered) == due


# --- 3. and 4. recording a complaint -----------------------------------------------------------


async def test_a_complaint_lands_on_the_numbers_business_and_stops_calls_to_the_person() -> None:
    tenant_id = await _tenant()
    number = await _holding(tenant_id)
    complaint = _complaint(number)
    with alert_scope() as raised:
        recorded = await complaints.record_complaint(complaint)
    assert recorded is not None and recorded.fresh and recorded.tenant_id == tenant_id
    assert "ucc_complaint_received" in raised
    row = await _row(tenant_id, complaint.reference_id)
    assert (row.status, row.to_e164, row.call_id) == ("open", complaint.to_e164, None)
    assert row.proof_due_at == complaints.proof_due_at(complaint.registered_at)  # type: ignore[arg-type]
    assert await _suppressed(tenant_id, complaint.to_e164) == "regulator"
    async with tenant_session(tenant_id) as session:
        bell = await session.scalar(
            text("SELECT title FROM notification_deliveries WHERE kind = 'complaints'")
        )
    assert bell == "Someone complained about a call"

    with alert_scope() as raised:
        again = await complaints.record_complaint(complaint)
    assert again is not None and not again.fresh and not again.changed
    assert raised == []


async def test_a_later_state_wins_and_an_earlier_one_changes_nothing() -> None:
    tenant_id = await _tenant()
    number = await _holding(tenant_id)
    first = _complaint(number)
    await complaints.record_complaint(first)
    later = first.changed_at + timedelta(days=1)  # type: ignore[operator]
    rejected = _complaint(
        number,
        ref=first.reference_id,
        status="rejected",
        changed=later,
        registered=first.registered_at,
        to_e164=first.to_e164,
    )
    with alert_scope() as raised:
        moved = await complaints.record_complaint(rejected)
    assert moved is not None and moved.changed and moved.status == "rejected"
    assert raised == ["ucc_proof_rejected"]
    stale = _complaint(
        number,
        ref=first.reference_id,
        status="open",
        changed=first.changed_at,
        registered=first.registered_at,
        to_e164=first.to_e164,
    )
    kept = await complaints.record_complaint(stale)
    assert kept is not None and kept.status == "rejected" and not kept.changed
    assert (await _row(tenant_id, first.reference_id)).rejection_reason == "Logo missing"


async def test_the_call_the_carrier_names_decides_whose_complaint_it_is() -> None:
    caller, holder = await _tenant(), await _tenant()
    number = await _holding(holder)
    call_id, carrier_call = uuid7(), str(uuid.uuid4())
    async with tenant_session(caller) as session:
        await session.execute(
            text(
                "INSERT INTO voice_calls (id, tenant_id, engine_agent_ref, direction, carrier, "
                "carrier_call_id, status, time_limit_s) VALUES (:id, :t, 'pipecat:x', "
                "'outbound', 'plivo', :c, 'completed', 60)"
            ),
            {"id": call_id, "t": caller, "c": carrier_call},
        )
    recorded = await complaints.record_complaint(_complaint(number, call=carrier_call))
    assert recorded is not None and recorded.tenant_id == caller
    owner = await complaints.owner_of(_complaint(number, call=str(uuid.uuid4())))
    assert owner is not None and (owner.tenant_id, owner.call_id) == (holder, None)


async def test_a_complaint_about_a_number_nobody_holds_suppresses_the_person_everywhere() -> None:
    complaint = _complaint(_number())
    with alert_scope() as raised:
        assert await complaints.record_complaint(complaint) is None
    assert "ucc_complaint_unowned" in raised
    assert await _suppressed(None, complaint.to_e164) == "regulator"


async def test_a_complaint_stays_with_its_business_after_the_number_moves_on() -> None:
    """The carrier tells us of one complaint for a month: each change, and the daily sweep. By
    then the number may have been given back, or rented to somebody else."""
    first, second = await _tenant(), await _tenant()
    number = await _holding(first)
    complaint = _complaint(number)
    await complaints.record_complaint(complaint)
    async with tenant_session(first) as session:
        await session.execute(text("UPDATE phone_numbers SET released_at = now()"))

    with alert_scope() as raised:
        swept = await complaints.record_complaint(complaint)
    assert swept is not None and (swept.tenant_id, swept.fresh) == (first, False)
    assert raised == []
    assert await _suppressed(None, complaint.to_e164) is None

    async with tenant_session(second) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, e164, series, created_at, updated_at) "
                "VALUES (:id, :t, :e, 'standard', now(), now())"
            ),
            {"id": uuid7(), "t": second, "e": number},
        )
    moved = await complaints.record_complaint(
        _complaint(
            number,
            ref=complaint.reference_id,
            status="rejected",
            changed=complaint.changed_at + timedelta(days=1),  # type: ignore[operator]
            registered=complaint.registered_at,
            to_e164=complaint.to_e164,
        )
    )
    assert moved is not None and (moved.tenant_id, moved.status) == (first, "rejected")
    assert await _suppressed(second, complaint.to_e164) is None


async def test_different_people_complaining_about_one_business_page_before_suspension(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "ucc_complainants_alarm", 2)
    tenant_id = await _tenant()
    number = await _holding(tenant_id)
    with alert_scope() as raised:
        await complaints.record_complaint(_complaint(number))
    assert "ucc_complaints_piling_up" not in raised
    with alert_scope() as raised:
        await complaints.record_complaint(_complaint(number))
    assert "ucc_complaints_piling_up" in raised


# --- 5. tenancy ------------------------------------------------------------------------------


@pytest.mark.rls
async def test_another_tenant_reads_zero_rows_and_cannot_write_one() -> None:
    mine, theirs = await _tenant(), await _tenant()
    complaint = _complaint(await _holding(mine))
    await complaints.record_complaint(complaint)
    async with tenant_session(theirs) as session:
        assert (await session.scalar(text("SELECT count(*) FROM carrier_complaints"))) == 0
        assert await complaints.own_complaints(session) == []
    with pytest.raises(Exception, match="row-level security"):
        async with tenant_session(theirs) as session:
            await session.execute(
                text(
                    "INSERT INTO carrier_complaints (id, tenant_id, carrier, reference_id, "
                    "status, from_e164, to_e164, registered_at, proof_due_at) VALUES "
                    "(:id, :t, 'plivo', :r, 'open', '+1', '+2', now(), now())"
                ),
                {"id": uuid7(), "t": mine, "r": _ref()},
            )
    assert complaint.reference_id in {c.reference_id for c in await complaints.every_complaint()}


# --- 6. voice-runtime ---------------------------------------------------------------------------


def _ucc_form(ref: str, status: str = "created") -> dict[str, str]:
    return {
        "Endpoint": "ucc",
        "Status": status,
        "UCCReferenceID": ref,
        "FromNumber": "+911600123456",
        # A fresh complainant each time: settling a complaint puts this number on the
        # platform-wide do-not-call list, and a fixed one would refuse every other test's dial.
        "ToNumber": _number(),
        "ResourceCreationTime": "2026-12-10 08:04:16.720 +0000 UTC",
        "ResourceUpdatedTime": "2026-12-10 08:04:16.720 +0000 UTC",
    }


async def _post_ucc(form: dict[str, str], *, signed: bool = True) -> httpx.Response:
    await carrier_signing.keep_plivo_token(LOOP_SETTINGS["plivo_auth_token"])
    carrier_signing.forget()
    path = (
        f"{CARRIER_PATH}/plivo/ucc?"
        f"{httpx.QueryParams({'callback_key': engine_callback_secret('pipecat')})}"
    )
    headers = plivo_headers(get_settings().webhook_base_url + path, params=form) if signed else {}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=voice_app), base_url="http://hooks"
    ) as hooks:
        return await hooks.post(path, data=form, headers=headers)


async def test_a_signed_complaint_is_queued_once_per_transition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queued: list[dict[str, Any]] = []

    async def enqueue(job: str, payload: dict[str, Any], *_a: Any, **kwargs: Any) -> str:
        queued.append({"job": job, "job_id": kwargs.get("job_id"), **payload})
        return str(kwargs.get("job_id"))

    monkeypatch.setattr(webhook_routes, "enqueue", enqueue)
    ref = _ref()
    first = await _post_ucc(_ucc_form(ref))
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "accepted"
    again = await _post_ucc(_ucc_form(ref))
    assert again.json()["status"] == "duplicate"
    assert [q["job"] for q in queued] == ["settle_carrier_complaint"]
    assert queued[0]["key_id"] == f"plivo:{ref}" and "ToNumber" not in json.dumps(queued[0])
    rejected = await _post_ucc(_ucc_form(ref, "rejected"))
    assert rejected.json()["status"] == "accepted" and len(queued) == 2


async def test_an_unsigned_or_unkeyable_complaint_is_not_queued(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queued: list[str] = []

    async def enqueue(job: str, *_a: Any, **_k: Any) -> str:
        queued.append(job)
        return job

    monkeypatch.setattr(webhook_routes, "enqueue", enqueue)
    assert (await _post_ucc(_ucc_form(_ref()), signed=False)).status_code == 401
    ignored = await _post_ucc({"Endpoint": "ucc", "Status": "created"})
    assert ignored.status_code == 200 and ignored.json()["status"] == "ignored"
    assert queued == []


# --- 7. the jobs -------------------------------------------------------------------------------


async def test_the_job_records_the_complaint_and_mails_the_owner_once(mailbox: Mailbox) -> None:
    tenant_id = await _tenant()
    number = await _holding(tenant_id)
    ref = _ref()
    form = {**_ucc_form(ref), "FromNumber": number}
    key_id = f"plivo:{ref}"
    payload = {
        "key_id": key_id,
        "inbox_row_id": str(uuid7()),
        "delivery": seal_delivery(
            json.dumps(form), engine="pipecat", execution_id=key_id, event_name="ucc:created:x"
        ),
    }
    assert await jobs.settle_carrier_complaint({}, payload) == "open"
    assert await jobs.settle_carrier_complaint({}, payload) == "open"
    assert [m["to"] for m in mailbox.sent] == ["accounts@example.com"]
    assert form["ToNumber"] not in mailbox.sent[0]["body"]
    assert (await _row(tenant_id, ref)).owner_told_at is not None


async def test_the_job_says_what_it_could_not_use(mailbox: Mailbox) -> None:
    unowned = {**_ucc_form(_ref()), "FromNumber": _number()}
    payload = {
        "key_id": "plivo:x",
        "delivery": seal_delivery(
            json.dumps(unowned), engine="pipecat", execution_id="plivo:x", event_name="ucc:x"
        ),
    }
    assert await jobs.settle_carrier_complaint({}, payload) == "unowned"
    bad = {
        **payload,
        "delivery": seal_delivery(
            "{}", engine="pipecat", execution_id="plivo:x", event_name="ucc:y"
        ),
    }
    assert await jobs.settle_carrier_complaint({}, bad) == "unreadable"
    with pytest.raises(ProblemError):
        await jobs.settle_carrier_complaint(
            {}, {"key_id": "plivo:x", "delivery": {}, "inbox_row_id": str(uuid7())}
        )
    with pytest.raises(ProblemError):
        await jobs.settle_carrier_complaint({}, {"key_id": "plivo:x", "delivery": {}})
    assert mailbox.sent == []


async def test_a_mail_nobody_received_pages_the_operator(mailbox: Mailbox) -> None:
    mailbox.accept = False
    tenant_id = await _tenant()
    recorded = await complaints.record_complaint(_complaint(await _holding(tenant_id)))
    assert recorded is not None
    with alert_scope() as raised:
        assert await jobs.tell_owner(tenant_id, recorded.complaint_id) == 0
    assert raised == ["ucc_owner_not_told"]
    assert await jobs.tell_owner(tenant_id, recorded.complaint_id) == 0


@dataclass
class Listing:
    found: list[CarrierComplaint]
    cut: bool = False

    async def listing(self, *, since: datetime, most: int) -> tuple[list[CarrierComplaint], bool]:
        return self.found, self.cut


async def test_the_sweep_records_what_no_callback_brought(
    mailbox: Mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id = await _tenant()
    complaint = _complaint(await _holding(tenant_id))
    install_carrier_complaints(Listing([complaint, _complaint(_number())], cut=True))  # type: ignore[arg-type]
    with alert_scope() as raised:
        summary = json.loads(await jobs.sweep_carrier_complaints({}))
    assert summary == {"read": 2, "fresh": 1, "unowned": 1}
    assert "ucc_sweep_truncated" in raised and len(mailbox.sent) == 1
    assert (await _row(tenant_id, complaint.reference_id)).status == "open"
    install_carrier_complaints(Listing([complaint]))  # type: ignore[arg-type]
    with alert_scope() as raised:
        again = json.loads(await jobs.sweep_carrier_complaints({}))
    assert again == {"read": 1, "fresh": 0, "unowned": 0} and raised == []
    monkeypatch.setattr(get_settings(), "plivo_auth_id", "")
    assert await jobs.sweep_carrier_complaints({}) == "no_carrier_account"


async def test_complaints_near_or_past_their_deadline_page_until_proof_is_sent() -> None:
    tenant_id = await _tenant()
    number = await _holding(tenant_id)
    now = datetime.now(UTC)
    late = _complaint(number, registered=now - timedelta(days=12))
    near = _complaint(number, registered=now - timedelta(days=6))
    calm = _complaint(number, registered=now)
    sent = _complaint(number, registered=now - timedelta(days=12), status="proof_submitted")
    for each in (late, near, calm, sent):
        await complaints.record_complaint(each)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE carrier_complaints SET proof_due_at = :soon WHERE reference_id = :r"),
            {"soon": now + timedelta(hours=3), "r": near.reference_id},
        )
    with alert_scope() as raised:
        await jobs.check_complaint_deadlines({})
    assert raised.count("ucc_proof_overdue") >= 1 and raised.count("ucc_proof_due_soon") >= 1
    async with tenant_session(tenant_id) as session:
        due = await session.scalar(
            text("SELECT count(*) FROM notification_deliveries WHERE dedupe_key LIKE :due"),
            {"due": "complaint:%:due"},
        )
    assert due == 2


# --- 8. the screens ------------------------------------------------------------------------------


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


async def _operator(role: str = "superadmin") -> dict[str, str]:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', :role, now(), now())"
            ),
            {"id": admin_id, "role": role},
        )
    return {"Authorization": f"Bearer dev:admin:{admin_id}"}


async def _owner(tenant_id: uuid.UUID) -> dict[str, str]:
    user_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, created_at, updated_at) "
                "VALUES (:id, :e, now(), now())"
            ),
            {"id": user_id, "e": f"{user_id}@example.com"},
        )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO memberships (id, tenant_id, user_id, role, created_at, updated_at) "
                "VALUES (:id, :tid, :uid, 'owner', now(), now())"
            ),
            {"id": uuid.uuid4(), "tid": tenant_id, "uid": user_id},
        )
    return {"Authorization": f"Bearer dev:client:{user_id}"}


@dataclass
class Uploads:
    sent: list[tuple[str, str, int]] = field(default_factory=list)

    async def send_proof(
        self, reference_id: str, *, file_name: str, content: bytes, content_type: str
    ) -> None:
        self.sent.append((reference_id, content_type, len(content)))


async def test_the_operator_sees_the_consent_held_and_sends_the_proof() -> None:
    tenant_id = await _tenant()
    complaint = _complaint(await _holding(tenant_id))
    recorded = await complaints.record_complaint(complaint)
    assert recorded is not None
    async with tenant_session(tenant_id) as session:
        for captured, status in (
            (complaint.registered_at - timedelta(days=30), "granted"),  # type: ignore[operator]
            (complaint.registered_at - timedelta(days=400), "granted"),  # type: ignore[operator]
        ):
            await session.execute(
                text(
                    "INSERT INTO consent_ledger (id, tenant_id, phone_e164, purpose, status, "
                    "consent_source, captured_at, evidence, created_at) VALUES (:id, :t, :p, "
                    "'marketing', :s, 'web_form_optin', :at, '{\"form\": \"site\"}', now())"
                ),
                {
                    "id": uuid7(),
                    "t": tenant_id,
                    "p": complaint.to_e164,
                    "s": status,
                    "at": captured,
                },
            )
    uploads = Uploads()
    install_carrier_complaints(uploads)  # type: ignore[arg-type]
    headers = await _operator()
    base = f"/v1/admin/call-complaints/{recorded.complaint_id}"
    confirmed = {
        **headers,
        "X-Confirm-Action": routes.complaint_proof_confirmation(recorded.complaint_id),
    }
    async with _client() as http:
        listed = await http.get("/v1/admin/call-complaints", headers=headers)
        assert listed.status_code == 200, listed.text
        mine = next(c for c in listed.json() if c["id"] == str(recorded.complaint_id))
        assert mine["tenant_name"] == "Sri Lakshmi Traders" and mine["status"] == "open"
        detail = await http.get(base, headers=headers)
        assert detail.status_code == 200, detail.text
        assert [e["in_window"] for e in detail.json()["consent"]] == [True, False]

        files = {"file": ("proof.pdf", PDF, "application/pdf")}
        assert (await http.post(f"{base}/proof", headers=headers, files=files)).status_code >= 400
        fake = {"file": ("proof.pdf", b"not a pdf", "application/pdf")}
        refused = await http.post(f"{base}/proof", headers=confirmed, files=fake)
        assert refused.status_code == 422 and "complaint_proof_invalid" in refused.text
        sent = await http.post(f"{base}/proof", headers=confirmed, files=files)
        assert sent.status_code == 200, sent.text
        assert sent.json()["status"] == "proof_submitted"
        assert uploads.sent == [(complaint.reference_id, "application/pdf", len(PDF))]
        twice = await http.post(f"{base}/proof", headers=confirmed, files=files)
        assert "complaint_proof_not_owed" in twice.text
        missing = await http.get(f"/v1/admin/call-complaints/{uuid7()}", headers=headers)
        assert missing.status_code == 404
    async with tenant_session(tenant_id) as session:
        action = await session.scalar(
            text("SELECT action FROM audit_log WHERE object_id = :id"),
            {"id": str(recorded.complaint_id)},
        )
    assert action == "compliance.complaint_proof_sent"


async def test_the_callback_address_is_shown_only_when_confirmed() -> None:
    headers = await _operator()
    path = "/v1/admin/call-complaints/callback-address"
    async with _client() as http:
        assert (await http.post(path, headers=headers)).status_code >= 400
        shown = await http.post(
            path, headers={**headers, "X-Confirm-Action": routes.COMPLAINT_ADDRESS_CONFIRMATION}
        )
        # It holds the key that proves the phone company's requests: not for every operator.
        refused = await http.post(
            path,
            headers={
                **await _operator("operator"),
                "X-Confirm-Action": routes.COMPLAINT_ADDRESS_CONFIRMATION,
            },
        )
    assert refused.status_code == 403, refused.text
    assert shown.status_code == 200, shown.text
    assert shown.json()["address"].startswith(
        "https://hooks.example.test/hooks/v1/carrier/plivo/ucc?callback_key="
    )


async def test_a_business_sees_its_own_complaints_only() -> None:
    mine, theirs = await _tenant(), await _tenant()
    await complaints.record_complaint(_complaint(await _holding(mine)))
    await complaints.record_complaint(_complaint(await _holding(theirs)))
    async with _client() as http:
        listed = await http.get("/v1/call-complaints", headers=await _owner(mine))
    assert listed.status_code == 200, listed.text
    assert len(listed.json()) == 1 and listed.json()[0]["status"] == "open"


def test_proof_files_are_checked_by_their_first_bytes() -> None:
    assert complaints.check_proof_file(b"\x89PNG\r\n\x1a\n...", "image/png") == "image/png"
    assert complaints.check_proof_file(b"\xff\xd8\xff\xe0", "image/jpeg; x=1") == "image/jpeg"
    for content, kind in (
        (PDF, "text/plain"),
        (PDF, None),
        (b"x" * 11 * 1024 * 1024, "application/pdf"),
    ):
        with pytest.raises(ProblemError, match="PDF, PNG or JPEG"):
            complaints.check_proof_file(content, kind)
