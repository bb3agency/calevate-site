"""The daily summary covers every call, and a report that comes late is still paid for."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from apps.api.analytics import speed
from apps.api.billing.history import spent_between
from apps.api.billing.plans import IST
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.notifications import daily_summary
from apps.workers import owner_digest, pipeline
from calevate_shared.events import CallBackupUsage, CallLlmUsage
from sqlalchemy import text
from tests import analytics_speed_test as speeds
from tests import inbound_number_and_not_placed_test as not_placed
from tests import own_key_engine_money_test as own_key
from tests import proof_and_retention_test as proof

clean_prices = own_key.clean_prices


async def _one(tenant_id: UUID, sql: str, **params: Any) -> Any:
    async with tenant_session(tenant_id) as session:
        return (await session.execute(text(sql), params)).one()


async def _run(tenant_id: UUID, sql: str, **params: Any) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(text(sql), params)


# --- where each summary begins and ends ----------------------------------------------------

DAY = date(2026, 12, 14)


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)


@pytest.mark.parametrize(
    ("slot", "previous", "start", "end", "when"),
    [
        ("evening", None, _at(DAY, 0), _at(DAY, 20, 55), "today"),
        (
            "evening",
            date(2026, 12, 13),
            _at(date(2026, 12, 13), 20, 55),
            _at(DAY, 20, 55),
            "since yesterday evening",
        ),
        (
            "evening",
            date(2026, 12, 11),
            _at(date(2026, 12, 11), 20, 55),
            _at(DAY, 20, 55),
            "since the evening of 11 Dec",
        ),
        ("morning", None, _at(DAY, 0), _at(date(2026, 12, 15), 0), "yesterday"),
        ("morning", date(2026, 12, 13), _at(DAY, 0), _at(date(2026, 12, 15), 0), "yesterday"),
        (
            "morning",
            date(2026, 12, 11),
            _at(date(2026, 12, 12), 0),
            _at(date(2026, 12, 15), 0),
            "since 12 Dec",
        ),
    ],
)
def test_a_summary_begins_where_the_last_one_stopped_and_says_so(
    slot: daily_summary.Slot,
    previous: date | None,
    start: datetime,
    end: datetime,
    when: str,
) -> None:
    window = daily_summary.window_for(DAY, slot, previous=previous)
    assert (window.start, window.end) == (start, end)
    summary = proof._summary(day=DAY, slot=slot, window=window)
    assert summary.when == when
    assert daily_summary.email_subject(summary).startswith(when[0].upper() + when[1:] + ":")


def test_an_evening_summary_says_exactly_what_it_covers() -> None:
    window = daily_summary.window_for(DAY, "evening", previous=date(2026, 12, 13))
    summary = proof._summary(day=DAY, window=window)
    assert (
        "This covers 13 Dec, 8:55 pm to 14 Dec, 8:55 pm. Anything later is in your next summary."
        in owner_digest.compose_email(summary).text
    )
    morning = daily_summary.window_for(DAY, "morning", previous=None)
    assert proof._summary(day=DAY, slot="morning", window=morning).covers is None


async def _settled(tenant_id: UUID, agent_id: UUID, *, began: datetime, at: datetime) -> None:
    """A call that began and was metered at these two moments."""
    async with tenant_session(tenant_id) as session:
        await proof._call(session, tenant_id, agent_id, at=began)
        call_id = (
            await session.execute(text("SELECT id FROM calls WHERE started_at = :a"), {"a": began})
        ).scalar_one()
        await session.execute(
            text(
                "INSERT INTO usage_events (id, tenant_id, call_id, unit_type, qty, "
                "unit_cost_paid, occurred_at, created_at) VALUES (:i, :t, :c, 'telephony_s', 60, "
                "0, :at, :at)"
            ),
            {"i": uuid7(), "t": tenant_id, "c": call_id, "at": at},
        )


async def test_every_call_is_in_exactly_one_evening_summary() -> None:
    tenant_id, _slug, _token = await proof._make_tenant()
    day = proof._today_ist() - timedelta(days=3)
    after = day + timedelta(days=1)
    async with tenant_session(tenant_id) as session:
        agent_id = await proof._agent(session)
    # Before the cut; on the line at the cut; late in the evening; the next afternoon.
    await _settled(tenant_id, agent_id, began=_at(day, 11), at=_at(day, 11, 5))
    await _settled(tenant_id, agent_id, began=_at(day, 20, 50), at=_at(day, 21, 10))
    await _settled(tenant_id, agent_id, began=_at(day, 22, 30), at=_at(day, 22, 35))
    await _settled(tenant_id, agent_id, began=_at(after, 15), at=_at(after, 15, 5))

    answered = []
    for of, previous in ((day, None), (after, day)):
        async with tenant_session(tenant_id) as session:
            summary = await daily_summary.build_summary(
                session,
                tenant_id=tenant_id,
                day=of,
                window=daily_summary.window_for(of, "evening", previous=previous),
            )
        answered.append(summary.answered)
    assert answered == [1, 3]


async def test_the_next_evening_is_sent_from_the_last_ones_cut(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, _slug, _token = await proof._make_tenant()
    day = proof._today_ist() - timedelta(days=3)
    async with tenant_session(tenant_id) as session:
        agent_id = await proof._agent(session)
        await session.execute(
            text(
                "UPDATE organizations SET owner_digest_enabled = true, billing_email = :e, "
                "owner_digest_sent_on = :d"
            ),
            {"e": f"{tenant_id.hex[:8]}@example.com", "d": day},
        )
    await _settled(tenant_id, agent_id, began=_at(day, 22), at=_at(day, 22, 5))
    sent = proof._Sent()
    monkeypatch.setattr(owner_digest, "get_transport", lambda _purpose: sent)
    assert await owner_digest.send_one(tenant_id, day=day + timedelta(days=1)) == "sent"
    assert "1 call answered and 0 missed since yesterday evening." in sent.mails[0]["body"]


async def test_changing_when_it_comes_leaves_no_hours_out() -> None:
    """An evening summary stops at 8:55 pm and a morning one at midnight: moved to the morning,
    the last evening's day is taken up again whole."""
    tenant_id, _slug, _token = await proof._make_tenant()
    day = proof._today_ist()
    await _run(tenant_id, "UPDATE organizations SET owner_digest_sent_on = :d", d=day)
    stamped = "SELECT owner_digest_sent_on FROM organizations"
    async with tenant_session(tenant_id) as session:
        assert await daily_summary.write_slot(session, slot="morning")
    assert (await _one(tenant_id, stamped))[0] == day - timedelta(days=1)
    async with tenant_session(tenant_id) as session:
        assert await daily_summary.write_slot(session, slot="evening")
    assert (await _one(tenant_id, stamped))[0] == day - timedelta(days=1)


