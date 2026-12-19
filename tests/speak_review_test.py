"""Ops > How agents speak, the language review, end to end against the database (D-1137).

FAILS IF: the words agents used on real calls are not asked about first; a decision is lost, or
reaches a caller before the language is published; an undo leaves anything behind, or takes back
somebody else's change; publishing part-way drops a line or an entry; a call count carries words,
counts a caller, or stops the review when it cannot be read; or a paid help runs, or is offered,
without its key.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from apps.api.billing import rates
from apps.api.core.errors import ProblemError
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.crm import assist as crm_assist
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.ops import (
    call_words_store,
    line_review,
    speak_review_routes,
    spoken_style_store,
    spoken_usage,
    voice_lines_routes,
)
from apps.api.ops.spoken_style_routes import publish_confirmation
from apps.api.ops.voice_lines_routes import change_confirmation
from apps.workers import spoken_suggest
from apps.workers.chat import TokenUsage
from apps.workers.extraction import GOOGLE_PROVIDER, PaidTurn, SpentRefusalError
from apps.workers.script_assist import JsonAnswer, UnusableAnswerError
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from tests.api_security_test import _make_tenant
from tests.call_words_console_test import _auth, _client, _make_admin
from tests.model_pricing_test import _purge_table
from tests.voice_comparison_test import (
    MP3,
    OwnKeysEngine,
    _catalogue_row,
    _drop_rows,
    clips,
    selected,
)
from tests.voice_lines_test import _forget_every_line
from whyb_shared import spoken_lines, voice_lines
from whyb_shared.config import Settings
from whyb_shared.spoken_style import default_entries, style_for

__all__ = ["clips"]

TELUGU = "te-IN"
REVIEW = f"/v1/ops/speaking/{TELUGU}/review"
HEAR = f"/v1/ops/speaking/{TELUGU}/hear"
SUGGEST = f"/v1/ops/speaking/{TELUGU}/suggest"
STYLE = f"/v1/ops/spoken-style/{TELUGU}"
SWAPS = [e for e in default_entries(TELUGU) if e.kind == "swap"]
#: A swap late in the file that is not in every agent's instructions, so only use moves it up.
RARE = next(e for e in reversed(SWAPS) if not e.value["in_prompt"] and "(" not in e.value["spoken"])
Item = dict[str, Any]


async def _forget() -> None:
    owner_url = Settings().alembic_database_url
    assert owner_url, "ALEMBIC_DATABASE_URL required: the tables are append-only"
    engine = create_async_engine(owner_url)
    keys = [
        call_words_store.line_review_key(line, TELUGU)
        for line in (*voice_lines.LINE_KEYS, *spoken_lines.AGENT_LINE_KEYS)
    ]
    try:
        async with engine.begin() as conn:
            for table in ("spoken_style_publications", "spoken_style_revisions"):
                await _purge_table(conn, table, "language", [TELUGU])
            await _purge_table(conn, "call_word_revisions", "entry_key", keys)
            await conn.execute(
                text("DELETE FROM live_apply_runs WHERE reasons ? :reason"),
                {"reason": f"spoken_style:{TELUGU}"},
            )
    finally:
        await engine.dispose()
    await _forget_every_line()
    spoken_style_store.reset_for_test()
    await get_redis().delete(f"whyb:spoken-usage:v1:{TELUGU}")


@pytest.fixture(autouse=True)
async def _clean() -> AsyncIterator[None]:
    await _forget()
    yield
    await _forget()


async def _read(http: AsyncClient, token: str) -> dict[str, Any]:
    answer = await http.get(REVIEW, headers=_auth(token))
    assert answer.status_code == 200, answer.text
    return cast(dict[str, Any], answer.json())


async def _decide(http: AsyncClient, token: str, item: Item, action: str, **more: Any) -> Any:
    return await http.post(
        REVIEW,
        headers=_auth(token),
        json={"kind": item["kind"], "key": item["key"], "action": action, **more},
    )


async def _publish(http: AsyncClient, token: str) -> Any:
    return await http.post(
        f"{STYLE}/publish",
        headers=_auth(token, publish_confirmation(TELUGU)),
        json={"reviewer_name": "Umesh"},
    )


def _item(review: dict[str, Any], kind: str, key: str) -> Item:
    return next(i for i in review["items"] if i["kind"] == kind and i["key"] == key)


async def _call(said: list[tuple[str, str]], *, trial: bool = False) -> uuid.UUID:
    """One finished call of a new Telugu account, with these turns."""
    tenant_id, _slug, _token = await _make_tenant()
    agent_id, call_id = uuid.uuid4(), uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO agents (id, tenant_id, name, direction, language_primary, "
                "disclosure_line, ai_disclosure_line, recording_notice_line, "
                "caller_memory_notice_line, created_at, updated_at) VALUES (:id, :t, 'Asha', "
                "'inbound', 'te-IN', 'AI', 'AI', 'Recorded', 'Note', now(), now())"
            ),
            {"id": agent_id, "t": tenant_id},
        )
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "trial_call, voice_settings, created_at, updated_at) VALUES (:id, :t, :a, :e, "
                "'inbound', 'completed', :trial, CAST(:voice AS jsonb), now(), now())"
            ),
            {
                "id": call_id,
                "t": tenant_id,
                "a": agent_id,
                "e": f"speak-{call_id}",
                "trial": trial,
                "voice": json.dumps({"engine_voice": "engine:heard-most"}),
            },
        )
        for idx, (speaker, words) in enumerate(said):
            await session.execute(
                text(
                    "INSERT INTO transcript_turns (id, tenant_id, call_id, idx, speaker, text, "
                    "text_redacted, created_at, updated_at) VALUES (gen_random_uuid(), :t, :c, "
                    ":i, :s, :w, :w, now(), now())"
                ),
                {"t": tenant_id, "c": call_id, "i": idx, "s": speaker, "w": words},
            )
    return tenant_id


# --- the order, and the counts it comes from --------------------------------------------------


async def test_only_ops_manage_may_review_and_an_unknown_language_is_not_found() -> None:
    operator, _ = await _make_admin("operator")
    token, _ = await _make_admin()
    async with _client() as http:
        assert (await http.get(REVIEW, headers=_auth(operator))).status_code == 403
        missing = await http.get("/v1/ops/speaking/xx-XX/review", headers=_auth(token))
    assert missing.status_code == 404


async def test_what_agents_said_on_real_calls_is_asked_about_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Counts are of agents' own words on real calls: not the caller's, not a trial call's, and
    not a word that only appears inside a longer one."""
    formal, spoken = RARE.value["formal"], RARE.value["spoken"]
    quiet = next(e for e in SWAPS if e.key != RARE.key and e.key not in formal)
    ours = [
        await _call([("agent", f"సరే, {formal}."), ("caller", quiet.value["formal"])]),
        await _call([("agent", f"({formal}) {spoken}")]),
        await _call([("agent", quiet.value["formal"])], trial=True),
        await _call([("agent", f"క{quiet.value['formal']}")]),
    ]

    # Only this test's accounts: the suites before it leave more than one read covers.
    async def accounts() -> list[uuid.UUID]:
        return ours

    monkeypatch.setattr(spoken_usage, "live_tenants", accounts)
    token, _ = await _make_admin()
    async with _client() as http:
        review = await _read(http, token)
    used = _item(review, "swap", RARE.key)
    assert used["heard"] == {"calls": 2, "instead": 1}
    assert _item(review, "swap", quiet.key)["heard"]["calls"] == 0
    assert review["calls_read"] == 3 and review["calls_days"] == 30
    counts = [(i["heard"] or {"calls": 0, "instead": 0}) for i in review["items"]]
    totals = [c["calls"] + c["instead"] for c in counts]
    assert totals == sorted(totals, reverse=True)
    # Nothing said on a call is in the answer, only the platform's own words.
    assert f"సరే, {formal}" not in json.dumps(review, ensure_ascii=False)


