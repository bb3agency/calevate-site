"""Stand-ins for the two accounts that take a business's documents by request (D-1117), answering
only what their pages describe: `own-loop-findings/2026-12-03/plivo/numbers_compliance.md`,
`numbers_phone-numbers.md`, and `bolna-findings/snapshots/2026-12-02/pages/docs/api-reference/
compliance/`. Anything else they are asked is the end of the test."""

from __future__ import annotations

import json
import uuid
from email.parser import BytesParser
from typing import Any

import httpx

PLIVO_AUTH = "MAXXXXXXXXXXXXXXXXXX"
_STARTS = {"application/pdf": b"%PDF-", "image/png": b"\x89PNG", "image/jpeg": b"\xff\xd8\xff"}

REGISTRATION, GST = str(uuid.uuid4()), str(uuid.uuid4())


def parts(request: httpx.Request) -> dict[str, tuple[str | None, bytes]]:
    """A multipart body as `{field: (filename, bytes)}`."""
    kind = request.headers["content-type"]
    assert kind.startswith("multipart/form-data"), kind
    message = BytesParser().parsebytes(
        b"Content-Type: " + kind.encode() + b"\r\n\r\n" + request.content
    )
    found: dict[str, tuple[str | None, bytes]] = {}
    for part in message.get_payload():
        assert not isinstance(part, str)
        name = part.get_param("name", header="content-disposition")
        payload = part.get_payload(decode=True)
        assert isinstance(payload, bytes)
        found[str(name)] = (part.get_filename(), payload)
    return found


