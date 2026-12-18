"""Zoho CRM and HubSpot: find the caller, create or update their record, and leave a note of
the call on it (D-700).

Both connect by OAuth (`oauth.py`); the refresh token is the client's `integration_credentials`
row (`zoho_crm` / `hubspot`). The record is matched on the caller's phone number, which is
OUR record of who is on the line, never a model argument.

MATCHING A NUMBER. Indian businesses store the same number as `+919876543210`,
`919876543210`, `09876543210`, `9876543210` or `+91 98765 43210`, so an exact match on the
E.164 form misses most of a real CRM. Each vendor is asked in the way it documents:

* Zoho: a `criteria` search with the `in` operator over every spelling (`phone_variants`),
  on `Phone` OR `Mobile`. We do not use the `phone=` shortcut because its matching rule is
  not documented, nor `equals`, which "behaves like contains" on text-like fields.
* HubSpot: the number WITHOUT its country code, because HubSpot "standardizes phone numbers
  using only the area code and local number", on `phone` OR `mobilephone`.

SEVERAL MATCHES. Both searches ask for up to `MATCH_LIMIT` records. A push updates the one
changed most recently; a lookup gives the agent a name only when every match carries the
same one, so a shared office line never has the agent greet one caller by another's name.

SEARCH THEN WRITE, not Zoho's upsert. Upsert's `duplicate_check_fields` accepts only
system-defined or user-defined UNIQUE fields (…/upsert-records.html), and `Phone` is neither
by default, so it either refuses or inserts a duplicate; it would also overwrite a real
`Last_Name` with our placeholder. A found record is updated (only the fields the client
mapped); a new one is inserted with the placeholder name Zoho requires.

VERIFIED-VENDOR-DOCS, read 18 Dec 2026:

Zoho CRM v8 (zoho.com/crm/developer/docs/api/v8/…), `Authorization: Zoho-oauthtoken <token>`
on `{api_domain}` from the token response:
* search: `GET /crm/v8/{module}/search?criteria=((Phone:in:a,b)or(Mobile:in:a,b))`; the `in`
  operator takes up to 100 values, at most 10 criteria; needs the module's READ scope and
  `ZohoSearch.securesearch.READ`; nothing found is HTTP 204 (…/search-records.html).
* insert: `POST /crm/v8/{module}` `{"data": [record]}`, CREATE scope; `Last_Name` is
  mandatory on Leads and Contacts (…/insert-records.html).
* update: `PUT /crm/v8/{module}/{id}` `{"data": [record]}`, UPDATE scope (…/update-records.html).
* note: `POST /crm/v8/Notes` `{"data": [{"Parent_Id": {"module": {"api_name": m}, "id": id},
  "Note_Content": text}]}`, the module's scope plus `ZohoCRM.modules.notes.CREATE`
  (…/create-notes.html).
* every write answers `data[i].code == "SUCCESS"` with `details.id`.

HubSpot (developers.hubspot.com/docs/api-reference/latest/crm/…), `Authorization: Bearer`:
* search: `POST /crm/objects/2026-09/contacts/search`; filters inside a group are AND, groups
  are OR, up to 5 groups; one sort rule; 5 search requests a second per account
  (…/search-the-crm).
* create: `POST /crm/objects/2026-09/contacts`; update: `PATCH /crm/objects/2026-09/contacts/
  {contactId}`; list: `GET /crm/objects/2026-09/contacts?limit=` (…/objects/contacts/guide).
* note: `POST /crm/objects/2026-09/notes` with `hs_timestamp` (UTC or epoch ms) and
  `hs_note_body`, associated inline (…/activities/notes/guide). `crm.objects.contacts.write`
  is one of the scopes the endpoint accepts (…/activities/notes/create-note), so notes need
  no scope beyond the contacts pair. Association type 202 is HubSpot-defined "Note to
  contact" (developers.hubspot.com/docs/guides/api/crm/associations/associations-v4).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Final
from urllib.parse import quote, urlsplit

from apps.api.actions.schema import PreparedRequest

HUBSPOT_API: Final = "https://api.hubapi.com"
HUBSPOT_CONTACTS: Final = f"{HUBSPOT_API}/crm/objects/2026-09/contacts"
HUBSPOT_NOTES: Final = f"{HUBSPOT_API}/crm/objects/2026-09/notes"
HUBSPOT_SEARCH_PROPERTIES: Final = ("firstname", "lastname", "email", "lifecyclestage")
HUBSPOT_NAME_PROPERTIES: Final = ("firstname", "lastname")
HUBSPOT_PHONE_PROPERTIES: Final = ("phone", "mobilephone")
#: HubSpot-defined association type "Note to contact".
HUBSPOT_NOTE_TO_CONTACT: Final = 202
#: The Zoho fields a lookup hands the model: a name to greet by and a little context.
ZOHO_LOOKUP_FIELDS: Final = ("Full_Name", "First_Name", "Last_Name", "Lead_Status", "Description")
ZOHO_NAME_FIELDS: Final = ("Full_Name", "First_Name", "Last_Name")
ZOHO_PHONE_FIELDS: Final = ("Phone", "Mobile")
#: What a new Zoho record's mandatory `Last_Name` holds when the caller gave no name. Never
#: written over an existing record's name.
UNNAMED_CALLER: Final = "Phone caller"
#: How many matches a search asks for: enough to tell "one" from "several".
MATCH_LIMIT: Final = 5
#: The most of a call summary written into a CRM note.
NOTE_MAX_CHARS: Final = 4000

#: Zoho's API hosts (the `api_domain` a token response names). Checked before a token is
#: sent anywhere, as `oauth.ZOHO_ACCOUNTS_HOSTS` is for the accounts server. Only
#: `www.zohoapis.in` and `.com` are printed by a page we read (access-refresh.html,
#: refresh.html); the rest follow the data-centre suffixes of multi-dc.html and are
#: UNVERIFIED until a client in that data centre connects (OPERATIONS gate A-2). An unlisted
#: host is refused, which fails closed: that client sees "could not connect", never a token
#: sent elsewhere.
ZOHO_API_HOSTS: Final = frozenset(
    {
        "www.zohoapis.com",
        "www.zohoapis.in",
        "www.zohoapis.eu",
        "www.zohoapis.com.au",
        "www.zohoapis.jp",
        "www.zohoapis.uk",
        "www.zohoapis.sa",
        "www.zohoapis.ca",
    }
)


def zoho_api_domain(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    parts = urlsplit(raw.strip())
    if parts.scheme != "https" or (parts.hostname or "") not in ZOHO_API_HOSTS:
        return None
    return f"https://{parts.hostname}"


# --- numbers ----------------------------------------------------------------------------


def national_number(phone_e164: str) -> str:
    """The number without `+91`, which is how HubSpot's search wants an Indian number."""
    digits = phone_e164.lstrip("+")
    return digits[2:] if digits.startswith("91") and len(digits) == 12 else digits


