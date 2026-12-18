"""A stand-in Plivo account with sub-accounts (D-1126), answering only what Plivo's pages describe
(read 11 Dec 2026): `account/api/subaccount`, `account/api/application`,
`numbers/account-phone-numbers`, `numbers/phone-numbers` (Buy) and the List, Get, Delete and Bulk
Link parts of `numbers/compliance`, each with its `subaccount` parameter and the error sentences
those pages list. Filing papers is not served here: it is `number_papers_fakes.PlivoAccount`'s.

`SubaccountRoutes` is the part about sub-accounts, applications and numbers, for any stand-in
that keeps `numbers` and `applications` dicts; `PlivoReseller` is it on its own."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx

MAIN_AUTH = "MAXXXXXXXXXXXXXXXXXX"
_OTHER_ACCOUNT = (
    "Compliance application {ref} was filed for another sub-account. Use one filed for this "
    "number's sub-account, or one of the account's own."
)


def _error(status: int, what: str) -> httpx.Response:
    return httpx.Response(status, json={"api_id": str(uuid.uuid4()), "error": what})


class SubaccountRoutes:
    numbers: dict[str, dict[str, Any]]
    applications: dict[str, dict[str, Any]]

    def _init_subaccounts(self) -> None:
        self.subaccounts: dict[str, dict[str, Any]] = {}
        self.voice_apps: dict[str, dict[str, Any]] = {}
        #: Each sub-account deleted, with the `cascade` it was asked with.
        self.deleted_subaccounts: list[tuple[str, str | None]] = []

    def make_subaccount(self, name: str, *, enabled: bool = True) -> str:
        auth_id = f"SA{uuid.uuid4().hex[:18].upper()}"
        self.subaccounts[auth_id] = {
            "auth_id": auth_id,
            "auth_token": "a-sub-account-token",
            "name": name,
            "enabled": enabled,
        }
        return auth_id

    def answering_of(self, number: str) -> dict[str, Any]:
        """The voice application a number answers through."""
        uri = str(self.numbers[number]["application"])
        return self.voice_apps[uri.rstrip("/").rsplit("/", 1)[1]]

    def route(self, request: httpx.Request, path: str) -> httpx.Response | None:
        """The answer for a sub-account, application or number path; None for any other."""
        if path.startswith("/Subaccount/"):
            return self._subaccount(request, path.removeprefix("/Subaccount/").strip("/"))
        if path.startswith("/Application/"):
            return self._voice_app(request, path.removeprefix("/Application/").strip("/"))
        if path == "/Number/" and request.method == "GET":
            owner = request.url.params.get("subaccount")
            rows = [
                r for r in self.numbers.values() if owner is None or r.get("subaccount") == owner
            ]
            return httpx.Response(200, json={"meta": {"total_count": len(rows)}, "objects": rows})
        if path.startswith("/Number/"):
            return self._number(request, path.split("/")[2])
        return None

    def _subaccount(self, request: httpx.Request, auth_id: str) -> httpx.Response:
        if not auth_id:
            if request.method == "POST":
                body = json.loads(request.content)
                made = self.make_subaccount(body["name"], enabled=body.get("enabled") is True)
                token = self.subaccounts[made]["auth_token"]
                return httpx.Response(
                    201, json={"auth_id": made, "auth_token": token, "message": "created"}
                )
            rows = list(self.subaccounts.values())
            offset = int(request.url.params.get("offset", 0))
            limit = int(request.url.params.get("limit", 20))
            assert limit <= 20, "Maximum 20."
            return httpx.Response(
                200,
                json={
                    "meta": {"total_count": len(rows), "limit": limit, "offset": offset},
                    "objects": rows[offset : offset + limit],
                },
            )
        row = self.subaccounts.get(auth_id)
        if row is None:
            return _error(404, "not found")
        if request.method == "GET":
            return httpx.Response(200, json=row)
        if request.method == "POST":
            body = json.loads(request.content)
            assert body.get("name"), "the update's name is required"
            row |= {k: body[k] for k in ("name", "enabled") if k in body}
            return httpx.Response(202, json={"message": "changed"})
        assert request.method == "DELETE"
        cascade = request.url.params.get("cascade")
        del self.subaccounts[auth_id]
        self.deleted_subaccounts.append((auth_id, cascade))
        # `cascade=false` "maps them to the main account".
        for kept in (*self.numbers.values(), *self.voice_apps.values()):
            if kept.get("subaccount") == auth_id:
                kept["subaccount"] = None
        return httpx.Response(204)

    def _voice_app(self, request: httpx.Request, ident: str) -> httpx.Response:
        if not ident:
            if request.method == "POST":
                body = json.loads(request.content)
                owner = body.get("subaccount")
                if owner is not None and owner not in self.subaccounts:
                    return _error(400, f"There is no subaccount with auth_id {owner}")
                made = str(len(self.voice_apps) + 77)
                self.voice_apps[made] = {"app_id": made, **body, "subaccount": owner}
                return httpx.Response(201, json={"app_id": made, "message": "created"})
            name = request.url.params.get("app_name", "")
            owner = request.url.params.get("subaccount")
            rows = [
                a
                for a in self.voice_apps.values()
                if a["app_name"].startswith(name) and (owner is None or a["subaccount"] == owner)
            ]
            offset = int(request.url.params.get("offset", 0))
            limit = int(request.url.params.get("limit", 20))
            assert limit <= 20, "Maximum 20."
            return httpx.Response(
                200,
                json={
                    "meta": {"total_count": len(rows), "limit": limit, "offset": offset},
                    "objects": rows[offset : offset + limit],
                },
            )
        if ident not in self.voice_apps:
            return _error(404, "not found")
        if request.method == "DELETE":
            del self.voice_apps[ident]
            return httpx.Response(204)
        self.voice_apps[ident] |= json.loads(request.content)
        return httpx.Response(202, json={"message": "changed"})

    def _number(self, request: httpx.Request, number: str) -> httpx.Response:
        held = self.numbers.get(number)
        if held is None:
            return _error(404, "not found")
        if request.method == "DELETE":
            del self.numbers[number]
            return httpx.Response(204)
        if request.method == "GET":
            return httpx.Response(200, json={"subaccount": None, "application": None, **held})
        body = json.loads(request.content)
        if "subaccount" in body and body["subaccount"] != held.get("subaccount"):
            tied = self.applications.get(held.get("compliance_application_id") or "")
            if tied is not None and tied.get("subaccount"):
                return _error(
                    400,
                    f"Number {number} is linked to compliance application "
                    f"{tied['compliance_id']}, which was filed for its sub-account. Keep the "
                    "number on that sub-account, or release it and rent it again for the new one.",
                )
            held["subaccount"] = body["subaccount"]
        if "app_id" in body:
            chosen = self.voice_apps.get(str(body["app_id"])) if body["app_id"] else None
            if chosen is not None and chosen.get("subaccount") != held.get("subaccount"):
                return _error(400, "The application belongs to another account.")
            held["application"] = (
                f"/v1/Account/{MAIN_AUTH}/Application/{body['app_id']}/" if body["app_id"] else None
            )
        return httpx.Response(202, json={"message": "changed"})

    def rent_into(self, number: str, body: dict[str, Any]) -> httpx.Response | None:
        """A Buy's refusal for papers of another sub-account; None when it may go ahead."""
        application = self.applications.get(body.get("compliance_application_id") or "")
        owner = body.get("subaccount")
        if application is not None and application.get("subaccount") not in (None, owner):
            return _error(400, _OTHER_ACCOUNT.format(ref=application["compliance_id"]))
        return None

    def placed(self, number: str, body: dict[str, Any]) -> None:
        """A number just bought: in the sub-account named, answering through `app_id`."""
        chosen = self.voice_apps[str(body["app_id"])]
        owner = body.get("subaccount")
        assert chosen["subaccount"] == owner, "a sub-account's numbers answer through its own"
        self.numbers[number] |= {
            "subaccount": owner,
            "application": f"/v1/Account/{MAIN_AUTH}/Application/{chosen['app_id']}/",
        }

    def link_refusal(self, number: str, ref: str) -> str | None:
        """Bulk Link's `remarks` for papers filed for another sub-account than the number's."""
        application, held = self.applications.get(ref), self.numbers.get(number)
        if application is None or held is None:
            return None
        if application.get("subaccount") != held.get("subaccount"):
            return _OTHER_ACCOUNT.format(ref=ref)
        return None


