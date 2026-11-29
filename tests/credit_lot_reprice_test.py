"""Selling credit a client ALREADY HOLDS at another pack's rates (plan §0 Q6).

A lot's terms are frozen for the life of its credit — `credit_lots_terms_frozen` refuses
any UPDATE that touches the two rates, the source or the pack — and that refusal IS the
promise the client was sold ("the rates shown when you paid apply to that purchase's credit
until it is spent"). So the promotion nobody applied at the till, and the rate negotiated
after the transfer landed, cannot be an edit. They are a CLOSE AND REPLACE: the original
lot closes at its own terms and a replacement opens carrying its remaining credit at the
new ones.

THREE PROPERTIES CARRY THE WHOLE FEATURE, and each has a test below that fails without it:

1. **No money moves.** `SUM(credits_remaining)` is unchanged across the pair (invariant
   §2.3.1) and the balance does not twitch. The ledger nonetheless gets a ZERO-DELTA
   `adjustment` marker, because `credit_lots.ledger_entry_id` is NOT NULL and the
   replacement must name an entry — the device migration `c9f3a71e58d2` used for the
   opening lots and for exactly this reason.
2. **The replacement inherits `opened_at`.** Consumption is FIFO by that column, so a
   replacement stamped with the current clock would silently move re-priced credit to the
   BACK of the client's queue: a lot bought in March would start being spent after one
   bought in June because an operator corrected its price.
3. **Both rows survive.** The closed one says what was sold; the open one says what is now
   promised. Neither is deleted and neither is edited.

**IT IS NOT THE TOP-UP'S `rates_of_pack_id`.** That field prices credit AS IT ARRIVES and
is the only instant it CAN be set there; this corrects a decision already made on credit
the client is holding. Two acts, two step-up strings, two audit actions — and the test
below that posts the same pack to both surfaces is what pins them apart.

Run: uv run pytest -q tests/credit_lot_reprice_test.py
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from apps.api.billing import lots as credit_lots
from apps.api.billing.credit_packs import CreditPack, pack_by_id
from apps.api.billing.credit_routes import (
    credit_adjustment_confirmation,
    lot_reprice_confirmation,
    topup_restatement_confirmation,
)
from apps.api.billing.credit_routes import lots_router as credit_lots_router
from apps.api.billing.credit_routes import router as credit_router
from apps.api.billing.lots import CallDemand, read_open_lots
from apps.api.billing.service import (
    LotRates,
    absorbed_calling_inr,
    charge_for_call,
    get_balance,
    lot_reprice_ref,
    rate_to_display,
    reprice_lot,
)
from apps.api.core.errors import ProblemError, install_error_handlers
from apps.api.db.session import tenant_session, untenanted_session
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist
from tests.credit_lots_helpers import (
    GRADUATED_CARD,
    add_lot,
    graduated_card,  # noqa: F401 - pytest fixture
    graduated_pack,
    lot_rows,
)

pytestmark = pytest.mark.usefixtures("graduated_card")


#: BOTH routers on one app, deliberately: the wallet writes and the lot write are separate
#: surfaces on separate nouns, and a test that mounted only one could not assert that the
#: two step-up strings do not open each other's door.
def _app() -> FastAPI:
    application = FastAPI()
    install_error_handlers(application)
    application.include_router(credit_router)
    application.include_router(credit_lots_router)
    return application


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=_app()), base_url="http://api")


def _pack(pack_id: str) -> CreditPack:
    """A rung of the card this suite installs (`graduated_card`), so every rate below is READ
    from it rather than typed. The re-price rules are about the ORDER of two rates, never
    about their values, and the card on sale prices every rung alike (D-728)."""
    return graduated_pack(pack_id)


async def _admin() -> str:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'operator', now(), now())"
            ),
            {"id": admin_id},
        )
    return f"dev:admin:{admin_id}"


async def _tenant() -> uuid.UUID:
    created = await create_org_with_receptionist(
        name="Reprice Clinic",
        slug=f"rp-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id: uuid.UUID = created["id"]
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET plan_tier = 'self_serve' WHERE id = :i"),
            {"i": tenant_id},
        )
    return tenant_id


def _headers(token: str, confirm: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if confirm is not None:
        headers["X-Confirm-Action"] = confirm
    return headers


async def _wallet_with_one_lot(http: AsyncClient, token: str, tenant_id: uuid.UUID) -> uuid.UUID:
    """₹6,000 recorded as a bank transfer — the free-amount rule sells it at the ₹5,000
    (`growth`) rung, which is the card position a re-price then moves off. The RUNG is the
    fact; its two rates come from the card (`_pack("growth")`)."""
    posted = await http.post(
        f"/v1/admin/tenants/{tenant_id}/credits",
        headers={**_headers(token), "X-Confirm-Action": f"record_payment:{tenant_id}"},
        json={"amount_inr": "6000.00", "payment_ref": f"UTR-{uuid.uuid4().hex[:8]}"},
    )
    assert posted.status_code == 200, posted.text
    lot_id: str = posted.json()["lot"]["lot_id"]
    return uuid.UUID(lot_id)


async def _balance(tenant_id: uuid.UUID) -> Decimal:
    async with tenant_session(tenant_id) as session:
        return (await get_balance(session, tenant_id=tenant_id)).amount_inr


async def test_a_reprice_closes_the_lot_and_opens_its_replacement_at_the_new_rates() -> None:
    """The whole shape in one pass: two rows, the credit moved across, the rates changed,
    and the client's balance untouched."""
    token, tenant_id = await _admin(), await _tenant()
    async with _client() as http:
        lot_id = await _wallet_with_one_lot(http, token, tenant_id)
        before = await _balance(tenant_id)
        answer = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token, lot_reprice_confirmation(lot_id)),
            json={"pack_id": "max", "reason": "founding client, agreed in week three"},
        )
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["recorded"] is True
    assert body["closed_lot_id"] == str(lot_id)
    assert body["credits_inr"] == "6000.00"
    assert body["ref"] == lot_reprice_ref(lot_id=lot_id, pack_id="max")

    rows = {row["id"]: row for row in await lot_rows(tenant_id)}
    assert len(rows) == 2, "close-and-replace, never an edit"
    closed = rows[lot_id]
    replacement = rows[uuid.UUID(body["lot"]["lot_id"])]

    # The closed row is the truthful record of what was ORIGINALLY sold. Its rates did not
    # move — the freeze trigger is what makes that a fact rather than an intention.
    assert closed["closed_at"] is not None
    assert closed["credits_remaining"] == Decimal("0.0000")
    growth = _pack("growth")
    assert (closed["clear_inr_per_min"], closed["studio_inr_per_min"]) == (
        growth.clear_inr_per_min,
        growth.studio_inr_per_min,
    )
    # The replacement carries the credit at the ₹50,000 pack's rates, under `override`,
    # naming the pack whose terms were borrowed — the field that answers "why is this
    # client's minute cheaper than the card" from the row itself.
    assert replacement["closed_at"] is None
    assert replacement["credits_remaining"] == Decimal("6000.0000")
    assert replacement["source"] == "override"
    assert replacement["pack_id"] is None, "the client did not buy that pack"
    assert replacement["override_of_pack_id"] == "max"
    deepest = _pack("max")
    assert (replacement["clear_inr_per_min"], replacement["studio_inr_per_min"]) == (
        deepest.clear_inr_per_min,
        deepest.studio_inr_per_min,
    )
    # NO MONEY MOVED, in either direction, and invariant §2.3.1 still holds.
    assert await _balance(tenant_id) == before
    assert closed["credits_remaining"] + replacement["credits_remaining"] == before