@pytest.mark.parametrize(("ago", "kept"), [(1, True), (30, False)])
async def test_switched_on_after_a_break_it_starts_afresh(ago: int, kept: bool) -> None:
    tenant_id, _slug, _token = await proof._make_tenant()
    last = proof._today_ist() - timedelta(days=ago)
    await _run(tenant_id, "UPDATE organizations SET owner_digest_sent_on = :d", d=last)
    async with tenant_session(tenant_id) as session:
        assert await daily_summary.write_switch(session, enabled=True)
    held = (await _one(tenant_id, "SELECT owner_digest_sent_on FROM organizations"))[0]
    assert held == (last if kept else None)


async def test_what_was_spent_is_counted_over_the_same_hours() -> None:
    tenant_id, _slug, _token = await proof._make_tenant()
    day = proof._today_ist() - timedelta(days=3)
    for at, delta in ((_at(day, 20), "-5"), (_at(day, 22), "-7"), (_at(day, 22), "100")):
        await _run(
            tenant_id,
            "INSERT INTO credit_ledger (id, tenant_id, delta, reason, ref, balance_after, "
            "occurred_at, created_at) VALUES (:i, :t, :d, :r, :ref, 0, :at, :at)",
            i=uuid7(),
            t=tenant_id,
            d=Decimal(delta),
            r="usage" if delta.startswith("-") else "bonus",
            ref=str(uuid7()),
            at=at,
        )
    window = daily_summary.window_for(day + timedelta(days=1), "evening", previous=day)
    async with tenant_session(tenant_id) as session:
        spent = await spent_between(
            session, tenant_id=tenant_id, start=window.start, end=window.end
        )
    assert spent == Decimal("7.00")


