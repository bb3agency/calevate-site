"""Our Plivo account kept tidy: client numbers labelled and on our application, stray applications
of ours removed, others reported, and a closed client's papers withdrawn once its numbers are gone.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator
from typing import Any
from uuid import UUID

import httpx
import pytest
from apps.api.campaigns import papers_withdrawal
from apps.api.core.alerting import alert_scope
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.engine import carriers, plivo_hygiene
from apps.api.engine.carrier_hold import hold_name
from apps.api.engine.carriers import PlivoCarrier, number_handle
from apps.api.engine.vendor_http import EngineRejectedError
from apps.api.tenancy import closure
from apps.workers import number_holds as hold_jobs
from apps.workers import plivo_hygiene as sweep
from arq import Retry
from scripts import refresh_plivo_addresses
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist
from tests.own_loop_fakes import LOOP_SETTINGS

pytestmark = [pytest.mark.rls]

ACCOUNT = "/v1/Account/MATEST"
#: Client sub-accounts (D-1126), as Plivo names them.
SA1, SA2 = "SA1XXXXXXXXXXXXXXXXX", "SA2XXXXXXXXXXXXXXXXX"


def _uri(app_id: str) -> str:
    return f"{ACCOUNT}/Application/{app_id}/"


class PlivoAccount:
    """Numbers, applications and compliance applications on one Plivo account, over HTTP, paged
    twenty at a time like Plivo's own listings."""

    def __init__(self) -> None:
        self.numbers: dict[str, dict[str, Any]] = {}
        self.apps: dict[str, dict[str, Any]] = {}
        self.papers: set[str] = set()
        self.sent: list[tuple[str, str, Any]] = []
        self.refuse: tuple[str, str] | None = None
        self.no_total = False

    def app(self, name: str, app_id: str | None = None, *, sub: str | None = None) -> str:
        app_id = app_id or str(uuid.uuid4().int)[:17]
        self.apps[app_id] = {
            "app_id": app_id,
            "app_name": name,
            "answer_url": "https://x.test/",
            "sub_account": f"{ACCOUNT}/Subaccount/{sub}/" if sub else None,
        }
        return app_id

    def number(
        self,
        digits: str,
        *,
        app_id: str | None = None,
        alias: str | None = None,
        sub: str | None = None,
    ) -> None:
        self.numbers[digits] = {
            "number": digits,
            "alias": alias,
            "application": _uri(app_id) if app_id else None,
            "voice_enabled": True,
            "subaccount": sub,
        }

    def _subaccounts(self) -> list[str]:
        held = {str(n.get("subaccount") or "") for n in self.numbers.values()}
        held |= {
            str(a.get("sub_account") or "").rstrip("/").rsplit("/", 1)[-1]
            for a in self.apps.values()
        }
        return sorted(sub for sub in held if sub)

    def _page(self, rows: list[dict[str, Any]], request: httpx.Request) -> httpx.Response:
        if owner := request.url.params.get("subaccount"):
            rows = [
                r
                for r in rows
                if owner in (str(r.get("subaccount") or ""), str(r.get("sub_account") or ""))
                or str(r.get("sub_account") or "").rstrip("/").endswith(owner)
            ]
        limit = int(request.url.params.get("limit", 20))
        offset = int(request.url.params.get("offset", 0))
        meta = {} if self.no_total else {"total_count": len(rows)}
        return httpx.Response(200, json={"objects": rows[offset : offset + limit], "meta": meta})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.split(ACCOUNT, 1)[1]
        body: Any = json.loads(request.content) if request.content else {}
        self.sent.append((request.method, path, body))
        if self.refuse and request.method == self.refuse[0] and path.endswith(self.refuse[1]):
            return httpx.Response(400, json={"error": "refused"})
        if path == "/Subaccount/":
            subs = [{"auth_id": a, "name": a, "enabled": True} for a in self._subaccounts()]
            return httpx.Response(200, json={"objects": subs, "meta": {"total_count": len(subs)}})
        if path == "/Number/":
            return self._page(list(self.numbers.values()), request)
        if found := re.fullmatch(r"/Number/(\d+)/", path):
            row = self.numbers.get(found.group(1))
            if row is None:
                return httpx.Response(404, json={"error": "not found"})
            if request.method == "POST":
                if "alias" in body:
                    row["alias"] = body["alias"]
                if "app_id" in body:
                    row["application"] = _uri(body["app_id"]) if body["app_id"] else None
                return httpx.Response(202, json={"message": "changed"})
            return httpx.Response(200, json=row)
        if path == "/Application/" and request.method == "GET":
            rows = list(self.apps.values())
            if name := request.url.params.get("app_name"):
                rows = [a for a in rows if a["app_name"] == name]
            return self._page(rows, request)
        if path == "/Application/" and request.method == "POST":
            app_id = self.app(body["app_name"])
            self.apps[app_id].update(body)
            return httpx.Response(201, json={"app_id": app_id, "message": "created"})
        if found := re.fullmatch(r"/Application/(\w+)/", path):
            if request.method == "DELETE":
                self.apps.pop(found.group(1), None)
                return httpx.Response(204)
            self.apps[found.group(1)].update(body)
            return httpx.Response(202, json={"message": "changed"})
        if found := re.fullmatch(r"/PhoneNumber/Compliance/([\w-]+)", path):
            if found.group(1) not in self.papers:
                return httpx.Response(404, json={"error": "not found"})
            self.papers.discard(found.group(1))
            return httpx.Response(200, json={"message": "Compliance application deleted."})
        return httpx.Response(404, json={"error": f"no route {path}"})

    def deleted(self) -> list[str]:
        return [path for method, path, _ in self.sent if method == "DELETE"]


