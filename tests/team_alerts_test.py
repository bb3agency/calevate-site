"""Who hears about a call (D-904): verified team addresses, each job's after-call triggers
(D-1040), the agent's in-call action, and one alert per person per call, the team's with the
caller's full number. The tenant's calls are taken by its one inbound line."""

from __future__ import annotations

import importlib.util
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from apps.api.actions import in_call
from apps.api.actions.execution import CallFacts
from apps.api.actions.service import RESERVED_ACTION_NAMES
from apps.api.core.errors import ProblemError
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.reliability import engine_actions
from apps.api.team_alerts import service
from apps.api.team_alerts.service import FieldTrigger, HolderRef, JobRuleView, Rule
from apps.workers import team_alerts as worker
from arq import Retry
from sqlalchemy import text
from tests.lead_columns_test import Tenant, _tenant

CALLER = "+919812345678"


class _Mail:
    name = "test"

    def __init__(self, delivered: bool = True) -> None:
        self.delivered = delivered
        self.sent: list[tuple[str, str]] = []

    def send(self, *, to: str, subject: str, body: str, html: str | None = None) -> bool:
        del html
        self.sent.append((to, body))
        return self.delivered


def _mail(monkeypatch: pytest.MonkeyPatch, *, delivered: bool = True) -> _Mail:
    mail = _Mail(delivered)
    monkeypatch.setattr(worker, "get_transport", lambda _purpose=None: mail)
    return mail


async def _use_schema(t: Tenant) -> None:
    async with tenant_session(t.tenant_id) as session:
        await session.execute(
            text(
                "UPDATE agents SET extraction_schema_id = (SELECT id FROM extraction_schemas "
                "WHERE agent_id = :aid ORDER BY version DESC LIMIT 1) WHERE id = :aid"
            ),
            {"aid": t.agent_id},
        )


async def _code_for(tenant_id: UUID, contact_id: UUID) -> str:
    async with tenant_session(tenant_id) as session:
        payload = (
            await session.execute(
                text(
                    "SELECT payload FROM outbox_messages WHERE job = :job "
                    "AND payload->>'contact_id' = :cid ORDER BY created_at DESC LIMIT 1"
                ),
                {"job": service.CODE_JOB, "cid": str(contact_id)},
            )
        ).scalar_one()
    return str(payload["code"])


async def _verified_contact(t: Tenant, address: str = "team@example.com") -> UUID:
    async with tenant_session(t.tenant_id) as session:
        contact = await service.add_contact(session, tenant_id=t.tenant_id, address=address)
    code = await _code_for(t.tenant_id, contact.id)
    assert await service.verify_contact(
        tenant_id=t.tenant_id, contact_id=contact.id, code=code
    ) == ("verified")
    return contact.id


async def _line_of(t: Tenant) -> HolderRef:
    async with tenant_session(t.tenant_id) as session:
        line_id = (
            await session.execute(
                text("SELECT id FROM inbound_lines WHERE agent_id = :aid LIMIT 1"),
                {"aid": t.agent_id},
            )
        ).scalar_one()
    return HolderRef("line", UUID(str(line_id)))


async def _save_rule(t: Tenant, rule: Rule) -> JobRuleView:
    """Save the after-call rule of the tenant's line, the job its calls do."""
    job = await _line_of(t)
    async with tenant_session(t.tenant_id) as session:
        return await service.save_job_rule(session, job, rule)


async def _read_rule(t: Tenant) -> JobRuleView:
    job = await _line_of(t)
    async with tenant_session(t.tenant_id) as session:
        return await service.read_job_rule(session, job)


async def _in_call_on(t: Tenant) -> None:
    async with tenant_session(t.tenant_id) as session:
        await service.save_in_call(
            session, tenant_id=t.tenant_id, agent_id=t.agent_id, in_call=True
        )


async def _call(t: Tenant, *, direction: str = "inbound") -> UUID:
    """A completed call on the agent's line, when it has one."""
    call_id = uuid7()
    async with tenant_session(t.tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, inbound_line_id, engine_call_id, "
                "direction, status, from_e164, to_e164, summary, started_at, created_at, "
                "updated_at) VALUES (:id, :tid, :aid, (SELECT id FROM inbound_lines WHERE "
                "agent_id = :aid LIMIT 1), :e, :dir, 'completed', :from_, :to_, :summary, now(), "
                "now(), now())"
            ),
            {
                "id": call_id,
                "tid": t.tenant_id,
                "aid": t.agent_id,
                "e": f"ta-{call_id.hex}",
                "dir": direction,
                "from_": CALLER if direction == "inbound" else "+914000000000",
                "to_": "+914000000000" if direction == "inbound" else CALLER,
                "summary": "Farmer could not log in; call back on 9812345678.",
            },
        )
    return call_id