async def test_the_replacement_keeps_the_originals_place_in_the_spend_queue() -> None:
    """FIFO is `opened_at` (invariant §2.3.2). A replacement stamped NOW would be spent
    after every lot the client bought later — the order they were promised their money
    would go in, changed by an operator correcting a price."""
    token, tenant_id = await _admin(), await _tenant()
    async with _client() as http:
        first = await _wallet_with_one_lot(http, token, tenant_id)
        # A SECOND, LATER purchase. Without the inheritance the replacement lands behind
        # this one and this test is the only thing that would ever have noticed.
        await _wallet_with_one_lot(http, token, tenant_id)
        answer = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{first}/override",
            headers=_headers(token, lot_reprice_confirmation(first)),
            json={"pack_id": "pro", "reason": "promotion nobody applied at the till"},
        )
    assert answer.status_code == 200, answer.text
    replacement = uuid.UUID(answer.json()["lot"]["lot_id"])
    async with tenant_session(tenant_id) as session:
        queue = await read_open_lots(session, tenant_id=tenant_id)
    assert next(lot.lot_id for lot in queue) == replacement, (
        "the re-priced credit must still be spent first"
    )


async def test_the_next_call_is_charged_at_the_replacements_rate() -> None:
    """The point of the whole feature, asserted where it lands: the client's next minute
    costs what they were promised, out of the lot the walk now finds.

    ⚠ **ON THE STUDIO VOICE, AND THAT IS NOT AN ARBITRARY CHOICE.** This drove a Clear
    minute and asserted ₹45 — ten minutes at the ₹50,000 pack's ₹4.50. Since the founder's
    card of 14 Sep 2026 the Clear column is FLAT at ₹4.00, so `growth` and `max` price a
    Clear minute identically and the assertion would have passed whether or not the
    re-price had done anything at all. A test of "the rate changed" has to be run on a tier
    whose rate changes; the guard that the rates DIFFER is asserted here so this cannot
    quietly become vacuous again.
    """
    token, tenant_id = await _admin(), await _tenant()
    growth, deepest = _pack("growth"), _pack("max")
    assert deepest.studio_inr_per_min < growth.studio_inr_per_min, (
        "the re-price must actually lower this tier, or this test proves nothing"
    )
    async with _client() as http:
        lot_id = await _wallet_with_one_lot(http, token, tenant_id)
        await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token, lot_reprice_confirmation(lot_id)),
            json={"pack_id": "max", "reason": "negotiated after the transfer landed"},
        )
    async with tenant_session(tenant_id) as session:
        charged = await charge_for_call(
            session,
            tenant_id=tenant_id,
            call_id=uuid.uuid4(),
            demand=CallDemand(
                minutes=Decimal("10"),
                voice_tier="studio",
                fallback_rates=LotRates(Decimal("5.00"), Decimal("8.00")),
            ),
        )
    assert charged == Decimal("10") * deepest.studio_inr_per_min, (
        "ten minutes at the ₹50,000 pack's Studio rate, not at the rung it was bought on"
    )