# --- a report that comes after the call was metered ----------------------------------------


async def _late_rows(tenant_id: UUID, call_id: UUID) -> list[tuple[str, str, Decimal]]:
    async with tenant_session(tenant_id) as session:
        rows = await session.execute(
            text(
                "SELECT meta->>'paid_for', meta->>'unit', qty FROM usage_events "
                "WHERE call_id = :c AND meta->>'kind' = :k ORDER BY created_at, 1, 2"
            ),
            {"c": call_id, "k": pipeline.LATE_REPORT_META_KIND},
        )
        return [(str(r[0]), str(r[1]), r[2]) for r in rows]


def _used(tokens_in: int, tokens_out: int) -> dict[str, Any]:
    return {
        "llm_usage": CallLlmUsage(
            input_tokens=tokens_in, output_tokens=tokens_out, cached_input_tokens=0
        )
    }


async def test_what_a_late_report_says_was_used_is_added_once_and_charges_nobody(
    clean_prices: None,
) -> None:
    await own_key._attest("pipecat", "studio", "3.90")
    tenant_id, call_id, ref = await own_key._call_on("pipecat", "studio")
    final = own_key._snapshot("pipecat", ref, call_id, 65)
    # Closed by the sweep on the loop's last ten-second account, or on none at all.
    partial = final.model_copy(update=_used(4000, 100))
    assert await pipeline._meter(tenant_id, call_id, partial) > 0
    charged = "SELECT minutes_used, billed_inr, spend_used FROM spend_state"
    before = tuple(await _one(tenant_id, charged))

    assert await pipeline._meter(tenant_id, call_id, final) == 2
    expected = [
        ("call", "llm_ktok_in", Decimal(5)),
        ("call", "llm_ktok_out", Decimal("0.2")),
    ]
    assert await _late_rows(tenant_id, call_id) == expected
    assert await pipeline._meter(tenant_id, call_id, final) == 0, "the same report again"
    assert await pipeline._meter(tenant_id, call_id, partial) == 0, "an older account"
    assert await _late_rows(tenant_id, call_id) == expected
    assert tuple(await _one(tenant_id, charged)) == before
    priced = await _one(
        tenant_id,
        "SELECT count(*) FROM usage_events l JOIN usage_events m ON m.call_id = l.call_id "
        "AND m.unit_type = l.meta->>'unit' WHERE l.call_id = :c AND l.unit_type = 'other' "
        "AND l.unit_cost_paid IS NOT DISTINCT FROM m.unit_cost_paid",
        c=call_id,
    )
    assert priced[0] == 2, "at the price of the rows it completes"


async def test_a_call_metered_with_no_report_gets_all_of_its_late_one(
    clean_prices: None,
) -> None:
    await own_key._attest("pipecat", "studio", "3.90")
    tenant_id, call_id, ref = await own_key._call_on("pipecat", "studio")
    final = own_key._snapshot("pipecat", ref, call_id, 65)
    silent = final.model_copy(update={"llm_usage": None, "tts_characters": None})
    assert await pipeline._meter(tenant_id, call_id, silent) > 0
    assert await pipeline._meter(tenant_id, call_id, final) == 2
    assert [qty for _who, _unit, qty in await _late_rows(tenant_id, call_id)] == [
        Decimal(9),
        Decimal("0.3"),
    ]