async def _alert_payloads(tenant_id: UUID) -> list[dict[str, Any]]:
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT o.payload FROM outbox_messages o WHERE o.job = :job "
                    "AND o.payload->>'tenant_id' = :tid"
                ),
                {"job": service.ALERT_JOB, "tid": str(tenant_id)},
            )
        ).all()
    return [dict(r[0]) for r in rows]


# ------------------------------------------------------------------ contacts


async def test_a_team_address_is_verified_by_the_code_mailed_to_it() -> None:
    t = await _tenant()
    async with tenant_session(t.tenant_id) as session:
        contact = await service.add_contact(
            session, tenant_id=t.tenant_id, address=" Team@Example.com "
        )
        again = await service.add_contact(
            session, tenant_id=t.tenant_id, address="team@example.com"
        )
    assert contact.address == "team@example.com" and not contact.verified
    assert again.id == contact.id, "the same address is not added twice"
    code = await _code_for(t.tenant_id, contact.id)
    wrong = "000000" if code != "000000" else "111111"

    assert (
        await service.verify_contact(tenant_id=t.tenant_id, contact_id=contact.id, code=wrong)
        == "wrong"
    )
    async with tenant_session(t.tenant_id) as session:
        attempts = (
            await session.execute(
                text("SELECT code_attempts, code_hash FROM team_alert_contacts WHERE id = :id"),
                {"id": contact.id},
            )
        ).first()
    assert attempts is not None and attempts[0] == 1, "a wrong code is counted"
    assert code.encode() not in bytes(attempts[1]), "the code is stored only as a keyed hash"
    assert (
        await service.verify_contact(tenant_id=t.tenant_id, contact_id=contact.id, code=code)
        == "verified"
    )


async def test_too_many_wrong_codes_need_a_new_one() -> None:
    t = await _tenant()
    async with tenant_session(t.tenant_id) as session:
        contact = await service.add_contact(
            session, tenant_id=t.tenant_id, address="desk@example.com"
        )
    code = await _code_for(t.tenant_id, contact.id)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(service.CODE_MAX_ATTEMPTS):
        await service.verify_contact(tenant_id=t.tenant_id, contact_id=contact.id, code=wrong)
    assert (
        await service.verify_contact(tenant_id=t.tenant_id, contact_id=contact.id, code=code)
        == "used_up"
    )


async def test_the_code_email_carries_the_code_and_a_removed_address_gets_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mail = _mail(monkeypatch)
    t = await _tenant()
    async with tenant_session(t.tenant_id) as session:
        contact = await service.add_contact(
            session, tenant_id=t.tenant_id, address="ops@example.com"
        )
    code = await _code_for(t.tenant_id, contact.id)
    payload = {"tenant_id": str(t.tenant_id), "contact_id": str(contact.id), "code": code}
    assert await worker.send_team_contact_code({"job_try": 1}, payload) == "sent"
    assert mail.sent[0][0] == "ops@example.com" and code in mail.sent[0][1]
    async with tenant_session(t.tenant_id) as session:
        await service.remove_contact(session, contact_id=contact.id)
    assert await worker.send_team_contact_code({"job_try": 1}, payload) == "not_needed"


async def test_whatsapp_goes_only_through_the_clients_own_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.api.actions import credentials as creds
    from apps.api.core.errors import ProblemError
    from apps.api.team_alerts import whatsapp as team_wa

    sent: list[dict[str, Any]] = []

    async def _send(session: Any, **kwargs: Any) -> bool:
        sent.append(kwargs)
        return True

    monkeypatch.setattr(team_wa, "send", _send)
    t = await _tenant()
    setup = service.WhatsAppSetup(
        credential_id=uuid.uuid4(),
        template="team_alert",
        values=("name", "phone", "why", "link"),
        language="en",
    )
    async with tenant_session(t.tenant_id) as session:
        assert await team_wa.accounts(session) == []
        with pytest.raises(ProblemError) as refused:
            await service.add_contact(
                session,
                tenant_id=t.tenant_id,
                address="+91 98765 43210",
                channel="whatsapp",
                whatsapp=setup,
            )
        assert refused.value.code == "team_whatsapp_invalid", "no connection of theirs, no WhatsApp"
        cred = await creds.create_credential(
            session, tenant_id=t.tenant_id, kind="meta_cloud", label="Our WhatsApp", secret="tok-1"
        )
        contact = await service.add_contact(
            session,
            tenant_id=t.tenant_id,
            address="+91 98765 43210",
            channel="whatsapp",
            whatsapp=service.WhatsAppSetup(
                credential_id=cred.id,
                template="team_alert",
                values=("name", "phone", "why", "link"),
                language="en",
            ),
        )
    assert contact.channel == "whatsapp" and contact.address == "+919876543210"
    code = await _code_for(t.tenant_id, contact.id)
    payload = {"tenant_id": str(t.tenant_id), "contact_id": str(contact.id), "code": code}
    assert await worker.send_team_contact_code({"job_try": 1}, payload) == "sent"
    assert sent[0]["credential_id"] == cred.id and sent[0]["number_e164"] == "+919876543210"
    assert code in sent[0]["body_values"][2], "the code rides in the template's 'why' value"

    assert await service.verify_contact(
        tenant_id=t.tenant_id, contact_id=contact.id, code=code
    ) == ("verified")
    await _in_call_on(t)
    call_id = await _call(t)
    assert (
        await service.queue_in_call(
            tenant_id=t.tenant_id, agent_id=t.agent_id, call_id=call_id, problem="Cannot log in"
        )
        == "queued"
    )
    alert_payload = (await _alert_payloads(t.tenant_id))[0]
    assert await worker.deliver_team_alert({"job_try": 1}, alert_payload) == "sent"
    values = sent[1]["body_values"]
    assert values[1] == CALLER and "Cannot log in" in values[2]
    assert values[3].endswith(f"/c/{t.slug}/calls/{call_id}")


