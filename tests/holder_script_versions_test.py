"""An Inbound line's and a campaign's script: saves carry the version they edited, and a move to
another agent keeps the script the holder owns (D-992).

1. A save from an editor opened before another save landed (a person's, or one of Pip's passes)
   is refused 409 `script_changed_elsewhere` and the newer script stays; the editor holding the
   current version saves.
2. A move to an agent whose calls are held in another language than the script's is refused
   422; a move in the same language keeps the body, makes the openings and the notice writer's
   record name the new agent, keeps that as a script version, and asks the notice weave.

Every organisation is minted here; the engine is the fake and the put-live is replaced at its
seam where a test judges only the save.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents import lifecycle
from apps.api.agents.opening_notices import HOLDER_WEAVE_JOB
from apps.api.campaigns import agent_move, workspace, workspace_routes
from apps.api.campaigns.script_history import SCRIPT_CHANGED_ELSEWHERE
from apps.api.db.session import tenant_session
from apps.api.inbound import lines
from apps.api.inbound import routes as line_routes
from apps.api.main import app
from calevate_shared.call_script import CallScript
from calevate_shared.opening_notices import OpeningNotices
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.a2p_declaration_test import _org_headers
from tests.script_heal_2026_11_24_test import PLAIN, _account, _campaign, _line, _script

pytestmark = pytest.mark.rls

OWNERS_LINE = "Open the app store, search for Rytu Khata and press Install."
NAMED = "Hello, this is Asha from Sunrise Homes, an AI assistant. How can I help you today?"
WOVEN_AI = "an AI assistant"


async def line_version(tenant_id: UUID, line_id: UUID) -> int:
    """The `version` a line's script editor opens and sends back."""
    async with tenant_session(tenant_id) as session:
        return (await lines.read_line(session, line_id)).version


async def campaign_digest(tenant_id: UUID, campaign_id: UUID) -> str:
    """The `script_digest` a campaign's script editor opens and sends back."""
    async with tenant_session(tenant_id) as session:
        return str(
            (
                await session.execute(
                    text(f"SELECT {workspace.SCRIPT_DIGEST_SQL} FROM campaigns WHERE id = :c"),
                    {"c": campaign_id},
                )
            ).scalar_one()
        )


async def _http(tenant_id: UUID, method: str, path: str, body: Any = None) -> Any:
    headers = await _org_headers(tenant_id)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        return await http.request(method, path, headers=headers, json=body)


def _code(response: Any) -> str:
    return str(response.json()["type"]).rsplit("/", 1)[-1]


async def _stored(tenant_id: UUID, table: str, holder_id: UUID) -> CallScript:
    async with tenant_session(tenant_id) as session:
        raw = (
            await session.execute(
                text(f"SELECT script FROM {table} WHERE id = :h"), {"h": holder_id}
            )
        ).scalar_one()
    return CallScript.model_validate(raw)


async def _named_account(prefix: str) -> tuple[UUID, UUID]:
    """An English account whose agent is called Asha, as the openings below name her."""
    tenant_id, agent_id = await _account(prefix)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET name = 'Asha', language_primary = 'en-IN' WHERE id = :a"),
            {"a": agent_id},
        )
        # The AI notice on, so an opening that does not say it in its own words is the
        # weave's to rewrite.
        await session.execute(
            text("UPDATE organizations SET notice_ai_enabled = true WHERE id = :t"),
            {"t": tenant_id},
        )
    return tenant_id, agent_id


async def _agent(tenant_id: UUID, name: str, language: str) -> UUID:
    async with tenant_session(tenant_id) as session:
        return await lifecycle.create_agent(
            session, tenant_id=tenant_id, name=name, direction="both", language_primary=language
        )


def _named_script(*, woven: bool) -> CallScript:
    script = _script(PLAIN).model_copy(update={"opening_line": NAMED})
    if not woven:
        return script
    return script.model_copy(
        update={"opening_notices": OpeningNotices(line=NAMED, ai=WOVEN_AI, kept_own="")}
    )


