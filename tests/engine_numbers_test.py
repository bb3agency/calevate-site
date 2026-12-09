"""Numbers rented in ThinnestAI's console: record, price, attach, reconcile (D-691).

The vendor is a mock built from `thinnest-findings/mirror/snapshots/2026-10-08/pages/
api-reference/phone-numbers/`: `GET /phone-numbers/{number}` carries `agent` and
`callingAgent` (`get-phone-number.md:405-418`); `PATCH` applies `label`, `agent`,
`callingAgent` in that order and "a refusal stops there with the earlier changes kept"
(`update-phone-number.md:7`); `GET /phone-numbers/business-details` reports the workspace's
application (`get-business-details.md:412-470`).
"""

from __future__ import annotations

import json
import secrets
import uuid
from collections.abc import Iterator, Sequence
from decimal import Decimal
from typing import Any

import httpx
import pytest
from apps.api.admin import number_routes
from apps.api.campaigns import engine_numbers, number_catalog
from apps.api.campaigns.number_pricing import record_attested_price_inr
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine.fake import FakeEngine
from apps.api.engine.thinnest_numbers import ThinnestNumbers, set_thinnest_numbers
from apps.api.main import app
from apps.api.ops import config_service
from apps.workers import number_rental
from calevate_shared.engine import ProvisionedNumber
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist

PRICE = Decimal("499.00")


def _number() -> str:
    """A rented Indian number as the vendor spells it: digits with the country code."""
    return f"9180{secrets.randbelow(10**8):08d}"


class FakeVendor:
    """ThinnestAI's numbers, in memory."""

    def __init__(self) -> None:
        self.numbers: dict[str, dict[str, Any]] = {}
        self.patches: list[tuple[str, dict[str, Any]]] = []
        self.refuse_calling_agent = False
        self.business: dict[str, Any] = {"status": "accepted", "canRent": True}

    def hold(self, number: str, *, rented: bool = True, agent: str | None = None) -> None:
        self.numbers[number] = {
            "number": number,
            "label": None,
            "source": "rented" if rented else "brought",
            "agent": agent,
            "since": "2026-10-08T07:15:40Z",
            "provider": None,
            "callingAgent": None,
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1")
        if path == "/phone-numbers/business-details":
            return httpx.Response(200, json=self.business)
        number = path.removeprefix("/phone-numbers/")
        row = self.numbers.get(number)
        if row is None:
            return httpx.Response(404, json={"error": "Not found.", "code": "not_found"})
        if request.method == "GET":
            return httpx.Response(200, json=row)
        body = json.loads(request.content)
        self.patches.append((number, body))
        if "agent" in body:
            row["agent"] = body["agent"]
        if "callingAgent" in body:
            if self.refuse_calling_agent:
                return httpx.Response(409, json={"error": "Turn voice on.", "code": "conflict"})
            row["callingAgent"] = body["callingAgent"]
        return httpx.Response(200, json=row)


class _ListingEngine(FakeEngine):
    name = "thinnest"

    def __init__(self, vendor: FakeVendor) -> None:
        super().__init__()
        self._vendor = vendor

    async def list_engine_numbers(self) -> Sequence[ProvisionedNumber]:
        return [
            ProvisionedNumber(
                e164=f"+{row['number']}",
                provider="thinnest",
                engine_number_ref=row["number"],
                engine_owned=row["source"] == "rented",
                answering_agent_ref=row["agent"],
            )
            for row in self._vendor.numbers.values()
        ]


@pytest.fixture
def vendor(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeVendor]:
    import apps.api.engine as engine_module

    fake = FakeVendor()
    set_thinnest_numbers(
        ThinnestNumbers(
            api_key="ta_live_test",
            client=httpx.AsyncClient(
                transport=httpx.MockTransport(fake.handler),
                base_url="https://app.thinnest.ai/api/v1",
            ),
        )
    )
    previous = dict(engine_module._instances)
    engine_module._instances["thinnest"] = _ListingEngine(fake)
    monkeypatch.setattr(get_settings(), "engine", "thinnest")
    try:
        yield fake
    finally:
        set_thinnest_numbers(None)
        engine_module._instances.clear()
        engine_module._instances.update(previous)


@pytest.fixture
def alerts(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    raised: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        engine_numbers, "alert", lambda _kind, code, **kw: raised.append((code, kw))
    )
    return raised


async def _admin() -> tuple[uuid.UUID, dict[str, str]]:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    return admin_id, {"Authorization": f"Bearer dev:admin:{admin_id}"}


async def _attested(admin_id: uuid.UUID) -> None:
    async with untenanted_session() as session:
        await record_attested_price_inr(
            session, inr_per_month=PRICE, source="console, D-681", attested_by=admin_id
        )


async def _client_with_agent(direction: str = "inbound") -> tuple[uuid.UUID, uuid.UUID, str]:
    created = await create_org_with_receptionist(
        name="Console Numbers",
        slug=f"cn-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id, agent_id = uuid.UUID(str(created["id"])), uuid.UUID(str(created["agent_id"]))
    ref = f"ag_{uuid.uuid4()}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE agents SET engine = 'thinnest', engine_agent_ref = :r, status = 'live', "
                "direction = :d WHERE id = :a"
            ),
            {"r": ref, "a": agent_id, "d": direction},
        )
        await session.execute(
            text(
                "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
                "active, created_at, updated_at) VALUES ('thinnest', :ref, :tid, :aid, true, "
                "now(), now())"
            ),
            {"ref": ref, "tid": tenant_id, "aid": agent_id},
        )
    return tenant_id, agent_id, ref