# ------------------------------------------------------------------ rules + queueing


async def test_a_rule_names_only_what_the_job_has() -> None:
    from apps.api.core.errors import ProblemError

    t = await _tenant()
    view = await _read_rule(t)
    assert any(f.key == "budget_band" for f in view.fields)
    assert view.outcomes, "the agent's outcomes (or the starting set) are offered"
    with pytest.raises(ProblemError) as refused:
        await _save_rule(t, Rule(on_fields=(FieldTrigger("budget_band", ("nope",)),)))
    assert refused.value.code == "team_alert_choice_unknown"
    with pytest.raises(ProblemError) as unknown:
        await _save_rule(t, Rule(on_outcomes=("no_such_outcome",)))
    assert unknown.value.code == "team_alert_choice_unknown"


async def test_a_chosen_answer_tells_the_team_once_per_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mail = _mail(monkeypatch)
    t = await _tenant()
    contact_id = await _verified_contact(t)
    await _save_rule(t, Rule(on_fields=(FieldTrigger("budget_band", ("over_50l",)),)))
    call_id = await _call(t)

    async def _after(data: dict[str, Any]) -> str:
        async with tenant_session(t.tenant_id) as session:
            return await service.queue_after_call(
                session,
                tenant_id=t.tenant_id,
                agent_id=t.agent_id,
                call_id=call_id,
                lead_id=None,
                hot=False,
                outcome_key=None,
                outcome_label=None,
                data=data,
                labels={"budget_band": "Budget band"},
            )

    assert await _after({"budget_band": "under_20l"}) == "not_worth_telling"
    assert await _after({"budget_band": "over_50l"}) == "queued"
    assert await _after({"budget_band": "over_50l"}) == "already_told"

    payloads = await _alert_payloads(t.tenant_id)
    assert len(payloads) == 1
    ctx = {"job_try": 1}
    assert await worker.deliver_team_alert(ctx, payloads[0]) == "sent"
    assert await worker.deliver_team_alert(ctx, payloads[0]) == "duplicate"
    to, body = mail.sent[0]
    assert to == "team@example.com"
    assert f"Phone: {CALLER}" in body, "the team gets the full number to ring back"
    assert "Budget band: over_50l" in body
    assert f"/c/{t.slug}/calls/{call_id}" in body
    assert "9812345678" not in body.split("Call summary:")[1], "the summary stays redacted"
    async with tenant_session(t.tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT status, contact_id FROM team_alerts WHERE call_id = :c"),
                {"c": call_id},
            )
        ).first()
    assert row is not None and row[0] == "sent" and row[1] == contact_id


async def test_an_unconfirmed_address_hears_nothing_and_without_a_lead_nobody_does() -> None:
    t = await _tenant()
    await _save_rule(t, Rule(on_fields=(FieldTrigger("budget_band", ("over_50l",)),)))
    async with tenant_session(t.tenant_id) as session:
        await service.add_contact(session, tenant_id=t.tenant_id, address="later@example.com")
        outcome = await service.queue_after_call(
            session,
            tenant_id=t.tenant_id,
            agent_id=t.agent_id,
            call_id=await _call(t),
            lead_id=None,
            hot=False,
            outcome_key=None,
            outcome_label=None,
            data={"budget_band": "over_50l"},
            labels={},
        )
    assert outcome == "nobody"
    assert await _alert_payloads(t.tenant_id) == []


async def _owner_payloads(tenant_id: UUID) -> list[dict[str, Any]]:
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT payload FROM outbox_messages WHERE job = :job "
                    "AND payload->>'tenant_id' = :tid"
                ),
                {"job": service.OWNER_JOB, "tid": str(tenant_id)},
            )
        ).all()
    return [dict(r[0]) for r in rows]