async def _weave_queued(tenant_id: UUID, kind: str, holder_id: UUID) -> bool:
    async with tenant_session(tenant_id) as session:
        found = (
            await session.execute(
                text(
                    "SELECT count(*) FROM outbox_messages WHERE job = :job "
                    "AND payload->>'holder_id' = :h AND payload->>'kind' = :k"
                ),
                {"job": HOLDER_WEAVE_JOB, "h": str(holder_id), "k": kind},
            )
        ).scalar_one()
    return int(found) > 0


@pytest.fixture
def _line_put_live(monkeypatch: pytest.MonkeyPatch) -> list[UUID]:
    """The line's put-live, recorded instead of published: only the save is judged here."""
    put_live: list[UUID] = []

    async def put_line_live(*, tenant_id: UUID, line_id: UUID, **_kwargs: Any) -> str:
        put_live.append(line_id)
        return "ref"

    monkeypatch.setattr(line_routes, "put_line_live", put_line_live)
    return put_live


# --- 1. A save carries the version it edited -----------------------------------------------


async def test_a_line_save_from_a_stale_editor_is_refused_and_the_newer_script_stays(
    _line_put_live: list[UUID],
) -> None:
    """FAILS IF: a line's save opened before Pip's pass writes over that pass, or a save from
    the current version is refused."""
    tenant_id, agent_id = await _account("cas-line")
    line_id = await _line(tenant_id, agent_id, _script(PLAIN))
    opened = await line_version(tenant_id, line_id)
    async with tenant_session(tenant_id) as session:
        await lines.save_script(session, line_id, _script(f"{PLAIN} Now."), author="pip_repair")
    path = f"/v1/inbound-lines/{line_id}/script"
    mine = _script(OWNERS_LINE).model_dump(mode="json")

    stale = await _http(tenant_id, "PUT", path, {"script": mine, "expected_version": opened})

    assert stale.status_code == 409, stale.text
    assert _code(stale) == SCRIPT_CHANGED_ELSEWHERE
    assert "Reload" in stale.json()["remediation"]
    assert (await _stored(tenant_id, "inbound_lines", line_id)).stages[0].sounds_like == (
        f"{PLAIN} Now."
    )
    assert _line_put_live == []

    current = await line_version(tenant_id, line_id)
    fresh = await _http(tenant_id, "PUT", path, {"script": mine, "expected_version": current})

    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["version"] == current + 1
    assert (await _stored(tenant_id, "inbound_lines", line_id)).stages[0].sounds_like == (
        OWNERS_LINE
    )


async def test_a_line_save_must_say_which_version_it_edited() -> None:
    """FAILS IF: a save with no version is taken as last-write-wins."""
    tenant_id, agent_id = await _account("cas-none")
    line_id = await _line(tenant_id, agent_id, _script(PLAIN))
    refused = await _http(
        tenant_id,
        "PUT",
        f"/v1/inbound-lines/{line_id}/script",
        {"script": _script(OWNERS_LINE).model_dump(mode="json")},
    )
    assert refused.status_code == 422, refused.text
    assert (await _stored(tenant_id, "inbound_lines", line_id)).stages[0].sounds_like == PLAIN


