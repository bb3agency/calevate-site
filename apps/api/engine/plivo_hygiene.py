"""Our Plivo account read whole, and the few writes that keep it tidy: each client number labelled
with our opaque reference, hold applications nothing uses removed, a closed client's papers
withdrawn. The decisions are `workers/plivo_hygiene.py`'s and `campaigns/papers_withdrawal.py`'s.

Vendor facts (plivo.com/docs, read 11 Dec 2026):
- `GET /Number/` and `GET /Application/` page by `limit` (at most 20) and `offset` and report
  `meta.total_count` (`numbers/account-phone-numbers`, `account/api/application`).
- `POST /Number/{number}/` takes `alias` (`numbers/account-phone-numbers`, "Update").
- `DELETE /PhoneNumber/Compliance/{id}` is a soft delete, refused for an `expired` application,
  and unlinks the numbers of an accepted one (`numbers/compliance`, "Delete").
- Both lists take a `subaccount` filter. Whether the main account's list without it includes its
  sub-accounts' numbers and applications is not stated ("Returns all phone numbers in your
  account"), so each client's sub-account (D-1126) is also listed with the filter and a row is
  taken once.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final
from urllib.parse import quote
from uuid import UUID

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.engine.agent_lock import writing_agent
from apps.api.engine.carrier_hold import HOLD_PREFIX, application_id
from apps.api.engine.carriers import PlivoCarrier, carrier, number_at
from apps.api.engine.plivo_subaccounts import PlivoSubaccounts
from apps.api.engine.vendor_http import EngineRejectedError

log = get_logger(__name__)

#: The application every client number of our loop answers through.
OUR_APPLICATION: Final = PlivoCarrier._APPLICATION
_PAGE: Final = 20


@dataclass(frozen=True, slots=True)
class AccountNumber:
    digits: str
    #: The number's `application` as Plivo writes it, or None for none.
    application: str | None
    alias: str | None
    #: The sub-account holding it, or None for our main account.
    subaccount: str | None = None

    @property
    def application_id(self) -> str | None:
        return application_id(self.application)


@dataclass(frozen=True, slots=True)
class AccountApplication:
    app_id: str
    name: str
    #: The sub-account it was made on, or None for our main account.
    subaccount: str | None = None


def plivo() -> PlivoCarrier:
    held = carrier("plivo")
    if not isinstance(held, PlivoCarrier):
        raise TypeError("the Plivo carrier is not installed")
    return held


def number_alias(number_id: UUID) -> str:
    """What a client number is labelled with at Plivo: our own id for it, which an operator looks
    up in our console. Never a business name or a person's number."""
    return str(number_id)


def _subaccount(row: dict[str, object]) -> str | None:
    """The page names the attribute `subaccount` and its example `sub_account`
    (`numbers/account-phone-numbers`, `account/api/application`), so either is read."""
    value = row.get("sub_account") or row.get("subaccount")
    if not value:
        return None
    # A sub-account may be written as its auth id or as its resource URI.
    return str(value).rstrip("/").rsplit("/", 1)[-1]


async def _listed(path: str, subaccount: str | None = None) -> tuple[list[dict[str, object]], bool]:
    """Every row of a paged listing, and whether the listing said it was whole."""
    rows: list[dict[str, object]] = []
    owner = {"subaccount": subaccount} if subaccount else {}
    while True:
        page = await plivo().request(
            "GET", path, route=path, params={"limit": _PAGE, "offset": len(rows), **owner}
        )
        found = [row for row in page.get("objects") or () if isinstance(row, dict)]
        rows.extend(found)
        total = (page.get("meta") or {}).get("total_count")
        if not isinstance(total, int):
            return rows, False
        if not found or len(rows) >= total:
            return rows, len(rows) >= total


async def _every(path: str, key: str) -> tuple[list[dict[str, object]], bool]:
    """A listing of our account and of each client sub-account, a row (by `key`) once, with the
    sub-account it came from where the row does not say."""
    rows, whole = await _listed(path)
    found = {str(row.get(key)): row for row in rows if row.get(key)}
    for sub in await PlivoSubaccounts(plivo().request).every():
        more, sub_whole = await _listed(path, sub.auth_id)
        whole = whole and sub_whole
        for row in more:
            if row.get(key):
                found[str(row[key])] = {**row, "subaccount": _subaccount(row) or sub.auth_id}
    return list(found.values()), whole


