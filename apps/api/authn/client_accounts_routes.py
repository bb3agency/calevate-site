"""`GET /v1/auth/client/accounts`: the accounts a signed-in person can open.

`/c` sends a person to their console, and every console is `/c/<slug>`. A person in one
account gets its slug from `GET /v1/me`; a person in more than one gets `org_required`
there, because naming the account is exactly what is missing. This read lists them so
`/c` can offer a choice instead of a refusal.

On the client realm's auth prefix for the reason `/mobile-number` is: it names no account,
needs no role and reads only the caller's own rows, through `user_session`, whose policy
shows a user their own memberships and nothing else. An operator's view-as session holds
no client cookie, so it gets the same 401 as anyone without a client session.

The list matches what `core/auth.current_client` lets a person enter: open accounts and
suspended ones (whose people must still reach the wallet and KYC), never closed ones.
"""

from __future__ import annotations

from typing import Final

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from apps.api.authn.routes import _authenticated, _require_enabled
from apps.api.db.session import user_session

_REALM = "client"
#: A person in more accounts than this is not a client of ours: the list is bounded so the
#: read is, and the screen says when it was cut.
MAX_ACCOUNTS: Final = 50

router = APIRouter(prefix=f"/v1/auth/{_REALM}", tags=[f"auth-{_REALM}"])


class ClientAccountOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str
    name: str
    role: str


class ClientAccountsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accounts: list[ClientAccountOut] = Field(max_length=MAX_ACCOUNTS)
    #: True when the person belongs to more than `MAX_ACCOUNTS`.
    more: bool


@router.get(
    "/accounts",
    response_model=ClientAccountsOut,
    summary="The accounts your login can open, oldest membership first",
)
async def my_accounts(request: Request) -> ClientAccountsOut:
    _require_enabled()
    verified = await _authenticated(request, _REALM)
    async with user_session(verified.subject_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT o.slug, o.name, m.role FROM memberships m "
                    "JOIN organizations o ON o.id = m.tenant_id "
                    "WHERE m.user_id = :uid AND o.deleted_at IS NULL "
                    "AND o.status <> 'churned' "
                    "ORDER BY m.created_at, o.slug LIMIT :limit"
                ),
                {"uid": verified.subject_id, "limit": MAX_ACCOUNTS + 1},
            )
        ).all()
    return ClientAccountsOut(
        accounts=[
            ClientAccountOut(slug=str(r[0]), name=str(r[1]), role=str(r[2]))
            for r in rows[:MAX_ACCOUNTS]
        ],
        more=len(rows) > MAX_ACCOUNTS,
    )


__all__ = ["MAX_ACCOUNTS", "ClientAccountOut", "ClientAccountsOut", "router"]
