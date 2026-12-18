"""What keeps working across the rename for things made before it (D-1127).

Razorpay hands back the notes we attached to an order, refund or mandate months later, and
client receivers check the webhook headers they were built against, so both keep their old
spellings readable.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import httpx
import pytest
from apps.api.billing import payments, reconciliation
from apps.api.integrations import service


def test_a_note_written_before_the_rename_is_still_read() -> None:
    """FAILS IF: a refund or mandate charge from before the rename lost its account."""
    tenant = str(uuid.uuid4())
    old = {"calevate_tenant_id": tenant, "calevate_pack_id": "pack-a"}
    assert payments.note(old, payments.NOTES_TENANT_KEY) == tenant
    assert payments.note(old, payments.NOTES_PACK_KEY) == "pack-a"
    assert reconciliation._tenant_of_notes(old) == uuid.UUID(tenant)


def test_the_new_key_wins_and_odd_notes_read_as_nothing() -> None:
    both = {"whyb_tenant_id": "new", "calevate_tenant_id": "old"}
    assert payments.note(both, payments.NOTES_TENANT_KEY) == "new"
    # Razorpay sends `notes` as `[]` when empty.
    assert payments.note([], payments.NOTES_TENANT_KEY) is None
    assert payments.note({}, payments.NOTES_TENANT_KEY) is None


async def test_a_delivery_carries_both_header_spellings(monkeypatch: pytest.MonkeyPatch) -> None:
    """FAILS IF: a receiver that checks the old signature header starts refusing us."""
    seen: dict[str, str] = {}

    async def _vetted(url: str) -> SimpleNamespace:
        return SimpleNamespace(url=url)

    def _answer(request: httpx.Request) -> httpx.Response:
        seen.update(request.headers)
        return httpx.Response(200)

    monkeypatch.setattr(service, "assert_public_http_url", _vetted)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_answer)) as client:
        result = await service.deliver(
            url="https://receiver.example/hook",
            secret="s" * 32,
            event="lead.created",
            envelope={"id": "evt_1"},
            client=client,
        )
    assert result.delivered
    for suffix in ("Signature", "Timestamp", "Event", "Delivery"):
        assert seen[f"x-calevate-{suffix.lower()}"] == seen[f"x-whyb-{suffix.lower()}"]


def test_a_stored_acceptance_still_names_the_words_it_recorded() -> None:
    """FAILS IF: changing the provisional statement erased what earlier acceptances read."""
    from apps.api.legal import statements

    assert "Calevate will ask me" in statements.statement_for("1+pre-review")
    assert "Calevate" not in statements.statement_for("2+pre-review")
    assert statements.statement_for("1") == statements.statement_for("2")
    assert statements.statement_for(statements.statement_version()) == statements.statement_text()


def test_a_statement_revision_never_written_is_refused() -> None:
    """FAILS IF: a stored version naming no known revision quietly reads as today's words."""
    from apps.api.legal import statements

    with pytest.raises(ValueError, match="no statement revision"):
        statements.statement_for("9+pre-review")


def test_a_bolna_call_placed_before_the_rename_is_still_ours() -> None:
    """FAILS IF: a call dialled just before the switch stops matching its row."""
    from apps.api.engine import bolna

    ours = str(uuid.uuid4())
    assert bolna._our_call_id(f'{{"calevate_call_id":"{ours}"}}'.encode()) == ours
    assert bolna._our_call_id(f'{{"whyb_call_id":"{ours}"}}'.encode()) == ours