class PlivoReseller(SubaccountRoutes):
    """Our main account with its clients' sub-accounts: numbers, applications and the papers
    already filed (`applications`, set by a test), with Buy, Bulk Link and the compliance reads."""

    def __init__(self) -> None:
        self._init_subaccounts()
        self.numbers: dict[str, dict[str, Any]] = {}
        self.applications: dict[str, dict[str, Any]] = {}
        self.sold = f"9180{uuid.uuid4().int % 10**8:08d}"
        #: Call records each sub-account holds, by call id: reached only acting as it.
        self.sub_calls: dict[str, dict[str, dict[str, Any]]] = {}
        #: The bodies of the calls each sub-account was asked to place (Make a Call).
        self.sub_dials: dict[str, list[dict[str, Any]]] = {}

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self.answer), base_url="https://api.plivo.com"
        )

    def paper(self, status: str, subaccount: str | None) -> str:
        ref = str(uuid.uuid4())
        self.applications[ref] = {"compliance_id": ref, "status": status, "subaccount": subaccount}
        return ref

    def answer(self, request: httpx.Request) -> httpx.Response:
        for sub in self.subaccounts:
            prefix = f"/v1/Account/{sub}/Call/"
            if request.url.path == prefix and request.method == "POST":
                self.sub_dials.setdefault(sub, []).append(json.loads(request.content))
                made = f"r-{len(self.sub_dials[sub])}"
                return httpx.Response(201, json={"message": "call fired", "request_uuid": made})
            if request.url.path.startswith(prefix):
                calls = self.sub_calls.get(sub, {})
                found = calls.get(request.url.path.removeprefix(prefix).strip("/"))
                return httpx.Response(200, json=found) if found else _error(404, "not found")
        root = f"/v1/Account/{MAIN_AUTH}"
        assert request.url.path.startswith(root), request.url.path
        path = request.url.path.removeprefix(root)
        if (routed := self.route(request, path)) is not None:
            return routed
        if path == "/PhoneNumber/Compliance/" and request.method == "GET":
            owner = request.url.params.get("subaccount")
            rows = [
                r
                for r in self.applications.values()
                if owner is None or (r["subaccount"] or "") == owner
            ]
            return httpx.Response(
                200, json={"meta": {"total_count": len(rows)}, "compliances": rows}
            )
        if path == "/PhoneNumber/Compliance/Link/" and request.method == "POST":
            return self._link(json.loads(request.content))
        if path.startswith("/PhoneNumber/Compliance/"):
            return self._paper(request, path.rsplit("/", 1)[1])
        if path.startswith("/PhoneNumber/") and request.method == "POST":
            return self._rent(path.split("/")[2], json.loads(request.content))
        raise AssertionError(f"Plivo's pages describe no {request.method} {path}")

    def _paper(self, request: httpx.Request, ref: str) -> httpx.Response:
        row = self.applications.get(ref)
        owner = request.url.params.get("subaccount")
        if row is None or (owner is not None and (row["subaccount"] or "") != owner):
            return _error(404, f"Compliance application '{ref}' not found.")
        if request.method == "GET":
            return httpx.Response(200, json={"compliance": row})
        assert request.method == "DELETE", request.method
        if row["status"] == "expired":
            return _error(400, "Applications with status=expired cannot be deleted.")
        del self.applications[ref]
        return httpx.Response(200, json={"message": "Compliance application deleted."})

    def _link(self, body: dict[str, Any]) -> httpx.Response:
        report = []
        for wanted in body["numbers"]:
            number = wanted["number"].removeprefix("+")
            ref = wanted["compliance_application_id"]
            refused = self.link_refusal(number, ref)
            ok = refused is None and number in self.numbers and ref in self.applications
            if ok:
                self.numbers[number]["compliance_application_id"] = ref
            report.append(
                {
                    "number": wanted["number"],
                    "status": "success" if ok else "failed",
                    "remarks": "linked" if ok else refused or "Number not found on your account.",
                }
            )
        return httpx.Response(200, json={"total_count": len(report), "report": report})

    def _rent(self, number: str, body: dict[str, Any]) -> httpx.Response:
        application = self.applications.get(body.get("compliance_application_id") or "")
        if application is None or application["status"] != "accepted":
            return _error(400, "Compliance application must be in 'accepted' status.")
        if (refused := self.rent_into(number, body)) is not None:
            return refused
        self.numbers[number] = {
            "number": number,
            "voice_enabled": True,
            "monthly_rental_rate": "2.40000",
            "compliance_application_id": application["compliance_id"],
        }
        self.placed(number, body)
        return httpx.Response(
            201, json={"numbers": [{"number": number, "status": "Success"}], "status": "fulfilled"}
        )


__all__ = ["MAIN_AUTH", "PlivoReseller", "SubaccountRoutes"]
