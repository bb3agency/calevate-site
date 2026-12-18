"""Each paying client's own Plivo sub-account (D-1126): made at the first payment and before the
first filing, never for a free trial, its papers filed and its numbers bought in it with our main
credentials, checked daily, and deleted only once the closed account has nothing left in it.

The phone company is the stand-in of `number_papers_fakes`, answering what Plivo's pages describe
(`account/api/subaccount`, `numbers/compliance`, `numbers/phone-numbers`,
`numbers/account-phone-numbers`, `account/api/application`, read 11 Dec 2026)."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from apps.api.billing.first_payment import on_operator_conversion, on_payment_credited
from apps.api.billing.trials import start_trial
from apps.api.campaigns import carrier_accounts
from apps.api.campaigns.carrier_accounts import (
    check_carrier_account,
    close_carrier_account,
    ensure_carrier_account,
    read_carrier_account,
)
from apps.api.core.alerting import alert_scope
from apps.api.core.errors import ProblemError
from apps.api.core.queue import WORKER_MAX_TRIES
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import carrier_hold
from apps.api.engine.carrier_refusals import plivo_papers_refusal
from apps.api.engine.carriers import PlivoCarrier, install_carrier, line_of_number
from apps.api.engine.plivo_subaccounts import subaccount_of
from apps.api.ops import trial_number
from apps.workers import carrier_accounts as carrier_jobs
from apps.workers.fleet_walk import resumed_walk
from arq import Retry
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist
from tests.plivo_subaccount_fakes import MAIN_AUTH, PlivoReseller
from whyb_shared.engine import NumberSpec

pytestmark = [pytest.mark.rls, pytest.mark.asyncio]


async def _org() -> UUID:
    made = await create_org_with_receptionist(
        name="Sub Account Traders",
        slug=f"sub-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    return UUID(str(made["id"]))


async def _owed(tenant_id: UUID) -> list[dict[str, Any]]:
    async with untenanted_session() as session:
        rows = await session.execute(
            text(
                "SELECT payload FROM outbox_messages WHERE job = :job "
                "AND payload->>'tenant_id' = :t"
            ),
            {"job": carrier_accounts.CREATE_JOB, "t": str(tenant_id)},
        )
        return [dict(row) for row in rows.scalars()]


@pytest.fixture
def plivo(monkeypatch: pytest.MonkeyPatch) -> Any:
    there = PlivoReseller()
    monkeypatch.setattr(get_settings(), "plivo_auth_id", MAIN_AUTH)
    monkeypatch.setattr(get_settings(), "plivo_auth_token", "token")
    monkeypatch.setattr(get_settings(), "carrier", "plivo")
    install_carrier(PlivoCarrier(there.client()))
    yield there
    install_carrier(None)


def _on_plivo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "engine", "pipecat")


# --- the record ---------------------------------------------------------------------------------


async def test_a_clients_sub_account_is_invisible_to_every_other_client(
    plivo: PlivoReseller,
) -> None:
    mine, theirs = await _org(), await _org()
    await ensure_carrier_account(mine)
    async with tenant_session(theirs) as session:
        assert (await session.execute(text("SELECT count(*) FROM carrier_accounts"))).scalar() == 0
        assert await read_carrier_account(session, tenant_id=mine) is None
    async with tenant_session(mine) as session:
        assert (await session.execute(text("SELECT count(*) FROM carrier_accounts"))).scalar() == 1


async def test_it_is_made_once_switched_on_named_by_our_id_and_its_token_is_never_kept(
    plivo: PlivoReseller,
) -> None:
    tenant_id = await _org()
    first = await ensure_carrier_account(tenant_id)
    assert await ensure_carrier_account(tenant_id) == first
    (made,) = plivo.subaccounts.values()
    assert made == {
        "auth_id": first,
        "auth_token": "a-sub-account-token",
        "name": f"calevate-{tenant_id}",
        "enabled": True,
    }
    async with tenant_session(tenant_id) as session:
        row = (await session.execute(text("SELECT * FROM carrier_accounts"))).mappings().one()
    assert "a-sub-account-token" not in {str(v) for v in row.values()}
    assert (row["vendor_ref"], row["status"]) == (first, "active")


async def test_two_requests_at_once_make_one_sub_account(plivo: PlivoReseller) -> None:
    tenant_id = await _org()
    refs = await asyncio.gather(*(ensure_carrier_account(tenant_id) for _ in range(3)))
    assert len(set(refs)) == 1 and len(plivo.subaccounts) == 1


async def test_one_made_before_a_crash_is_found_by_name_and_one_switched_off_is_switched_on(
    plivo: PlivoReseller,
) -> None:
    tenant_id = await _org()
    for n in range(25):  # More than one page of the list.
        plivo.make_subaccount(f"someone-else-{n}")
    lost = plivo.make_subaccount(f"calevate-{tenant_id}", enabled=False)
    with alert_scope() as raised:
        assert await ensure_carrier_account(tenant_id) == lost
    assert len(plivo.subaccounts) == 26 and plivo.subaccounts[lost]["enabled"] is True
    assert raised == ["carrier_account_disabled"]


async def test_a_free_trial_gets_none(plivo: PlivoReseller) -> None:
    tenant_id = await _org()
    async with tenant_session(tenant_id) as session:
        await start_trial(session, tenant_id=tenant_id, days=14, actor_user_id=None)
    with pytest.raises(ProblemError) as refused:
        await ensure_carrier_account(tenant_id)
    assert refused.value.code == "carrier_account_on_trial" and plivo.subaccounts == {}


# --- the first payment ----------------------------------------------------------------------------


async def test_the_first_payment_and_an_operator_conversion_owe_it_once(
    plivo: PlivoReseller, monkeypatch: pytest.MonkeyPatch
) -> None:
    _on_plivo(monkeypatch)
    paid, converted = await _org(), await _org()
    async with tenant_session(paid) as session:
        await on_payment_credited(
            session, tenant_id=paid, amount_inr=Decimal("500.00"), via="manual_topup"
        )
        await on_payment_credited(
            session, tenant_id=paid, amount_inr=Decimal("500.00"), via="manual_topup"
        )
    async with tenant_session(converted) as session:
        assert await on_operator_conversion(session, tenant_id=converted)
    assert await _owed(paid) == [{"tenant_id": str(paid)}]
    assert await _owed(converted) == [{"tenant_id": str(converted)}]


async def test_nothing_is_owed_where_numbers_are_not_rented_on_plivo(
    plivo: PlivoReseller, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "engine", "bolna")
    tenant_id = await _org()
    async with tenant_session(tenant_id) as session:
        await on_payment_credited(
            session, tenant_id=tenant_id, amount_inr=Decimal("500.00"), via="manual_topup"
        )
    assert await _owed(tenant_id) == []
    assert await carrier_jobs.create_carrier_account({}, {"tenant_id": str(tenant_id)}) == (
        "not_on_plivo"
    )


async def test_the_job_retries_then_alarms_and_leaves_a_trial_alone(
    plivo: PlivoReseller, monkeypatch: pytest.MonkeyPatch
) -> None:
    _on_plivo(monkeypatch)
    tenant_id = await _org()
    payload = {"tenant_id": str(tenant_id)}

    async def down(_tenant_id: UUID) -> str:
        raise ProblemError(kind="dependency", code="engine_unreachable", title="x", detail="x")

    monkeypatch.setattr(carrier_jobs, "ensure_carrier_account", down)
    with pytest.raises(Retry):
        await carrier_jobs.create_carrier_account({"job_try": 1}, payload)
    with alert_scope() as raised:
        last = {"job_try": WORKER_MAX_TRIES}
        assert await carrier_jobs.create_carrier_account(last, payload) == "failed"
    assert raised == ["carrier_account_not_created"]

    async def broken(_tenant_id: UUID) -> str:
        raise RuntimeError("boom")

    monkeypatch.setattr(carrier_jobs, "ensure_carrier_account", broken)
    with pytest.raises(Retry):
        await carrier_jobs.create_carrier_account({"job_try": 1}, payload)
    monkeypatch.undo()
    _on_plivo(monkeypatch)
    async with tenant_session(tenant_id) as session:
        await start_trial(session, tenant_id=tenant_id, days=14, actor_user_id=None)
    assert await carrier_jobs.create_carrier_account({}, payload) == "on_trial"


# --- numbers, applications and papers in it -------------------------------------------------------


async def test_a_number_is_bought_into_it_answering_through_its_own_application(
    plivo: PlivoReseller,
) -> None:
    sub = plivo.make_subaccount("whyb-x")
    ref = plivo.paper("accepted", sub)
    carrier = PlivoCarrier(plivo.client())
    bought = await carrier.buy(
        NumberSpec(e164=f"+{plivo.sold}", application_ref=ref, account_ref=sub)
    )
    held = plivo.numbers[plivo.sold]
    app = plivo.voice_apps[held["application"].rstrip("/").rsplit("/", 1)[1]]
    assert (held["subaccount"], app["subaccount"], app["app_name"]) == (sub, sub, "calevate-calls")
    assert bought.account_ref == sub
    # The main account's own application is a different one, and both are found again.
    main = await carrier._application()
    assert plivo.voice_apps[main]["subaccount"] is None and main != app["app_id"]
    assert await carrier._application(sub) == app["app_id"]

    listed = {n.engine_number_ref: n.account_ref for n in await carrier.numbers()}
    assert listed == {plivo.sold: sub}

    await carrier.answer_here(bought.e164, plivo.sold, on=False)
    assert held["application"] is None
    await carrier.answer_here(bought.e164, plivo.sold, on=True)
    assert held["application"].endswith(f"/{app['app_id']}/")


async def test_our_own_application_is_found_behind_a_full_page_of_client_ones(
    plivo: PlivoReseller,
) -> None:
    carrier = PlivoCarrier(plivo.client())
    for n in range(21):
        await carrier._application(plivo.make_subaccount(f"whyb-{n}"))
    main = await carrier._application()
    # The main account's list holds every client's `calevate-calls` first, past one page.
    assert await carrier._application() == main
    mains = [a for a in plivo.voice_apps.values() if a["subaccount"] is None]
    assert [a["app_id"] for a in mains] == [main]


async def test_papers_filed_for_another_sub_account_are_refused_by_name(
    plivo: PlivoReseller,
) -> None:
    mine, theirs = plivo.make_subaccount("a"), plivo.make_subaccount("b")
    ref = plivo.paper("accepted", theirs)
    with pytest.raises(ProblemError) as refused:
        await PlivoCarrier(plivo.client()).buy(
            NumberSpec(e164=f"+{plivo.sold}", application_ref=ref, account_ref=mine)
        )
    assert refused.value.code == "carrier_papers_other_account" and plivo.numbers == {}
    assert "Plivo" not in str(refused.value.detail)


@pytest.mark.parametrize(
    ("status", "said", "code"),
    [
        (400, "Compliance application x was filed for another sub-account.", "papers_other"),
        (
            400,
            "Number 9180 is linked to compliance application x, which was filed for its "
            "sub-account. Keep the number on that sub-account.",
            "number_tied",
        ),
        (404, "There is no subaccount with auth_id SAXXXXXXXXXXXXXXXXXX", "account_missing"),
        (400, "Something else entirely", None),
        (500, "There is no subaccount with auth_id SAX", None),
    ],
)
async def test_plivos_sub_account_refusals_read_as_ours(
    status: int, said: str, code: str | None
) -> None:
    refused = plivo_papers_refusal(status, {"error": said})
    named = {
        "papers_other": "carrier_papers_other_account",
        "number_tied": "carrier_number_tied_to_account",
        "account_missing": "carrier_account_missing",
    }
    assert (refused.code if refused else None) == (named[code] if code else None)
    assert plivo_papers_refusal(400, None) is None


async def test_a_sub_account_is_read_from_an_id_or_a_uri() -> None:
    sub = "SA2025RK4E639VJFZAMM"
    assert subaccount_of({"subaccount": sub}) == sub
    assert subaccount_of({"sub_account": f"/v1/Account/MAX/Subaccount/{sub}/"}) == sub
    assert subaccount_of({"subaccount": None}) is None
    assert subaccount_of({"subaccount": "not an id!"}) is None
    assert subaccount_of({"subaccount": "/"}) is None


async def test_a_number_held_while_its_agent_is_broken_is_held_inside_its_sub_account(
    plivo: PlivoReseller,
) -> None:
    sub = plivo.make_subaccount("whyb-x")
    number = plivo.sold
    plivo.numbers[number] = {"number": number, "subaccount": sub, "application": None}
    e164 = f"+{number}"
    assert await carrier_hold.hold_number(e164, to="+919000000001")
    (held,) = plivo.voice_apps.values()
    assert held["subaccount"] == sub and held["app_name"] == carrier_hold.hold_name(e164)
    assert await carrier_hold.hold_number(e164, to="+919000000002")
    assert await carrier_hold.release_number(e164)
    assert plivo.voice_apps == {} and plivo.numbers[number]["application"] is None


async def test_a_number_our_main_account_holds_moves_into_the_client_before_it_is_linked(
    plivo: PlivoReseller,
) -> None:
    from apps.api.engine.number_papers import number_papers

    sub = plivo.make_subaccount("whyb-x")
    ref = plivo.paper("accepted", sub)
    plivo.numbers[plivo.sold] = {"number": plivo.sold, "subaccount": None}
    desk = number_papers("plivo")
    assert desk is not None
    await desk.link(f"+{plivo.sold}", ref, account_ref=sub)
    held = plivo.numbers[plivo.sold]
    assert held["subaccount"] == sub and held["compliance_application_id"] == ref
    # Linked where it already is: nothing moves.
    await desk.link(f"+{plivo.sold}", ref, account_ref=sub)
    # A number tied to another business's papers does not move, and says why.
    other = plivo.make_subaccount("whyb-y")
    with pytest.raises(ProblemError) as refused:
        await desk.link(f"+{plivo.sold}", ref, account_ref=other)
    assert refused.value.code == "carrier_number_tied_to_account"


async def test_a_desk_that_cannot_move_a_number_says_so() -> None:
    from apps.api.engine.number_papers import PlivoPapers

    async def request(*_a: Any, **_kw: Any) -> dict[str, Any]:
        return {"number": "918000000000", "subaccount": None}

    with pytest.raises(ProblemError) as refused:
        await PlivoPapers(request).link("+918000000000", "x", account_ref="SA2025RK4E639VJFZAMM")
    assert refused.value.code == "number_papers_refused"


# --- the daily check ---------------------------------------------------------------------------


async def test_one_switched_off_in_the_console_is_switched_on_and_one_gone_is_made_again(
    plivo: PlivoReseller,
) -> None:
    tenant_id = await _org()
    assert await check_carrier_account(tenant_id) == "none"
    sub = await ensure_carrier_account(tenant_id)
    assert await check_carrier_account(tenant_id) == "fine"
    plivo.subaccounts[sub]["enabled"] = False
    with alert_scope() as raised:
        assert await check_carrier_account(tenant_id) == "enabled_again"
    assert raised == ["carrier_account_disabled"] and plivo.subaccounts[sub]["enabled"] is True
    del plivo.subaccounts[sub]
    with alert_scope() as raised:
        assert await check_carrier_account(tenant_id) == "missing"
    assert raised == ["carrier_account_missing"]
    async with tenant_session(tenant_id) as session:
        kept = await read_carrier_account(session, tenant_id=tenant_id)
    assert kept is not None and kept.status == "missing"
    again = await ensure_carrier_account(tenant_id)
    assert again != sub and again in plivo.subaccounts


# --- closing ------------------------------------------------------------------------------------


async def _close(tenant_id: UUID) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE organizations SET status = 'churned', "
                "closed_at = now() - interval '40 days', "
                "erase_after = now() - interval '1 day' WHERE id = :t"
            ),
            {"t": tenant_id},
        )


async def test_a_closed_accounts_sub_account_is_deleted_once_it_is_empty(
    plivo: PlivoReseller, monkeypatch: pytest.MonkeyPatch
) -> None:
    _on_plivo(monkeypatch)
    tenant_id, open_one = await _org(), await _org()
    sub = await ensure_carrier_account(tenant_id)
    await ensure_carrier_account(open_one)
    await _close(tenant_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, e164, series, dlt_status, provider, "
                "direction, created_at, updated_at) VALUES (gen_random_uuid(), :t, :e, "
                "'standard', 'registered', 'pipecat', 'both', now(), now())"
            ),
            {"t": tenant_id, "e": f"+{plivo.sold}"},
        )
    assert await close_carrier_account(tenant_id) == "numbers_held"
    async with tenant_session(tenant_id) as session:
        await session.execute(text("UPDATE phone_numbers SET released_at = now()"))

    # Still rented there though released here: left alone and alarmed.
    plivo.numbers[plivo.sold] = {"number": plivo.sold, "subaccount": sub}
    with alert_scope() as raised:
        assert await close_carrier_account(tenant_id) == "still_holds"
    assert raised == ["carrier_account_still_holds_numbers"] and sub in plivo.subaccounts
    del plivo.numbers[plivo.sold]

    papers, expired = plivo.paper("accepted", sub), plivo.paper("expired", sub)
    app = await PlivoCarrier(plivo.client())._application(sub)

    async def only_these(name: str, tenants: Any, budget: Any) -> Any:
        async for t in resumed_walk(
            name, [t for t in tenants if t in (tenant_id, open_one)], budget
        ):
            yield t

    monkeypatch.setattr(carrier_jobs, "resumed_walk", only_these)
    tally = await carrier_jobs.check_carrier_accounts({})
    assert '"closed": 1' in tally and '"fine": 1' in tally
    assert plivo.deleted_subaccounts == [(sub, "false")]
    assert papers not in plivo.applications and expired in plivo.applications
    assert app not in plivo.voice_apps
    async with tenant_session(tenant_id) as session:
        kept = await read_carrier_account(session, tenant_id=tenant_id)
    assert kept is not None and kept.status == "closed" and kept.closed_at is not None
    assert await close_carrier_account(tenant_id) == "none"


async def test_the_check_does_nothing_off_plivo_and_counts_what_it_could_not_read(
    plivo: PlivoReseller, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "engine", "bolna")
    assert '"fine": 0' in await carrier_jobs.check_carrier_accounts({})
    _on_plivo(monkeypatch)
    tenant_id = await _org()
    await ensure_carrier_account(tenant_id)

    async def only_this(name: str, tenants: Any, budget: Any) -> Any:
        yield tenant_id

    async def unreadable(_tenant_id: UUID) -> str:
        raise ProblemError(kind="dependency", code="engine_unreachable", title="x", detail="x")

    monkeypatch.setattr(carrier_jobs, "resumed_walk", only_this)
    monkeypatch.setattr(carrier_jobs, "check_carrier_account", unreadable)
    assert '"failed": 1' in await carrier_jobs.check_carrier_accounts({})


async def test_a_missing_one_of_a_closed_account_is_simply_marked_closed(
    plivo: PlivoReseller,
) -> None:
    tenant_id = await _org()
    sub = await ensure_carrier_account(tenant_id)
    del plivo.subaccounts[sub]
    await check_carrier_account(tenant_id)
    assert await close_carrier_account(tenant_id) == "closed"
    assert plivo.deleted_subaccounts == []


# --- the shared trial number ----------------------------------------------------------------------


async def test_the_shared_trial_number_is_only_ever_one_of_our_main_account(
    plivo: PlivoReseller, monkeypatch: pytest.MonkeyPatch
) -> None:
    sub = plivo.make_subaccount("whyb-x")
    ours, theirs = "918011110001", "918011110002"
    plivo.numbers[ours] = {"number": ours, "voice_enabled": True, "subaccount": None}
    plivo.numbers[theirs] = {"number": theirs, "voice_enabled": True, "subaccount": sub}
    carrier = PlivoCarrier(plivo.client())

    class _Engine:
        async def list_engine_numbers(self) -> Any:
            return await carrier.numbers()

    monkeypatch.setattr(trial_number, "get_engine", lambda: _Engine())

    async def nobody() -> set[str]:
        return set()

    monkeypatch.setattr(trial_number, "recorded_number_digits", nobody)
    assert [c.e164 for c in await trial_number.trial_number_candidates()] == [f"+{ours}"]


async def test_papers_are_filed_and_read_for_the_clients_sub_account() -> None:
    import json

    from apps.api.engine.number_papers import BusinessPapers, Paper, PlivoPapers

    sub = "SA2025RK4E639VJFZAMM"
    asked: list[tuple[str, str, dict[str, Any]]] = []

    async def request(method: str, path: str, **kw: Any) -> dict[str, Any]:
        asked.append((method, path, kw))
        if path.endswith("Requirements"):
            kind = {"document_type_id": "d1", "name": "GST Certificate", "required_fields": []}
            return {"document_types": [kind]}
        if method == "GET" and path.endswith("/Compliance/"):
            return {"compliances": []}
        if method == "GET":
            return {"compliance": {"compliance_id": "c1", "status": "submitted"}}
        return {"compliance_id": "c1"}

    desk = PlivoPapers(request)
    business = BusinessPapers(
        legal_name="Walk Traders",
        owner_name="Asha Rao",
        gstin=None,
        papers=(Paper(kind="gst", filename="g.txt", content_type="text/plain", data=b"x"),),
    )
    assert await desk.find(business, marker="m", account_ref=sub) is None
    await desk.send(business, marker="m", rejected_ref=None, account_ref=sub)
    await desk.send(business, marker="m", rejected_ref="c1", account_ref=sub)
    assert (await desk.read("c1", account_ref=sub)) is not None
    await desk.read("c1")
    listed, _req, filed, _req2, corrected, read, read_main = asked
    assert listed[2]["params"]["subaccount"] == sub
    assert json.loads(filed[2]["data"]["data"])["subaccount"] == sub
    assert filed[2]["refusal"] is plivo_papers_refusal
    # `subaccount` "cannot be changed" on a correction, so it is left out.
    assert corrected[0] == "PATCH" and "subaccount" not in json.loads(corrected[2]["data"]["data"])
    assert read[2]["params"] == {"subaccount": sub} and read_main[2]["params"] == {}


# --- calls on a client's number -------------------------------------------------------------


async def test_a_call_on_a_clients_number_is_handled_acting_as_its_sub_account(
    plivo: PlivoReseller,
) -> None:
    sub = plivo.make_subaccount("whyb-x")
    plivo.numbers[plivo.sold] = {"number": plivo.sold, "subaccount": sub}
    plivo.numbers["918011112222"] = {"number": "918011112222", "subaccount": None}
    plivo.sub_calls[sub] = {
        "c-1": {"call_uuid": "c-1", "call_duration": "30", "call_direction": "outbound"}
    }
    main = PlivoCarrier(plivo.client())
    moved = await line_of_number(main, f"+{plivo.sold}")
    assert isinstance(moved, PlivoCarrier) and moved.subaccount == sub
    stated = await moved.call("c-1")
    assert stated is not None and stated.duration_s == 30
    # Already acting as it, or no number to go by: the line is used as it is.
    assert await line_of_number(moved, f"+{plivo.sold}") is moved
    assert await line_of_number(main, None) is main
    # Our main account's number (the trial shared line) stays on our account.
    assert await line_of_number(main, "+918011112222") is main
    with pytest.raises(TypeError):
        await moved.acting_as(sub)
    assert await moved.every_account() == ([moved], 0)


async def test_a_number_nobody_holds_falls_back_to_our_account_except_for_a_dial(
    plivo: PlivoReseller,
) -> None:
    main = PlivoCarrier(plivo.client())
    assert await line_of_number(main, "+918099999999") is main
    with pytest.raises(ProblemError):
        await line_of_number(main, "+918099999999", strict=True)


async def test_a_dial_from_a_clients_number_is_placed_by_its_sub_account(
    plivo: PlivoReseller,
) -> None:
    sub = plivo.make_subaccount("whyb-x")
    plivo.numbers[plivo.sold] = {"number": plivo.sold, "subaccount": sub}
    line = await line_of_number(PlivoCarrier(plivo.client()), f"+{plivo.sold}", strict=True)
    placed = await line.dial(
        to="+919000000001", caller_id=f"+{plivo.sold}", ref="r", time_limit_s=60, movable=False
    )
    assert placed == "r-1"
    assert plivo.sub_dials[sub][0]["from"] == plivo.sold


async def test_every_account_skips_and_counts_a_sub_account_it_cannot_act_as(
    plivo: PlivoReseller, monkeypatch: pytest.MonkeyPatch
) -> None:
    good, bad = plivo.make_subaccount("a"), plivo.make_subaccount("b")
    plivo.make_subaccount("off", enabled=False)
    plivo.subaccounts[bad]["auth_token"] = ""
    main = PlivoCarrier(plivo.client())
    accounts, unread = await main.every_account()
    assert [a.subaccount for a in accounts] == [None, good] and unread == 1