async def _post(path: str, body: dict[str, Any], headers: dict[str, str]) -> httpx.Response:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
        return await client.post(path, json=body, headers=headers)


async def _record(
    tenant_id: uuid.UUID, body: dict[str, Any], headers: dict[str, str]
) -> httpx.Response:
    """ "Record this number", confirmed: it collects a month and starts a renewal (D-731)."""
    return await _post(
        f"/v1/admin/numbers/tenants/{tenant_id}/engine/record",
        body,
        {**headers, "X-Confirm-Action": f"record_engine_number:{tenant_id}"},
    )


async def _get(path: str, headers: dict[str, str]) -> httpx.Response:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as client:
        return await client.get(path, headers=headers)


def _code(response: httpx.Response) -> str:
    return str(response.json()["type"]).rsplit("/", 1)[-1]


async def _row(tenant_id: uuid.UUID, number_id: str) -> Any:
    async with tenant_session(tenant_id) as session:
        return (
            await session.execute(
                text(
                    "SELECT provider, engine_number_ref, engine_owned, client_inr_per_month, "
                    "agent_id, series FROM phone_numbers WHERE id = :id"
                ),
                {"id": number_id},
            )
        ).one()


# --- record this number ----------------------------------------------------------------


async def test_record_this_number_prices_it_attaches_it_and_it_renews(vendor: FakeVendor) -> None:
    admin_id, headers = await _admin()
    await _attested(admin_id)
    tenant_id, agent_id, ref = await _client_with_agent()
    number = _number()
    vendor.hold(number)

    page = await _get(f"/v1/admin/numbers/tenants/{tenant_id}/engine", headers)
    listed = {n["e164"]: n for n in page.json()["numbers"]}
    assert listed[f"+{number}"]["number_id"] is None

    recorded = await _record(
        tenant_id,
        {"e164": f"+{number}", "direction": "both", "agent_id": str(agent_id)},
        headers,
    )

    assert recorded.status_code == 201, recorded.text
    body = recorded.json()
    assert Decimal(body["client_inr_per_month"]) == PRICE
    assert body["platform_attachment"] == "applied"
    assert body["series"] == "standard"
    provider, engine_ref, owned, inr, bound, _series = await _row(tenant_id, body["number_id"])
    assert (provider, engine_ref, owned, inr, bound) == ("thinnest", number, True, PRICE, agent_id)
    # Our binding is the vendor's now: the agent's own line, lent to nobody else.
    assert (vendor.numbers[number]["agent"], vendor.numbers[number]["callingAgent"]) == (ref, None)

    page = await _get(f"/v1/admin/numbers/tenants/{tenant_id}/engine", headers)
    listed = {n["e164"]: n for n in page.json()["numbers"]}
    assert listed[f"+{number}"]["number_id"] == body["number_id"]
    async with tenant_session(tenant_id) as session:
        renewing = {str(r[0]) for r in (await session.execute(text(number_rental._RENEWING))).all()}
    assert body["number_id"] in renewing


async def test_recording_a_console_number_takes_the_step_up_recording_by_hand_does(
    vendor: FakeVendor,
) -> None:
    admin_id, headers = await _admin()
    await _attested(admin_id)
    tenant_id, _agent_id, _ref = await _client_with_agent()
    number = _number()
    vendor.hold(number)

    refused = await _post(
        f"/v1/admin/numbers/tenants/{tenant_id}/engine/record", {"e164": f"+{number}"}, headers
    )

    assert (refused.status_code, _code(refused)) == (403, "step_up_required")
    assert vendor.patches == []
    async with tenant_session(tenant_id) as session:
        recorded = (
            await session.execute(
                text("SELECT count(*) FROM phone_numbers WHERE engine_number_ref = :n"),
                {"n": number},
            )
        ).scalar_one()
    assert recorded == 0