def phone_variants(phone_e164: str) -> list[str]:
    """Every common spelling of one number, for an exact-match search. An Indian mobile
    (`+91` and ten digits) gets the forms a person types; any other number its E.164 form
    with and without the `+`."""
    digits = phone_e164.lstrip("+")
    if not digits.isdigit():
        return []
    if not (digits.startswith("91") and len(digits) == 12):
        return [f"+{digits}", digits]
    local = digits[2:]
    return [
        f"+91{local}",
        f"91{local}",
        f"0{local}",
        local,
        f"+91 {local}",
        f"+91-{local}",
        f"+91 {local[:5]} {local[5:]}",
        f"{local[:5]} {local[5:]}",
    ]


# --- Zoho -------------------------------------------------------------------------------


def _zoho_headers(token: str, *, json_body: bool = False) -> dict[str, str]:
    headers = {"Authorization": f"Zoho-oauthtoken {token}"}
    if json_body:
        headers["Content-Type"] = "application/json"
    return headers


def zoho_criteria(phone_e164: str) -> str:
    values = ",".join(phone_variants(phone_e164))
    return "(" + "or".join(f"({field}:in:{values})" for field in ZOHO_PHONE_FIELDS) + ")"


def zoho_search(*, api_domain: str, token: str, module: str, phone_e164: str) -> PreparedRequest:
    criteria = quote(zoho_criteria(phone_e164), safe="")
    return PreparedRequest(
        method="GET",
        url=f"{api_domain}/crm/v8/{module}/search?criteria={criteria}&per_page={MATCH_LIMIT}",
        headers=_zoho_headers(token),
    )