async def test_re_posting_the_same_reprice_changes_nothing() -> None:
    """Idempotent by the marker's own `ref`, enforced by
    `ux_credit_ledger_tenant_reason_ref` rather than by a reader's `if`. A double-clicked
    Save must not close the replacement it just opened."""
    token, tenant_id = await _admin(), await _tenant()
    async with _client() as http:
        lot_id = await _wallet_with_one_lot(http, token, tenant_id)
        first = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token, lot_reprice_confirmation(lot_id)),
            json={"pack_id": "max", "reason": "founding client"},
        )
        again = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token, lot_reprice_confirmation(lot_id)),
            json={"pack_id": "max", "reason": "founding client"},
        )
    assert first.status_code == again.status_code == 200, again.text
    assert again.json()["recorded"] is False
    assert again.json()["lot"]["lot_id"] == first.json()["lot"]["lot_id"], (
        "the replay names the object the first click created, not a second one"
    )
    assert len(await lot_rows(tenant_id)) == 2, "no third lot"


async def test_a_reprice_needs_the_confirmation_bound_to_that_lot() -> None:
    """The step-up is bound to the LOT, so a header captured while looking at a ₹2,000 lot
    cannot be replayed against the ₹50,000 one beside it."""
    token, tenant_id = await _admin(), await _tenant()
    async with _client() as http:
        lot_id = await _wallet_with_one_lot(http, token, tenant_id)
        other = await _wallet_with_one_lot(http, token, tenant_id)
        bare = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token),
            json={"pack_id": "max", "reason": "no confirmation at all"},
        )
        wrong_lot = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token, lot_reprice_confirmation(other)),
            json={"pack_id": "max", "reason": "the other lot's header"},
        )
        # A PACK-bound header from the top-up surface is not this route's key either: the
        # two acts share a prefix and cannot open each other's door.
        wrong_shape = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token, "override_lot_rates:max"),
            json={"pack_id": "max", "reason": "the purchase-time header"},
        )
    assert bare.status_code == 403, bare.text
    assert wrong_lot.status_code == 403, wrong_lot.text
    assert wrong_shape.status_code == 403, wrong_shape.text
    assert len(await lot_rows(tenant_id)) == 2, "nothing was re-priced"


