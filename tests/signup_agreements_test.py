"""Self-serve signup takes the agreements and the no-cold-calls pledge, as two ticks (D-855).

What these pin:

- **No account without both.** A signup missing either tick, or naming fewer than every
  agreement, makes nothing.
- **The record is the screens' record.** The four agreements land in `legal_acceptances` and
  the pledge in `outbound_pledge_acceptances` at the versions the form was served, the new
  owner as accepter, with the same audit rows (actor and caller address) the agreements and
  pledge screens write.
- **A stale version is refused**, with the code the form refreshes on, and makes nothing.
- **A fresh owner's first test call is not refused for either**: every gate that asks
  (`account_dial_blockers`, the trial panel, publish) answers from the same rows.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from apps.api.agents.trial_panel import read_trial_panel
from apps.api.compliance.outbound_pledge import (
    PLEDGE_MISSING_RULE,
    PLEDGE_TEXT,
    PLEDGE_TEXT_SHA256,
    PLEDGE_VERSION,
    pledge_blocker,
)
from apps.api.compliance.service import account_dial_blockers
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.legal import catalogue, statements
from apps.api.legal.service import (
    AGREEMENTS_RULE,
    agreements_blocker,
    assert_agreements_accepted,
)
from apps.api.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.self_serve_test import _client, _headers, _signed_up_user, _signup_body

CALLER = "203.0.113.77"


@pytest.fixture(autouse=True)
def _signup_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "self_serve_signup_enabled", True)


async def _post(body: dict[str, Any]) -> tuple[Any, uuid.UUID]:
    token, user_id = await _signed_up_user()
    async with _client(CALLER) as http:
        response = await http.post("/v1/auth/signup", headers=_headers(token), json=body)
    return response, user_id


async def _memberships(user_id: uuid.UUID) -> int:
    async with untenanted_session() as session:
        return int(
            (
                await session.execute(
                    text("SELECT count(*) FROM memberships WHERE user_id = :u"), {"u": user_id}
                )
            ).scalar()
            or 0
        )


async def test_the_form_is_served_every_agreement_and_the_pledge_at_current_versions() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        response = await http.get("/v1/public/signup-terms")
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    served = response.json()
    assert [d["slug"] for d in served["documents"]] == list(catalogue.BLOCKING_SLUGS)
    for doc in served["documents"]:
        spec = catalogue.document(doc["slug"])
        assert spec is not None
        assert doc["version"] == spec.current_version
        assert doc["href"] == f"/legal/{doc['slug']}"
    assert served["acceptance_statement"] == statements.statement_text()
    assert served["acceptance_statement_version"] == statements.statement_version()
    assert served["pledge_text"] == PLEDGE_TEXT
    assert served["pledge_version"] == PLEDGE_VERSION
    assert served["pledge_text_sha256"] == PLEDGE_TEXT_SHA256


@pytest.mark.parametrize("missing", ["agreements", "pledge"])
async def test_a_signup_without_either_tick_makes_no_account(missing: str) -> None:
    body = _signup_body()
    del body[missing]
    response, user_id = await _post(body)
    assert response.status_code == 422, response.text
    assert await _memberships(user_id) == 0


@pytest.mark.parametrize("shape", ["one_short", "one_twice"])
async def test_every_agreement_has_to_be_named_once(shape: str) -> None:
    body = _signup_body()
    documents = body["agreements"]["documents"]
    if shape == "one_short":
        documents.pop()
    else:
        documents[-1] = documents[0]
    response, user_id = await _post(body)
    assert response.status_code == 422, response.text
    assert response.json()["type"].endswith("/signup_agreements_incomplete")
    assert await _memberships(user_id) == 0


async def test_a_signup_records_the_four_agreements_and_the_pledge_against_the_owner() -> None:
    response, user_id = await _post(_signup_body())
    assert response.status_code == 201, response.text
    tenant_id = uuid.UUID(response.json()["tenant_id"])

    async with tenant_session(tenant_id) as session:
        accepted = (
            await session.execute(
                text(
                    "SELECT document_slug, document_version, statement_version, "
                    "accepted_by_user_id FROM legal_acceptances WHERE tenant_id = :t"
                ),
                {"t": tenant_id},
            )
        ).all()
        pledged = (
            await session.execute(
                text(
                    "SELECT pledge_version, text_sha256, accepted_by_user_id, ip "
                    "FROM outbound_pledge_acceptances WHERE tenant_id = :t"
                ),
                {"t": tenant_id},
            )
        ).all()
    assert sorted(row[0] for row in accepted) == sorted(catalogue.BLOCKING_SLUGS)
    for slug, version, statement, by in accepted:
        spec = catalogue.document(slug)
        assert spec is not None and version == spec.current_version
        assert statement == statements.statement_version()
        assert by == user_id
    assert len(pledged) == 1
    assert pledged[0][0] == PLEDGE_VERSION
    assert pledged[0][1] == PLEDGE_TEXT_SHA256
    assert pledged[0][2] == user_id
    assert str(pledged[0][3]) == CALLER

    async with untenanted_session() as session:
        audited = (
            await session.execute(
                text(
                    "SELECT action, actor_type, actor_id, ip FROM audit_log "
                    "WHERE tenant_id = :t AND action IN "
                    "('legal.agreement_accepted', 'outbound_pledge.accepted')"
                ),
                {"t": tenant_id},
            )
        ).all()
    actions = sorted(row[0] for row in audited)
    assert actions == ["legal.agreement_accepted"] * 4 + ["outbound_pledge.accepted"]
    for _action, actor_type, actor_id, ip in audited:
        assert actor_type == "user"
        assert str(actor_id) == str(user_id)
        assert str(ip) == CALLER


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("document", "legal_version_not_current"),
        ("statement", "legal_statement_not_current"),
        ("pledge", "outbound_pledge_version_stale"),
    ],
)
async def test_a_version_that_changed_while_the_form_was_open_makes_no_account(
    change: str, code: str
) -> None:
    body = _signup_body()
    if change == "document":
        body["agreements"]["documents"][0]["version"] = "0"
    elif change == "statement":
        body["agreements"]["statement_version"] = "0"
    else:
        body["pledge"]["version"] = PLEDGE_VERSION - 1
    response, user_id = await _post(body)
    assert response.status_code == 422, response.text
    assert response.json()["type"].endswith(f"/{code}")
    assert await _memberships(user_id) == 0
    async with untenanted_session() as session:
        org = (
            await session.execute(
                text("SELECT 1 FROM organizations WHERE slug = :s"), {"s": body["slug"]}
            )
        ).first()
    assert org is None, "the refused signup left no account and its address is free"


async def test_a_fresh_owners_first_test_call_is_not_refused_for_agreements_or_pledge() -> None:
    response, _ = await _post(_signup_body())
    assert response.status_code == 201, response.text
    tenant_id = uuid.UUID(response.json()["tenant_id"])

    async with tenant_session(tenant_id) as session:
        assert await agreements_blocker(session, tenant_id=tenant_id) is None
        assert await pledge_blocker(session, tenant_id=tenant_id) is None
        await assert_agreements_accepted(session, tenant_id=tenant_id)
        rules = {
            rule
            for rule, _ in await account_dial_blockers(
                session, tenant_id=tenant_id, trial_call=True
            )
        }
        panel = await read_trial_panel(session, tenant_id=tenant_id)
    assert AGREEMENTS_RULE not in rules
    assert PLEDGE_MISSING_RULE not in rules
    assert panel.pledge_accepted is True
    assert panel.blocked_rule != PLEDGE_MISSING_RULE