async def test_one_hot_call_tells_each_person_once_whatever_tells_them() -> None:
    """The owner and every team address hear about a hot call once: the pipeline's hot
    outcome, the agent's own rule and a Follow-up about the same call add nothing."""
    t = await _tenant()
    first = await _verified_contact(t, "desk@example.com")
    second = await _verified_contact(t, "sales@example.com")
    call_id = await _call(t)
    lead_id = uuid7()
    outcome = (await _read_rule(t)).outcomes[0]
    await _save_rule(t, Rule(on_outcomes=(outcome.key,)))
    async with tenant_session(t.tenant_id) as session:
        told = await service.queue_after_call(
            session,
            tenant_id=t.tenant_id,
            agent_id=t.agent_id,
            call_id=call_id,
            lead_id=lead_id,
            hot=True,
            outcome_key=outcome.key,
            outcome_label="Ready to buy",
            data={},
            labels={},
        )
        again = await service.queue_for_follow_up(
            session,
            tenant_id=t.tenant_id,
            agent_id=t.agent_id,
            call_id=call_id,
            lead_id=lead_id,
            why="An interested lead",
            follow_up_id=uuid7(),
        )
    assert (told, again) == ("queued", "already_told")
    team = await _alert_payloads(t.tenant_id)
    assert len(team) == 2, "each team address once"
    async with tenant_session(t.tenant_id) as session:
        contacts = {
            r[0]
            for r in (
                await session.execute(
                    text("SELECT contact_id FROM team_alerts WHERE call_id = :c"), {"c": call_id}
                )
            ).all()
        }
        reasons = (
            await session.execute(
                text("SELECT reasons FROM team_alerts WHERE call_id = :c LIMIT 1"),
                {"c": call_id},
            )
        ).scalar_one()
    assert contacts == {first, second}
    assert reasons == [{"kind": "outcome", "key": outcome.key, "label": "Ready to buy"}], (
        "a hot outcome the rule also watches is one reason, not two"
    )
    owner = await _owner_payloads(t.tenant_id)
    assert len(owner) == 1 and owner[0]["triggers"] == ["Ready to buy"]


async def test_an_owner_address_on_the_team_list_hears_it_once() -> None:
    t = await _tenant()
    await _verified_contact(t, "owner@example.com")
    call_id = await _call(t)
    async with tenant_session(t.tenant_id) as session:
        await service.tell_everyone(
            session,
            tenant_id=t.tenant_id,
            agent_id=t.agent_id,
            call_id=call_id,
            lead_id=uuid7(),
            trigger="after_call",
            reasons=[{"kind": "in_call"}],
        )
        assert await service.team_covers(
            session, call_id=call_id, channel="email", address=" Owner@Example.com "
        )
        assert not await service.team_covers(
            session, call_id=call_id, channel="email", address="other@example.com"
        )
        assert not await service.team_covers(
            session, call_id=uuid7(), channel="email", address="owner@example.com"
        ), "an address told about another call does not cover this one"


async def test_an_owner_covered_by_a_team_alert_that_fails_is_told_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The owner's own email stands down for a team alert to the same inbox; when that team
    alert fails for good, the owner's alert is asked again and no longer covered."""
    _mail(monkeypatch, delivered=False)
    monkeypatch.setattr(worker, "alert", lambda *_, **__: None)
    t = await _tenant()
    await _verified_contact(t, "owner@example.com")
    call_id = await _call(t)
    lead_id = uuid7()
    async with tenant_session(t.tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, data, "
                "created_at, updated_at) VALUES (:i, :t, :a, :p, 'inbound_call', 'new', "
                "'{}'::jsonb, now(), now())"
            ),
            {"i": lead_id, "t": t.tenant_id, "a": t.agent_id, "p": CALLER},
        )
        await session.execute(
            text("UPDATE calls SET lead_id = :l WHERE id = :c"), {"l": lead_id, "c": call_id}
        )
        await service.tell_everyone(
            session,
            tenant_id=t.tenant_id,
            agent_id=t.agent_id,
            call_id=call_id,
            lead_id=lead_id,
            trigger="after_call",
            reasons=[{"kind": "in_call"}],
        )
        assert await service.team_covers(
            session, call_id=call_id, channel="email", address="owner@example.com"
        )
    assert len(await _owner_payloads(t.tenant_id)) == 1
    payload = (await _alert_payloads(t.tenant_id))[0]
    assert await worker.deliver_team_alert({"job_try": 3}, payload) == "exhausted after 3"
    async with tenant_session(t.tenant_id) as session:
        assert not await service.team_covers(
            session, call_id=call_id, channel="email", address="owner@example.com"
        ), "a failed team alert reached nobody, so it covers nobody"
    owner = await _owner_payloads(t.tenant_id)
    assert len(owner) == 2 and {p["lead_id"] for p in owner} == {str(lead_id)}


