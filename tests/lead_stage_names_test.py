"""Each business's own names for its lead stages, and its saved contact-file columns.

What is under test:

1. **The rule.** Only the shown name changes: unknown keys, blanks, the platform's name and a
   name another stage reads by are never stored; the keys every rule reads stay the same.
2. **The readers.** The owner's alert email, its WhatsApp variable, the daily summary, the
   Needs-you title, the bell milestone, the campaign-finished line and the export read the
   business's names, and read today's words until it names one.
3. **The screen's API.** An owner names the stages, gets suggestions from its own outcomes
   and campaign goals, and cannot give two stages one name.
4. **Import columns.** A file's choices are saved per business by folded header, merged
   newest last, and bounded.
5. **Tenancy (hard rule 1).** One business's names and columns never reach another.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal
from typing import Any, get_args

import pytest
from apps.api.core.errors import install_error_handlers
from apps.api.core.rbac import assert_policy_registry_complete
from apps.api.crm import import_columns
from apps.api.crm.attention import goal_title
from apps.api.crm.export_words import lead_stage
from apps.api.crm.import_column_routes import router as import_columns_router
from apps.api.crm.lead_definition import (
    STAGE_KEYS,
    STAGE_LABEL_MAX_CHARS,
    clean_stage_labels,
    goal_reached_words,
    stage_name,
)
from apps.api.crm.stage_labels import MAX_SUGGESTIONS, stage_labels
from apps.api.crm.stage_routes import StageKey
from apps.api.crm.stage_routes import router as stages_router
from apps.api.db.session import tenant_session
from apps.api.notifications import campaign_finished
from apps.api.notifications.daily_summary import DailySummary, email_facts, email_lines
from apps.api.tenancy.caller_words import CallerWords
from apps.workers.notifications import _compose
from apps.workers.whatsapp import _compose_variables
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.lead_fields_test import _agent_id, _tenant

APP = {"hot": "App installed"}


def _app() -> FastAPI:
    application = FastAPI()
    install_error_handlers(application)
    application.include_router(stages_router)
    application.include_router(import_columns_router)
    assert_policy_registry_complete(application)
    return application


async def _call(method: str, path: str, token: str, body: Any = None) -> tuple[int, Any]:
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://api") as http:
        response = await http.request(
            method, path, json=body, headers={"Authorization": f"Bearer {token}"}
        )
    return response.status_code, response.json()


def test_only_a_new_name_for_a_known_stage_is_kept() -> None:
    named = clean_stage_labels(
        {
            "hot": "  App   installed ",
            "new": "",
            "won": "Won",
            "unknown": "Anything",
            "interested": "x" * (STAGE_LABEL_MAX_CHARS + 10),
            "contacted": "Lost",
            "lost": 7,
        }
    )
    assert named == {"interested": "x" * STAGE_LABEL_MAX_CHARS, "hot": "App installed"}


def test_two_stages_never_share_a_name() -> None:
    assert clean_stage_labels({"interested": "Keen", "hot": "keen"}) == {"interested": "Keen"}


def test_the_route_names_exactly_the_ladder() -> None:
    assert get_args(StageKey) == STAGE_KEYS


def test_a_stage_reads_by_its_own_name_and_the_platforms_until_named() -> None:
    assert stage_name("hot") == "Goal reached"
    assert stage_name("hot", APP) == "App installed"
    assert stage_name("won", APP) == "Won"
    assert goal_reached_words() == "reached a goal"
    assert goal_reached_words(APP) == "at App installed"
    assert lead_stage("hot", APP) == "App installed"
    assert lead_stage(None, APP) is None


def test_the_owners_alert_and_its_whatsapp_variable_name_the_goal_stage() -> None:
    body = _compose(
        "Ravi",
        "+919876543210",
        "hot",
        None,
        [],
        business="Rytu Khata",
        slug="rk",
        lead_id=uuid.uuid4(),
        stages=APP,
    ).text
    assert "Stage: App installed" in body
    plain = _compose(
        "Ravi",
        "+919876543210",
        "hot",
        None,
        [],
        business="Rytu Khata",
        slug="rk",
        lead_id=uuid.uuid4(),
    ).text
    assert "Stage: Goal reached" in plain
    assert _compose_variables([], APP) == ("app installed",)
    assert _compose_variables([]) == ("goal reached",)
    assert _compose_variables(["Wants a demo"], APP) == ("Wants a demo",)


def _summary(stages: dict[str, str]) -> DailySummary:
    from apps.api.notifications.daily_summary import HotLead

    return DailySummary(
        day=date(2026, 11, 29),
        business_name="Rytu Khata",
        slug="rk",
        answered=4,
        missed=1,
        leads=3,
        hot_leads=2,
        top_hot=(HotLead(name="Ravi", phone_masked="+91XXXXXXXX10"),),
        spent_inr=Decimal("12.50"),
        per_lead_inr=None,
        follow_ups_waiting=0,
        words=CallerWords(caller_noun="farmer"),
        stages=stages,
    )


def test_the_daily_summary_says_the_goal_in_the_businesss_words() -> None:
    assert "3 interested farmers, 2 of them at App installed." in email_lines(_summary(APP))
    assert "3 interested farmers, 2 of them reached a goal." in email_lines(_summary({}))
    assert ("App installed", "Ravi (+91XXXXXXXX10)") in email_facts(_summary(APP))


def test_needs_you_names_the_goal_stage_when_no_outcome_does() -> None:
    words = CallerWords(caller_noun="farmer")
    assert goal_title("Ravi", None, words, APP) == "Ravi: App installed"
    assert goal_title("Ravi", "Recorded an expense", words, APP) == "Ravi: Recorded an expense"
    assert goal_title(None, None, words) == "A farmer reached a goal"


def test_a_finished_campaign_counts_its_own_goal_when_it_has_one() -> None:
    words = CallerWords()
    with_goal = campaign_finished.title("Install drive", (10, 3, 1), words, goal=2)
    assert "2 reached the goal" in with_goal
    assert campaign_finished.goal_reached({"goal": {"reached": 2}}) == 2
    assert campaign_finished.goal_reached({"goal": None}) is None
    assert "reached the goal" not in campaign_finished.title("Drive", (10, 3, 1), words)


def test_a_header_folds_the_way_the_screen_folds_it() -> None:
    assert import_columns.fold("  Mobile_No. ") == "mobile no"
    assert import_columns.fold("Farmer" + chr(0x2019) + "s Name") == "farmer s name"


def test_choices_merge_newest_last_and_stay_bounded() -> None:
    saved = import_columns.merged({"mobile no": "phone"}, [("Village", "detail")])
    saved = import_columns.merged(saved, [("Mobile No", "skip"), ("Phone", "phone")])
    assert list(saved.items()) == [("village", "detail"), ("mobile no", "skip"), ("phone", "phone")]
    many = import_columns.merged({}, [(f"c{i}", "detail") for i in range(150)])
    assert len(many) == import_columns.MAX_SAVED_COLUMNS
    assert "c149" in many and "c0" not in many
    assert import_columns.clean_columns({"a": "phone", "b": "sideways", "": "name"}) == {
        "a": "phone"
    }


@pytest.mark.rls
async def test_an_owner_names_the_stages_and_the_readers_follow() -> None:
    tenant_id, token = await _tenant("custom", "Rytu Khata")
    code, body = await _call("GET", "/v1/lead-stages", token)
    assert code == 200, body
    assert [s["key"] for s in body["stages"]] == list(STAGE_KEYS)
    assert {s["key"]: s["label"] for s in body["stages"]}["hot"] == "Goal reached"

    code, body = await _call("PUT", "/v1/lead-stages", token, {"labels": APP})
    assert code == 200, body
    hot = next(s for s in body["stages"] if s["key"] == "hot")
    assert hot == {
        "key": "hot",
        "label": "App installed",
        "default_label": "Goal reached",
        "named": True,
    }
    async with tenant_session(tenant_id) as session:
        assert await stage_labels(session) == APP
        audited = (
            await session.execute(
                text(
                    "SELECT count(*) FROM audit_log WHERE tenant_id = :tid "
                    "AND action = 'organization.stage_labels_set'"
                ),
                {"tid": tenant_id},
            )
        ).scalar_one()
    assert audited == 1

    code, body = await _call("PUT", "/v1/lead-stages", token, {"labels": {"hot": ""}})
    assert code == 200, body
    assert {s["key"]: s["label"] for s in body["stages"]}["hot"] == "Goal reached"


@pytest.mark.rls
async def test_two_stages_under_one_name_are_refused_by_name() -> None:
    _, token = await _tenant("custom")
    code, body = await _call(
        "PUT", "/v1/lead-stages", token, {"labels": {"interested": "Keen", "hot": "Keen"}}
    )
    assert code == 422, body
    assert body["type"].endswith("/stage_label_taken"), body
    code, body = await _call("PUT", "/v1/lead-stages", token, {"labels": {"hot": "Won"}})
    assert code == 422, body
    code, body = await _call("PUT", "/v1/lead-stages", token, {"labels": {"warm": "Warm"}})
    assert code == 422, body


@pytest.mark.rls
async def test_suggestions_come_from_the_businesss_own_outcomes_and_goals() -> None:
    tenant_id, token = await _tenant("custom", "Rytu Khata")
    agent_id = await _agent_id(tenant_id)
    outcomes = [
        {"key": "app_installed", "label": "App installed", "lead_status": "hot"},
        {"key": "wants_demo", "label": "Wants a demo", "lead_status": "interested"},
    ]
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET business_outcomes = CAST(:o AS jsonb) WHERE id = :aid"),
            {"o": json.dumps(outcomes), "aid": agent_id},
        )
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, status, "
                "goal) VALUES (:id, :tid, :aid, 'Install drive', 'service', 'draft', "
                "'Install the app')"
            ),
            {"id": uuid.uuid4(), "tid": tenant_id, "aid": agent_id},
        )
    code, body = await _call("GET", "/v1/lead-stages/suggestions", token)
    assert code == 200, body
    offered = {s["key"]: s["names"] for s in body["suggestions"]}
    assert offered == {
        "interested": ["Wants a demo"],
        "hot": ["App installed", "Install the app"],
    }


async def test_the_platforms_starting_outcomes_are_not_offered_and_a_stage_offers_only_a_few() -> (
    None
):
    tenant_id, token = await _tenant("custom", "Rytu Khata")
    agent_id = await _agent_id(tenant_id)

    async def offered(outcomes: list[dict[str, str]]) -> dict[str, list[str]]:
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text("UPDATE agents SET business_outcomes = CAST(:o AS jsonb) WHERE id = :aid"),
                {"o": json.dumps(outcomes), "aid": agent_id},
            )
        code, body = await _call("GET", "/v1/lead-stages/suggestions", token)
        assert code == 200, body
        return {s["key"]: s["names"] for s in body["suggestions"]}

    assert await offered([]) == {}
    many = [
        {"key": f"plot_{n}", "label": f"Plot {word}", "lead_status": "interested"}
        for n, word in enumerate(("seen", "held", "priced", "shown", "asked", "kept", "named"))
    ]
    names = (await offered(many))["interested"]
    assert names == [o["label"] for o in many[:MAX_SUGGESTIONS]]


async def test_a_name_already_read_or_already_offered_is_not_offered() -> None:
    """A platform name or the business's own name for any stage would be refused on save
    (`clean_stage_labels`) or give two stages one name; a name offered under two stages
    leaves the owner to guess which it is for."""
    tenant_id, token = await _tenant("custom", "Salon Eleven")
    agent_id = await _agent_id(tenant_id)
    outcomes = [
        {"key": "contacted_once", "label": "Contacted", "lead_status": "interested"},
        {"key": "booked", "label": "Booked a slot", "lead_status": "hot"},
        {"key": "booked_again", "label": "booked-a-slot", "lead_status": "interested"},
        {"key": "regular", "label": "Regular client", "lead_status": "interested"},
        {"key": "ring", "label": "Ring 9876543210", "lead_status": "interested"},
    ]
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET business_outcomes = CAST(:o AS jsonb) WHERE id = :aid"),
            {"o": json.dumps(outcomes), "aid": agent_id},
        )
        await session.execute(
            text("UPDATE organizations SET lead_stage_labels = CAST(:l AS jsonb) WHERE id = :tid"),
            {"l": json.dumps({"won": "Regular client"}), "tid": tenant_id},
        )
    code, body = await _call("GET", "/v1/lead-stages/suggestions", token)
    assert code == 200, body
    offered = {s["key"]: s["names"] for s in body["suggestions"]}
    assert offered == {"hot": ["Booked a slot"]}


@pytest.mark.rls
async def test_a_files_columns_are_saved_for_the_next_file() -> None:
    _, token = await _tenant("custom")
    code, body = await _call("GET", "/v1/contact-import/columns", token)
    assert code == 200, body
    assert body == {"columns": []}
    code, body = await _call(
        "PUT",
        "/v1/contact-import/columns",
        token,
        {
            "columns": [
                {"header": "Mobile_No", "role": "phone"},
                {"header": "Farmer Name", "role": "name"},
                {"header": "Village", "role": "detail"},
                {"header": "Aadhaar", "role": "skip"},
            ]
        },
    )
    assert code == 200, body
    assert body["columns"][0] == {"header": "mobile no", "role": "phone"}
    code, body = await _call("GET", "/v1/contact-import/columns", token)
    assert [c["role"] for c in body["columns"]] == ["phone", "name", "detail", "skip"]
    code, body = await _call(
        "PUT", "/v1/contact-import/columns", token, {"columns": [{"header": "x", "role": "id"}]}
    )
    assert code == 422, body


@pytest.mark.rls
async def test_one_business_never_sees_anothers_names_or_columns() -> None:
    tenant_a, token_a = await _tenant("custom", "Rytu Khata")
    _, token_b = await _tenant("custom", "Beta Traders")
    await _call("PUT", "/v1/lead-stages", token_a, {"labels": APP})
    await _call(
        "PUT",
        "/v1/contact-import/columns",
        token_a,
        {"columns": [{"header": "Mobile", "role": "phone"}]},
    )
    code, body = await _call("GET", "/v1/lead-stages", token_b)
    assert code == 200, body
    assert {s["key"]: s["label"] for s in body["stages"]}["hot"] == "Goal reached"
    code, body = await _call("GET", "/v1/contact-import/columns", token_b)
    assert body == {"columns": []}
    async with tenant_session(tenant_a) as session:
        assert await stage_labels(session, tenant_id=uuid.uuid4()) == {}