async def test_a_campaign_save_from_a_stale_editor_is_refused_and_the_newer_script_stays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: a campaign's save opened before another save writes over it, the workspace
    does not give the digest a save sends back, or a save from the current one is refused."""
    tenant_id, agent_id = await _account("cas-campaign")
    campaign_id = await _campaign(tenant_id, agent_id, _script(PLAIN))

    async def holds(*_args: Any) -> bool:
        return False

    monkeypatch.setattr(workspace_routes.workspace, "holds_engine_agent", holds)
    path = f"/v1/campaigns/{campaign_id}"
    opened = (await _http(tenant_id, "GET", f"{path}/workspace")).json()["script_digest"]
    async with tenant_session(tenant_id) as session:
        await workspace.save_script(
            session, campaign_id, _script(f"{PLAIN} Now."), author="pip_outcomes"
        )
    mine = _script(OWNERS_LINE).model_dump(mode="json")

    stale = await _http(
        tenant_id, "PUT", f"{path}/script", {"script": mine, "expected_digest": opened}
    )

    assert stale.status_code == 409, stale.text
    assert _code(stale) == SCRIPT_CHANGED_ELSEWHERE
    assert (await _stored(tenant_id, "campaigns", campaign_id)).stages[0].sounds_like == (
        f"{PLAIN} Now."
    )

    current = (await _http(tenant_id, "GET", f"{path}/workspace")).json()["script_digest"]
    assert current != opened
    fresh = await _http(
        tenant_id, "PUT", f"{path}/script", {"script": mine, "expected_digest": current}
    )

    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["script_digest"] == await campaign_digest(tenant_id, campaign_id)
    assert fresh.json()["script_digest"] != current
    assert (await _stored(tenant_id, "campaigns", campaign_id)).stages[0].sounds_like == (
        OWNERS_LINE
    )


# --- 2. A move to another agent --------------------------------------------------------------


def test_a_name_is_replaced_only_where_it_is_a_whole_word() -> None:
    """FAILS IF: a name inside a longer word is replaced, or a Telugu name ending on a vowel
    sign is missed (Python's `\\b` treats the sign as a word break)."""
    assert agent_move.renamed("Hi, Asha here.", old="Asha", new="Meera") == "Hi, Meera here."
    assert agent_move.renamed("Ashalatha calls", old="Asha", new="Meera") == "Ashalatha calls"
    assert agent_move.renamed("నేను రవి, మీ సహాయకుడిని", old="రవి", new="సీత") == ("నేను సీత, మీ సహాయకుడిని")
    assert agent_move.renamed("రవికిరణ్ మాట్లాడుతున్నాను", old="రవి", new="సీత") == ("రవికిరణ్ మాట్లాడుతున్నాను")


async def test_a_line_is_not_moved_to_an_agent_who_does_not_speak_its_script() -> None:
    """FAILS IF: a line with an English script moves to an agent whose calls are in Telugu."""
    tenant_id, agent_id = await _named_account("move-lang")
    other = await _agent(tenant_id, "Ravi", "te-IN")
    line_id = await _line(tenant_id, agent_id, _named_script(woven=False))

    refused = await _http(
        tenant_id, "PATCH", f"/v1/inbound-lines/{line_id}", {"agent_id": str(other)}
    )

    assert refused.status_code == 422, refused.text
    assert _code(refused) == agent_move.LANGUAGE_UNSPOKEN
    assert "English" in refused.json()["detail"] and "Telugu" in refused.json()["detail"]
    async with tenant_session(tenant_id) as session:
        line = await lines.read_line(session, line_id)
    assert line.agent_id == agent_id
    assert line.script is not None and line.script.opening_line == NAMED


async def test_a_line_with_no_script_moves_to_any_agent() -> None:
    tenant_id, agent_id = await _named_account("move-empty")
    other = await _agent(tenant_id, "Ravi", "te-IN")
    async with tenant_session(tenant_id) as session:
        line_id = await lines.create_line(
            session, tenant_id=tenant_id, agent_id=agent_id, created_by=None
        )
    moved = await _http(
        tenant_id, "PATCH", f"/v1/inbound-lines/{line_id}", {"agent_id": str(other)}
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["agent_id"] == str(other)


async def test_a_line_moved_in_its_language_keeps_its_script_and_its_opening_names_the_new_agent(
    _line_put_live: list[UUID],
) -> None:
    """FAILS IF: the move drops or rewrites the script body, leaves the opening introducing the
    old agent, leaves the notice record on the old line (so its woven notice stops counting),
    or keeps no version of it."""
    tenant_id, agent_id = await _named_account("move-same")
    other = await _agent(tenant_id, "Meera", "en-IN")
    line_id = await _line(tenant_id, agent_id, _named_script(woven=True))
    before = await line_version(tenant_id, line_id)

    moved = await _http(
        tenant_id, "PATCH", f"/v1/inbound-lines/{line_id}", {"agent_id": str(other)}
    )

    assert moved.status_code == 200, moved.text
    body = moved.json()
    assert (body["agent_id"], body["agent_name"]) == (str(other), "Meera")
    assert body["version"] == before + 1
    stored = await _stored(tenant_id, "inbound_lines", line_id)
    renamed = NAMED.replace("Asha", "Meera")
    assert stored.opening_line == renamed
    assert stored.stages == _named_script(woven=True).stages
    assert stored.opening_notices.line == renamed
    assert stored.opening_notices.ai == WOVEN_AI
    async with tenant_session(tenant_id) as session:
        newest = (
            await session.execute(
                text(
                    "SELECT author, reason FROM script_versions WHERE inbound_line_id = :l "
                    "ORDER BY created_at DESC, id DESC LIMIT 1"
                ),
                {"l": line_id},
            )
        ).one()
    assert newest.author == "owner" and "Meera" in newest.reason


async def test_a_move_leaves_the_business_name_alone_when_it_holds_the_old_agents_name(
    _line_put_live: list[UUID],
) -> None:
    """FAILS IF: the move renames the business where its name holds the old agent's ("Asha
    Homes" said as "Meera Homes") rather than only the agent."""
    tenant_id, agent_id = await _named_account("move-business")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET name = 'Asha Homes' WHERE id = :t"), {"t": tenant_id}
        )
    other = await _agent(tenant_id, "Meera", "en-IN")
    opening = "Hello, this is Asha from Asha Homes. How can I help you today?"
    script = _script(PLAIN).model_copy(update={"opening_line": opening})
    line_id = await _line(tenant_id, agent_id, script)

    moved = await _http(
        tenant_id, "PATCH", f"/v1/inbound-lines/{line_id}", {"agent_id": str(other)}
    )

    assert moved.status_code == 200, moved.text
    stored = await _stored(tenant_id, "inbound_lines", line_id)
    assert stored.opening_line == "Hello, this is Meera from Asha Homes. How can I help you today?"


def test_a_name_inside_a_kept_name_is_not_replaced() -> None:
    assert agent_move.renamed(
        "Asha Homes: Asha speaking, from Asha Homes.",
        old="Asha",
        new="Meera",
        keep=("Asha Homes",),
    ) == ("Asha Homes: Meera speaking, from Asha Homes.")
    assert agent_move.renamed("Hi, Asha here.", old="Asha", new="Meera", keep=("",)) == (
        "Hi, Meera here."
    )


async def test_a_moved_lines_opening_that_does_not_say_the_notices_is_given_to_the_weave() -> None:
    """FAILS IF: a move leaves an opening that says no notice in its own words for the stored
    sentences alone, without asking the notice writer (D-971)."""
    tenant_id, agent_id = await _named_account("move-weave")
    other = await _agent(tenant_id, "Meera", "en-IN")
    line_id = await _line(tenant_id, agent_id, _named_script(woven=False))
    assert not await _weave_queued(tenant_id, "line", line_id)

    moved = await _http(
        tenant_id, "PATCH", f"/v1/inbound-lines/{line_id}", {"agent_id": str(other)}
    )

    assert moved.status_code == 200, moved.text
    assert await _weave_queued(tenant_id, "line", line_id)


SECOND = "Hello, this is Asha with a quick question."
LONG_AGO = datetime(2026, 11, 1, 9, tzinfo=UTC)


async def _under_test(tenant_id: UUID, campaign_id: UUID) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE campaigns SET opening_b = :b, opening_test_started_at = :at WHERE id = :c"
            ),
            {"b": SECOND, "at": LONG_AGO, "c": campaign_id},
        )