@pytest.fixture(autouse=True)
def _deployment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name, value in LOOP_SETTINGS.items():
        monkeypatch.setattr(get_settings(), name, value)
    monkeypatch.setattr(get_settings(), "plivo_known_applications", "")
    yield
    carriers.install_carrier(None)


@pytest.fixture
def plivo() -> PlivoAccount:
    account = PlivoAccount()
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(account), base_url="https://api.plivo.com"
    )
    carriers.install_carrier(PlivoCarrier(client))
    return account


def _digits() -> str:
    return f"9180{uuid.uuid4().int % 10**8:08d}"


async def _client(*, answers: bool = True) -> tuple[UUID, UUID]:
    created = await create_org_with_receptionist(
        name="Hygiene Stores",
        slug=f"hyg-{uuid.uuid4().hex[:8]}",
        vertical_template="retail",
        billing_email=None,
        created_by=None,
    )
    tenant, agent = UUID(str(created["id"])), UUID(str(created["agent_id"]))
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "UPDATE agents SET status = :status, direction = 'both', engine_agent_ref = :ref "
                "WHERE id = :id"
            ),
            {
                "status": "live" if answers else "paused",
                "ref": f"pipecat:{uuid.uuid4()}:{uuid.uuid4()}",
                "id": agent,
            },
        )
    return tenant, agent


async def _our_number(tenant: UUID, agent: UUID | None, digits: str, **row: Any) -> UUID:
    number_id = uuid7()
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, agent_id, e164, series, provider, "
                "engine_number_ref, engine_owned, direction, released_at, created_at, "
                "updated_at) VALUES (:id, :tid, :aid, :e, 'standard', :provider, :ref, true, "
                "'inbound', :released, now(), now())"
            ),
            {
                "id": number_id,
                "tid": tenant,
                "aid": agent,
                "e": f"+{digits}",
                "provider": row.get("provider", "pipecat"),
                "ref": row.get("ref", number_handle("plivo", digits)),
                "released": row.get("released"),
            },
        )
    return number_id


# --- reading the account -----------------------------------------------------------------


async def test_every_page_of_numbers_is_read_and_a_listing_without_a_total_is_not_whole(
    plivo: PlivoAccount,
) -> None:
    for _ in range(45):
        plivo.number(_digits())

    numbers, whole = await plivo_hygiene.account_numbers()
    assert len(numbers) == 45 and whole

    plivo.no_total = True
    numbers, whole = await plivo_hygiene.account_numbers()
    assert len(numbers) == 20 and not whole


