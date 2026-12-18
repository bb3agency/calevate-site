"""`GET /v1/auth/client/session/status`: the public pages' signed-in question.

The marketing header asked `GET /session`, which answers a visitor with no session 401 —
correct for the console, and printed by every browser as a console error on every public
page load. This route answers the same question with 200 and a boolean, so being signed
out is not an error. These pin that every `auth` refusal folds into `signed_in: false`,
that a live session is `true`, that anything else still fails, and that the admin realm
has no such route.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from apps.api.authn import service
from apps.api.authn.cookies import cookie_name
from apps.api.authn.sessions import issue_session, revoke_session
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import credential_session
from apps.api.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

PATH = "/v1/auth/client/session/status"
#: Plain HTTP, so the request carries the stripped cookie name (`cookies.read_token`).
API_ORIGIN = "http://api"


@pytest_asyncio.fixture
async def subjects() -> AsyncIterator[list[uuid.UUID]]:
    """Subject ids this file owns, and their cleanup (`tests/authn_session_test.py`)."""
    owned: list[uuid.UUID] = []
    yield owned
    if owned:
        async with credential_session() as session:
            await session.execute(
                text("DELETE FROM auth_sessions WHERE subject_id = ANY(:ids)"), {"ids": owned}
            )


async def _issue(owned: list[uuid.UUID]) -> tuple[uuid.UUID, str]:
    subject_id = uuid.uuid4()
    owned.append(subject_id)
    async with credential_session() as session:
        issued = await issue_session(
            session, realm="client", subject_id=subject_id, mfa_verified_at=datetime.now(UTC)
        )
    return issued.session_id, issued.token


async def _status(token: str | None = None) -> tuple[int, object]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=API_ORIGIN) as http:
        if token is not None:
            http.cookies.set(cookie_name("client", secure=False), token)
        response = await http.get(PATH)
    return response.status_code, response.json()


@pytest.fixture
def subject_exists(monkeypatch: pytest.MonkeyPatch) -> None:
    """The person behind the session still exists; the account tables are not this file's."""

    async def found(realm: str, subject_id: uuid.UUID) -> object:
        return SimpleNamespace(subject_id=subject_id, email_verified_at=None)

    monkeypatch.setattr(service, "find_subject_for_session", found)


@pytest.mark.asyncio
async def test_a_visitor_with_no_cookie_is_signed_out_not_refused() -> None:
    assert await _status() == (200, {"signed_in": False})


@pytest.mark.asyncio
async def test_an_unknown_token_is_signed_out_not_refused() -> None:
    assert await _status(uuid.uuid4().hex) == (200, {"signed_in": False})


@pytest.mark.asyncio
async def test_a_live_session_is_signed_in(subjects: list[uuid.UUID], subject_exists: None) -> None:
    _, token = await _issue(subjects)
    assert await _status(token) == (200, {"signed_in": True})


@pytest.mark.asyncio
async def test_a_revoked_session_is_signed_out(
    subjects: list[uuid.UUID], subject_exists: None
) -> None:
    session_id, token = await _issue(subjects)
    async with credential_session() as session:
        await revoke_session(session, session_id=session_id, reason="signed_out")
    assert await _status(token) == (200, {"signed_in": False})


@pytest.mark.asyncio
async def test_a_session_whose_account_went_away_is_signed_out(
    subjects: list[uuid.UUID],
) -> None:
    """No `subject_exists`: the session row is live and nobody is behind it."""
    _, token = await _issue(subjects)
    assert await _status(token) == (200, {"signed_in": False})


@pytest.mark.asyncio
async def test_sign_in_switched_off_reads_as_signed_out(
    subjects: list[uuid.UUID], subject_exists: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = await _issue(subjects)
    monkeypatch.setattr(get_settings(), "first_party_auth_enabled", False)
    assert await _status(token) == (200, {"signed_in": False})


@pytest.mark.asyncio
async def test_a_failure_that_is_not_about_the_session_is_not_folded_in(
    subjects: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A broken lookup is not evidence of being signed out; saying so would be false."""
    _, token = await _issue(subjects)

    async def unavailable(realm: str, subject_id: uuid.UUID) -> object:
        raise ProblemError(kind="dependency", code="dependency_down", title="Down", detail="Down")

    monkeypatch.setattr(service, "find_subject_for_session", unavailable)
    status, _ = await _status(token)
    assert status == 503


@pytest.mark.asyncio
async def test_the_admin_realm_has_no_status_route() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=API_ORIGIN) as http:
        response = await http.get("/v1/auth/admin/session/status")
    assert response.status_code in {404, 405}