async def test_a_lot_already_at_those_rates_is_refused_rather_than_re_opened() -> None:
    """It would be a valid close-and-replace producing an identical lot, a marker row and
    an audit entry recording a decision nobody made — and it is what an operator sees when
    they have picked the wrong lot."""
    token, tenant_id = await _admin(), await _tenant()
    async with _client() as http:
        lot_id = await _wallet_with_one_lot(http, token, tenant_id)
        # ₹6,000 was already sold at the ₹5,000 (`growth`) rung's rates.
        answer = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token, lot_reprice_confirmation(lot_id)),
            json={"pack_id": "growth", "reason": "no change at all"},
        )
    assert answer.status_code == 422, answer.text
    assert answer.json()["type"].endswith("/lot_already_at_those_rates"), answer.text
    assert len(await lot_rows(tenant_id)) == 1


async def test_a_lot_whose_credit_is_all_spent_is_refused_with_a_sentence() -> None:
    """Re-pricing changes what the credit a client STILL HOLDS costs per minute; it cannot
    repay minutes already made. A 404 would send an operator looking for a lot they can
    see on their screen."""
    token, tenant_id = await _admin(), await _tenant()
    async with _client() as http:
        lot_id = await _wallet_with_one_lot(http, token, tenant_id)
        async with tenant_session(tenant_id) as session:
            await charge_for_call(
                session,
                tenant_id=tenant_id,
                call_id=uuid.uuid4(),
                demand=CallDemand(
                    # THE WHOLE LOT, derived: ₹6,000 divided by the rung's own Clear rate.
                    # A typed 1,200 minutes was ₹6,000 at ₹5.00 and is ₹4,800 at ₹4.00,
                    # which leaves the lot open and the refusal untested.
                    minutes=Decimal("6000") / _pack("growth").clear_inr_per_min,
                    voice_tier="clear",
                    fallback_rates=LotRates(Decimal("5.00"), Decimal("8.00")),
                ),
            )
        answer = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token, lot_reprice_confirmation(lot_id)),
            json={"pack_id": "max", "reason": "too late"},
        )
    assert answer.status_code == 422, answer.text
    assert answer.json()["type"].endswith("/lot_is_spent"), answer.text


async def test_an_unknown_pack_is_refused_before_the_confirmation_is_read() -> None:
    """`record_topup`'s order and its reason: an operator who named a pack that does not
    exist should be told that, not told their header is wrong — which sends them to fix
    the header and meet the same refusal again."""
    token, tenant_id = await _admin(), await _tenant()
    async with _client() as http:
        lot_id = await _wallet_with_one_lot(http, token, tenant_id)
        answer = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token),
            json={"pack_id": "platinum", "reason": "a pack that does not exist"},
        )
    assert answer.status_code == 422, answer.text
    assert answer.json()["type"].endswith("/unknown_credit_pack"), answer.text