async def test_a_number_bought_is_labelled_with_our_id_and_anothers_handle_is_left(
    plivo: PlivoAccount,
) -> None:
    digits, number_id = _digits(), uuid.uuid4()
    plivo.number(digits)

    assert await plivo_hygiene.label_number(number_handle("plivo", digits), number_id)
    assert plivo.numbers[digits]["alias"] == str(number_id)
    assert not await plivo_hygiene.label_number(f"bolna:{digits}", number_id)
    assert not await plivo_hygiene.label_number(None, number_id)

    plivo.refuse = ("POST", f"/Number/{digits}/")
    assert not await plivo_hygiene.label_number(number_handle("plivo", digits), uuid.uuid4())


async def test_label_number_does_nothing_without_plivo_keys(
    plivo: PlivoAccount, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "plivo_auth_token", None)
    assert not await plivo_hygiene.label_number(number_handle("plivo", _digits()), uuid.uuid4())
    assert plivo.sent == []


async def test_a_hold_application_is_deleted_only_when_its_number_has_left_it(
    plivo: PlivoAccount,
) -> None:
    held, left, gone = _digits(), _digits(), _digits()
    held_app = plivo.app(hold_name(f"+{held}"))
    left_app = plivo.app(hold_name(f"+{left}"))
    gone_app = plivo.app(hold_name(f"+{gone}"))
    plivo.number(held, app_id=held_app)
    plivo.number(left, app_id=None)

    def one(app_id: str) -> plivo_hygiene.AccountApplication:
        return plivo_hygiene.AccountApplication(app_id, plivo.apps[app_id]["app_name"])

    assert not await plivo_hygiene.delete_stray_hold(one(held_app))
    assert await plivo_hygiene.delete_stray_hold(one(left_app))
    # Its number is no longer on the account at all.
    assert await plivo_hygiene.delete_stray_hold(one(gone_app))
    assert set(plivo.apps) == {held_app}
    # Not a name our hold makes, or one that changed since it was listed.
    assert not await plivo_hygiene.delete_stray_hold(
        plivo_hygiene.AccountApplication("1", "calevate-hold-abc")
    )
    assert not await plivo_hygiene.delete_stray_hold(
        plivo_hygiene.AccountApplication("2", hold_name(f"+{held}"))
    )


async def test_a_hold_application_whose_number_cannot_be_read_is_kept(plivo: PlivoAccount) -> None:
    digits = _digits()
    app_id = plivo.app(hold_name(f"+{digits}"))
    plivo.number(digits)
    plivo.refuse = ("GET", f"/Number/{digits}/")
    with pytest.raises(EngineRejectedError):
        await plivo_hygiene.delete_stray_hold(
            plivo_hygiene.AccountApplication(app_id, hold_name(f"+{digits}"))
        )
    assert app_id in plivo.apps


# --- where a number points ---------------------------------------------------------------


def _ours(e164: str, *, answers: bool) -> sweep.OurNumber:
    return sweep.OurNumber(uuid.uuid4(), uuid.uuid4(), e164, answers)


@pytest.mark.parametrize(
    ("application", "answers", "expected"),
    [
        ("ours", True, "ok"),
        ("ours", False, "ok"),
        ("own_hold", True, "ok"),
        ("other_hold", True, "reattach"),
        ("foreign", True, "reattach"),
        (None, True, "reattach"),
        (None, False, "ok"),
        ("foreign", False, "foreign"),
        ("trunk", False, "foreign"),
    ],
)
def test_where_a_number_should_point(application: str | None, answers: bool, expected: str) -> None:
    e164 = "+918040000001"
    holds = {
        "h1": plivo_hygiene.AccountApplication("h1", hold_name(e164)),
        "h2": plivo_hygiene.AccountApplication("h2", hold_name("+918040000002")),
    }
    written = {
        "ours": _uri("ours1"),
        "own_hold": _uri("h1"),
        "other_hold": _uri("h2"),
        "foreign": _uri("bolna1"),
        "trunk": f"{ACCOUNT}/Trunk/abc",
        None: None,
    }[application]
    number = plivo_hygiene.AccountNumber("918040000001", written, None)
    mine = _ours(e164, answers=answers)
    assert sweep.routing(number, mine, ours="ours1", holds=holds, sub_calls={}) == expected