async def _second_opening(tenant_id: UUID, campaign_id: UUID) -> Any:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT opening_b, opening_test_started_at FROM campaigns WHERE id = :c"),
                {"c": campaign_id},
            )
        ).one()
    return tuple(row)


async def test_a_campaign_moves_only_to_an_agent_who_holds_its_calls_in_its_language() -> None:
    """FAILS IF: a campaign's English script moves to a Telugu agent, a campaign whose own
    language is set is refused although that language is laid over any agent, or the move
    leaves the opening introducing the old agent."""
    tenant_id, agent_id = await _named_account("move-campaign")
    telugu = await _agent(tenant_id, "Ravi", "te-IN")
    english = await _agent(tenant_id, "Meera", "en-IN")
    campaign_id = await _campaign(tenant_id, agent_id, _named_script(woven=False))
    path = f"/v1/campaigns/{campaign_id}"

    refused = await _http(tenant_id, "PATCH", path, {"agent_id": str(telugu)})

    assert refused.status_code == 422, refused.text
    assert _code(refused) == agent_move.LANGUAGE_UNSPOKEN
    assert "this campaign's language" in refused.json()["remediation"]

    await _under_test(tenant_id, campaign_id)
    moved = await _http(tenant_id, "PATCH", path, {"agent_id": str(english)})

    assert moved.status_code == 204, moved.text
    stored = await _stored(tenant_id, "campaigns", campaign_id)
    assert stored.opening_line == NAMED.replace("Asha", "Meera")
    second, started = await _second_opening(tenant_id, campaign_id)
    assert second == SECOND.replace("Asha", "Meera"), "half the list hears the second opening"
    assert started > LONG_AGO, "calls in the old voice do not decide for the new one"
    assert await _weave_queued(tenant_id, "campaign", campaign_id)

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE campaigns SET settings_overrides = "
                'CAST(\'{"language_primary": "en-IN"}\' AS jsonb) WHERE id = :c'
            ),
            {"c": campaign_id},
        )
    overridden = await _http(tenant_id, "PATCH", path, {"agent_id": str(telugu)})
    assert overridden.status_code == 204, overridden.text
    assert (await _stored(tenant_id, "campaigns", campaign_id)).opening_line == NAMED.replace(
        "Asha", "Ravi"
    )