async def test_a_brought_number_is_recorded_unpriced(vendor: FakeVendor) -> None:
    _admin_id, headers = await _admin()
    tenant_id, _agent_id, _ref = await _client_with_agent()
    number = _number()
    vendor.hold(number, rented=False)

    recorded = await _record(tenant_id, {"e164": f"+{number}"}, headers)

    assert recorded.status_code == 201, recorded.text
    assert recorded.json()["client_inr_per_month"] is None
    assert recorded.json()["platform_attachment"] == "unchanged"


async def test_a_number_the_platform_does_not_hold_or_another_client_answers_is_refused(
    vendor: FakeVendor,
) -> None:
    admin_id, headers = await _admin()
    await _attested(admin_id)
    tenant_id, _agent_id, _ref = await _client_with_agent()
    _neighbour, _their_agent, their_ref = await _client_with_agent()
    theirs = _number()
    vendor.hold(theirs, agent=their_ref)

    absent = await _record(tenant_id, {"e164": f"+{_number()}"}, headers)
    taken = await _record(tenant_id, {"e164": f"+{theirs}"}, headers)

    assert (absent.status_code, _code(absent)) == (422, "engine_number_not_held")
    assert (taken.status_code, _code(taken)) == (409, "engine_number_answered_by_other_client")
    assert vendor.patches == []


async def test_a_calevate_number_is_offered_only_while_no_client_and_no_test_call_uses_it(
    vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch, platform_line: Any
) -> None:
    """Founder, 3 Nov 2026: a Calevate number given to one client is that client's alone, and
    never one free-trial or forwarding test calls ring from."""
    admin_id, headers = await _admin()
    await _attested(admin_id)
    tenant_id, _agent_id, _ref = await _client_with_agent()
    neighbour, _their_agent, _their_ref = await _client_with_agent()
    trial, forwarding, given, free = _number(), _number(), _number(), _number()
    for number in (trial, forwarding, given, free):
        vendor.hold(number)
    await platform_line("trial_caller_number", f"+{trial}")
    await platform_line("forwarding_test_second_number", f"+{forwarding}")
    assert (await _record(neighbour, {"e164": f"+{given}"}, headers)).status_code == 201

    page = await _get(f"/v1/admin/numbers/tenants/{tenant_id}/engine", headers)
    listed = {n["e164"]: n for n in page.json()["numbers"]}
    assert f"+{given}" not in listed
    assert page.json()["other_numbers"] >= 1
    assert listed[f"+{free}"]["test_line"] is False
    # Any number may be given, a test line too (founder, 3 Nov 2026): it is offered, marked.
    assert listed[f"+{trial}"]["test_line"] is True
    assert listed[f"+{forwarding}"]["test_line"] is True

    async def busy(_session: Any) -> int:
        return 1

    async def idle(_session: Any) -> int:
        return 0

    monkeypatch.setattr(number_routes, "calls_on_platform_lines", busy)
    refused = await _record(tenant_id, {"e164": f"+{trial}"}, headers)
    assert (refused.status_code, _code(refused)) == (409, "trial_call_on_number")

    monkeypatch.setattr(number_routes, "calls_on_platform_lines", idle)
    given_trial = await _record(tenant_id, {"e164": f"+{trial}"}, headers)
    assert given_trial.status_code == 201, given_trial.text
    # Taken off test use first: free trials place no test call until another is set.
    async with untenanted_session() as session:
        stored = (
            await session.execute(
                text("SELECT value FROM platform_settings WHERE key = 'trial_caller_number'")
            )
        ).scalar_one()
    assert stored is None