@pytest.mark.parametrize(
    ("application", "answers", "expected"),
    [
        ("sub_calls", True, "ok"),
        ("main_calls", True, "reattach"),
        ("other_sub_calls", False, "foreign"),
        (None, True, "reattach"),
        (None, False, "ok"),
    ],
)
def test_a_number_on_a_sub_account_is_right_only_on_that_accounts_calls(
    application: str | None, answers: bool, expected: str
) -> None:
    written = {
        "sub_calls": _uri("s1"),
        "main_calls": _uri("ours1"),
        "other_sub_calls": _uri("s2"),
        None: None,
    }[application]
    number = plivo_hygiene.AccountNumber("918040000001", written, None, subaccount=SA1)
    mine = _ours("+918040000001", answers=answers)
    got = sweep.routing(number, mine, ours="ours1", holds={}, sub_calls={SA1: {"s1"}, SA2: {"s2"}})
    assert got == expected


async def test_a_sub_accounts_numbers_are_labelled_repointed_and_its_stray_holds_tidied(
    plivo: PlivoAccount,
) -> None:
    tenant, agent = await _client()
    plivo.app(plivo_hygiene.OUR_APPLICATION)
    sub_calls = plivo.app(plivo_hygiene.OUR_APPLICATION, sub=SA1)
    spare = plivo.app(plivo_hygiene.OUR_APPLICATION, sub=SA1)
    sub_hold = plivo.app(hold_name(f"+{_digits()}"), sub=SA1)
    on_sub, astray = _digits(), _digits()
    plivo.number(on_sub, app_id=sub_calls, sub=SA1)
    plivo.number(astray, sub=SA1)
    await _our_number(tenant, agent, on_sub)
    await _our_number(tenant, agent, astray)

    with alert_scope() as raised:
        await sweep.sweep_plivo_account({})

    assert {sub_calls, spare} <= set(plivo.apps) and sub_hold not in plivo.apps
    assert plivo.numbers[astray]["application"] in (_uri(sub_calls), _uri(spare))
    assert plivo.numbers[on_sub]["alias"] is not None
    assert set(raised) == {"plivo_number_reattached"}


# --- the daily sweep ---------------------------------------------------------------------


async def test_the_sweep_labels_repoints_and_tidies_applications(plivo: PlivoAccount) -> None:
    tenant, agent = await _client()
    ours = plivo.app(plivo_hygiene.OUR_APPLICATION)
    duplicate = plivo.app(plivo_hygiene.OUR_APPLICATION)
    bolnas = plivo.app("bolna-app")
    accepted = plivo.app("known-app")
    answering, moved, held, idle, idle_foreign = (_digits() for _ in range(5))
    stray = plivo.app(hold_name(f"+{_digits()}"))
    own_hold = plivo.app(hold_name(f"+{held}"))

    plivo.number(answering, app_id=ours)
    plivo.number(moved, app_id=bolnas)
    plivo.number(held, app_id=own_hold)
    plivo.number(idle)
    plivo.number(idle_foreign, app_id=bolnas)
    bolna_number, unknown = _digits(), _digits()
    plivo.number(bolna_number, app_id=bolnas)
    plivo.number(unknown)

    ids = {d: await _our_number(tenant, agent, d) for d in (answering, moved, held)}
    idle_tenant, idle_agent = await _client(answers=False)
    ids[idle] = await _our_number(idle_tenant, idle_agent, idle)
    ids[idle_foreign] = await _our_number(idle_tenant, idle_agent, idle_foreign)
    await _our_number(tenant, agent, bolna_number, provider="bolna", ref=f"bolna:{bolna_number}")
    get_settings().plivo_known_applications = accepted

    with alert_scope() as raised:
        summary = await sweep.sweep_plivo_account({})

    for digits, number_id in ids.items():
        assert plivo.numbers[digits]["alias"] == str(number_id)
    assert plivo.numbers[bolna_number]["alias"] is None
    assert plivo.numbers[unknown]["alias"] is None
    assert plivo.numbers[moved]["application"] == _uri(ours)
    assert plivo.numbers[held]["application"] == _uri(own_hold)
    assert plivo.numbers[idle]["application"] is None
    assert plivo.numbers[idle_foreign]["application"] == _uri(bolnas)
    assert plivo.numbers[bolna_number]["application"] == _uri(bolnas)
    assert set(plivo.apps) == {ours, bolnas, accepted, own_hold}
    assert duplicate not in plivo.apps and stray not in plivo.apps
    assert set(raised) == {
        "plivo_number_reattached",
        "plivo_number_foreign_application",
        "plivo_application_unknown",
    }
    assert "'reattached': 1" in summary and "'labelled': 5" in summary

    # Everything is in order now: the second run changes nothing and raises only what is left.
    plivo.sent.clear()
    with alert_scope() as raised:
        await sweep.sweep_plivo_account({})
    assert [m for m, *_ in plivo.sent if m != "GET"] == []
    assert set(raised) == {"plivo_number_foreign_application", "plivo_application_unknown"}