async def test_another_tenants_lot_is_not_visible_to_re_price() -> None:
    """RLS makes "no such lot" and "someone else's lot" one answer, deliberately."""
    token = await _admin()
    mine, theirs = await _tenant(), await _tenant()
    async with _client() as http:
        lot_id = await _wallet_with_one_lot(http, token, theirs)
        answer = await http.post(
            f"/v1/admin/tenants/{mine}/credit-lots/{lot_id}/override",
            headers=_headers(token, lot_reprice_confirmation(lot_id)),
            json={"pack_id": "max", "reason": "reaching across the wall"},
        )
    assert answer.status_code == 404, answer.text
    (untouched,) = await lot_rows(theirs)
    assert untouched["closed_at"] is None


async def test_the_marker_moves_no_money_and_says_where_the_lot_came_from() -> None:
    """The ledger row exists so the replacement has an entry to name, and for no other
    reason: zero delta, `balance_after` unchanged, and every fact of the decision on it."""
    token, tenant_id = await _admin(), await _tenant()
    async with _client() as http:
        lot_id = await _wallet_with_one_lot(http, token, tenant_id)
        answer = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token, lot_reprice_confirmation(lot_id)),
            json={"pack_id": "max", "reason": "founding client, agreed in week three"},
        )
    assert answer.status_code == 200, answer.text
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT delta, balance_after, reason, meta FROM credit_ledger "
                    "WHERE tenant_id = :t AND ref = :r"
                ),
                {"t": tenant_id, "r": answer.json()["ref"]},
            )
        ).one()
    delta, balance_after, reason, meta = row
    assert delta == Decimal("0.0000")
    assert balance_after == Decimal("6000.0000")
    assert reason == "adjustment"
    assert meta["kind"] == "lot_rate_override"
    assert meta["reason"] == "founding client, agreed in week three"
    # Rates as STRINGS on both sides of the change (hard rule 7), written out rather than
    # left to be looked up from today's card: the card moves and this decision does not.
    assert meta["previous_clear_inr_per_min"] == f"{_pack('growth').clear_inr_per_min:.4f}"
    assert meta["clear_inr_per_min"] == str(_pack("max").clear_inr_per_min)
    assert meta["rates_of_pack_id"] == "max"


async def test_the_reprice_is_audited_under_its_own_action() -> None:
    """ "Show me every below-card sale" must be one query. A re-price is a DIFFERENT act
    from a purchase-time override on a different object, so it has its own action name."""
    token, tenant_id = await _admin(), await _tenant()
    async with _client() as http:
        lot_id = await _wallet_with_one_lot(http, token, tenant_id)
        await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token, lot_reprice_confirmation(lot_id)),
            json={"pack_id": "max", "reason": "founding client"},
        )
    async with untenanted_session() as session:
        found = (
            await session.execute(
                text(
                    "SELECT actor_type, object_type, object_id FROM audit_log "
                    "WHERE action = 'credit.lot_rate_override' AND tenant_id = :t"
                ),
                {"t": tenant_id},
            )
        ).one()
    # The SUMMARY is not a column — `compliance.audit.write_audit` sends it to the log
    # stream, because hashing a field the row does not carry would make the chain
    # unverifiable. What the row itself must say is WHO acted on WHICH object.
    assert found == ("admin", "credit_lots", str(lot_id))


