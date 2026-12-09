"""A script saved over one that moved while it was being written (`campaigns/script_merge`).

SHARED DATABASE DISCIPLINE: every organisation is minted here. The model is never called.
"""

from __future__ import annotations

import json
import uuid
from typing import Any
from uuid import UUID

import pytest
from apps.api.campaigns import workspace
from apps.api.campaigns.script_merge import three_way
from apps.api.db.session import tenant_session
from calevate_shared.call_script import CallScript
from sqlalchemy import text
from tests.campaign_script_writer_2026_11_15_test import _script
from tests.script_draft_live_test import _campaign, _http, _row

pytestmark = pytest.mark.rls

BASE = _script("Which phone do you use?", "When can you install it?")


def _with(script: CallScript, **fields: Any) -> CallScript:
    return CallScript.model_validate({**script.model_dump(mode="json"), **fields})


def _step(script: CallScript, index: int, **fields: Any) -> CallScript:
    stages = script.model_dump(mode="json")["stages"]
    stages[index].update(fields)
    return _with(script, stages=stages)


def test_changes_to_different_parts_are_both_kept() -> None:
    mine = _step(BASE, 0, name="Their phone")
    theirs = _with(_step(BASE, 1, name="A day"), ending="Thank them.")
    merged, clash = three_way(BASE, mine, theirs)
    assert merged is not None and not clash
    assert [s.name for s in merged.stages][:2] == ["Their phone", "A day"]
    assert merged.ending == "Thank them."


def test_a_step_one_side_added_and_a_step_the_other_removed() -> None:
    stages = BASE.model_dump(mode="json")["stages"]
    added = {**stages[0], "id": "new", "name": "Added", "branches": [], "otherwise": ""}
    mine = _with(BASE, stages=[stages[0], added, *stages[1:]])
    theirs = _with(BASE, stages=stages[:-1])
    merged, clash = three_way(BASE, mine, theirs)
    assert merged is not None and not clash
    kept = [s["id"] for s in stages[:-1]]
    assert [s.id for s in merged.stages] == [kept[0], "new", *kept[1:]]


def test_the_same_words_changed_twice_is_a_clash_and_takes_mine() -> None:
    merged, clash = three_way(BASE, _with(BASE, goal="Mine"), _with(BASE, goal="Theirs"))
    assert clash and merged is not None and merged.goal == "Mine"


async def _saved(
    tenant_id: UUID, campaign_id: UUID, script: CallScript, *, author: Any, by: UUID | None
) -> None:
    async with tenant_session(tenant_id) as session:
        await workspace.save_script(session, campaign_id, script, author=author, made_by=by)


async def _digest(tenant_id: UUID, campaign_id: UUID) -> str:
    async with tenant_session(tenant_id) as session:
        return (await workspace.read_workspace(session, campaign_id)).script_digest


async def _put(
    token: str, campaign_id: UUID, script: CallScript, base: CallScript, digest: str
) -> Any:
    return await _http(
        token,
        "PUT",
        f"/v1/campaigns/{campaign_id}/script",
        {
            "script": script.model_dump(mode="json"),
            "expected_digest": digest,
            "edited_from": base.model_dump(mode="json"),
        },
    )


async def _colleague(tenant_id: UUID) -> UUID:
    user_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("INSERT INTO users (id, email, name) VALUES (:u, :e, 'Colleague')"),
            {"u": user_id, "e": f"{user_id}@example.com"},
        )
    return user_id


async def test_a_save_keeps_what_pip_repaired_while_the_editor_was_open() -> None:
    tenant_id, campaign_id, token = await _campaign(BASE)
    opened = await _digest(tenant_id, campaign_id)
    repaired = _step(BASE, 1, name="Repaired by Pip")
    await _saved(tenant_id, campaign_id, repaired, author="pip_repair", by=None)
    saved = await _put(token, campaign_id, _step(BASE, 0, name="My words"), BASE, opened)
    assert saved.status_code == 200, saved.text
    script = CallScript.model_validate((await _row(tenant_id, campaign_id)).script)
    assert [s.name for s in script.stages][:2] == ["My words", "Repaired by Pip"]


async def test_a_persons_words_in_the_same_place_are_never_replaced_unseen() -> None:
    tenant_id, campaign_id, token = await _campaign(BASE)
    opened = await _digest(tenant_id, campaign_id)
    theirs = _step(BASE, 0, name="A colleague's words")
    colleague = await _colleague(tenant_id)
    await _saved(tenant_id, campaign_id, theirs, author="owner", by=colleague)
    refused = await _put(token, campaign_id, _step(BASE, 0, name="My words"), BASE, opened)
    assert refused.status_code == 409, refused.text
    assert str(refused.json()["type"]).rsplit("/", 1)[-1] == "script_changed_elsewhere"
    assert CallScript.model_validate((await _row(tenant_id, campaign_id)).script) == theirs


async def test_keeping_a_draft_keeps_what_the_owner_edited_while_pip_wrote_it() -> None:
    tenant_id, campaign_id, token = await _campaign(BASE)

    async def _ready(draft: CallScript) -> UUID:
        async with tenant_session(tenant_id) as session:
            proposal = await workspace.request_proposal(
                session, tenant_id=tenant_id, campaign_id=campaign_id, requested_by=None
            )
            await session.execute(
                text(
                    "UPDATE campaigns SET script_proposal = script_proposal || CAST(:u AS jsonb) "
                    "WHERE id = :c"
                ),
                {
                    "c": campaign_id,
                    "u": json.dumps({"status": "ready", "script": draft.model_dump(mode="json")}),
                },
            )
        return proposal.id

    owner = await _colleague(tenant_id)
    proposal_id = await _ready(_step(BASE, 1, name="Pip's step"))
    edited = _step(BASE, 0, name="The owner's step")
    await _saved(tenant_id, campaign_id, edited, author="owner", by=owner)
    kept = await _http(
        token, "POST", f"/v1/campaigns/{campaign_id}/script-draft/{proposal_id}/keep-live"
    )
    assert kept.status_code == 200, kept.text
    stages = kept.json()["script"]["stages"]
    assert [s["name"] for s in stages][:2] == ["The owner's step", "Pip's step"]

    now = CallScript.model_validate(kept.json()["script"])
    proposal_id = await _ready(_step(now, 0, name="Pip's words"))
    again = _step(now, 0, name="The owner's new words")
    await _saved(tenant_id, campaign_id, again, author="owner", by=owner)
    refused = await _http(
        token, "POST", f"/v1/campaigns/{campaign_id}/script-draft/{proposal_id}/keep-live"
    )
    assert refused.status_code == 409, refused.text
    assert CallScript.model_validate((await _row(tenant_id, campaign_id)).script) == again