async def test_a_duplicate_of_ours_is_kept_while_the_number_list_is_not_whole(
    plivo: PlivoAccount,
) -> None:
    ours = plivo.app(plivo_hygiene.OUR_APPLICATION)
    duplicate = plivo.app(plivo_hygiene.OUR_APPLICATION)
    plivo.no_total = True

    await sweep.sweep_plivo_account({})

    assert set(plivo.apps) == {ours, duplicate}


async def test_without_plivo_keys_the_sweep_is_skipped(
    plivo: PlivoAccount, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "plivo_auth_id", None)
    assert await sweep.sweep_plivo_account({}) == "skipped"
    assert plivo.sent == []


async def test_what_could_not_be_put_right_is_retried_then_alarmed(plivo: PlivoAccount) -> None:
    tenant, agent = await _client()
    digits = _digits()
    plivo.number(digits)
    await _our_number(tenant, agent, digits)
    plivo.app(hold_name(f"+{_digits()}"))
    plivo.refuse = ("POST", f"/Number/{digits}/")

    with pytest.raises(Retry):
        await sweep.sweep_plivo_account({"job_try": 1})
    with alert_scope() as raised:
        await sweep.sweep_plivo_account({"job_try": 99})
    assert "plivo_account_sweep_incomplete" in raised


async def test_an_application_that_cannot_be_deleted_counts_as_a_failure(
    plivo: PlivoAccount,
) -> None:
    plivo.app(plivo_hygiene.OUR_APPLICATION)
    duplicate = plivo.app(plivo_hygiene.OUR_APPLICATION)
    plivo.refuse = ("DELETE", f"/Application/{duplicate}/")

    with alert_scope() as raised:
        await sweep.sweep_plivo_account({"job_try": 99})

    assert "plivo_account_sweep_incomplete" in raised and duplicate in plivo.apps


# --- a closed client's papers --------------------------------------------------------------


async def _papers(tenant: UUID, ref: str, status: str = "accepted") -> None:
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "INSERT INTO number_applications (id, tenant_id, account, status, vendor_ref, "
                "filed_by, sent_at, created_at, updated_at) VALUES (:id, :tid, 'plivo', "
                ":status, :ref, 'request', now(), now(), now())"
            ),
            {"id": uuid7(), "tid": tenant, "status": status, "ref": ref},
        )


async def _papers_row(tenant: UUID) -> Any:
    async with tenant_session(tenant) as session:
        return (
            await session.execute(
                text("SELECT status, note FROM number_applications WHERE account = 'plivo'")
            )
        ).one()