async def test_a_lot_that_moved_under_the_reprice_is_a_conflict_not_a_silent_mint() -> None:
    """The CAS on `credits_remaining` is the backstop the advisory lock should make
    unreachable, and it is real rather than defensive: without it a call that spent part of
    this lot between the read and the write would move a STALE figure onto the replacement
    and mint or destroy credit. Driven by making the close fail, which is exactly what a
    lost race does."""
    token, tenant_id = await _admin(), await _tenant()
    async with _client() as http:
        lot_id = await _wallet_with_one_lot(http, token, tenant_id)
    pack = pack_by_id("max")
    assert pack is not None
    with pytest.MonkeyPatch.context() as patch:

        async def _lost_race(*_args: object, **_kwargs: object) -> bool:
            return False

        patch.setattr(credit_lots, "close_lot", _lost_race)
        with pytest.raises(ProblemError) as raised:
            async with tenant_session(tenant_id) as session:
                await reprice_lot(
                    session,
                    tenant_id=tenant_id,
                    lot_id=lot_id,
                    pack=pack,
                    reason="a call landed mid-flight",
                    operator_id=None,
                )
    assert raised.value.code == "credit_lots_contended"
    # NOTHING WAS MINTED: the transaction rolled back, so there is still one lot and it is
    # still open at its original terms.
    (only,) = await lot_rows(tenant_id)
    assert only["closed_at"] is None
    assert only["credits_remaining"] == Decimal("6000.0000")


async def test_a_reprice_with_no_operator_records_no_actor_on_the_marker() -> None:
    """`operator_id` is optional because the SERVICE is callable from a path that has no
    human behind it (a migration, a future automated correction). The key is then ABSENT
    rather than null — the tri-state a nullable would create is what `split_meta` avoids on
    the row beside it, and a `repriced_by: null` reads as "we do not know who", which is a
    different and worse claim than "nobody was asked"."""
    token, tenant_id = await _admin(), await _tenant()
    async with _client() as http:
        lot_id = await _wallet_with_one_lot(http, token, tenant_id)
    pack = pack_by_id("max")
    assert pack is not None
    async with tenant_session(tenant_id) as session:
        answer = await reprice_lot(
            session,
            tenant_id=tenant_id,
            lot_id=lot_id,
            pack=pack,
            reason="no human in this path",
            operator_id=None,
        )
        assert answer is not None
        meta = (
            await session.execute(
                text("SELECT meta FROM credit_ledger WHERE id = :i"),
                {"i": answer.ledger_entry_id},
            )
        ).scalar_one()
    assert "repriced_by" not in meta


def test_a_managed_trial_is_absorbed_at_the_plan_rungs_and_not_at_a_list_rate() -> None:
    """`absorbed_calling_inr`'s other branch. A managed tenant has no wallet, so there is
    nothing counterfactual about their calling except that it is not invoiced — the figure
    is the overage their plan would have charged, exactly as `calling_revenue_inr` answers
    it when the month is billed."""
    assert absorbed_calling_inr(
        plan_tier="managed",
        minutes_by_voice={"clear": Decimal("120")},
        overage_cost_inr=Decimal("240.00"),
        llm_surcharge_inr=Decimal("18.00"),
        # NOT READ on this branch: rates nothing else here uses, so an answer that ever
        # moved with them would be unmistakable.
        list_rates=LotRates(
            clear_inr_per_min=Decimal("999.00"), studio_inr_per_min=Decimal("999.00")
        ),
    ) == Decimal("258.00")


# ============================================================================
# A re-price only ever goes DOWN (D-561)
# ============================================================================