async def test_a_refused_record_puts_the_test_line_back(
    vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The release commits before the record. A record then refused (here: another client's
    agent answers the number) left the trial line cleared, so every free trial stopped
    placing test calls for a number no client got."""
    admin_id, headers = await _admin()
    await _attested(admin_id)
    tenant_id, _agent_id, _ref = await _client_with_agent()
    _neighbour, _their_agent, their_ref = await _client_with_agent()
    trial = _number()
    vendor.hold(trial, agent=their_ref)
    from apps.api.ops.config_service import current_revision, set_value

    async with untenanted_session() as session:
        await set_value(
            session,
            key="trial_caller_number",
            value=f"+{trial}",
            note="fixture",
            actor_id=admin_id,
            expected_revision=await current_revision(session, "trial_caller_number"),
        )
    monkeypatch.setattr(get_settings(), "trial_caller_number", f"+{trial}")

    async def idle(_session: Any) -> int:
        return 0

    monkeypatch.setattr(number_routes, "calls_on_platform_lines", idle)
    refused = await _record(tenant_id, {"e164": f"+{trial}"}, headers)

    assert (refused.status_code, _code(refused)) == (409, "engine_number_answered_by_other_client")
    async with untenanted_session() as session:
        stored = (
            await session.execute(
                text("SELECT value FROM platform_settings WHERE key = 'trial_caller_number'")
            )
        ).scalar_one()
        await set_value(
            session,
            key="trial_caller_number",
            value=None,
            note="fixture cleanup",
            actor_id=admin_id,
            expected_revision=await current_revision(session, "trial_caller_number"),
        )
    assert stored == f"+{trial}"


async def test_a_test_line_saved_on_another_process_is_released_and_audited(
    vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch, platform_line: Any
) -> None:
    """This process's settings still say no trial number; another process has just saved
    one. Giving that number to a client takes it off test use first, read as committed, and
    the release's audit row says what the setting was and what it is now."""
    admin_id, headers = await _admin()
    await _attested(admin_id)
    tenant_id, _agent_id, _ref = await _client_with_agent()
    trial = _number()
    vendor.hold(trial)
    monkeypatch.setattr(get_settings(), "trial_caller_number", None)
    await platform_line("trial_caller_number", f"+{trial}")
    summaries: list[dict[str, Any]] = []
    real_write_audit = config_service.write_audit

    async def spy(session: Any, **kwargs: Any) -> Any:
        if kwargs.get("action") == "platform.config_set":
            summaries.append(kwargs["summary"])
        return await real_write_audit(session, **kwargs)

    monkeypatch.setattr(config_service, "write_audit", spy)

    recorded = await _record(tenant_id, {"e164": f"+{trial}"}, headers)
    assert recorded.status_code == 201, recorded.text

    async with untenanted_session() as session:
        stored = (
            await session.execute(
                text("SELECT value FROM platform_settings WHERE key = 'trial_caller_number'")
            )
        ).scalar_one()
    assert stored is None
    assert len(summaries) == 1, "the release must leave one audit row"
    assert summaries[0]["config_key"] == "trial_caller_number"
    assert summaries[0]["old"] == f"+{trial}"
    assert summaries[0]["new"] is None


async def _store_platform_line(key: str, e164: str | None, admin_id: uuid.UUID) -> None:
    """A console row for one platform line, written past the save checks."""
    async with untenanted_session() as session:
        if e164 is None:
            await session.execute(text("DELETE FROM platform_settings WHERE key = :k"), {"k": key})
            return
        await session.execute(
            text(
                "INSERT INTO platform_settings (key, value, updated_by, note) "
                "VALUES (:k, CAST(:v AS jsonb), :by, 'fixture') ON CONFLICT (key) DO UPDATE "
                "SET value = EXCLUDED.value"
            ),
            {"k": key, "v": json.dumps(e164), "by": admin_id},
        )


async def test_the_trial_number_may_not_be_the_forwarding_tests_second_number(
    vendor: FakeVendor,
) -> None:
    """The forwarding test rings from both numbers at once; the second number's save refused
    the trial number, and the trial number's save must refuse the second number too. The
    check reads the second number as committed, not this process's last refresh, which can
    predate a save another process has just made."""
    from apps.api.ops.config_service import current_revision, set_value

    admin_id, _headers = await _admin()
    second = _number()
    vendor.hold(second)
    await _store_platform_line("forwarding_test_second_number", f"+{second}", admin_id)
    assert get_settings().forwarding_test_second_number is None
    try:
        async with untenanted_session() as session:
            with pytest.raises(ProblemError) as refused:
                await set_value(
                    session,
                    key="trial_caller_number",
                    value=f"+{second}",
                    note="same as the second number",
                    actor_id=admin_id,
                    expected_revision=await current_revision(session, "trial_caller_number"),
                )
        assert refused.value.code == "forwarding_second_number_is_trial_number"
    finally:
        await _store_platform_line("forwarding_test_second_number", None, admin_id)


async def test_one_number_saved_to_both_platform_lines_at_once_is_refused_once(
    vendor: FakeVendor,
) -> None:
    """Two operators give the same number, one as the trial number and one as the second
    number. The console's lock is per key, so without one lock for the pair each save reads
    the other key's old value and both land, leaving the forwarding test ringing twice from
    one number."""
    import asyncio

    from apps.api.ops import config_service

    admin_id, _headers = await _admin()
    shared = _number()
    vendor.hold(shared)
    trial_checked = asyncio.Event()
    release_trial = asyncio.Event()

    async def save_trial() -> None:
        async with untenanted_session() as session:
            await config_service._gated_value(session, "trial_caller_number", f"+{shared}")
            await session.execute(
                text(
                    "INSERT INTO platform_settings (key, value, updated_by, note) "
                    "VALUES ('trial_caller_number', CAST(:v AS jsonb), :by, 't') "
                    "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
                ),
                {"v": json.dumps(f"+{shared}"), "by": admin_id},
            )
            trial_checked.set()
            await release_trial.wait()

    async def save_second() -> None:
        await trial_checked.wait()
        async with untenanted_session() as session:
            await config_service._gated_value(
                session, "forwarding_test_second_number", f"+{shared}"
            )

    try:
        trial = asyncio.create_task(save_trial())
        second = asyncio.create_task(save_second())
        # The trial task's own failure ends the wait too, rather than hanging the suite.
        checked = asyncio.create_task(trial_checked.wait())
        await asyncio.wait({trial, checked}, timeout=30, return_when=asyncio.FIRST_COMPLETED)
        if trial.done():
            second.cancel()
            trial.result()
        await asyncio.sleep(0.3)
        release_trial.set()
        await trial
        with pytest.raises(ProblemError) as raised:
            await second
        assert raised.value.code == "forwarding_second_number_is_trial_number"
    finally:
        await _store_platform_line("trial_caller_number", None, admin_id)


async def test_the_trial_number_answered_by_calevates_line_agent_can_be_given(
    vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Founder, 4 Nov 2026: giving the shared trial number was refused as "another client's
    agent answers it" — the agent was Calevate's own line agent, and the one it was lent to
    for calling out was the last trial client's."""
    admin_id, headers = await _admin()
    await _attested(admin_id)
    tenant_id, agent_id, ref = await _client_with_agent()
    _trial_client, _trial_agent, trial_ref = await _client_with_agent()
    trial = _number()
    vendor.hold(trial, agent="ag_line")
    vendor.numbers[trial]["callingAgent"] = trial_ref
    monkeypatch.setattr(engine_numbers, "_TRIAL_LINE_AGENT", "ag_line")
    monkeypatch.setattr(get_settings(), "trial_caller_number", f"+{trial}")

    async def idle(_session: Any) -> int:
        return 0

    monkeypatch.setattr(number_routes, "calls_on_platform_lines", idle)
    page = await _get(f"/v1/admin/numbers/tenants/{tenant_id}/engine", headers)
    assert {n["e164"]: n for n in page.json()["numbers"]}[f"+{trial}"]["unassigned"] is True

    given = await _record(tenant_id, {"e164": f"+{trial}", "agent_id": str(agent_id)}, headers)

    assert given.status_code == 201, given.text
    assert vendor.numbers[trial]["agent"] == ref
    assert vendor.numbers[trial]["callingAgent"] is None


async def test_a_rented_number_is_recorded_unpriced_until_a_price_is_set(
    vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Founder, 4 Nov 2026: giving a client a number Calevate holds was refused while no
    monthly number price was attested. It is recorded, the client is not charged, and the
    daily sweep prices it from its next renewal once a price is set."""
    _admin_id, headers = await _admin()
    tenant_id, _agent_id, _ref = await _client_with_agent()
    number = _number()
    vendor.hold(number)

    async def no_price(_session: Any) -> None:
        return None

    monkeypatch.setattr(engine_numbers, "attested_price_inr", no_price)

    recorded = await _record(tenant_id, {"e164": f"+{number}"}, headers)

    assert recorded.status_code == 201, recorded.text
    assert recorded.json()["awaiting_price"] is True
    assert recorded.json()["client_inr_per_month"] is None
    assert recorded.json()["first_period"] is None


async def test_the_record_route_refuses_off_the_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    _admin_id, headers = await _admin()
    tenant_id, _agent_id, _ref = await _client_with_agent()
    monkeypatch.setattr(get_settings(), "engine", "fake")
    refused = await _record(tenant_id, {"e164": f"+{_number()}"}, headers)
    assert _code(refused) == "number_provider_not_on_this_engine"


async def test_an_unknown_client_has_no_number_list_rather_than_an_empty_one() -> None:
    """A mistyped client id is a 404, as on the sibling reads, not an `[]` that reads as
    "this client has no numbers", and no audited read of a client that does not exist."""
    _admin_id, headers = await _admin()
    missing = uuid.uuid4()

    listed = await _get(f"/v1/admin/numbers/tenants/{missing}", headers)

    assert listed.status_code == 404, listed.text
    async with untenanted_session() as session:
        trail = (
            await session.execute(
                text("SELECT count(*) FROM audit_log WHERE tenant_id = :t"), {"t": missing}
            )
        ).scalar_one()
    assert trail == 0


async def test_a_hand_entered_number_is_checked_against_the_platforms_list(
    vendor: FakeVendor,
) -> None:
    admin_id, headers = await _admin()
    await _attested(admin_id)
    tenant_id, _agent_id, _ref = await _client_with_agent()
    number = _number()
    vendor.hold(number)
    base = {"series": "standard", "provider": "thinnest", "direction": "both"}
    path = f"/v1/admin/tenants/{tenant_id}/numbers"
    # Recording a number is a step-up write (D-731); a `dev:` token needs only the echo.
    headers = {**headers, "X-Confirm-Action": f"provision_number:{tenant_id}"}

    absent = await _post(path, {**base, "e164": f"+{_number()}"}, headers)
    wrong_ref = await _post(
        path, {**base, "e164": f"+{number}", "engine_number_ref": "9100000000"}, headers
    )
    recorded = await _post(path, {**base, "e164": f"+{number}"}, headers)

    assert _code(absent) == "engine_number_not_held"
    assert _code(wrong_ref) == "engine_number_ref_mismatch"
    assert recorded.status_code == 201, recorded.text
    _provider, engine_ref, owned, inr, _bound, _series = await _row(
        tenant_id, recorded.json()["id"]
    )
    assert (engine_ref, owned, inr) == (number, True, PRICE)


# --- attaching ---------------------------------------------------------------------------


async def test_attaching_points_the_platform_and_a_partial_apply_alarms(
    vendor: FakeVendor, alerts: list[tuple[str, dict[str, Any]]]
) -> None:
    _admin_id, headers = await _admin()
    tenant_id, agent_id, ref = await _client_with_agent()
    number = _number()
    vendor.hold(number, rented=False)
    number_id = (await _record(tenant_id, {"e164": f"+{number}"}, headers)).json()["number_id"]
    # Somebody lent it to a stranger in the console, and the vendor will now refuse the
    # `callingAgent` half: `agent` is applied first and kept.
    vendor.numbers[number]["callingAgent"] = "ag_stranger"
    vendor.refuse_calling_agent = True

    attached = await _post(
        f"/v1/admin/tenants/{tenant_id}/numbers/{number_id}/agent",
        {"agent_id": str(agent_id)},
        headers,
    )

    assert attached.status_code == 200, attached.text
    assert attached.json()["platform_attachment"] == "partial"
    assert vendor.numbers[number]["agent"] == ref
    assert vendor.patches[-1] == (number, {"agent": ref, "callingAgent": None})
    [(code, fields)] = alerts
    assert code == "engine_number_attachment_failed"
    assert fields["number_id"] == number_id

    vendor.refuse_calling_agent = False
    async with tenant_session(tenant_id) as session:
        routing = await number_catalog.assign_number_to_agent(
            session, tenant_id=tenant_id, number_id=uuid.UUID(number_id), agent_id=None
        )
    assert routing.failed == 0
    assert (vendor.numbers[number]["agent"], vendor.numbers[number]["callingAgent"]) == (
        None,
        None,
    )


async def test_an_outbound_only_agent_is_lent_the_number_and_answers_nothing(
    vendor: FakeVendor,
) -> None:
    _admin_id, headers = await _admin()
    tenant_id, agent_id, ref = await _client_with_agent(direction="outbound")
    number = _number()
    vendor.hold(number, rented=False)

    recorded = await _record(
        tenant_id,
        {"e164": f"+{number}", "direction": "outbound", "agent_id": str(agent_id)},
        headers,
    )

    assert recorded.json()["platform_attachment"] == "applied"
    assert (vendor.numbers[number]["agent"], vendor.numbers[number]["callingAgent"]) == (
        None,
        ref,
    )


@pytest.mark.parametrize(
    ("released", "direction", "status", "ref", "archived", "wanted"),
    [
        (False, "inbound", "live", "ag_1", False, ("ag_1", None)),
        (False, "both", "live", "ag_1", False, ("ag_1", None)),
        (False, "outbound", "live", "ag_1", False, (None, "ag_1")),
        (True, "inbound", "live", "ag_1", False, (None, None)),
        (False, "inbound", "paused", "ag_1", False, (None, None)),
        (False, "inbound", "live", None, False, (None, None)),
        (False, "inbound", "live", "ag_1", True, (None, None)),
        (False, None, None, None, False, (None, None)),
    ],
)
def test_the_wanted_attachment_follows_our_binding(
    released: bool,
    direction: str | None,
    status: str | None,
    ref: str | None,
    archived: bool,
    wanted: tuple[str | None, str | None],
) -> None:
    assert (
        engine_numbers.wanted_attachment(
            released=released,
            direction=direction,
            status=status,
            engine_agent_ref=ref,
            archived=archived,
        )
        == wanted
    )


async def test_a_number_on_another_engine_is_not_applicable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "engine", "fake")
    async with untenanted_session() as session:
        outcome = await engine_numbers.sync_number_attachment(session, number_id=uuid.uuid4())
    assert outcome == "not_applicable"


async def test_an_unreachable_platform_counts_as_refused_and_alarms(
    vendor: FakeVendor, alerts: list[tuple[str, dict[str, Any]]]
) -> None:
    _admin_id, headers = await _admin()
    tenant_id, agent_id, _ref = await _client_with_agent()
    number = _number()
    vendor.hold(number, rented=False)
    number_id = (await _record(tenant_id, {"e164": f"+{number}"}, headers)).json()["number_id"]
    del vendor.numbers[number]  # the GET now answers 404

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE phone_numbers SET agent_id = :a WHERE id = :n"),
            {"a": agent_id, "n": number_id},
        )
        outcome = await engine_numbers.sync_number_attachment(
            session, number_id=uuid.UUID(number_id)
        )
    assert outcome == "refused"
    assert [code for code, _ in alerts] == ["engine_number_attachment_failed"]


async def test_a_changed_attachment_brings_the_clients_live_agents_up_to_date(
    vendor: FakeVendor,
) -> None:
    """F1: an agent answers on the phone only with a number attached, so a sync that moved
    the platform's attachment queues the client's live apply (`phone_number`); one that
    found it already right queues nothing."""
    _admin_id, headers = await _admin()
    tenant_id, agent_id, _ref = await _client_with_agent()
    number = _number()
    vendor.hold(number, rented=False)
    number_id = (await _record(tenant_id, {"e164": f"+{number}"}, headers)).json()["number_id"]

    async def runs() -> list[str]:
        async with untenanted_session() as session:
            rows = await session.execute(
                text(
                    "SELECT reasons FROM live_apply_runs WHERE tenant_id = :t "
                    "AND status = 'pending'"
                ),
                {"t": tenant_id},
            )
            return [reason for row in rows for reason in row[0]]

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE phone_numbers SET agent_id = :a WHERE id = :n"),
            {"a": agent_id, "n": number_id},
        )
        first = await engine_numbers.sync_number_attachment(session, number_id=uuid.UUID(number_id))
    assert first == "applied"
    assert "phone_number" in await runs()
    async with tenant_session(tenant_id) as session:
        again = await engine_numbers.sync_number_attachment(session, number_id=uuid.UUID(number_id))
    assert again == "unchanged"


# --- the daily reconciliation ------------------------------------------------------------


async def _only(monkeypatch: pytest.MonkeyPatch, tenant_id: uuid.UUID) -> None:
    """The directory narrowed to one client: the shared test database holds thousands."""

    async def _directory() -> list[uuid.UUID]:
        return [tenant_id]

    monkeypatch.setattr(engine_numbers, "live_tenants", _directory)


async def test_the_sweep_alarms_both_ways_repairs_drift_and_adopts_nothing(
    vendor: FakeVendor,
    alerts: list[tuple[str, dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _admin_id, headers = await _admin()
    tenant_id, agent_id, ref = await _client_with_agent()
    await _only(monkeypatch, tenant_id)
    drifted, gone, stray = _number(), _number(), _number()
    for number in (drifted, gone):
        vendor.hold(number, rented=False)
        recorded = await _record(
            tenant_id,
            {"e164": f"+{number}", "agent_id": str(agent_id)},
            headers,
        )
        assert recorded.status_code == 201, recorded.text
    vendor.numbers[drifted]["agent"] = "ag_console_edit"
    del vendor.numbers[gone]
    vendor.hold(stray)
    vendor.business = {"status": "suspended", "canRent": False}

    summary = await number_rental.reconcile_engine_numbers({})

    assert vendor.numbers[drifted]["agent"] == ref
    codes = {code for code, _ in alerts}
    assert {
        "engine_number_unrecorded",
        "engine_number_missing_at_vendor",
        "engine_number_attachment_repaired",
        "engine_business_details_lapsed",
    } <= codes
    assert "'business_details': 'suspended'" in summary
    async with tenant_session(tenant_id) as session:
        adopted = (
            await session.execute(
                text("SELECT count(*) FROM phone_numbers WHERE engine_number_ref = :n"),
                {"n": stray},
            )
        ).scalar_one()
    assert adopted == 0


async def test_the_sweep_survives_an_unreadable_business_details_read(
    vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.api.core.errors import ProblemError

    async def _down() -> None:
        raise ProblemError.not_found("Business details")

    monkeypatch.setattr(number_rental, "read_business_details", _down)
    await _only(monkeypatch, uuid.uuid4())
    assert "'business_details': 'unreadable'" in await number_rental.reconcile_engine_numbers({})


# --- business details --------------------------------------------------------------------


async def test_the_business_details_status_is_shown_and_a_lapse_is_flagged(
    vendor: FakeVendor,
) -> None:
    _admin_id, headers = await _admin()
    vendor.business = {
        "status": "rejected",
        "businessName": "Sunrise Clinic Private Limited",
        "gstRegistered": True,
        "documentKind": "gst",
        "submittedAt": "2026-10-08T09:41:12.380Z",
        "reviewNote": "The name on the certificate does not match.",
        "canRent": False,
    }

    body = (await _get("/v1/admin/numbers/engine/business-details", headers)).json()

    assert body["available"] is True and body["platform"] == "ThinnestAI"
    assert (body["status"], body["can_rent"], body["lapsed"]) == ("rejected", False, True)
    assert body["review_note"] == "The name on the certificate does not match."
    assert body["submitted_at"].startswith("2026-10-08T09:41:12")

    vendor.business = {"status": "accepted", "canRent": True, "submittedAt": "not a time"}
    accepted = (await _get("/v1/admin/numbers/engine/business-details", headers)).json()
    assert (accepted["status"], accepted["lapsed"], accepted["submitted_at"]) == (
        "accepted",
        False,
        None,
    )
    vendor.business = {"status": "renamed_by_vendor"}
    assert (await _get("/v1/admin/numbers/engine/business-details", headers)).json()[
        "status"
    ] == "unknown"


async def test_the_business_details_read_is_empty_off_the_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _admin_id, headers = await _admin()
    monkeypatch.setattr(get_settings(), "engine", "fake")
    body = (await _get("/v1/admin/numbers/engine/business-details", headers)).json()
    assert body["available"] is False and body["status"] is None


async def test_a_rented_number_recorded_unpriced_is_priced_from_its_next_renewal(
    vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A number recorded by hand before recording priced it: the sweep prices it, and the
    period already under way is not charged (`rental_charged_from`, D-665's rule)."""
    from apps.api.billing.number_rental import today_ist

    admin_id, _headers = await _admin()
    await _attested(admin_id)
    tenant_id, _agent_id, _ref = await _client_with_agent()
    await _only(monkeypatch, tenant_id)
    number = _number()
    vendor.hold(number)
    number_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO phone_numbers (id, tenant_id, e164, series, provider, direction, "
                "dlt_status, engine_number_ref, engine_owned, created_at, updated_at) VALUES "
                "(:id, :tid, :e, 'standard', 'thinnest', 'both', 'pending', :ref, false, "
                "now() - interval '40 days', now())"
            ),
            {"id": number_id, "tid": tenant_id, "e": f"+{number}", "ref": number},
        )

    summary = await number_rental.reconcile_engine_numbers({})

    assert "'priced': 1" in summary
    async with tenant_session(tenant_id) as session:
        inr, owned, starts = (
            await session.execute(
                text(
                    "SELECT client_inr_per_month, engine_owned, rental_charged_from "
                    "FROM phone_numbers WHERE id = :id"
                ),
                {"id": number_id},
            )
        ).one()
    assert (inr, owned) == (PRICE, True)
    assert starts > today_ist()
    async with tenant_session(tenant_id) as session:
        assert not await engine_numbers.price_recorded_number(session, number_id=number_id)


@pytest.mark.parametrize(
    ("anchor", "today", "expected"),
    [
        ("2026-08-31", "2026-10-08", "2026-10-31"),
        ("2026-10-08", "2026-10-08", "2026-11-08"),
        ("2026-01-31", "2026-02-27", "2026-02-28"),
    ],
)
def test_the_next_renewal_is_the_first_period_start_after_today(
    anchor: str, today: str, expected: str
) -> None:
    from datetime import date

    assert engine_numbers._next_renewal(
        date.fromisoformat(anchor), date.fromisoformat(today)
    ) == date.fromisoformat(expected)