async def test_with_no_calls_it_goes_by_what_every_caller_hears(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def nobody() -> list[uuid.UUID]:
        return []

    monkeypatch.setattr(spoken_usage, "live_tenants", nobody)
    token, _ = await _make_admin()
    async with _client() as http:
        review = await _read(http, token)
    assert review["calls_read"] == 0
    kinds = [i["kind"] for i in review["items"]]
    order = ["line", "opening", "filler", "swap", "register", "example", "number_rule"]
    assert list(dict.fromkeys(kinds)) == [*order, "punctuation"]
    swaps = [i["value"]["in_prompt"] for i in review["items"] if i["kind"] == "swap"]
    assert swaps == sorted(swaps, reverse=True) and any(swaps)
    assert review["progress"] == {
        "total": len(kinds),
        "left": len(kinds),
        "kept": 0,
        "changed": 0,
        "removed": 0,
    }


async def test_counts_that_cannot_be_read_never_stop_the_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def down() -> list[uuid.UUID]:
        raise ConnectionError("no database")

    monkeypatch.setattr(spoken_usage, "live_tenants", down)
    token, _ = await _make_admin()
    async with _client() as http:
        review = await _read(http, token)
    assert review["calls_read"] is None
    assert all(i["heard"] is None for i in review["items"])


async def test_the_read_is_bounded_and_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[int] = []

    async def account(_tenant: uuid.UUID, **asked: Any) -> spoken_usage.Usage:
        reads.append(asked["cap"])
        return spoken_usage.Usage(calls=asked["cap"], said={"x": 1})

    async def many() -> list[uuid.UUID]:
        return [uuid.uuid4() for _ in range(500)]

    monkeypatch.setattr(spoken_usage, "live_tenants", many)
    monkeypatch.setattr(spoken_usage, "_read_account", account)
    usage = await spoken_usage.language_usage(TELUGU, ["x"])
    assert usage is not None and usage.calls == spoken_usage.MAX_CALLS
    assert set(reads) == {spoken_usage.MIN_PER_ACCOUNT}
    asked = len(reads)
    assert await spoken_usage.language_usage(TELUGU, ["x"]) == usage
    assert len(reads) == asked, "the kept counts were read again"
    await spoken_usage.language_usage(TELUGU, ["x", "y"])
    assert len(reads) > asked, "a phrase nobody counted was answered from what was kept"


def test_a_phrase_is_matched_without_marks_and_never_by_an_instruction() -> None:
    assert spoken_usage.phrase("(leave it out)") is None
    assert spoken_usage.phrase("?") is None
    assert spoken_usage.phrase("Hello {name}, welcome to {business}!") == "welcome to"


# --- deciding, undoing, publishing part-way ---------------------------------------------------


async def test_a_review_waits_undoes_resumes_and_publishes_part_way() -> None:
    token, admin_id = await _make_admin()
    async with _client() as http:
        start = await _read(http, token)
        total = start["progress"]["total"]
        kept, changed, removed = [
            i for i in start["items"] if i["kind"] == "swap" and "(" not in i["value"]["spoken"]
        ][:3]
        line = _item(start, "line", "trouble")
        assert (line["source"], line["can_remove"]) == ("draft", False)
        assert line["said_when"]

        assert (await _decide(http, token, kept, "keep")).status_code == 200
        new = {**changed["value"], "spoken": "okay అండి"}
        answer = await _decide(http, token, changed, "change", value=new)
        assert answer.json()["item"]["value"]["spoken"] == "okay అండి"
        assert answer.json()["item"]["before"] == changed["value"]
        gone = await _decide(http, token, removed, "remove")
        assert gone.json()["item"]["status"] == "retired"
        spoken = voice_lines.shipped("say_again")[TELUGU]
        said = await _decide(http, token, line, "change", value={"text": f" {spoken} "})
        assert said.status_code == 200, said.text
        assert said.json()["item"]["value"]["text"] == spoken
        assert said.json()["progress"] == {
            "total": total,
            "left": total - 4,
            "kept": 1,
            "changed": 2,
            "removed": 1,
        }

        # The last one is taken back, and what it was before is what is left.
        revision = gone.json()["item"]["revision"]
        undone = await _decide(http, token, removed, "undo", revision=revision)
        assert undone.status_code == 200, undone.text
        assert undone.json()["item"]["status"] == "needs_review"
        assert undone.json()["item"]["value"] == removed["value"]
        assert undone.json()["progress"]["removed"] == 0
        stale = await _decide(http, token, removed, "undo", revision=revision)
        assert stale.status_code == 409

        # Leaving and coming back: the same decisions, the same count.
        again = await _read(http, token)
        assert again["progress"]["left"] == total - 3
        assert _item(again, "swap", kept["key"])["status"] == "approved"
        listed = (await http.get(STYLE, headers=_auth(token))).json()
        assert (listed["review_left"], listed["unpublished_changes"]) == (total - 3, 3)

        # Nothing has reached a caller.
        await spoken_style_store.refresh_spoken_style()
        await call_words_store.refresh_call_words()
        assert style_for(TELUGU).word_swaps == tuple(  # type: ignore[union-attr]
            (e.value["formal"], e.value["spoken"]) for e in SWAPS
        )
        assert voice_lines.said("trouble", TELUGU).source == "draft"

        published = await _publish(http, token)
        assert published.status_code == 200, published.text
        assert published.json()["unpublished_changes"] == 0
        assert published.json()["review"] == "needs_native_review"
        assert (await _publish(http, token)).status_code == 409
        after = await _read(http, token)

    assert after["progress"] == {
        "total": total,
        "left": total - 3,
        "kept": 0,
        "changed": 0,
        "removed": 0,
    }
    assert _item(after, "line", "trouble")["source"] == "written"
    await spoken_style_store.refresh_spoken_style()
    await call_words_store.refresh_call_words()
    swaps = dict(style_for(TELUGU).word_swaps)  # type: ignore[union-attr]
    assert swaps[changed["key"]] == "okay అండి"
    assert voice_lines.said("trouble", TELUGU).text == spoken
    async with untenanted_session() as session:
        actions = (
            (
                await session.execute(
                    text("SELECT action FROM audit_log WHERE actor_id = :a"), {"a": admin_id}
                )
            )
            .scalars()
            .all()
        )
    assert {
        "platform.spoken_style_approve",
        "platform.spoken_style_edit",
        "platform.spoken_style_retire",
        "platform.spoken_style_undo",
        "platform.voice_line_review_change",
        "platform.spoken_style_published",
    } <= set(actions)


async def test_undo_goes_back_to_the_decision_before_it() -> None:
    token, _ = await _make_admin()
    async with _client() as http:
        review = await _read(http, token)
        filler = next(i for i in review["items"] if i["kind"] == "filler")
        opening = next(i for i in review["items"] if i["kind"] == "opening")
        await _decide(http, token, filler, "keep")
        value = {"text": "okay", "use": "A short yes."}
        changed = await _decide(http, token, filler, "change", value=value)
        revision = changed.json()["item"]["revision"]
        back = await _decide(http, token, filler, "undo", revision=revision)
        untouched = await _decide(http, token, opening, "undo", revision=None)
    assert back.json()["item"]["status"] == "approved"
    assert back.json()["item"]["value"]["text"] == filler["value"]["text"]
    assert untouched.status_code == 409


async def test_a_line_kept_is_saved_only_when_it_was_a_draft() -> None:
    """A machine's draft he keeps becomes his words; a line that is already settled stays with
    the file, so a later correction of ours still reaches callers."""
    token, _ = await _make_admin()
    keys = ("say_again", "handover", "still_there")
    async with _client() as http:
        review = await _read(http, token)
        assert [_item(review, "line", k)["source"] for k in keys] == ["draft", "missing", "shipped"]
        for key in keys:
            kept = await _decide(http, token, {"kind": "line", "key": key}, "keep")
            assert kept.json()["item"]["status"] == "approved", kept.text
        assert kept.json()["progress"]["kept"] == 1
        assert (await _publish(http, token)).status_code == 200
        after = await _read(http, token)
    assert [_item(after, "line", k)["source"] for k in keys] == ["written", "missing", "shipped"]
    assert {_item(after, "line", k)["status"] for k in keys} == {"approved"}


async def test_a_line_saved_on_its_own_wins_over_an_older_decision() -> None:
    token, _ = await _make_admin()
    line = {"kind": "line", "key": "trouble"}
    other = {key: {"text": voice_lines.shipped(key)[TELUGU]} for key in voice_lines.LINE_KEYS}
    async with _client() as http:
        first = await _decide(http, token, line, "change", value=other["say_again"])
        assert first.json()["progress"]["changed"] == 1
        saved = await http.put(
            f"/v1/ops/voice-lines/trouble/{TELUGU}",
            headers=_auth(token, change_confirmation("trouble", TELUGU)),
            json=other["time_up"],
        )
        assert saved.status_code == 200, saved.text
        now = await _read(http, token)
        assert _item(now, "line", "trouble")["value"]["text"] == other["time_up"]["text"]
        assert now["progress"]["changed"] == 0

        # A decision after the save waits again; undoing it returns to the saved line, not to
        # the decision the save replaced.
        second = await _decide(http, token, line, "change", value=other["cannot_share"])
        revision = second.json()["item"]["revision"]
        back = await _decide(http, token, line, "undo", revision=revision)
        assert back.json()["item"]["value"]["text"] == other["time_up"]["text"]
        assert back.json()["progress"]["changed"] == 0


async def test_undoing_a_change_to_a_line_leaves_the_keep_before_it() -> None:
    token, _ = await _make_admin()
    async with _client() as http:
        line = _item(await _read(http, token), "line", "trouble")
        kept = (await _decide(http, token, line, "keep")).json()["item"]
        words = {"text": voice_lines.shipped("say_again")[TELUGU]}
        changed = (await _decide(http, token, line, "change", value=words)).json()["item"]
        back = (await _decide(http, token, line, "undo", revision=changed["revision"])).json()
        assert back["item"]["status"] == "approved"
        assert back["item"]["value"] == line["value"]
        gone = await _decide(http, token, line, "undo", revision=kept["revision"])
        assert gone.status_code == 409


@pytest.mark.parametrize(
    ("action", "value"),
    [("remove", None), ("change", None), ("change", {"text": "Please hold on."})],
)
async def test_a_line_a_caller_could_not_hear_is_refused(action: str, value: object) -> None:
    token, _ = await _make_admin()
    async with _client() as http:
        refused = await _decide(
            http, token, {"kind": "line", "key": "trouble"}, action, value=value
        )
        unknown = await _decide(http, token, {"kind": "line", "key": "consent"}, "keep")
        nothing = await _decide(http, token, {"kind": "swap", "key": "nope"}, "keep")
    assert refused.status_code == 422, refused.text
    assert (unknown.status_code, nothing.status_code) == (404, 404)


async def test_decisions_that_wait_are_never_installed() -> None:
    """The waiting words share a table with the word lists and the saved lines, and neither
    reads them."""
    token, _ = await _make_admin()
    async with _client() as http:
        await _decide(http, token, {"kind": "line", "key": "trouble"}, "keep")
    async with untenanted_session() as session:
        revisions = await call_words_store.latest(session)
    key = call_words_store.line_review_key("trouble", TELUGU)
    assert key in revisions
    assert key not in call_words_store.overrides(revisions)
    assert ("trouble", TELUGU) not in call_words_store.written_lines(revisions)


def test_a_line_the_platform_asks_in_its_own_words_is_not_asked_about(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = voice_lines_routes.line_row

    def asked(line: Any, row: Any, revisions: Any, offered: bool) -> Any:
        return real(line, row, revisions, offered).model_copy(update={"source": "platform"})

    monkeypatch.setattr(line_review, "line_row", asked)
    assert line_review.line_items({}, TELUGU) == []


# --- hear and suggest -------------------------------------------------------------------------


@pytest.fixture
async def voices() -> AsyncIterator[list[str]]:
    vendors = [f"speak{uuid.uuid4().hex[:8]}" for _ in range(2)]
    ids = [await _catalogue_row("byok", "cartesia", v, f"Voice {i}") for i, v in enumerate(vendors)]
    yield vendors
    await _drop_rows(ids)


async def test_a_line_is_heard_once_paid_once(clips: dict[str, bytes], voices: list[str]) -> None:
    token, _ = await _make_admin()
    body = {"text": "నమస్కారం, {business} నుంచి {name}."}
    engine = OwnKeysEngine()
    with selected(engine):
        async with _client() as http:
            offer = (await _read(http, token))["hear"]
            assert offer["voice"] and Decimal(offer["inr_per_character"]) > 0
            first = await http.post(HEAR, headers=_auth(token), json=body)
            again = await http.post(HEAR, headers=_auth(token), json=body)
            long = await http.post(HEAR, headers=_auth(token), json={"text": "క" * 201})
    assert first.status_code == 200, first.text
    assert first.content == again.content == MP3
    assert first.headers["content-type"] == "audio/mpeg"
    assert long.status_code == 422
    assert len(engine.preview_lines) == 1
    heard, language = engine.preview_lines[0]
    assert heard is not None and "{" not in heard and language == TELUGU


async def test_a_clip_no_browser_plays_is_refused_and_not_kept(
    clips: dict[str, bytes], voices: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    token, _ = await _make_admin()
    monkeypatch.setattr(speak_review_routes, "sniff_preview_type", lambda _data: None)
    with selected(OwnKeysEngine()):
        async with _client() as http:
            refused = await http.post(HEAR, headers=_auth(token), json={"text": "సరే"})
    assert refused.status_code == 422 and clips == {}


class _NoKey(OwnKeysEngine):
    async def own_key_state(self) -> Any:
        state = await super().own_key_state()
        return state.model_copy(update={"complete": False, "using": "none"})


async def test_hear_is_not_offered_without_a_voice_key(
    voices: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    token, _ = await _make_admin()
    monkeypatch.setattr(get_settings(), "sarvam_voice_api_key", None)
    async with _client() as http:
        assert (await _read(http, token))["hear"] is None  # the fake engine hosts no voices
        with selected(_NoKey()):
            assert (await _read(http, token))["hear"] is None
            refused = await http.post(HEAR, headers=_auth(token), json={"text": "సరే"})
    assert refused.status_code == 422, refused.text


def test_the_price_shown_is_the_providers_own() -> None:
    def price(vendor_id: str) -> Decimal:
        row = SimpleNamespace(source="engine", vendor_id=vendor_id)
        return speak_review_routes._inr_per_character(cast(Any, row))

    assert price("sarvam-v3-priya") == Decimal("0.003")
    assert price("sarvam-v4-priya") == Decimal("0.002")
    assert price("gnani-v3-lakshmi") == Decimal("0.0018")
    # A model we have no price for is shown at the dearest one, never a low one.
    assert price("somebody-else") == Decimal("0.003")


_GEMINI = SimpleNamespace(
    provider=GOOGLE_PROVIDER, available=True, disclosure=None, fallback_reason=None
)
_MODEL = "gemini-3.1-flash-lite"


@pytest.fixture
def paid(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Gemini set up and priced; what the platform ledger is asked to record is returned."""
    monkeypatch.setattr(get_settings(), "gemini_api_key", "g-test")
    monkeypatch.setattr(speak_review_routes, "dashboard_gemini_model", lambda: _MODEL)
    price = {"in": Decimal("0.025"), "out": Decimal("0.15")}
    monkeypatch.setattr(rates, "llm_inr_per_ktok", lambda _model: price)
    monkeypatch.setattr(
        spoken_suggest, "google_assist_leg", lambda: SimpleNamespace(serves_dashboard=True)
    )
    rows: list[dict[str, Any]] = []

    async def meter(_session: Any, **kwargs: Any) -> Any:
        rows.append(kwargs)
        return SimpleNamespace(cost_inr=Decimal("0.019"))

    monkeypatch.setattr(crm_assist, "meter_platform_assist", meter)
    return rows


def _answers(monkeypatch: pytest.MonkeyPatch, offered: list[str]) -> list[str]:
    asked: list[str] = []

    async def answer(description: str, _instruction: str, **kwargs: Any) -> Any:
        assert kwargs["gemini_only"] is True and kwargs["task"] == "spoken_suggest"
        asked.append(description)
        return JsonAnswer(
            value=kwargs["parse"]({"suggestions": offered}),
            capability=cast(Any, _GEMINI),
            usage=TokenUsage(400, 60),
            model=_MODEL,
        )

    monkeypatch.setattr(spoken_suggest, "ask_json", answer)
    return asked


async def test_suggestions_are_offers_metered_to_us_and_never_saved(
    paid: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    good = ["thank you అండి", "థాంక్యూ అండి", "ok"]
    asked = _answers(monkeypatch, [good[0], good[0], "x" * 400, " ", good[1], good[2], "fine"])
    token, _ = await _make_admin()
    async with _client() as http:
        before = await _read(http, token)
        assert Decimal(before["suggest"]["about_inr"]) > 0
        swap = {"kind": "swap", "key": SWAPS[0].key}
        got = await http.post(SUGGEST, headers=_auth(token), json=swap)
        rule = await http.post(
            SUGGEST, headers=_auth(token), json={"kind": "register", "key": "line"}
        )
        after = await _read(http, token)
    assert got.status_code == 200, got.text
    assert got.json() == {"suggestions": good, "cost_inr": "0.019"}
    assert len(asked) == 1 and SWAPS[0].key in asked[0]
    assert [(p["feature"], p["model"]) for p in paid] == [("spoken_suggest", _MODEL)]
    assert rule.status_code == 422
    assert after["items"] == before["items"]


async def test_only_words_that_could_be_saved_are_offered(
    paid: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    fine = voice_lines.shipped("say_again")[TELUGU]
    asked = _answers(monkeypatch, [fine, "Please hold.", f"{fine} {{business}}"])
    filler = next(e for e in default_entries(TELUGU) if e.kind == "filler")
    token, _ = await _make_admin()
    got: dict[str, list[str]] = {}
    async with _client() as http:
        for kind, key in (("line", "handover"), ("opening", "inbound"), ("filler", filler.key)):
            answer = await http.post(SUGGEST, headers=_auth(token), json={"kind": kind, "key": key})
            assert answer.status_code == 200, answer.text
            got[kind] = answer.json()["suggestions"]
    # A fixed line has to be in Telugu letters throughout.
    assert got["line"] == [fine]
    # The opening says the business's name, so a wording that lost it is not offered.
    assert got["opening"] == [f"{fine} {{business}}"]
    assert all("When it is said:" in one for one in asked) and len(paid) == 3


async def test_a_refusal_after_a_paid_answer_is_still_paid_for(
    paid: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise SpentRefusalError(
            ProblemError(kind="dependency", code="assist_unavailable", title="No", detail="No."),
            [PaidTurn(TokenUsage(10, 5), cast(Any, _GEMINI), "m")],
        )

    monkeypatch.setattr(spoken_suggest, "ask_json", refuse)
    token, _ = await _make_admin()
    async with _client() as http:
        refused = await http.post(
            SUGGEST, headers=_auth(token), json={"kind": "swap", "key": SWAPS[0].key}
        )
    assert refused.status_code >= 500 and [p["model"] for p in paid] == ["m"]


async def test_suggest_is_not_offered_without_its_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "gemini_api_key", None)
    token, _ = await _make_admin()
    async with _client() as http:
        assert (await _read(http, token))["suggest"] is None
        refused = await http.post(
            SUGGEST, headers=_auth(token), json={"kind": "swap", "key": SWAPS[0].key}
        )
    assert refused.status_code == 422, refused.text


def test_an_answer_in_another_shape_is_sent_back() -> None:
    with pytest.raises(UnusableAnswerError):
        spoken_suggest.parse_suggestions({"suggestions": "one"}, words="a", problem=lambda _s: None)
