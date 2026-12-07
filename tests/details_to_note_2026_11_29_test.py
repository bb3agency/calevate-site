"""The details an owner's kept request lists become what the campaign's calls note (29 Nov 2026).

The Rytu Khata request listed DETAILS TO NOTE (why not using yet, which phone, app language,
how far they got, call back), and the next call still showed the eleven details the campaign
started with, two of them "Language: Telugu" and "Preferred Language: English". The request's
details were only offered by the model's pass, which waits for Pip's consent and the AI
allowance, and nothing offered to stop noting the old ones.

Driven over HTTP as the owner where a route exists: the script saved, the suggestions read,
accepted, and the list read back. SHARED DATABASE DISCIPLINE: every account is minted here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents.owner_plan_text import laid_out
from apps.api.campaigns.notes import retired_after
from apps.api.crm import service as crm_service
from apps.api.crm.captured import captured_fields
from apps.api.db.session import tenant_session
from apps.api.main import app
from apps.workers import field_suggestions as passer
from calevate_shared.extraction import ExtractionField
from calevate_shared.lead_fields import core_meaning
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.a2p_declaration_test import _org_headers
from tests.holder_script_versions_test import campaign_digest
from tests.script_heal_2026_11_24_test import PLAIN, _account, _campaign, _script

pytestmark = pytest.mark.rls

REQUEST = laid_out(
    (
        Path(__file__).parent / "fixtures" / "owner_layouts" / "rytu_khata_2026_11_29_v3.txt"
    ).read_text(encoding="utf-8")
)


def _f(key: str, label: str, *choices: str) -> ExtractionField:
    if choices:
        return ExtractionField(key=key, label=label, type="enum", enum_values=list(choices))
    return ExtractionField(key=key, label=label, type="text")


#: What the campaign noted before: its business's auto-made starting set.
OLD = [
    _f("installation_status", "Installation Status", "Installed", "Not installed"),
    _f("setup_progress", "Setup Progress", "Not started", "Partly set up", "Fully operational"),
    _f("interaction_outcome", "Interaction Outcome"),
    _f("campaign_goal_met", "Campaign Goal Met", "Yes", "No"),
    _f("technical_comfort_level", "Technical Comfort Level", "Low", "Medium", "High"),
    _f("primary_usage_interest", "Primary Usage Interest"),
    _f("customer_barrier", "Customer Barrier"),
    _f("follow_up_action", "Follow Up Action"),
    _f("extra_details", "Extra Details"),
    _f("preferred_language", "Preferred Language", "Telugu", "English"),
    _f("phone_type", "Phone Type", "Android", "iPhone"),
]
OLD_LABELS = [f.label for f in OLD]
WANTED = ["Why not using yet", "Which phone", "App language", "How far they got"]


async def _http(tenant_id: UUID, method: str, path: str, body: Any = None) -> Any:
    headers = await _org_headers(tenant_id)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        return await http.request(method, path, headers=headers, json=body)


async def _old_campaign(prefix: str, request: str | None = REQUEST) -> tuple[UUID, UUID, UUID]:
    # Pip is off: the owner's own request needs no model, so it needs no consent either.
    tenant_id, agent_id = await _account(prefix, pip_on=False)
    campaign_id = await _campaign(tenant_id, agent_id, _script(PLAIN))
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE campaigns SET extraction_fields = CAST(:f AS jsonb), script_request = :r "
                "WHERE id = :c"
            ),
            {
                "f": "[" + ",".join(f.model_dump_json(exclude_none=True) for f in OLD) + "]",
                "r": request,
                "c": campaign_id,
            },
        )
    return tenant_id, agent_id, campaign_id


async def _keep_script(tenant_id: UUID, campaign_id: UUID) -> None:
    saved = await _http(
        tenant_id,
        "PUT",
        f"/v1/campaigns/{campaign_id}/script",
        {
            "script": _script(PLAIN).model_dump(mode="json"),
            "expected_digest": await campaign_digest(tenant_id, campaign_id),
        },
    )
    assert saved.status_code == 200, saved.text


async def _suggestions(tenant_id: UUID, campaign_id: UUID) -> list[dict[str, Any]]:
    read = await _http(tenant_id, "GET", f"/v1/campaigns/{campaign_id}/lead-suggestions")
    assert read.status_code == 200, read.text
    return list(read.json()["suggestions"])


def test_a_detail_that_means_a_core_one_is_told_apart_from_one_about_something_else() -> None:
    assert core_meaning("Preferred Language") == "language"
    assert core_meaning("Caller's language") == "language"
    assert core_meaning("Call back") == "preferred_time"
    assert core_meaning("Callback time") == "preferred_time"
    assert core_meaning("Caller Name") == "name"
    assert core_meaning("Alternate number") == "other_number"
    for own in ("App language", "Farm name", "Shop number", "Which phone", "Follow Up Action"):
        assert core_meaning(own) is None, own


def test_the_request_offers_its_details_by_their_names_and_to_stop_noting_the_rest() -> None:
    offered = passer.shape_suggestions(
        "campaign", passer.Inputs(context="", fields=OLD, purpose=" ".join(REQUEST.split()))
    )
    gone, *new = offered
    assert gone.kind == "remove_fields"
    assert gone.values == OLD_LABELS
    assert [s.field_label for s in new] == WANTED
    by_label = {s.field_label: s for s in new}
    assert by_label["Which phone"].values == ["Android", "iPhone", "Other"]
    assert by_label["App language"].values == ["Telugu", "English", "Other"]
    # An app's language is not the language the call was spoken in, and the extractor is
    # told so; "Call back" is the core's call-back time, never a second field for it.
    assert by_label["App language"].field is not None
    assert "Not the language they spoke on this call" in by_label["App language"].field.reason
    assert "Call back" not in by_label


def test_a_detail_the_job_already_notes_by_that_name_stays() -> None:
    fields = [*OLD, _f("which_phone", "Which phone", "Android", "iPhone")]
    offered = passer.shape_suggestions(
        "campaign", passer.Inputs(context="", fields=fields, purpose=" ".join(REQUEST.split()))
    )
    assert "Which phone" not in offered[0].values
    assert "Which phone" not in [s.field_label for s in offered[1:]]


def test_a_removed_detail_keeps_its_definition_until_the_list_holds_it_again() -> None:
    before = [f.model_dump(mode="json") for f in OLD[:2]]
    after = [before[1]]
    retired = retired_after(before, after, [])
    assert [r["key"] for r in retired] == ["installation_status"]
    assert retired_after(after, [*after, before[0]], retired) == []


async def test_keeping_the_script_offers_the_details_and_accepting_makes_them_the_notes() -> None:
    """FAILS IF: a kept request's details wait on a model pass, the old details go on being
    noted beside them, or a removed detail's definition (and so its name on earlier calls
    and leads) is lost."""
    tenant_id, agent_id, campaign_id = await _old_campaign("details-kept")
    await _keep_script(tenant_id, campaign_id)

    offered = await _suggestions(tenant_id, campaign_id)
    assert [s["kind"] for s in offered] == ["remove_fields", *["new_field"] * 4]
    assert offered[0]["values"] == OLD_LABELS
    assert [s["field_label"] for s in offered[1:]] == WANTED

    accepted = await _http(
        tenant_id,
        "POST",
        f"/v1/campaigns/{campaign_id}/lead-suggestions/accept",
        {"ids": [s["id"] for s in offered]},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["remaining"]["suggestions"] == []

    notes = await _http(tenant_id, "GET", f"/v1/campaigns/{campaign_id}/notes")
    assert notes.status_code == 200, notes.text
    fields = [ExtractionField.model_validate(f) for f in notes.json()["fields"]]
    assert [f.label for f in fields] == WANTED
    assert {f.label: f.enum_values for f in fields}["Which phone"] == ["Android", "iPhone", "Other"]

    async with tenant_session(tenant_id) as session:
        retired = (
            await session.execute(
                text("SELECT retired_fields FROM campaigns WHERE id = :c"), {"c": campaign_id}
            )
        ).scalar_one()
        assert [r["label"] for r in retired] == OLD_LABELS
        # A call noted before: its old values keep their names; the new details are current.
        shown = await captured_fields(
            session,
            agent_id=agent_id,
            schema_version=None,
            data={
                "language": "Telugu",
                "app_language": "English",
                "setup_progress": "Fully operational",
                "phone_type": "Android",
            },
            holder=fields,
        )
        by_key = {c.key: c for c in shown}
        assert [c.label for c in shown if c.current and not c.core] == WANTED
        assert (by_key["setup_progress"].label, by_key["setup_progress"].current) == (
            "Setup Progress",
            False,
        )
        assert by_key["phone_type"].label == "Phone Type"
        assert (by_key["language"].value, by_key["app_language"].value) == ("Telugu", "English")
        # The campaign's leads keep a column for what its earlier calls noted.
        columns = [
            c.label for c in await crm_service.lead_columns(session, campaign_id=campaign_id)
        ]
        assert set(WANTED) | {"Setup Progress", "Phone Type"} <= set(columns)


async def test_a_turned_down_stop_stays_turned_down_when_the_script_is_saved_again() -> None:
    tenant_id, _agent_id, campaign_id = await _old_campaign("details-dismissed")
    await _keep_script(tenant_id, campaign_id)
    gone = (await _suggestions(tenant_id, campaign_id))[0]
    dismissed = await _http(
        tenant_id,
        "POST",
        f"/v1/campaigns/{campaign_id}/lead-suggestions/{gone['id']}/dismiss",
    )
    assert dismissed.status_code == 200, dismissed.text

    await _keep_script(tenant_id, campaign_id)
    again = await _suggestions(tenant_id, campaign_id)
    assert gone["id"] not in [s["id"] for s in again]
    assert [s["field_label"] for s in again] == WANTED


async def test_with_no_details_listed_only_the_judgements_of_the_call_are_offered_away() -> None:
    """FAILS IF: "Campaign Goal Met" and its kind go on restating the call's own goal verdict
    and step reading on a job whose request lists no details of its own."""
    tenant_id, _agent_id, campaign_id = await _old_campaign("details-none", request=None)
    await _keep_script(tenant_id, campaign_id)
    offered = await _suggestions(tenant_id, campaign_id)
    assert [(s["kind"], s["values"]) for s in offered] == [
        (
            "remove_fields",
            ["Installation Status", "Setup Progress", "Interaction Outcome", "Campaign Goal Met"],
        )
    ]
    accepted = await _http(
        tenant_id,
        "POST",
        f"/v1/campaigns/{campaign_id}/lead-suggestions/{offered[0]['id']}/accept",
    )
    assert accepted.status_code == 200, accepted.text
    notes = (await _http(tenant_id, "GET", f"/v1/campaigns/{campaign_id}/notes")).json()
    assert [f["label"] for f in notes["fields"]] == OLD_LABELS[4:]


async def test_a_detail_the_owner_removes_in_the_editor_keeps_its_definition() -> None:
    tenant_id, _agent_id, campaign_id = await _old_campaign("details-editor", request=None)
    read = (await _http(tenant_id, "GET", f"/v1/campaigns/{campaign_id}/notes")).json()
    saved = await _http(
        tenant_id,
        "PUT",
        f"/v1/campaigns/{campaign_id}/notes",
        {"fields": read["fields"][1:], "expected_digest": read["digest"]},
    )
    assert saved.status_code == 200, saved.text
    async with tenant_session(tenant_id) as session:
        retired = (
            await session.execute(
                text("SELECT retired_fields FROM campaigns WHERE id = :c"), {"c": campaign_id}
            )
        ).scalar_one()
    assert [r["key"] for r in retired] == ["installation_status"]