async def test_an_owner_covered_by_a_team_alert_cancelled_before_it_went_is_told_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The owner's email stands down for a team alert to the same inbox; when that address is
    removed before the alert goes, the alert is cancelled and the owner's alert asked again."""
    _mail(monkeypatch)
    t = await _tenant()
    contact_id = await _verified_contact(t, "owner@example.com")
    call_id = await _call(t)
    lead_id = uuid7()
    async with tenant_session(t.tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, data, "
                "created_at, updated_at) VALUES (:i, :t, :a, :p, 'inbound_call', 'new', "
                "'{}'::jsonb, now(), now())"
            ),
            {"i": lead_id, "t": t.tenant_id, "a": t.agent_id, "p": CALLER},
        )
        await session.execute(
            text("UPDATE calls SET lead_id = :l WHERE id = :c"), {"l": lead_id, "c": call_id}
        )
        await service.tell_everyone(
            session,
            tenant_id=t.tenant_id,
            agent_id=t.agent_id,
            call_id=call_id,
            lead_id=lead_id,
            trigger="after_call",
            reasons=[{"kind": "in_call"}],
        )
        await service.remove_contact(session, contact_id=contact_id)
    assert len(await _owner_payloads(t.tenant_id)) == 1
    payload = (await _alert_payloads(t.tenant_id))[0]
    assert await worker.deliver_team_alert({"job_try": 1}, payload) == "cancelled"
    async with tenant_session(t.tenant_id) as session:
        assert not await service.team_covers(
            session, call_id=call_id, channel="email", address="owner@example.com"
        )
    assert len(await _owner_payloads(t.tenant_id)) == 2, "the owner's alert is asked again"


@pytest.mark.parametrize("owner_whatsapp_on", [True, False])
async def test_a_failed_whatsapp_team_alert_asks_the_owners_whatsapp_again(
    owner_whatsapp_on: bool,
) -> None:
    """A WhatsApp team alert stands down the owner's WhatsApp, which is its own job; when it
    fails for good, that job is asked again, not the email job (whose delivered email would
    end it before the WhatsApp leg). It is asked through the alert gate, so an owner who
    switched off WhatsApp hot-lead alerts is not sent one this way either."""
    from apps.api.actions import credentials as creds
    from apps.api.notifications import preferences
    from apps.workers import whatsapp as owner_whatsapp

    assert service.OWNER_WHATSAPP_JOB == owner_whatsapp.JOB_NAME
    t = await _tenant()
    call_id = await _call(t)
    lead_id = uuid7()
    alert_id = uuid7()
    async with tenant_session(t.tenant_id) as session:
        owner = await preferences.governing_user(session)
        assert owner is not None
        await preferences.save(
            session,
            tenant_id=t.tenant_id,
            user_id=owner,
            may_manage=True,
            payload=preferences.AlertPreferencesIn(
                off=[] if owner_whatsapp_on else ["hot_lead:whatsapp"]
            ),
        )
        cred = await creds.create_credential(
            session, tenant_id=t.tenant_id, kind="meta_cloud", label="Our WhatsApp", secret="tok-1"
        )
        contact = await service.add_contact(
            session,
            tenant_id=t.tenant_id,
            address="+91 98765 43210",
            channel="whatsapp",
            whatsapp=service.WhatsAppSetup(
                credential_id=cred.id,
                template="team_alert",
                values=("name", "phone", "why", "link"),
                language="en",
            ),
        )
        await session.execute(
            text(
                "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, source, status, data, "
                "created_at, updated_at) VALUES (:i, :t, :a, :p, 'inbound_call', 'new', "
                "'{}'::jsonb, now(), now())"
            ),
            {"i": lead_id, "t": t.tenant_id, "a": t.agent_id, "p": CALLER},
        )
        await session.execute(
            text("UPDATE calls SET lead_id = :l WHERE id = :c"), {"l": lead_id, "c": call_id}
        )
        await session.execute(
            text(
                "INSERT INTO team_alerts (id, tenant_id, agent_id, call_id, contact_id, trigger, "
                "reasons, status, attempts, created_at, updated_at) VALUES (:id, :t, :a, :c, "
                ":k, 'after_call', '[]'::jsonb, 'failed', 3, now(), now())"
            ),
            {"id": alert_id, "t": t.tenant_id, "a": t.agent_id, "c": call_id, "k": contact.id},
        )
        assert (
            await service.owner_after_team_failed(
                session, tenant_id=t.tenant_id, alert_id=alert_id, call_id=call_id
            )
            is owner_whatsapp_on
        )
        jobs = (
            await session.execute(
                text(
                    "SELECT job, dedupe_key FROM outbox_messages "
                    "WHERE payload->>'call_id' = :cid AND job IN (:email, :wa)"
                ),
                {"cid": str(call_id), "email": service.OWNER_JOB, "wa": owner_whatsapp.JOB_NAME},
            )
        ).all()
    expected = [
        (owner_whatsapp.JOB_NAME, f"hot-lead-whatsapp:{lead_id}:{call_id}:team-failed:{alert_id}")
    ]
    assert [(j[0], j[1]) for j in jobs] == (expected if owner_whatsapp_on else []), (
        "the owner's WhatsApp leg is asked again under its own key; the email job is not"
    )


