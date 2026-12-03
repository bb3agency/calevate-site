"""Ops > Call lines: the fixed lines agents and our own call loop say, end to end (D-1101).

FAILS IF: a line nobody wrote in a language is hidden or is not the English one; a save does not
reach the next call's session; a line a voice could not read is accepted; a reset does not put the
shipped line back; a saved line is taken for a word list; a line of the agents' does not reach
what is published, or queues no republish; or a notice, or anything joined to one, can be changed
here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from apps.api.db.session import untenanted_session
from apps.api.ops import call_words_store
from apps.api.ops.voice_lines_routes import change_confirmation
from calevate_shared import spoken_lines, voice_lines
from calevate_shared.config import Settings
from calevate_shared.languages import built_language_tags
from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from tests.call_words_console_test import _auth, _client, _make_admin
from tests.model_pricing_test import _purge_table

BASE = "/v1/ops/voice-lines"
TELUGU = "te-IN"
#: A line the file already holds, so no Telugu is written here.
IN_TELUGU = voice_lines.shipped("say_again")[TELUGU]


async def _forget_every_line() -> None:
    owner_url = Settings().alembic_database_url
    assert owner_url, "ALEMBIC_DATABASE_URL required: the table is append-only"
    engine = create_async_engine(owner_url)
    keys = [
        call_words_store.line_key(line, tag)
        for line in (*voice_lines.LINE_KEYS, *spoken_lines.AGENT_LINE_KEYS)
        for tag in built_language_tags()
    ]
    try:
        async with engine.begin() as conn:
            await _purge_table(conn, "call_word_revisions", "entry_key", keys)
    finally:
        await engine.dispose()
    call_words_store.reset_for_test()


@pytest.fixture(autouse=True)
async def _clean() -> AsyncIterator[None]:
    # Before as well: the first test counts every line, so one saved by hand would show.
    await _forget_every_line()
    yield
    await _forget_every_line()


async def _put(http: AsyncClient, token: str, line: str, language: str, text: object) -> Response:
    return await http.put(
        f"{BASE}/{line}/{language}",
        headers=_auth(token, change_confirmation(line, language)),
        json={"text": text},
    )


def _row(body: dict[str, object], line: str, language: str) -> dict[str, object]:
    groups = body["lines"]
    assert isinstance(groups, list)
    group = next(g for g in groups if g["line"] == line)
    row: dict[str, object] = next(r for r in group["languages"] if r["language"] == language)
    return row


async def test_every_line_says_what_is_heard_and_what_is_waiting() -> None:
    operator, _ = await _make_admin("operator")
    token, _ = await _make_admin()
    async with _client() as http:
        assert (await http.get(BASE, headers=_auth(operator))).status_code == 403
        listed = await http.get(BASE, headers=_auth(token))
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert [g["line"] for g in body["lines"]] == [
        *spoken_lines.AGENT_LINE_KEYS,
        *voice_lines.LINE_KEYS,
    ]
    assert all(g["use"] for g in body["lines"])

    english = _row(body, "trouble", "en-IN")
    assert (english["source"], english["waiting"]) == ("shipped", False)
    telugu = _row(body, "trouble", TELUGU)
    assert (telugu["source"], telugu["waiting"], telugu["offered"]) == ("draft", True, True)
    tamil = _row(body, "trouble", "ta-IN")
    assert (tamil["source"], tamil["said"]) == ("missing", english["said"])
    # Nobody can have an agent in it yet, so it is shown and not asked for.
    assert (tamil["offered"], tamil["waiting"]) == (False, False)
    # The loop's four lines in Telugu and Hindi, and the hand-over in both.
    assert body["waiting"] == 2 * len(voice_lines.LINE_KEYS) + 2


async def test_a_saved_line_is_said_on_the_next_call_and_can_be_undone() -> None:
    token, _ = await _make_admin()
    async with _client() as http:
        saved = await _put(http, token, "trouble", TELUGU, f"  {IN_TELUGU} ")
        assert saved.status_code == 200, saved.text
        row = _row(saved.json(), "trouble", TELUGU)
        assert (row["said"], row["source"], row["waiting"]) == (IN_TELUGU, "written", False)
        again = await _put(http, token, "trouble", TELUGU, IN_TELUGU)
        assert again.status_code == 409

        await call_words_store.refresh_call_words()
        lines = voice_lines.lines_for(TELUGU)
        assert lines["trouble"] == IN_TELUGU
        assert lines["time_up"] == voice_lines.shipped("time_up")[TELUGU]

        reset = await _put(http, token, "trouble", TELUGU, None)
    assert reset.status_code == 200, reset.text
    assert _row(reset.json(), "trouble", TELUGU)["source"] == "draft"
    await call_words_store.refresh_call_words()
    assert voice_lines.lines_for(TELUGU)["trouble"] == voice_lines.shipped("trouble")[TELUGU]


async def test_a_line_a_voice_cannot_read_is_refused_in_plain_words() -> None:
    token, _ = await _make_admin()
    async with _client() as http:
        unconfirmed = await http.put(
            f"{BASE}/trouble/{TELUGU}", headers=_auth(token), json={"text": IN_TELUGU}
        )
        refused = {
            "letters": await _put(http, token, "trouble", TELUGU, "Sorry andi, line lo problem"),
            "mixed": await _put(http, token, "trouble", TELUGU, f"{IN_TELUGU} please"),
            "marks": await _put(http, token, "trouble", "en-IN", "Sorry, **please** wait."),
            "field": await _put(http, token, "trouble", "en-IN", "Sorry {{name}}."),
            "long": await _put(http, token, "trouble", "en-IN", "wait " * 60),
            "empty": await _put(http, token, "trouble", "en-IN", "   "),
        }
        unknown = await _put(http, token, "trouble", "xx-IN", "Sorry.")
        no_line = await _put(http, token, "nothing", TELUGU, IN_TELUGU)
    assert unconfirmed.status_code == 403
    for name, response in refused.items():
        assert response.status_code == 422, (name, response.text)
        assert response.json()["type"].endswith("/voice_line_invalid"), name
    assert "Telugu letters" in refused["letters"].json()["detail"]
    assert unknown.status_code == 404
    assert no_line.status_code in (404, 422)


def test_a_saved_line_is_never_read_as_a_word_list() -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    def revision(key: str, value: object) -> call_words_store.Revision:
        return call_words_store.Revision(1, key, value, None, uuid4(), datetime.now(UTC))

    line = call_words_store.line_key("time_up", TELUGU)
    held = {
        line: revision(line, IN_TELUGU),
        "detection.stalls": revision("detection.stalls", "wait"),
    }
    assert call_words_store.overrides(held) == {"detection.stalls": "wait"}
    assert call_words_store.written_lines(held) == {("time_up", TELUGU): IN_TELUGU}


def test_a_language_is_found_under_another_tag_before_english() -> None:
    assert voice_lines.said("trouble", "te").language == TELUGU
    mine = voice_lines.said("trouble", "ta", written={("trouble", "ta-IN"): "x"})
    assert (mine.text, mine.source) == ("x", "written")
    english = voice_lines.said("trouble", "ml-IN", written={("trouble", "en-IN"): "Mine."})
    assert (english.text, english.language, english.source) == ("Mine.", "en-IN", "missing")


async def test_an_agents_line_reaches_what_is_published_and_republishes() -> None:
    from apps.api.agents import handoff
    from apps.api.agents.service import platform_nudge_phrase

    token, _ = await _make_admin()
    english = handoff.spoken_line_for("en-IN")
    assert handoff.spoken_line_for(TELUGU) == english
    async with _client() as http:
        saved = await _put(http, token, "handover", TELUGU, IN_TELUGU)
        assert saved.status_code == 200, saved.text
        assert _row(saved.json(), "handover", TELUGU)["source"] == "written"
        asked = await _put(http, token, "on_the_line", TELUGU, IN_TELUGU)
        assert asked.status_code == 200, asked.text
    async with untenanted_session() as session:
        reasons = (
            (
                await session.execute(
                    text(
                        "SELECT jsonb_array_elements_text(reasons) FROM live_apply_runs "
                        "WHERE scope = 'platform' AND created_at > now() - interval '5 minutes'"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert {"call_line:handover", "call_line:on_the_line"} <= set(reasons)

    await call_words_store.refresh_call_words()
    assert handoff.spoken_line_for(TELUGU) == IN_TELUGU
    assert platform_nudge_phrase([TELUGU]) == IN_TELUGU
    assert handoff.spoken_line_for("en-IN") == english


@pytest.mark.parametrize(
    "entry",
    ["disclosure.ai", "disclosure.recording", "introduction_salutation"],
)
async def test_no_notice_can_be_changed_here(entry: str) -> None:
    token, _ = await _make_admin()
    async with _client() as http:
        body = (await http.get(BASE, headers=_auth(token))).json()
        refused = await _put(http, token, entry, "en-IN", "Something else.")
    assert entry not in {g["line"] for g in body["lines"]}
    assert refused.status_code in (404, 422)
    # Nor by a row written past the route.
    before = spoken_lines.lines(entry)
    spoken_lines.install({(entry, "en-IN"): "Something else.", (entry, "te"): "x"})
    assert spoken_lines.lines(entry) == before


def test_a_quiet_caller_is_asked_by_the_platform_or_in_english() -> None:
    nothing: dict[tuple[str, str], str] = {}
    on_platform = voice_lines.agent_line(
        "on_the_line", "hi-IN", written=nothing, platform_asks=True
    )
    assert (on_platform.text, on_platform.source) == ("", "platform")
    ours = voice_lines.agent_line("on_the_line", "hi-IN", written=nothing, platform_asks=False)
    assert (ours.text, ours.source) == (spoken_lines.lines("still_on_call")["en-IN"], "missing")
    founders = voice_lines.agent_line("on_the_line", TELUGU, written=nothing, platform_asks=True)
    assert founders.source == "shipped"