def zoho_insert(
    *, api_domain: str, token: str, module: str, record: dict[str, str]
) -> PreparedRequest:
    return PreparedRequest(
        method="POST",
        url=f"{api_domain}/crm/v8/{module}",
        headers=_zoho_headers(token, json_body=True),
        json_body={"data": [record]},
    )


def zoho_update(
    *, api_domain: str, token: str, module: str, record_id: str, record: dict[str, str]
) -> PreparedRequest:
    return PreparedRequest(
        method="PUT",
        url=f"{api_domain}/crm/v8/{module}/{quote(record_id, safe='')}",
        headers=_zoho_headers(token, json_body=True),
        json_body={"data": [record]},
    )


def zoho_note(
    *, api_domain: str, token: str, module: str, record_id: str, text: str
) -> PreparedRequest:
    return PreparedRequest(
        method="POST",
        url=f"{api_domain}/crm/v8/Notes",
        headers=_zoho_headers(token, json_body=True),
        json_body={
            "data": [
                {
                    "Parent_Id": {"module": {"api_name": module}, "id": record_id},
                    "Note_Content": text[:NOTE_MAX_CHARS],
                }
            ]
        },
    )


def zoho_probe(*, api_domain: str, token: str, module: str) -> PreparedRequest:
    """A read of one record: proves the token AND the module's READ scope, changing nothing.
    `fields` is mandatory when listing records (…/v8/get-records.html)."""
    return PreparedRequest(
        method="GET",
        url=f"{api_domain}/crm/v8/{module}?fields=Last_Name&per_page=1",
        headers=_zoho_headers(token),
    )


def zoho_records(body: object) -> list[dict[str, Any]]:
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        return []
    return [r for r in data if isinstance(r, dict)]


def zoho_first_record(body: object) -> dict[str, Any] | None:
    records = zoho_records(body)
    return records[0] if records else None


def zoho_written_id(body: object) -> str | None:
    """The record id a Zoho write answered with, or None when it did not succeed."""
    record = zoho_first_record(body)
    if record is None or record.get("code") != "SUCCESS":
        return None
    details = record.get("details")
    found = details.get("id") if isinstance(details, dict) else None
    return str(found) if found else None


def zoho_busy(body: object) -> bool:
    """Zoho's concurrency refusal, whatever HTTP status carried it (…/v8/api-limits.html
    names the code, not the status)."""
    return isinstance(body, dict) and body.get("code") == "TOO_MANY_REQUESTS"


# --- HubSpot ----------------------------------------------------------------------------


def _hubspot_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def hubspot_search(*, token: str, phone_e164: str) -> PreparedRequest:
    value = national_number(phone_e164)
    return PreparedRequest(
        method="POST",
        url=f"{HUBSPOT_CONTACTS}/search",
        headers=_hubspot_headers(token),
        json_body={
            "filterGroups": [
                {"filters": [{"propertyName": prop, "operator": "EQ", "value": value}]}
                for prop in HUBSPOT_PHONE_PROPERTIES
            ],
            "properties": [*HUBSPOT_SEARCH_PROPERTIES, "lastmodifieddate"],
            "sorts": [{"propertyName": "lastmodifieddate", "direction": "DESCENDING"}],
            "limit": MATCH_LIMIT,
        },
    )


def hubspot_results(body: object) -> list[dict[str, Any]]:
    results = body.get("results") if isinstance(body, dict) else None
    if not isinstance(results, list):
        return []
    return [r for r in results if isinstance(r, dict) and r.get("id")]


def hubspot_first_result(body: object) -> dict[str, Any] | None:
    results = hubspot_results(body)
    return results[0] if results else None


def hubspot_create(*, token: str, properties: dict[str, str]) -> PreparedRequest:
    return PreparedRequest(
        method="POST",
        url=HUBSPOT_CONTACTS,
        headers=_hubspot_headers(token),
        json_body={"properties": properties},
    )