async def _audited(tenant: UUID) -> int:
    async with tenant_session(tenant) as session:
        return int(
            await session.scalar(
                text("SELECT count(*) FROM audit_log WHERE action = :a AND tenant_id = :t"),
                {"a": papers_withdrawal.AUDIT_ACTION, "t": tenant},
            )
            or 0
        )


async def _close(tenant: UUID) -> None:
    async with tenant_session(tenant) as session:
        await closure.close_account(session, tenant_id=tenant, reason="test", closed_by=None)


async def test_a_closed_clients_papers_go_once_its_last_number_is_released(
    plivo: PlivoAccount,
) -> None:
    tenant, agent = await _client()
    ref = str(uuid.uuid4())
    plivo.papers.add(ref)
    await _papers(tenant, ref)
    number_id = await _our_number(tenant, agent, _digits())

    assert await papers_withdrawal.withdraw_closed_account_papers(tenant) == "open"
    await _close(tenant)
    assert await papers_withdrawal.withdraw_closed_account_papers(tenant) == "numbers_left"
    assert plivo.deleted() == []

    async with tenant_session(tenant) as session:
        await session.execute(
            text("UPDATE phone_numbers SET released_at = now() WHERE id = :id"), {"id": number_id}
        )
    tally, failed = await hold_jobs.settle_tenant(tenant)

    assert failed == 0 and tally["papers_withdrawn"] == 1
    assert plivo.deleted() == [f"/PhoneNumber/Compliance/{ref}"]
    row = await _papers_row(tenant)
    assert row.status == "expired" and row.note == papers_withdrawal.WITHDRAWN_NOTE
    assert await _audited(tenant) == 1

    # Withdrawn once: the next pass finds nothing to do.
    assert await papers_withdrawal.withdraw_closed_account_papers(tenant) == "nothing"
    assert len(plivo.deleted()) == 1


async def test_papers_plivo_no_longer_holds_count_as_withdrawn(plivo: PlivoAccount) -> None:
    tenant, _agent = await _client()
    await _papers(tenant, str(uuid.uuid4()), status="suspended")
    await _close(tenant)

    assert await papers_withdrawal.withdraw_closed_account_papers(tenant) == "withdrawn"
    assert (await _papers_row(tenant)).status == "expired"


async def test_papers_plivo_will_not_delete_alarm_and_stay_as_they_were(
    plivo: PlivoAccount,
) -> None:
    tenant, _agent = await _client()
    ref = str(uuid.uuid4())
    plivo.papers.add(ref)
    await _papers(tenant, ref)
    await _close(tenant)
    plivo.refuse = ("DELETE", f"/PhoneNumber/Compliance/{ref}")

    with alert_scope() as raised:
        tally, _failed = await hold_jobs.settle_tenant(tenant)

    assert raised == ["number_papers_withdrawal_failed"] and tally["papers_failed"] == 1
    assert (await _papers_row(tenant)).status == "accepted"
    assert await _audited(tenant) == 0


async def test_a_changed_address_reaches_every_calls_application_of_ours(
    plivo: PlivoAccount, monkeypatch: pytest.MonkeyPatch
) -> None:
    main = plivo.app(plivo_hygiene.OUR_APPLICATION)
    client = plivo.app(plivo_hygiene.OUR_APPLICATION, sub=SA1)
    other = plivo.app("somebody-elses")
    plivo.number(_digits(), app_id=client, sub=SA1)
    monkeypatch.setattr(get_settings(), "webhook_base_url", "https://hooks.new.test")

    assert await refresh_plivo_addresses.run() == (
        "Plivo applications answering on our current address: 2"
    )

    for app_id in (main, client):
        app = plivo.apps[app_id]
        for key in ("answer_url", "hangup_url", "fallback_answer_url"):
            assert app[key].startswith("https://hooks.new.test/")
    assert plivo.apps[other]["answer_url"] == "https://x.test/"
    assert len(plivo.apps) == 3


async def test_without_plivo_keys_there_is_no_address_to_change(
    plivo: PlivoAccount, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(PlivoCarrier, "ready", lambda self: False)
    assert "nothing to change" in await refresh_plivo_addresses.run()
    assert plivo.sent == []