async def test_a_late_report_adds_the_voices_characters_too(
    clean_prices: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Price:
        inr_per_1k_chars = Decimal("4")

    async def _prices(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {"cartesia": _Price()}

    bumped: list[Decimal] = []

    async def _bump(_session: Any, *, month: str, characters: Decimal, call_minutes: Any) -> None:
        bumped.append(characters)

    monkeypatch.setattr(pipeline, "attested_tts_prices", _prices)
    monkeypatch.setattr(pipeline, "bump_cartesia_volume", _bump)
    await own_key._attest("pipecat", "byok_llm_voice", "3.90")
    tenant_id, call_id, ref = await own_key._call_on("pipecat", "byok_llm_voice")
    final = own_key._snapshot("pipecat", ref, call_id, 65).model_copy(
        update={
            "backup_usage": [
                CallBackupUsage(
                    component="voice", provider="cartesia", model="sonic", characters=300
                )
            ]
        }
    )
    early = final.model_copy(update={"tts_characters": 200, "backup_usage": []})
    assert await pipeline._meter(tenant_id, call_id, early) > 0
    bumped.clear()
    assert await pipeline._meter(tenant_id, call_id, final) == 2
    assert await _late_rows(tenant_id, call_id) == [
        ("call", "tts_kchars", Decimal("0.4")),
        ("voice:cartesia:sonic", "kchars", Decimal("0.3")),
    ]
    assert bumped == [Decimal(400), Decimal(300)]
    assert await pipeline._meter(tenant_id, call_id, final) == 0


async def test_a_call_not_metered_by_the_minute_has_nothing_to_add() -> None:
    """An engine that states its own cost stated all of it."""
    tenant_id, call_id, ref = await own_key._call_on("pipecat", "studio")
    final = own_key._snapshot("pipecat", ref, call_id, 65)
    async with tenant_session(tenant_id) as session:
        added = await pipeline._meter_what_came_late(
            session,
            tenant_id=tenant_id,
            call_id=call_id,
            snapshot=final.model_copy(update={"tts_characters": None}),
            own_model=None,
            voice="clear",
        )
    assert added == 0


# --- a dial nobody was rung by ------------------------------------------------------------


async def test_a_dial_that_was_never_placed_never_started() -> None:
    """Charts and answer rates count calls by when they started. Our own loop names the dial's
    moment for one the phone company dropped unrung, and it read as a call nobody answered."""
    tenant_id, agent_id = await not_placed._seed_tenant(f"nostart_{uuid7().hex[:10]}")
    ringing = not_placed._snapshot(
        direction="outbound",
        status="queued",
        raw_status="queued",
        to_e164="+919812345678",
        started_at=_at(DAY, 11),
    )
    call_id = await pipeline._upsert_call(tenant_id, agent_id, ringing, None)
    started = "SELECT started_at FROM calls WHERE id = :c"
    assert (await _one(tenant_id, started, c=call_id))[0] == _at(DAY, 11)

    dropped = ringing.model_copy(
        update={"status": "failed", "raw_status": "failed", "not_placed_reason": "lines_full"}
    )
    assert await pipeline._upsert_call(tenant_id, agent_id, dropped, None) == call_id
    assert (await _one(tenant_id, started, c=call_id))[0] is None


async def test_a_dial_that_was_never_placed_is_not_the_first_call_to_a_lead() -> None:
    tenant_id, _slug, _token = await proof._make_tenant()
    t0 = speeds._base()
    async with tenant_session(tenant_id) as session:
        account = await speeds._Account(session, tenant_id).setup()
        form = await speeds._source(session, tenant_id, "website_form")
        lead_id = await account.lead(form, arrived=t0)
        unrung = await account.call(lead_id, at=t0 + timedelta(seconds=5), status="failed")
        await session.execute(
            text("UPDATE calls SET not_placed_reason = 'lines_full' WHERE id = :c"), {"c": unrung}
        )
        await account.call(lead_id, at=t0 + timedelta(minutes=5))
        out = await speed.speed_to_lead(session, period="7d")
    assert (out.total.median_s, out.total.within_60s) == (300, 0)