class PlivoAccount:
    """`/PhoneNumber/Compliance/` and the numbers rented under it."""

    def __init__(self) -> None:
        self.applications: dict[str, dict[str, Any]] = {}
        #: The one landline on offer.
        self.sold = f"9180{uuid.uuid4().int % 10**8:08d}"
        self.numbers: dict[str, dict[str, Any]] = {}
        self.filed: list[dict[str, tuple[str | None, bytes]]] = []
        #: Take the next filing and lose the answer.
        self.lose_next_answer = False
        #: Documents it asks for beyond the two its page shows.
        self.also_wants: list[dict[str, Any]] = []

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self.answer), base_url="https://api.plivo.com"
        )

    def decide(self, status: str, reason: str | None = None) -> None:
        for row in self.applications.values():
            row |= {"status": status, "rejection_reason": reason}

    def _error(self, status: int, what: str) -> httpx.Response:
        return httpx.Response(status, json={"api_id": str(uuid.uuid4()), "error": what})

    def answer(self, request: httpx.Request) -> httpx.Response:
        root = f"/v1/Account/{PLIVO_AUTH}"
        path = request.url.path
        assert path.startswith(root), path
        path = path.removeprefix(root)
        if path == "/PhoneNumber/Compliance/Requirements" and request.method == "GET":
            assert dict(request.url.params) == {
                "country_iso": "IN",
                "number_type": "local",
                "user_type": "business",
            }
            return httpx.Response(200, json=self._requirements())
        if path == "/PhoneNumber/Compliance/":
            return self._create(request) if request.method == "POST" else self._list(request)
        if path == "/PhoneNumber/Compliance/Link/" and request.method == "POST":
            return self._link(json.loads(request.content))
        if path.startswith("/PhoneNumber/Compliance/"):
            return self._one(request, path.rsplit("/", 1)[1])
        if path.startswith("/PhoneNumber/") and request.method == "POST":
            return self._rent(path.split("/")[2], json.loads(request.content))
        if path == "/PhoneNumber/" and request.method == "GET":
            row = {
                "number": self.sold,
                "city": "BENGALURU",
                "type": "local",
                "monthly_rental_rate": "2.40000",
                "voice_enabled": True,
                "restriction": None,
            }
            return httpx.Response(200, json={"meta": {"total_count": 1}, "objects": [row]})
        if path == "/Application/":
            made = {"app_id": "77", "app_name": "calevate-calls"}
            return httpx.Response(200, json=made if request.method == "POST" else {"objects": []})
        if path == "/Number/" and request.method == "GET":
            rows = list(self.numbers.values())
            return httpx.Response(200, json={"meta": {"total_count": len(rows)}, "objects": rows})
        if path.startswith("/Number/") and request.method in ("POST", "DELETE"):
            number = path.split("/")[2]
            if request.method == "DELETE":
                return httpx.Response(204 if self.numbers.pop(number, None) else 404)
            return httpx.Response(202, json={"message": "changed"})
        raise AssertionError(f"Plivo's pages describe no {request.method} {path}")

    def _requirements(self) -> dict[str, Any]:
        name = {
            "field_name": "business_name",
            "friendly_name": "Business Name",
            "field_type": "string",
            "required": True,
        }
        return {
            "requirement_id": str(uuid.uuid4()),
            "country_iso": "IN",
            "document_types": [
                {
                    "document_type_id": REGISTRATION,
                    "name": "Registration Certificate",
                    "description": "Certificate of Incorporation or Udyam Registration",
                    "proof_required": True,
                    "required_fields": [name],
                },
                {
                    "document_type_id": GST,
                    "name": "GST Certificate",
                    "description": "GST Registration Certificate (Form GST REG-06)",
                    "proof_required": True,
                    "required_fields": [],
                },
                *self.also_wants,
            ],
        }

    def _checked(
        self, request: httpx.Request
    ) -> tuple[dict[str, Any], dict[str, tuple[str | None, bytes]]] | httpx.Response:
        form = parts(request)
        data = json.loads(form.pop("data")[1])
        for index, document in enumerate(data["documents"]):
            filename, content = form.get(f"documents[{index}].file", (None, b""))
            if not filename or len(filename) > 99 or len(content) > 5 * 1024 * 1024:
                return self._error(400, f"documents[{index}].file is required.")
            if not any(content.startswith(start) for start in _STARTS.values()):
                return self._error(400, "Supported formats: PDF, JPEG, PNG.")
            if document["document_type_id"] == REGISTRATION and (
                document["data_fields"]["business_name"] != data["end_user"]["name"]
            ):
                return self._error(400, "business_name must match end_user.name.")
        self.filed.append(form)
        return data, form

    def _create(self, request: httpx.Request) -> httpx.Response:
        checked = self._checked(request)
        if isinstance(checked, httpx.Response):
            return checked
        data, _form = checked
        for field in ("country_iso", "number_type", "alias", "end_user", "documents"):
            if not data.get(field):
                return self._error(400, f"{field} is required.")
        assert data["end_user"]["type"] == "business" and len(data["alias"]) <= 99
        callback = data.get("callback_url")
        if callback is not None and not str(callback).startswith("https://"):
            return self._error(400, "callback_url must be an HTTPS URL.")
        ref = str(uuid.uuid4())
        self.applications[ref] = {
            "compliance_id": ref,
            "alias": data["alias"],
            "status": "submitted",
            "rejection_reason": None,
            "country_iso": data["country_iso"],
            "number_type": data["number_type"],
            "user_type": "business",
            "name": data["end_user"]["name"],
            "callback_url": callback,
        }
        if self.lose_next_answer:
            self.lose_next_answer = False
            raise httpx.ReadError("the answer was lost")
        return httpx.Response(201, json={"compliance_id": ref, "message": "created"})

    def _list(self, request: httpx.Request) -> httpx.Response:
        alias = request.url.params.get("alias")
        rows = [r for r in self.applications.values() if alias in (None, r["alias"])]
        return httpx.Response(200, json={"meta": {"total_count": len(rows)}, "compliances": rows})

    def _one(self, request: httpx.Request, ref: str) -> httpx.Response:
        row = self.applications.get(ref)
        if row is None:
            return self._error(404, f"Compliance application '{ref}' not found.")
        if request.method == "GET":
            return httpx.Response(200, json={"compliance": row})
        assert request.method == "PATCH", request.method
        if row["status"] != "rejected":
            return self._error(400, "Compliance application must be in 'rejected' status.")
        checked = self._checked(request)
        if isinstance(checked, httpx.Response):
            return checked
        assert "type" not in checked[0]["end_user"], "end_user.type cannot be changed"
        assert "callback_url" not in checked[0], "a correction keeps the application's callback"
        row |= {"status": "submitted", "rejection_reason": None}
        return httpx.Response(200, json={"message": "resubmitted", "compliance": row})

    def _link(self, body: dict[str, Any]) -> httpx.Response:
        report = []
        for wanted in body["numbers"]:
            held = self.numbers.get(wanted["number"].removeprefix("+"))
            application = self.applications.get(wanted["compliance_application_id"])
            ok = held is not None and application and application["status"] == "accepted"
            if held is not None and ok:
                held["compliance_application_id"] = wanted["compliance_application_id"]
            report.append(
                {
                    "number": wanted["number"],
                    "status": "success" if ok else "failed",
                    "remarks": "linked" if ok else "Number not found on your account.",
                }
            )
        return httpx.Response(200, json={"total_count": len(report), "report": report})

    def _rent(self, number: str, body: dict[str, Any]) -> httpx.Response:
        application = self.applications.get(body.get("compliance_application_id") or "")
        if application is None:
            return self._error(400, "compliance_application_id is required to rent this number.")
        if application["status"] != "accepted":
            return self._error(400, "Compliance application must be in 'accepted' status.")
        self.numbers[number] = {
            "number": number,
            "voice_enabled": True,
            "monthly_rental_rate": "2.40000",
            "compliance_application_id": body["compliance_application_id"],
        }
        return httpx.Response(
            201,
            json={"numbers": [{"number": number, "status": "Success"}], "status": "fulfilled"},
        )