async def test_a_renamed_agents_lines_and_campaigns_give_its_new_name() -> None:
    """FAILS IF: a call gives the agent's new name in its AI notice and the old one in the
    opening or when asked who it is, or a script that never said the name is saved again."""
    tenant_id, agent_id = await _named_account("rename-agent")
    named = _named_script(woven=True).model_copy(update={"identity": "Your name is Asha."})
    line_id = await _line(tenant_id, agent_id, named)
    nameless = _script(PLAIN).model_copy(update={"opening_line": "Hello, how can I help?"})
    quiet_id = await _line(tenant_id, agent_id, nameless)
    campaign_id = await _campaign(tenant_id, agent_id, _named_script(woven=False))
    await _under_test(tenant_id, campaign_id)
    draft = named.model_dump(mode="json")
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE inbound_lines SET script_proposal = CAST(:p AS jsonb) WHERE id = :l"),
            {"p": json.dumps({"id": "d", "script": draft, "base_script": draft}), "l": line_id},
        )
    quiet = await line_version(tenant_id, quiet_id)

    async with tenant_session(tenant_id) as session:
        await lifecycle.update_agent(session, tenant_id=tenant_id, agent_id=agent_id, name="Meera")

    renamed = NAMED.replace("Asha", "Meera")
    on_line = await _stored(tenant_id, "inbound_lines", line_id)
    assert (on_line.opening_line, on_line.identity) == (renamed, "Your name is Meera.")
    assert on_line.opening_notices.line == renamed, "the woven notice still counts"
    async with tenant_session(tenant_id) as session:
        waiting = (
            await session.execute(
                text("SELECT script_proposal FROM inbound_lines WHERE id = :l"), {"l": line_id}
            )
        ).scalar_one()
    assert waiting["id"] == "d"
    assert waiting["script"]["opening_line"] == renamed, "keeping the draft keeps the new name"
    assert waiting["base_script"]["opening_line"] == renamed
    assert (await _stored(tenant_id, "campaigns", campaign_id)).opening_line == renamed
    assert (await _second_opening(tenant_id, campaign_id))[0] == SECOND.replace("Asha", "Meera")
    assert await _weave_queued(tenant_id, "campaign", campaign_id)
    assert await line_version(tenant_id, quiet_id) == quiet


