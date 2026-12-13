"""Plivo sub-accounts: one per client business, Plivo's documented reseller path (D-1126).

A reseller files "a separate application per customer" (`https://www.plivo.com/docs/numbers/
rent-india-numbers.md`, "Business Types", read 11 Dec 2026), and the API way to keep each
customer's papers apart is a sub-account per customer: the customer's compliance application is
filed with `data.subaccount` and its numbers are bought with `subaccount`, both with the MAIN
account's credentials ("Using the API with subaccounts", same page). An accepted application then
activates only that sub-account's pending numbers; one filed on the main account would activate
every pending number not linked to a sub-account's, so one client's acceptance could switch on
another's number under the wrong papers.

We act with the main credentials everywhere. A sub-account's own Auth Token is returned by every
read of it (`https://www.plivo.com/docs/account/api/subaccount.md`, read 11 Dec 2026) and is
dropped here without being kept or logged: nothing we do needs it.

Vendor shapes stay in this module. The rows it reads name a sub-account either by its Auth ID or
by a resource URI ending in it, and the application object's example spells the field
`sub_account` while its attribute list says `subaccount`
(`https://www.plivo.com/docs/account/api/application.md`), so `subaccount_of` reads both.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import quote
from uuid import UUID

from apps.api.core.errors import ProblemError

Request = Callable[..., Awaitable[dict[str, Any]]]

#: What a client's sub-account is named at Plivo: our own id for the business and nothing about
#: it, so the vendor holds no personal data beyond what the papers themselves carry.
#: The earlier product name stays: a sub-account we made but could not record is found again by
#: this name (D-1127).
NAME_PREFIX: Final = "calevate-"
#: "Results per page. Maximum 20." on every list we page here.
_PAGE: Final = 20
#: A Plivo Auth ID: main accounts start `MA`, sub-accounts `SA` (the page's examples).
_AUTH_ID: Final = re.compile(r"^[A-Z0-9]{10,40}$")


def subaccount_name(tenant_id: UUID) -> str:
    return f"{NAME_PREFIX}{tenant_id}"


def subaccount_of(row: Mapping[str, Any]) -> str | None:
    """The sub-account a number, application or compliance row belongs to; None for the main
    account."""
    value = row.get("subaccount") or row.get("sub_account")
    if not value:
        return None
    last = [part for part in str(value).split("/") if part]
    found = last[-1] if last else ""
    return found if _AUTH_ID.match(found) else None


@dataclass(frozen=True, slots=True)
class Subaccount:
    auth_id: str
    name: str
    enabled: bool


def _read(row: Mapping[str, Any]) -> Subaccount | None:
    auth_id = str(row.get("auth_id") or "")
    if not _AUTH_ID.match(auth_id):
        return None
    return Subaccount(
        auth_id=auth_id, name=str(row.get("name") or ""), enabled=row.get("enabled") is True
    )


def _unusable(what: str) -> ProblemError:
    return ProblemError(
        kind="dependency",
        code="engine_bad_response",
        title="The phone company returned an unusable answer",
        detail=what,
        failure_stage="CORE_LOGIC",
    )


class PlivoSubaccounts:
    def __init__(self, request: Request) -> None:
        self._request = request

    async def _pages(
        self, path: str, *, route: str, key: str, params: Mapping[str, str] | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        offset = 0
        while True:
            page = await self._request(
                "GET",
                path,
                route=route,
                params={**(params or {}), "limit": _PAGE, "offset": offset},
            )
            rows = [row for row in page.get(key) or () if isinstance(row, dict)]
            for row in rows:
                yield row
            offset += len(rows)
            total = (page.get("meta") or {}).get("total_count")
            if not rows or not isinstance(total, int) or offset >= total:
                return

    async def named(self, name: str) -> Subaccount | None:
        """The sub-account of this name. The list takes no name filter, so every page is read."""
        async for row in self._pages("/Subaccount/", route="/Subaccount/", key="objects"):
            if row.get("name") == name and (found := _read(row)) is not None:
                return found
        return None

    async def create(self, name: str) -> Subaccount:
        # `enabled` "Default: `false`": one made without it cannot be used.
        made = await self._request(
            "POST", "/Subaccount/", route="/Subaccount/", json={"name": name, "enabled": True}
        )
        found = _read(made)
        if found is None:
            raise _unusable("The phone company made a sub-account without naming it.")
        return Subaccount(auth_id=found.auth_id, name=name, enabled=True)

    async def get(self, auth_id: str) -> Subaccount | None:
        row = await self._request(
            "GET",
            f"/Subaccount/{quote(auth_id, safe='')}/",
            route="/Subaccount/{id}/",
            absent_is_success=True,
        )
        return _read(row)

    async def enable(self, found: Subaccount) -> None:
        # The update's `name` is required.
        await self._request(
            "POST",
            f"/Subaccount/{quote(found.auth_id, safe='')}/",
            route="/Subaccount/{id}/",
            json={"name": found.name, "enabled": True},
        )

    async def numbers(self, auth_id: str) -> list[str]:
        """The digits of every number the sub-account holds."""
        return [
            str(row.get("number"))
            async for row in self._pages(
                "/Number/", route="/Number/", key="objects", params={"subaccount": auth_id}
            )
            if row.get("number")
        ]

    async def applications(self, auth_id: str) -> list[str]:
        """The ids of the sub-account's voice applications."""
        return [
            str(row["app_id"])
            async for row in self._pages(
                "/Application/",
                route="/Application/",
                key="objects",
                params={"subaccount": auth_id},
            )
            if row.get("app_id") and subaccount_of(row) == auth_id
        ]

    async def delete_application(self, app_id: str) -> None:
        await self._request(
            "DELETE",
            f"/Application/{quote(app_id, safe='')}/",
            route="/Application/{id}/",
            absent_is_success=True,
        )

    async def papers(self, auth_id: str) -> list[tuple[str, str]]:
        """`(compliance_id, status)` of every compliance application filed for it. The filter
        with a sub-account's Auth ID returns "only applications filed for that subaccount"
        (`https://www.plivo.com/docs/numbers/compliance.md`, List, read 11 Dec 2026)."""
        return [
            (str(row["compliance_id"]), str(row.get("status") or "").lower())
            async for row in self._pages(
                "/PhoneNumber/Compliance/",
                route="/PhoneNumber/Compliance/",
                key="compliances",
                params={"subaccount": auth_id},
            )
            if row.get("compliance_id")
        ]

    async def delete_papers(self, compliance_id: str) -> None:
        await self._request(
            "DELETE",
            f"/PhoneNumber/Compliance/{quote(compliance_id, safe='')}",
            route="/PhoneNumber/Compliance/{id}",
            absent_is_success=True,
        )

    async def delete(self, auth_id: str) -> None:
        """Delete the sub-account, never what it holds. `cascade=true` would delete its numbers
        and applications with it and `false` "maps them to the main account" (subaccount.md,
        Delete): false, so a number somebody added since our check that it was empty stays
        rented and visible on the main account (and is alarmed by the number reconcile) instead
        of vanishing from under a client."""
        await self._request(
            "DELETE",
            f"/Subaccount/{quote(auth_id, safe='')}/",
            route="/Subaccount/{id}/",
            params={"cascade": "false"},
            absent_is_success=True,
        )

    async def every(self) -> list[Subaccount]:
        return [
            found
            async for row in self._pages("/Subaccount/", route="/Subaccount/", key="objects")
            if (found := _read(row)) is not None
        ]


__all__ = [
    "NAME_PREFIX",
    "PlivoSubaccounts",
    "Subaccount",
    "subaccount_name",
    "subaccount_of",
]