class BolnaCompliance:
    """`/compliance/*`."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.filed: list[dict[str, tuple[str | None, bytes]]] = []

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self.answer), base_url="https://api.bolna.ai"
        )

    def decide(self, status: str, reason: str | None = None) -> None:
        for row in self.rows.values():
            row |= {"status": status, "rejection_reason": reason}

    def answer(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if (method, path) == ("GET", "/compliance/list"):
            return httpx.Response(200, json=list(self.rows.values()))
        if (method, path) == ("POST", "/compliance/create"):
            return self._create(parts(request))
        ref = path.removeprefix("/compliance/")
        if method == "GET" and ref in self.rows:
            return httpx.Response(200, json=self.rows[ref])
        if method == "DELETE" and self.rows.pop(ref, None) is not None:
            return httpx.Response(200, json={"message": "success"})
        if method in ("GET", "DELETE"):
            return httpx.Response(404, json={"message": "No compliance application found."})
        raise AssertionError(f"Bolna's pages describe no {method} {path}")

    def _create(self, form: dict[str, tuple[str | None, bytes]]) -> httpx.Response:
        wanted = {"first_name", "last_name", "company_name", "gst_number", "cin_file", "gst_file"}
        if set(form) != wanted or not all(form[name][1] for name in wanted):
            return httpx.Response(400, json={"message": "all fields are mandatory."})
        company, gst = form["company_name"][1].decode(), form["gst_number"][1].decode()
        if len(company) > 50:
            return httpx.Response(400, json={"message": "Business name should have 50 characters."})
        if not all(form[name][1].startswith(b"%PDF-") for name in ("cin_file", "gst_file")):
            return httpx.Response(400, json={"message": "CIN file must be a PDF."})
        if any(r["company_name"] == company for r in self.rows.values()):
            return httpx.Response(400, json={"message": "Application already exists."})
        self.filed.append(form)
        ref = str(uuid.uuid4())
        self.rows[ref] = {
            "id": ref,
            "first_name": form["first_name"][1].decode(),
            "last_name": form["last_name"][1].decode(),
            "company_name": company,
            "gst_number": gst,
            "status": "submitted",
            "created_at": "2026-12-03T09:15:42.123456",
            "rejection_reason": None,
        }
        return httpx.Response(200, json={"message": "submitted"})


__all__ = ["GST", "PLIVO_AUTH", "REGISTRATION", "BolnaCompliance", "PlivoAccount", "parts"]