def hubspot_update(*, token: str, record_id: str, properties: dict[str, str]) -> PreparedRequest:
    return PreparedRequest(
        method="PATCH",
        url=f"{HUBSPOT_CONTACTS}/{quote(record_id, safe='')}",
        headers=_hubspot_headers(token),
        json_body={"properties": properties},
    )


def hubspot_note(*, token: str, record_id: str, text: str, at: datetime) -> PreparedRequest:
    return PreparedRequest(
        method="POST",
        url=HUBSPOT_NOTES,
        headers=_hubspot_headers(token),
        json_body={
            "properties": {
                "hs_timestamp": str(int(at.timestamp() * 1000)),
                "hs_note_body": text[:NOTE_MAX_CHARS],
            },
            "associations": [
                {
                    "to": {"id": record_id},
                    "types": [
                        {
                            "associationCategory": "HUBSPOT_DEFINED",
                            "associationTypeId": HUBSPOT_NOTE_TO_CONTACT,
                        }
                    ],
                }
            ],
        },
    )


def hubspot_probe(*, token: str) -> PreparedRequest:
    """A read of one contact: proves the token AND the read scope, changing nothing."""
    return PreparedRequest(
        method="GET", url=f"{HUBSPOT_CONTACTS}?limit=1", headers=_hubspot_headers(token)
    )


def hubspot_written_id(body: object) -> str | None:
    found = body.get("id") if isinstance(body, dict) else None
    return str(found) if found else None


# --- several matches --------------------------------------------------------------------


def _zoho_name(record: dict[str, Any]) -> str:
    return " ".join(str(record.get(k) or "").strip() for k in ZOHO_NAME_FIELDS[1:]).strip()


def _hubspot_name(record: dict[str, Any]) -> str:
    props = record.get("properties")
    got: dict[str, Any] = props if isinstance(props, dict) else {}
    return " ".join(str(got.get(k) or "").strip() for k in HUBSPOT_NAME_PROPERTIES).strip()


def zoho_latest(records: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The match changed most recently. Zoho's search takes no sort parameter, and
    `Modified_Time` is ISO 8601 with one offset per account, so it orders as text."""
    if not records:
        return None
    return max(records, key=lambda r: str(r.get("Modified_Time") or ""))


def one_person(names: list[str]) -> bool:
    """Do all the matches name the same person (case and spacing aside)?"""
    return len({" ".join(n.lower().split()) for n in names}) <= 1


def zoho_lookup_details(records: list[dict[str, Any]]) -> dict[str, str]:
    """What a lookup tells the agent: the latest match's fields, or nothing at all when the
    matches name different people."""
    latest = zoho_latest(records)
    if latest is None or not one_person([_zoho_name(r) for r in records]):
        return {}
    return {k: str(latest[k]) for k in ZOHO_LOOKUP_FIELDS if latest.get(k)}


def hubspot_lookup_details(records: list[dict[str, Any]]) -> dict[str, str]:
    """As `zoho_lookup_details`; HubSpot's search is already newest first."""
    if not records or not one_person([_hubspot_name(r) for r in records]):
        return {}
    raw = records[0].get("properties")
    props: dict[str, Any] = raw if isinstance(raw, dict) else {}
    return {k: str(props[k]) for k in HUBSPOT_SEARCH_PROPERTIES if props.get(k)}


__all__ = [
    "HUBSPOT_NOTE_TO_CONTACT",
    "HUBSPOT_SEARCH_PROPERTIES",
    "MATCH_LIMIT",
    "NOTE_MAX_CHARS",
    "UNNAMED_CALLER",
    "ZOHO_API_HOSTS",
    "ZOHO_LOOKUP_FIELDS",
    "hubspot_create",
    "hubspot_first_result",
    "hubspot_lookup_details",
    "hubspot_note",
    "hubspot_probe",
    "hubspot_results",
    "hubspot_search",
    "hubspot_update",
    "hubspot_written_id",
    "national_number",
    "one_person",
    "phone_variants",
    "zoho_api_domain",
    "zoho_busy",
    "zoho_criteria",
    "zoho_first_record",
    "zoho_insert",
    "zoho_latest",
    "zoho_lookup_details",
    "zoho_note",
    "zoho_probe",
    "zoho_records",
    "zoho_search",
    "zoho_update",
    "zoho_written_id",
]