async def test_a_reprice_that_would_make_a_minute_dearer_is_refused_naming_both_figures() -> None:
    """THE ONE DIRECTION THIS FEATURE HAS. Our published Terms say it without qualification
    — "Each purchase of credit is priced at the per-minute rates shown for that purchase
    when you made it... Those rates apply to that purchase's credit until it is spent"
    (`apps/web/src/lib/legal/terms.ts:316-320`) — and the feature was specified as a
    founding-client promotion (plan §0 Q6), which is cheaper by construction.

    The trap this pins is that the ₹2,000 `starter` pack is not simply "the small one": its
    Clear rate MATCHES the ₹5,000 rung's, and only its Studio rate is dearer. So a guard
    that compared a single tier, or compared the packs by size, would have let this through
    — and the replacement inherits `opened_at`, so the dearer credit would be spent FIRST.
    Refused loudly, never clamped: the operator picked the wrong pack and a half-applied
    re-price is a decision nobody could later describe.

    ⚠ **THE TRAP GOT WIDER, NOT NARROWER, ON 14 SEP 2026.** It used to be a property of the
    `starter` rung alone (₹5.00 Clear on both, ₹8.00 against ₹7.00 Studio). The founder's
    card makes the WHOLE Clear column flat at ₹4.00, so on the card in force no re-price
    between two catalogue packs can ever move a Clear minute — every rate rise the guard
    will see is a Studio-only one. A single-tier comparison would now be wrong on every
    pair, which is why the figures below are read off the card rather than typed.
    """
    token, tenant_id = await _admin(), await _tenant()
    async with _client() as http:
        lot_id = await _wallet_with_one_lot(http, token, tenant_id)
        before = await _balance(tenant_id)
        answer = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token, lot_reprice_confirmation(lot_id)),
            json={"pack_id": "starter", "reason": "meant to pick the pro pack"},
        )
    assert answer.status_code == 422, answer.text
    body = answer.json()
    assert body["type"].endswith("/lot_reprice_raises_rate"), answer.text
    # BOTH figures, in the operator's own vocabulary, so the refusal can be acted on
    # without opening the rate card in another tab.
    was, now = _pack("growth").studio_inr_per_min, _pack("starter").studio_inr_per_min
    assert now > was, "this test needs a pack that raises the Studio rate"
    assert (
        f"Studio ₹{rate_to_display(was)} to ₹{rate_to_display(now)} a minute." in (body["detail"])
    ), body["detail"]
    assert "Clear" not in body["detail"], "the tier that did not move must not be named"
    assert "lower" in body["remediation"]

    # NOTHING MOVED: no replacement lot, no marker row, no money.
    rows = await lot_rows(tenant_id)
    assert len(rows) == 1 and rows[0]["closed_at"] is None
    assert rows[0]["studio_inr_per_min"] == _pack("growth").studio_inr_per_min
    assert await _balance(tenant_id) == before
    async with tenant_session(tenant_id) as session:
        marker = (
            await session.execute(
                text("SELECT count(*) FROM credit_ledger WHERE tenant_id = :t AND ref = :r"),
                {"t": tenant_id, "r": lot_reprice_ref(lot_id=lot_id, pack_id="starter")},
            )
        ).scalar_one()
    assert marker == 0, "a refused re-price leaves no marker to replay against"


async def test_a_reprice_that_raises_both_tiers_names_both_of_them() -> None:
    """The plural branch of the same message: BOTH tiers named, joined by "and".

    ⚠ **THE LOT IS BUILT DIRECTLY, AND THE CARD IS WHY.** This used to re-price a `growth`
    lot down to `max` (₹4.50 / ₹6.00) and then try to take it back to the ₹5,000 rung,
    which raised both tiers. Since the founder's card of 14 Sep 2026 the Clear column is
    FLAT at ₹4.00, so NO pair of catalogue packs raises both tiers and that route can no
    longer reach this branch at all. The branch is still live in
    `billing/service.reprice_lot` and still has to be covered, so the lot here carries
    rates below every rung of the card in force — which is exactly what a lot bought under
    a bespoke arrangement holds, and what the `override` source exists to record. A lot's
    rates are frozen at purchase and outlive any card; that is the feature, not a fixture
    contrivance.
    """
    token, tenant_id = await _admin(), await _tenant()
    cheapest_clear = min(clear for clear, _studio in GRADUATED_CARD.values())
    cheapest_studio = min(studio for _clear, studio in GRADUATED_CARD.values())
    bespoke = (cheapest_clear - Decimal("0.10"), cheapest_studio - Decimal("0.10"))
    lot_id = await add_lot(
        tenant_id,
        credits_inr="6000.00",
        rates=bespoke,
        source="override",
        pack_id=None,
        override_of_pack_id="max",
    )
    target = _pack("growth")
    assert target.clear_inr_per_min > bespoke[0] and target.studio_inr_per_min > bespoke[1]
    async with _client() as http:
        answer = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token, lot_reprice_confirmation(lot_id)),
            json={"pack_id": "growth", "reason": "the promotion is over"},
        )
    assert answer.status_code == 422, answer.text
    assert answer.json()["type"].endswith("/lot_reprice_raises_rate"), answer.text
    detail = answer.json()["detail"]
    clear = f"Clear ₹{rate_to_display(bespoke[0])} to ₹{rate_to_display(target.clear_inr_per_min)}"
    studio = (
        f"Studio ₹{rate_to_display(bespoke[1])} to "
        f"₹{rate_to_display(target.studio_inr_per_min)} a minute."
    )
    assert clear in detail, detail
    assert studio in detail, detail
    assert ", and " in detail, "both tiers, joined — this is the plural branch"
    assert len(await lot_rows(tenant_id)) == 1, "the refusal opened no second lot"