def test_a_new_name_that_does_not_fit_leaves_the_script_as_it_was() -> None:
    room = 1000 - len("I am Asha.")
    full = CallScript(schema_version=2, identity="I am Asha." + "x" * room, goal="Help.")
    assert agent_move.follow_agent_name(full, old_name="Asha", new_name="Lakshmi") is None


async def test_a_running_campaigns_refused_agent_change_puts_the_opening_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: a running campaign whose engine agent refused the new agent goes back to the
    old agent with its opening still introducing the new one."""
    from apps.api.campaigns import routes as campaign_routes
    from apps.api.core.errors import ProblemError

    tenant_id, agent_id = await _named_account("move-refused")
    english = await _agent(tenant_id, "Meera", "en-IN")
    campaign_id = await _campaign(tenant_id, agent_id, _named_script(woven=False))
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE campaigns SET status = 'running' WHERE id = :c"), {"c": campaign_id}
        )

    await _under_test(tenant_id, campaign_id)

    async def refuses(**_kwargs: Any) -> None:
        raise ProblemError.business_rule("engine_refused", "The calling platform said no.")

    monkeypatch.setattr(campaign_routes.campaign_engine_agent, "put_campaign_live", refuses)

    refused = await _http(
        tenant_id, "PATCH", f"/v1/campaigns/{campaign_id}", {"agent_id": str(english)}
    )

    assert refused.status_code == 422, refused.text
    async with tenant_session(tenant_id) as session:
        held = (
            await session.execute(
                text("SELECT agent_id FROM campaigns WHERE id = :c"), {"c": campaign_id}
            )
        ).scalar_one()
    assert held == agent_id
    assert (await _stored(tenant_id, "campaigns", campaign_id)).opening_line == NAMED
    assert await _second_opening(tenant_id, campaign_id) == (SECOND, LONG_AGO)


async def test_a_refused_agent_change_on_a_running_campaign_keeps_nothing_it_was_sent_with(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: the hours, retries or pace sent with a refused agent change stay saved while
    the owner is told the change failed, with no record of who changed them."""
    from apps.api.campaigns import routes as campaign_routes
    from apps.api.core.errors import ProblemError

    tenant_id, agent_id = await _named_account("move-refused-all")
    other = await _agent(tenant_id, "Meera", "en-IN")
    campaign_id = await _campaign(tenant_id, agent_id, _named_script(woven=False))
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE campaigns SET status = 'running', concurrency = 1, "
                "calling_hours = NULL WHERE id = :c"
            ),
            {"c": campaign_id},
        )

    async def refuses(**_kwargs: Any) -> None:
        raise ProblemError.business_rule("engine_refused", "The calling platform said no.")

    monkeypatch.setattr(campaign_routes.campaign_engine_agent, "put_campaign_live", refuses)

    refused = await _http(
        tenant_id,
        "PATCH",
        f"/v1/campaigns/{campaign_id}",
        {
            "agent_id": str(other),
            "concurrency": 2,
            "calling_hours": {"start": "10:00", "end": "18:00"},
        },
    )

    assert refused.status_code == 422, refused.text
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT agent_id, concurrency, calling_hours FROM campaigns WHERE id = :c"),
                {"c": campaign_id},
            )
        ).one()
    assert (row.agent_id, row.concurrency, row.calling_hours) == (agent_id, 1, None)
