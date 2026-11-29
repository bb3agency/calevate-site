"""Languages come from the agent, the business and the one language table, not from a
constant (languages-and-locale audit, 29 Nov 2026).

What these hold: the defaults a screen pre-fills are the server's (`GET /v1/agents/
languages` carries the new agent's main language and each language's default extras, from
the business profile, then the account's agents, then the console's starting language); a
line's letters are read back to a language from the table's Unicode blocks, every script an
agent can answer in included; a voice's accent is named by the table's own names; the
extraction prompt's code-mix sentence is per-language data.

Run: uv run pytest -q tests/languages_locale_2026_11_29_test.py
"""

from __future__ import annotations

import pytest
from apps.api.agents import turn_checks
from apps.api.agents.hosted_voices import accent_name
from apps.api.agents.languages import default_primary_language
from apps.api.agents.routes import router as agents_router
from apps.api.core.errors import install_error_handlers
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.ops import voice_comparison as vc
from apps.workers.call_language import call_language
from calevate_shared.extraction import ExtractionSchemaSpec, build_extraction_prompt
from calevate_shared.languages import built_languages, find_language, script_languages
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.product_languages_test import _tenant


def _app() -> FastAPI:
    application = FastAPI()
    install_error_handlers(application)
    application.include_router(agents_router)
    return application


async def _languages(token: str) -> dict[str, object]:
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://api") as http:
        response = await http.get(
            "/v1/agents/languages", headers={"Authorization": f"Bearer {token}"}
        )
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


def _extra_of(body: dict[str, object], tag: str) -> list[str]:
    rows = body["languages"]
    assert isinstance(rows, list)
    return next(row["default_extra"] for row in rows if row["tag"] == tag)


# ------------------------------------------------- the defaults a screen pre-fills


async def test_a_new_account_starts_where_its_agents_already_are() -> None:
    """The receptionist the account was created with speaks Telugu and there is no profile
    list, so a new agent starts in Telugu with the default pair."""
    _, token = await _tenant()
    body = await _languages(token)
    assert body["new_agent_language"] == "te-IN"
    assert _extra_of(body, "te-IN") == ["en-IN"]
    assert _extra_of(body, "hi-IN") == ["te-IN", "en-IN"]


async def test_the_business_profile_decides_the_next_agents_languages() -> None:
    tenant_id, token = await _tenant()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO business_profiles (id, tenant_id, languages) "
                "VALUES (:id, :tid, :langs) "
                "ON CONFLICT (tenant_id) DO UPDATE SET languages = EXCLUDED.languages"
            ),
            {"id": uuid7(), "tid": tenant_id, "langs": ["hi-IN", "en-IN"]},
        )
    body = await _languages(token)
    assert body["new_agent_language"] == "hi-IN"
    assert _extra_of(body, "hi-IN") == ["en-IN"]
    assert _extra_of(body, "te-IN") == ["hi-IN", "en-IN"]


def test_the_agents_own_language_comes_after_the_profile_and_before_the_platform() -> None:
    assert default_primary_language((), agents_main="hi-IN") == "hi-IN"
    assert default_primary_language(["en-IN"], agents_main="hi-IN") == "en-IN"
    assert default_primary_language((), agents_main="ta-IN") == "te-IN", "not offered"


# ------------------------------------------------- letters read back to a language


def _letters(language_tag: str, count: int = 6) -> str:
    row = find_language(language_tag)
    assert row is not None and row.script.block is not None
    first = row.script.block[0] + 0x15
    return "".join(chr(first + i) for i in range(count))


@pytest.mark.parametrize("tag", ["pa-IN", "or-IN", "ta-IN", "kn-IN", "bn-IN"])
def test_a_call_in_any_answerable_script_is_named_by_its_letters(tag: str) -> None:
    assert call_language([_letters(tag)], agent_language="en-IN") == tag


def test_every_answerable_script_reads_back_to_a_language_that_can_answer() -> None:
    for script, language in script_languages():
        assert language.conversational and language.script == script


def test_the_wrong_language_rule_knows_every_language_an_agent_can_speak() -> None:
    own_script = {
        row.bcp47.split("-")[0] for row in built_languages() if row.script.block is not None
    }
    assert set(turn_checks._SCRIPT_OF) == own_script


def test_a_letter_of_another_script_is_foreign_in_a_marathi_reply_too() -> None:
    devanagari, telugu = _letters("mr-IN"), _letters("te-IN", 1)
    assert turn_checks._foreign_letter(devanagari + " " + telugu, "mr-IN") == telugu
    assert turn_checks._foreign_letter(devanagari, "hi-IN") is None, "a shared script is own"
    assert turn_checks._foreign_letter(_letters("te-IN") + "।", "te-IN") is None, "danda"


# ------------------------------------------------- names from the one table


@pytest.mark.parametrize(
    ("tag", "name"),
    [("en-IN", "English (India)"), ("en_US", "English"), ("te", "Telugu"), ("xx-YY", "xx-YY")],
)
def test_a_voice_accent_is_named_by_the_language_table(tag: str, name: str) -> None:
    assert accent_name(tag) == name


def test_the_code_mix_sentence_is_per_language_data() -> None:
    spec = ExtractionSchemaSpec(fields=[])
    telugu = build_extraction_prompt(spec, "x", languages=["te-IN"])
    tamil = build_extraction_prompt(spec, "x", languages=["ta-IN"])
    assert "code-mixed with English or Hindi" in telugu
    assert "code-mixed with English," in tamil


def test_a_voice_comparison_starts_in_the_platforms_starting_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "default_agent_language", "hi-IN")
    assert vc.default_language() == "hi-IN"
    assert vc.default_sentences() == vc.default_sentences("hi-IN")