async def account_numbers() -> tuple[list[AccountNumber], bool]:
    """Every number on the account and its client sub-accounts, voice or not (each one is
    rented), and whether the list is known to be whole."""
    rows, whole = await _every("/Number/", "number")
    return [
        AccountNumber(
            digits="".join(ch for ch in str(row.get("number") or "") if ch.isdigit()),
            application=str(row["application"]) if row.get("application") else None,
            alias=str(row["alias"]) if row.get("alias") else None,
            subaccount=_subaccount(row),
        )
        for row in rows
    ], whole


async def account_applications() -> list[AccountApplication]:
    rows, _whole = await _every("/Application/", "app_id")
    return [
        AccountApplication(
            app_id=str(row["app_id"]),
            name=str(row.get("app_name") or ""),
            subaccount=_subaccount(row),
        )
        for row in rows
    ]


async def our_application_id() -> str | None:
    """The one `_application()` attaches main-account numbers to: the first of that name Plivo
    lists. A sub-account has its own, which this is not."""
    found = await plivo().application_named(OUR_APPLICATION)
    return str(found["app_id"]) if found else None


async def refresh_our_addresses() -> int:
    """Write the addresses we answer on now into every calls application of ours, on the main
    account and each sub-account, and say how many there are. For the day our own address
    changes: otherwise each is put right only when a number is next pointed at it, and until
    then its callers are sent to the old one."""
    ours = {a.subaccount for a in await account_applications() if a.name == OUR_APPLICATION}
    for owner in ours:
        await plivo()._application(owner)
    return len(ours)


async def set_alias(digits: str, alias: str) -> None:
    await plivo().request(
        "POST",
        f"/Number/{quote(digits, safe='')}/",
        route="/Number/{number}/",
        json={"alias": alias},
    )


async def label_number(handle: str | None, number_id: UUID) -> bool:
    """Label a number we have just recorded, when it is on our Plivo account. A failure is the
    daily sweep's to put right, so it is logged and not the purchase's failure."""
    held = number_at(handle)
    if held is None or held[0] != "plivo" or not plivo().ready():
        return False
    try:
        await set_alias(held[1], number_alias(number_id))
    except ProblemError as exc:
        log.warning(
            "plivo_number_not_labelled", extra={"number_id": str(number_id), "code": exc.code}
        )
        return False
    return True


async def delete_stray_hold(application: AccountApplication) -> bool:
    """Delete a hold application (`engine/carrier_hold.py`) its number does not point at. Under
    the hold's own lock and read again there, so a hold being placed this moment, whose
    application exists before the number is moved onto it, is never taken from under it. True
    when it was deleted."""
    digits = application.name.removeprefix(HOLD_PREFIX)
    if not application.name.startswith(HOLD_PREFIX) or not digits.isdigit():
        return False
    line = plivo()
    async with writing_agent("plivo", application.name):
        found = await line.application_named(application.name, subaccount=application.subaccount)
        if found is None or str(found.get("app_id")) != application.app_id:
            return False
        try:
            current = application_id(await line.number_application(f"+{digits}"))
        except EngineRejectedError as exc:
            if not exc.object_absent:
                raise
            current = None
        if current == application.app_id:
            return False
        await line.delete_application(application.app_id)
    return True


async def delete_application(app_id: str) -> None:
    await plivo().delete_application(app_id)


async def withdraw_papers(ref: str) -> None:
    """Soft-delete a compliance application. One already gone counts as withdrawn."""
    await plivo().request(
        "DELETE",
        f"/PhoneNumber/Compliance/{quote(ref, safe='')}",
        route="/PhoneNumber/Compliance/{id}",
        absent_is_success=True,
    )


__all__ = [
    "OUR_APPLICATION",
    "AccountApplication",
    "AccountNumber",
    "account_applications",
    "account_numbers",
    "delete_application",
    "delete_stray_hold",
    "label_number",
    "number_alias",
    "our_application_id",
    "plivo",
    "refresh_our_addresses",
    "set_alias",
    "withdraw_papers",
]