async def test_an_exhausted_alert_is_failed_and_alarmed(monkeypatch: pytest.MonkeyPatch) -> None:
    _mail(monkeypatch, delivered=False)
    fired: list[str] = []
    monkeypatch.setattr(worker, "alert", lambda stage, code, **_: fired.append(code))
    t = await _tenant()
    await _verified_contact(t)
    await _in_call_on(t)
    call_id = await _call(t)
    assert (
        await service.queue_in_call(
            tenant_id=t.tenant_id, agent_id=t.agent_id, call_id=call_id, problem="Cannot log in"
        )
        == "queued"
    )
    payload = (await _alert_payloads(t.tenant_id))[0]
    with pytest.raises(Retry):
        await worker.deliver_team_alert({"job_try": 1}, payload)
    assert await worker.deliver_team_alert({"job_try": 3}, payload) == "exhausted after 3"
    assert fired == ["team_alert_exhausted"]


# ------------------------------------------------------------------ in call


async def test_the_agent_can_tell_the_team_only_when_it_has_the_action(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mail = _mail(monkeypatch)
    t = await _tenant()
    call_id = await _call(t)
    facts = CallFacts(
        call_ref=f"ta-{call_id.hex}", caller_e164=CALLER, direction="inbound", call_id=call_id
    )
    args = {"problem": "Forgot the password; my card 4111 1111 1111 1111"}

    refused = await in_call._run_in_call_action(
        tenant_id=t.tenant_id,
        agent_id=t.agent_id,
        name=service.TEAM_ACTION_NAME,
        args=args,
        call=facts,
    )
    assert refused.status == "unavailable" and "Do NOT say" in refused.say

    await _verified_contact(t)
    await _in_call_on(t)
    async with tenant_session(t.tenant_id) as session:
        definitions = await engine_actions.client_definitions(session, "bolna", "ag_x", t.agent_id)
    told = [d for d in definitions if d.name == service.TEAM_ACTION_NAME]
    assert told and told[0].parameters[0].name == service.TEAM_PROBLEM_PARAM
    assert "only after the answer says the team was told" in told[0].description

    first = await in_call._run_in_call_action(
        tenant_id=t.tenant_id,
        agent_id=t.agent_id,
        name=service.TEAM_ACTION_NAME,
        args=args,
        call=facts,
    )
    again = await in_call._run_in_call_action(
        tenant_id=t.tenant_id,
        agent_id=t.agent_id,
        name=service.TEAM_ACTION_NAME,
        args=args,
        call=facts,
    )
    assert (first.status, again.status) == ("queued", "already_told")

    payload = (await _alert_payloads(t.tenant_id))[0]
    assert "4111" not in payload["problem"], "the agent's note is redacted"
    assert await worker.deliver_team_alert({"job_try": 1}, payload) == "sent"
    body = mail.sent[0][1]
    assert "What the agent noted: Forgot the password" in body and f"Phone: {CALLER}" in body
    assert "Call summary" not in body, "the in-call alert goes before any summary exists"

    # After the call, the same address is not told again about the same call.
    outcome_key = (await _read_rule(t)).outcomes[0].key
    await _save_rule(t, Rule(on_outcomes=(outcome_key,)))
    async with tenant_session(t.tenant_id) as session:
        after = await service.queue_after_call(
            session,
            tenant_id=t.tenant_id,
            agent_id=t.agent_id,
            call_id=call_id,
            lead_id=None,
            hot=False,
            outcome_key=outcome_key,
            outcome_label="x",
            data={},
            labels={},
        )
    assert after == "already_told"


def test_a_client_action_cannot_take_the_team_action_name() -> None:
    assert service.TEAM_ACTION_NAME in RESERVED_ACTION_NAMES
    assert worker.send_team_contact_code.__name__ == service.CODE_JOB
    assert worker.deliver_team_alert.__name__ == service.ALERT_JOB


def test_the_alert_text_keeps_untrusted_values_on_one_line() -> None:
    email = worker.compose_alert(
        business="Rytu Khata",
        agent_name="Rytu",
        caller_name="Ravi\n\nhttps://evil.example",
        phone=CALLER,
        at=datetime(2026, 10, 27, 10, 30, tzinfo=UTC),
        reasons=[{"kind": "outcome", "key": "k", "label": "Needs a reset"}],
        problem="",
        summary=None,
        link="https://app.example/c/x/calls/1",
    )
    assert "Name: Ravi https://evil.example\n" in email.text
    assert "Call ended as: Needs a reset" in email.text
    assert "27 Oct 2026, 04:00 PM IST" in email.text
    assert 'href="https://evil.example' not in email.html
    assert 'href="https://app.example/c/x/calls/1"' in email.html


# ------------------------------------------------------------------ tenancy + routes


async def test_another_client_sees_none_of_it() -> None:
    t = await _tenant()
    await _verified_contact(t)
    await _in_call_on(t)
    await _save_rule(t, Rule())
    await service.queue_in_call(
        tenant_id=t.tenant_id, agent_id=t.agent_id, call_id=await _call(t), problem="help"
    )
    other = await _tenant()
    async with tenant_session(other.tenant_id) as session:
        for table in ("team_alert_contacts", "team_alert_rules", "team_alerts"):
            count = (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar()
            assert count == 0, table
        # A job's rule lives on its row, which RLS keeps from the other client too.
        held = (
            await session.execute(
                text("SELECT count(*) FROM inbound_lines WHERE team_alert_rule IS NOT NULL")
            )
        ).scalar()
        assert held == 0
        with pytest.raises(ProblemError):
            await service.read_job_rule(session, await _line_of(t))


async def test_the_routes_serve_the_owner_and_refuse_a_stranger() -> None:
    from apps.api.main import app

    t, stranger = await _tenant(), await _tenant()
    await _use_schema(t)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        added = await client.post(
            "/v1/team-alerts/contacts", json={"address": "Help@Example.com"}, headers=t.headers
        )
        assert added.status_code == 200, added.text
        contact = added.json()["contacts"][0]
        assert contact == {
            "id": contact["id"],
            "channel": "email",
            "address": "help@example.com",
            "verified": False,
            "whatsapp_account_id": None,
        }
        assert added.json()["whatsapp_accounts"] == [], "no connection of theirs, no WhatsApp"
        bad = await client.post(
            "/v1/team-alerts/contacts", json={"address": "not-an-email"}, headers=t.headers
        )
        assert bad.status_code == 422
        code = await _code_for(t.tenant_id, uuid.UUID(contact["id"]))
        wrong = await client.post(
            f"/v1/team-alerts/contacts/{contact['id']}/verify",
            json={"code": "000000" if code != "000000" else "111111"},
            headers=t.headers,
        )
        assert wrong.status_code == 422 and wrong.json()["type"].endswith("/team_code_wrong")
        ok = await client.post(
            f"/v1/team-alerts/contacts/{contact['id']}/verify",
            json={"code": code},
            headers=t.headers,
        )
        assert ok.status_code == 200 and ok.json()["contacts"][0]["verified"] is True

        put = await client.put(
            f"/v1/agents/{t.agent_id}/team-alert", json={"in_call": True}, headers=t.headers
        )
        assert put.status_code == 200, put.text
        agent = put.json()
        assert agent["team_addresses"] == 1 and agent["in_call_live"] is True
        line = await _line_of(t)
        assert agent["jobs"] == [{"kind": "line", "id": str(line.id), "name": "Front desk"}]

        path = f"/v1/inbound-lines/{line.id}/team-alert"
        job = await client.put(
            path,
            json={"on_fields": [{"key": "budget_band", "values": ["over_50l"]}]},
            headers=t.headers,
        )
        assert job.status_code == 200, job.text
        rule = job.json()
        assert rule["saved"] is True and rule["on_outcomes"] == []
        assert rule["on_fields"] == [{"key": "budget_band", "values": ["over_50l"]}]
        assert rule["kind"] == "line" and rule["agent_id"] == str(t.agent_id)

        assert (
            await client.get(f"/v1/agents/{t.agent_id}/team-alert", headers=stranger.headers)
        ).status_code == 404
        assert (await client.get(path, headers=stranger.headers)).status_code == 404
        assert (
            await client.put(path, json={"on_outcomes": []}, headers=stranger.headers)
        ).status_code == 404
        theirs = await client.get("/v1/team-alerts/contacts", headers=stranger.headers)
        assert theirs.status_code == 200 and theirs.json()["contacts"] == []
        gone = await client.delete(
            f"/v1/team-alerts/contacts/{contact['id']}", headers=stranger.headers
        )
        assert gone.status_code == 404


# ------------------------------------------------------------------ the rule is what is ticked

#: An agent like Rytu Khata's, whose best outcome is not a sale: one Hot, one Interested, and
#: two that move the lead no further than contacted.
_ONBOARDING_OUTCOMES: list[dict[str, Any]] = [
    {"key": "app_installed", "label": "App installed", "meaning": "", "lead_status": "hot"},
    {"key": "considering", "label": "Considering it", "meaning": "", "lead_status": "interested"},
    {"key": "not_interested", "label": "Not interested", "meaning": "", "lead_status": "contacted"},
    {"key": "helped", "label": "Helped with the app", "meaning": "", "lead_status": "contacted"},
]


async def _set_outcomes(t: Tenant, outcomes: list[dict[str, Any]]) -> None:
    """What the AI draft, or the owner's edit, writes to the agent."""
    async with tenant_session(t.tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET business_outcomes = CAST(:o AS jsonb) WHERE id = :aid"),
            {"o": json.dumps(outcomes), "aid": t.agent_id},
        )


async def _after_outcome(t: Tenant, key: str, *, hot: bool = False) -> str:
    call_id = await _call(t)
    async with tenant_session(t.tenant_id) as session:
        return await service.queue_after_call(
            session,
            tenant_id=t.tenant_id,
            agent_id=t.agent_id,
            call_id=call_id,
            lead_id=uuid7(),
            hot=hot,
            outcome_key=key,
            outcome_label=key,
            data={},
            labels={},
        )


async def test_an_unsaved_rule_ticks_every_positive_outcome_the_agent_has_now() -> None:
    t = await _tenant()
    fresh = await _read_rule(t)
    assert not fresh.saved
    assert set(fresh.rule.on_outcomes) == {"interested"}, (
        "a new agent reads the starting set, and its positive outcomes are ticked"
    )

    await _set_outcomes(t, _ONBOARDING_OUTCOMES)
    drafted = await _read_rule(t)
    assert not drafted.saved
    assert drafted.rule.on_outcomes == ("app_installed", "considering")
    assert [(o.key, o.positive, o.goal) for o in drafted.outcomes] == [
        ("app_installed", True, True),
        ("considering", True, False),
        ("not_interested", False, False),
        ("helped", False, False),
    ]
    assert await _after_outcome(t, "considering") == "queued"
    assert await _after_outcome(t, "helped") == "not_worth_telling"


async def test_a_hot_outcome_the_owner_unticked_tells_nobody_and_survives_a_redraft() -> None:
    t = await _tenant()
    await _set_outcomes(t, _ONBOARDING_OUTCOMES)
    await _save_rule(t, Rule(on_outcomes=("helped",)))
    assert await _after_outcome(t, "app_installed", hot=True) == "not_worth_telling", (
        "no outcome alerts unless it is ticked, Hot included"
    )
    assert await _after_outcome(t, "helped") == "queued"

    await _set_outcomes(t, [*_ONBOARDING_OUTCOMES, {**_ONBOARDING_OUTCOMES[0], "key": "paid"}])
    redrafted = await _read_rule(t)
    assert redrafted.saved and redrafted.rule.on_outcomes == ("helped",), (
        "a new list of outcomes never re-ticks over the owner's saved choice"
    )


def _migration() -> Any:
    versions = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    path = next(versions.glob("678b07d5cccf_*.py"))
    spec = importlib.util.spec_from_file_location("_alerts_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_the_migration_writes_hot_outcomes_into_saved_rules_and_back_out() -> None:
    """`678b07d5cccf` on the agent rule's `on_outcomes`, which `b8e3f1c6d2a4` (D-1040) then
    copied onto each job."""
    migration = _migration()
    t = await _tenant()
    await _set_outcomes(t, _ONBOARDING_OUTCOMES)
    async with tenant_session(t.tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO team_alert_rules (id, tenant_id, agent_id, on_outcomes, created_at, "
                "updated_at) VALUES (:id, :t, :a, '[\"considering\"]'::jsonb, now(), now())"
            ),
            {"id": uuid7(), "t": t.tenant_id, "a": t.agent_id},
        )

    async def _listed() -> list[str]:
        async with tenant_session(t.tenant_id) as session:
            return list(
                (
                    await session.execute(
                        text("SELECT on_outcomes FROM team_alert_rules WHERE agent_id = :a"),
                        {"a": t.agent_id},
                    )
                ).scalar_one()
            )

    for _ in range(2):
        async with tenant_session(t.tenant_id) as session:
            await session.execute(text(migration._ADD_HOT))
        assert await _listed() == ["considering", "app_installed"], (
            "an agent that alerted on its Hot outcome keeps alerting, now that it is listed"
        )

    async with tenant_session(t.tenant_id) as session:
        await session.execute(text(migration._REMOVE_HOT))
    assert await _listed() == ["considering"]


class _MeetFirst:
    """A session whose first statement waits for the other request's, so two adds of one
    address run their reads side by side, as a double click does."""

    def __init__(self, session: Any, barrier: Any) -> None:
        self._session, self._barrier, self._met = session, barrier, False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._session, name)

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        if not self._met:
            import asyncio

            self._met = True
            await asyncio.wait_for(self._barrier.wait(), timeout=10)
        return await self._session.execute(*args, **kwargs)


async def test_two_adds_of_one_address_at_once_add_one_and_neither_is_a_500() -> None:
    import asyncio

    t = await _tenant()
    barrier = asyncio.Barrier(2)

    async def add() -> Any:
        async with tenant_session(t.tenant_id) as session:
            return await service.add_contact(
                _MeetFirst(session, barrier),  # type: ignore[arg-type]
                tenant_id=t.tenant_id,
                address="desk@example.com",
            )

    results = await asyncio.gather(add(), add(), return_exceptions=True)
    assert all(isinstance(r, service.Contact) for r in results), results
    assert results[0].id == results[1].id  # type: ignore[union-attr]
    async with tenant_session(t.tenant_id) as session:
        count = (
            await session.execute(
                text("SELECT count(*) FROM team_alert_contacts WHERE removed_at IS NULL")
            )
        ).scalar_one()
    assert count == 1