async def test_a_correction_of_a_repriced_purchase_lands_on_the_replacement() -> None:
    """A restatement and an adjustment correct the PURCHASE's credit, which after a re-price
    sits on the replacement. The restatement used to grow the lot the payment opened, so it
    reopened that closed lot at the superseded, dearer rates, ahead of the replacement in
    the queue: one bank transfer priced at two cards, and a re-price's 'only ever cheaper'
    rule bypassed for the added credit."""
    token, tenant_id = await _admin(), await _tenant()
    ref = f"UTR-{uuid.uuid4().hex[:8]}"
    async with _client() as http:
        posted = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credits",
            headers={**_headers(token), "X-Confirm-Action": f"record_payment:{tenant_id}"},
            json={"amount_inr": "6000.00", "payment_ref": ref},
        )
        assert posted.status_code == 200, posted.text
        entry_id = uuid.UUID(posted.json()["entry_id"])
        lot_id = uuid.UUID(posted.json()["lot"]["lot_id"])
        repriced = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credit-lots/{lot_id}/override",
            headers=_headers(token, lot_reprice_confirmation(lot_id)),
            json={"pack_id": "max", "reason": "founding client"},
        )
        assert repriced.status_code == 200, repriced.text
        replacement_id = uuid.UUID(repriced.json()["lot"]["lot_id"])
        restated = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credits/restatements",
            headers=_headers(token, topup_restatement_confirmation(ref, Decimal("8000.00"))),
            json={
                "payment_ref": ref,
                "corrected_amount_inr": "8000.00",
                "reason": "the statement shows the larger figure",
            },
        )
        assert restated.status_code == 200, restated.text
        assert restated.json()["lot"]["lot_id"] == str(replacement_id)
        adjusted = await http.post(
            f"/v1/admin/tenants/{tenant_id}/credits/adjustments",
            headers=_headers(token, credit_adjustment_confirmation(entry_id)),
            json={
                "corrects_entry_id": str(entry_id),
                "amount_inr": "1000.00",
                "reason": "part of it was a different client's transfer",
            },
        )
        assert adjusted.status_code in (200, 201), adjusted.text

    rows = {row["id"]: row for row in await lot_rows(tenant_id)}
    assert len(rows) == 2
    assert rows[lot_id]["closed_at"] is not None
    assert rows[lot_id]["credits_remaining"] == Decimal("0.0000")
    replacement = rows[replacement_id]
    assert replacement["credits_remaining"] == Decimal("7000.0000")
    deepest = _pack("max")
    assert replacement["clear_inr_per_min"] == deepest.clear_inr_per_min
    assert await _balance(tenant_id) == Decimal("7000.0000")
