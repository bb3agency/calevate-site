"""A campaign's own main task, sources and script (D-992, founder 15 Nov 2026: "The agent is
just a voice which will deliver the message ... The campaign will control what and how the
agents deliver").

The campaign holds what its calls say; the agent it is given is the voice. Pip writes the
script from the main task and the sources the campaign picked from What your agents know
(founder, 16 Nov 2026: one place to add things; `kb/picks.py`), through
`workers/campaign_script.py` and the one script writer `workers/script_writer.write_script`;
the owner reviews it with the same
review the Script page uses, and Start puts it live on the campaign's own engine agent, in its
agent's voice (`campaigns/engine_agent.put_campaign_live`, D-1003): the agent's own script and
the numbers it answers are never touched, and any number of campaigns may share one voice.

The pending Pip draft lives on the campaign row (`campaigns.script_proposal`), one at a time,
written with a compare-and-set on its id; the healer's fix of a mistake on the campaign's calls
is written there too (D-1005, `agents/mistake_fixes.request_holder_fix`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, Literal
from uuid import UUID

from calevate_shared.call_script import STANDARD_VARIABLES, CallScript, extract_variable_names
from calevate_shared.engine import PLATFORM_CALL_VARIABLES
from calevate_shared.opening_notices import OpeningNotices
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents import script_proposals
from apps.api.agents.field_suggestions import queue_job
from apps.api.agents.service import CAMPAIGN_HOLDING_STATUSES
from apps.api.campaigns import script_history, step_outcomes
from apps.api.core.errors import ProblemError
from apps.api.db.base import uuid7
from apps.api.kb.picks import CAMPAIGN_PICKS, add_pick, read_picks, replace_picks
from apps.api.reliability.service import enqueue_outbox
from apps.workers.script_assist import LeftOut

MAIN_TASK_MAX: Final = 4_000
NOTE_MAX: Final = 4_000
TITLE_MAX: Final = 200
#: The job that writes a campaign's script (`workers/campaign_script.py`).
CAMPAIGN_SCRIPT_JOB: Final = "draft_campaign_script"
#: A draft still "drafting" after this long is shown as failed: the job died without writing.
STALE_AFTER_S: Final = 15 * 60
#: What a campaign's script save compares, as the notice weave stamps a campaign
#: (`agents/opening_notices`): a campaign keeps no version number, so its saved script's own
#: digest; a campaign with no script yet has the digest of nothing, never null.
SCRIPT_DIGEST_SQL: Final = "md5(COALESCE(CAST(script AS text), ''))"
FAILED_NOTE: Final = "Pip could not write the script this time. Try again."

ProposalStatus = Literal["drafting", "ready", "failed"]


@dataclass(frozen=True)
class CampaignProposal:
    id: UUID
    status: ProposalStatus
    requested_at: datetime
    base_script: CallScript | None
    script: CallScript | None
    note: str | None
    #: Who wrote it when it was not the account's own model (D-127 G-6), shown with it.
    disclosure: str | None = None
    #: Ready: parts kept as the owner had them and warnings Pip could not clear. Failed:
    #: the parts it could not write (`script_proposals.LeftOut`).
    left_out: tuple[LeftOut, ...] = ()
    #: Failed: why, as the refusal's code (`assist_answer_unusable`, `ai_quota_exceeded`, ...),
    #: `crashed`, or `stale` for a job that never wrote back; the screen picks its words by it.
    reason: str | None = None
    #: Ready: Pip's one-sentence reason per part it wrote, by the part's key (`opening_line`,
    #: `stages.<id>`, ...), for the owner to read beside it (D-1004).
    why: dict[str, str] = field(default_factory=dict)
    #: A fix the healer asked for (D-1005): the mistake on real calls it fixes, in the
    #: owner's words. None for a draft the owner asked for.
    fixes: str | None = None
    #: The one part asked for (`focus.part`: "flow", "translate", a part's name), or None.
    focus_part: str | None = None


def _why(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items() if isinstance(v, str) and v.strip()}


@dataclass(frozen=True)
class Workspace:
    campaign_id: UUID
    agent_id: UUID
    status: str
    main_task: str
    script: CallScript | None
    script_live_version: int | None
    proposal: CampaignProposal | None
    #: The sources from What your agents know it is written from.
    sources: tuple[UUID, ...]
    #: Pip is writing the outcome of a step that has none (`step_outcomes`).
    step_outcomes_pending: bool = False
    #: An outcome is not one Pip wrote (the owner's, or written before Pip kept a record), so
    #: the owner may give the outcomes back to Pip to rewrite (`step_outcomes.hand_back_to_pip`).
    step_outcomes_by_owner: bool = False
    #: `SCRIPT_DIGEST_SQL` of the saved script, which a script save sends back.
    script_digest: str = ""


def _script(raw: Any) -> CallScript | None:
    if not raw:
        return None
    return CallScript.model_validate(raw)


def _proposal(raw: Any, *, now: datetime) -> CampaignProposal | None:
    if not raw:
        return None
    requested_at = datetime.fromisoformat(str(raw["requested_at"]))
    status: ProposalStatus = raw.get("status", "drafting")
    note = raw.get("note")
    reason = raw.get("reason")
    if status == "drafting" and (now - requested_at).total_seconds() > STALE_AFTER_S:
        status, note, reason = "failed", FAILED_NOTE, "stale"
    return CampaignProposal(
        id=UUID(str(raw["id"])),
        status=status,
        requested_at=requested_at,
        base_script=_script(raw.get("base_script")),
        script=_script(raw.get("script")),
        note=note,
        disclosure=raw.get("disclosure"),
        left_out=tuple(script_proposals.left_out_of(raw.get("left_out"))),
        reason=reason,
        why=_why(raw.get("why")),
        fixes=raw.get("fix_label"),
        focus_part=str(raw["focus"].get("part"))
        if isinstance(raw.get("focus"), dict) and raw["focus"].get("part")
        else None,
    )


#: The Pip draft and the script in the shape an inbound line keeps them too (D-997): one
#: reader for both holders, so the two review screens cannot read a draft differently.
read_call_script = _script
read_script_proposal = _proposal


async def _campaign_row(session: AsyncSession, campaign_id: UUID, *, lock: bool = False) -> Any:
    row = (
        await session.execute(
            text(
                "SELECT id, tenant_id, agent_id, status, main_task, script, script_proposal, "
                f"script_live_version, step_outcomes_pip, {SCRIPT_DIGEST_SQL} AS script_digest "
                "FROM campaigns "
                "WHERE id = :cid AND archived_at IS NULL" + (" FOR UPDATE" if lock else "")
            ),
            {"cid": campaign_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Campaign")
    return row


async def read_workspace(session: AsyncSession, campaign_id: UUID) -> Workspace:
    row = await _campaign_row(session, campaign_id)
    picked = await read_picks(session, CAMPAIGN_PICKS, [campaign_id])
    script = _script(row.script)
    return Workspace(
        campaign_id=row.id,
        agent_id=row.agent_id,
        status=row.status,
        main_task=row.main_task or "",
        script=script,
        script_live_version=row.script_live_version,
        proposal=_proposal(row.script_proposal, now=datetime.now(UTC)),
        sources=tuple(picked[campaign_id]),
        step_outcomes_pending=await step_outcomes.pending(session, "campaign", campaign_id),
        step_outcomes_by_owner=step_outcomes.by_owner(
            script, step_outcomes.PipRecord.read(row.step_outcomes_pip)
        ),
        script_digest=str(row.script_digest),
    )


def _invalid(code: str, title: str, detail: str) -> ProblemError:
    return ProblemError(kind="validation", code=code, title=title, detail=detail)


def _clean(value: str, *, limit: int, field: str) -> str:
    cleaned = value.strip()
    if len(cleaned) > limit:
        raise _invalid(
            f"{field}_too_long", "That is too long", f"Keep this under {limit:,} characters."
        )
    return cleaned


async def save_main_task(session: AsyncSession, campaign_id: UUID, value: str) -> str:
    await _campaign_row(session, campaign_id)
    task = _clean(value, limit=MAIN_TASK_MAX, field="main_task")
    await session.execute(
        text("UPDATE campaigns SET main_task = :t, updated_at = now() WHERE id = :cid"),
        {"t": task or None, "cid": campaign_id},
    )
    await queue_job(session, "campaign", campaign_id)
    return task


async def save_script(
    session: AsyncSession,
    campaign_id: UUID,
    script: CallScript,
    *,
    author: script_history.Author,
    made_by: UUID | None = None,
    reason: str | None = None,
    restored_from: UUID | None = None,
    expected_digest: str | None = None,
) -> None:
    """The owner's edit, a reviewed Pip draft they kept, or a pass's write, kept as a version
    under `author` (`script_history`). Pip repairs any line the script checks
    fault once the owner stops saving (`agents/script_heal`).

    `expected_digest` is the `script_digest` the editor opened, checked under the row lock: a
    save landed since (another person's, or one of Pip's passes) is refused, never written
    over. None for the platform's own writes, which make their own check."""
    from apps.api.agents import script_heal

    row = await _campaign_row(session, campaign_id, lock=True)
    if expected_digest is not None and str(row.script_digest) != expected_digest:
        raise script_history.script_changed_elsewhere()
    await session.execute(
        text(
            "UPDATE campaigns SET script = CAST(:s AS jsonb), "
            # Half the list hears the script's own opening while a second is tested (D-992).
            # Another opening line is another test: calls that heard the old one would decide
            # for a line nobody measured (`learning.opening_results`).
            "opening_test_started_at = CASE WHEN opening_b IS NOT NULL "
            "AND COALESCE(script->>'opening_line', '') <> CAST(:opening AS text) "
            "THEN now() ELSE opening_test_started_at END, "
            "script_request = COALESCE(script_proposal->'ask'->>'instruction', script_request), "
            "updated_at = now() WHERE id = :cid"
        ),
        {"s": script.model_dump_json(), "opening": script.opening_line, "cid": campaign_id},
    )
    await script_history.record(
        session,
        tenant_id=UUID(str(row.tenant_id)),
        kind="campaign",
        holder_id=campaign_id,
        script=script,
        author=author,
        made_by=made_by,
        reason=reason,
        restored_from=restored_from,
    )
    await queue_job(session, "campaign", campaign_id)
    await step_outcomes.queue_after_save(session, "campaign", campaign_id, script)
    await script_heal.queue_after_save(session, "campaign", campaign_id, script)


async def restore_version(
    session: AsyncSession,
    campaign_id: UUID,
    *,
    version_id: UUID | None,
    expected_version_id: UUID | None,
    made_by: UUID | None,
) -> script_history.Version:
    """Put back one version of the script, or with `version_id` None the owner's own last one
    ("Put back the flow from before Pip"). Saved as a new version, so it can be undone;
    refused when another save landed since the page read the history. Answers the version
    brought back."""
    row = await _campaign_row(session, campaign_id, lock=True)
    current = _script(row.script)
    script, brought = await script_history.script_to_restore(
        session,
        "campaign",
        campaign_id,
        version_id=version_id,
        expected_version_id=expected_version_id,
        current=current,
    )
    await save_script(
        session,
        campaign_id,
        script,
        author="restored",
        made_by=made_by,
        reason=script_history.restored_reason(brought.created_at),
        restored_from=brought.id,
    )
    return brought


async def set_sources(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    campaign_id: UUID,
    kb_source_ids: list[UUID],
    created_by: UUID | None,
) -> None:
    """The sources from What your agents know that Pip writes this campaign from, replacing
    the last choice. A source of another account is invisible under RLS and refused."""
    await _campaign_row(session, campaign_id, lock=True)
    await replace_picks(
        session,
        CAMPAIGN_PICKS,
        tenant_id=tenant_id,
        holder_id=campaign_id,
        kb_source_ids=kb_source_ids,
        created_by=created_by,
    )


async def pick_source(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    campaign_id: UUID,
    kb_source_id: UUID,
    created_by: UUID | None,
) -> None:
    """Pick one more source, keeping the others: a file or link added from the campaign page
    goes into What your agents know and is picked here."""
    await _campaign_row(session, campaign_id, lock=True)
    await add_pick(
        session,
        CAMPAIGN_PICKS,
        tenant_id=tenant_id,
        holder_id=campaign_id,
        kb_source_id=kb_source_id,
        created_by=created_by,
    )


async def add_note(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    campaign_id: UUID,
    title: str | None,
    note: str,
    created_by: UUID | None,
    auto_approve: bool,
) -> UUID:
    """A note written on the campaign page, or an answer to a question its calls raised, goes
    into What your agents know as a typed note and the campaign picks it. Answers its id.

    The name is made free ("Name (2)") rather than taken as given: a note sharing a name with
    an item already there would be that item's next version and replace it, which nobody
    writing on a campaign page means."""
    from apps.api.kb.service import submit_source
    from apps.api.kb.uploads import name_for_new_item

    await _campaign_row(session, campaign_id, lock=True)
    body = _clean(note, limit=NOTE_MAX, field="note")
    if not body:
        raise _invalid("note_required", "The note is empty", "Write the note.")
    given = _clean(title or "", limit=TITLE_MAX, field="title")
    name = await name_for_new_item(
        session, tenant_id=tenant_id, given=None, fallback=given or body[:60]
    )
    made = await submit_source(
        session,
        tenant_id=tenant_id,
        name=name,
        body=body,
        submitted_by=created_by,
        auto_approve=auto_approve,
    )
    source_id = UUID(str(made["id"]))
    await add_pick(
        session,
        CAMPAIGN_PICKS,
        tenant_id=tenant_id,
        holder_id=campaign_id,
        kb_source_id=source_id,
        created_by=created_by,
    )
    return source_id


async def add_link(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    campaign_id: UUID,
    url: str,
    name: str | None,
    created_by: UUID | None,
    auto_approve: bool,
) -> tuple[UUID, UUID]:
    """A web page added on the campaign page goes into What your agents know exactly as
    `POST /v1/kb/links` puts it, and the campaign picks it. Answers its source and upload ids.

    A name it is given is made free, as `add_note`'s is: taken as given, a name another item
    already has would make the link that item's next version, and publishing it would
    archive the item and take it off every agent."""
    from apps.api.kb.uploads import create_link, name_for_new_item

    await _campaign_row(session, campaign_id, lock=True)
    given = (name or "").strip()
    free = (
        await name_for_new_item(session, tenant_id=tenant_id, given=None, fallback=given)
        if given
        else None
    )
    made = await create_link(
        session,
        tenant_id=tenant_id,
        name=free,
        url=url.strip(),
        submitted_by=created_by,
        auto_approve=auto_approve,
    )
    source_id = UUID(str(made["source_id"]))
    await add_pick(
        session,
        CAMPAIGN_PICKS,
        tenant_id=tenant_id,
        holder_id=campaign_id,
        kb_source_id=source_id,
        created_by=created_by,
    )
    return source_id, UUID(str(made["id"]))


async def request_proposal(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    campaign_id: UUID,
    requested_by: UUID | None,
    focus: dict[str, str] | None = None,
    auto_save: bool = False,
    ask: dict[str, str] | None = None,
) -> CampaignProposal:
    """Ask Pip for the campaign's script. Needs a main task; replaces a ready draft; refused
    while one is still being written, so a second click does not spend twice.

    `auto_save`: the draft becomes the campaign's script as soon as it is written, with no
    review, while the campaign has none (the first run's campaign, Phase 3b).

    `focus` (`{"part": <the part's name as the editor shows it>, "language": <tag>}`) asks for
    that one part rewritten in that language, the rest kept (founder, 16 Nov 2026). It is an
    edit of the saved script, reviewed like any other draft, so it needs a script to edit.

    `ask` (`{"tone": ..., "instruction": ...}`, either may be absent) is how the owner wants
    this draft written (D-1004), for the whole script or the one part alike."""
    row = await _campaign_row(session, campaign_id, lock=True)
    if focus is not None and row.script is None:
        raise _invalid(
            "campaign_script_required",
            "Generate the script first",
            "Pip rewrites one part of a script that is already there.",
        )
    if not (row.main_task or "").strip():
        raise _invalid(
            "main_task_required",
            "Write the main task first",
            "Write the main task first, so Pip knows what the calls are for.",
        )
    now = datetime.now(UTC)
    pending = _proposal(row.script_proposal, now=now)
    if pending is not None and pending.status == "drafting":
        raise ProblemError.conflict(
            "campaign_script_in_progress",
            "Pip is still writing this campaign's script.",
            remediation="Wait for it to appear, or press Stop first.",
        )
    proposal_id = uuid7()
    record: dict[str, Any] = {
        "id": str(proposal_id),
        "status": "drafting",
        "requested_at": now.isoformat(),
        "requested_by": None if requested_by is None else str(requested_by),
        "base_script": row.script,
    }
    if focus is not None:
        record["focus"] = focus
    if ask:
        record["ask"] = ask
    if auto_save:
        record["auto_save"] = True
    await session.execute(
        text("UPDATE campaigns SET script_proposal = CAST(:p AS jsonb) WHERE id = :cid"),
        {"p": json.dumps(record), "cid": campaign_id},
    )
    await enqueue_outbox(
        session,
        job=CAMPAIGN_SCRIPT_JOB,
        payload={
            "tenant_id": str(tenant_id),
            "campaign_id": str(campaign_id),
            "proposal_id": str(proposal_id),
        },
    )
    proposal = _proposal(record, now=now)
    assert proposal is not None
    return proposal


async def clear_proposal(session: AsyncSession, campaign_id: UUID, proposal_id: UUID) -> bool:
    """Stop a draft being written, or discard / settle a written one. The job's own write is a
    compare-and-set on the id, so a stopped draft is never written back."""
    await _campaign_row(session, campaign_id)
    done = (
        await session.execute(
            text(
                "UPDATE campaigns SET script_proposal = NULL WHERE id = :cid "
                "AND script_proposal->>'id' = :pid RETURNING id"
            ),
            {"cid": campaign_id, "pid": str(proposal_id)},
        )
    ).first()
    return done is not None


async def copy_workspace(
    session: AsyncSession, *, tenant_id: UUID, source_id: UUID, target_id: UUID
) -> None:
    """A copied campaign keeps what it says and how: the main task, the script, the second
    opening, the setting overrides, what it notes and the sources it picked. Pip's unreviewed
    proposal and the engine agent are not copied: the first belongs to the old draft's review,
    the second is made by the copy's own Start or test call."""
    await session.execute(
        text(
            "UPDATE campaigns AS t SET main_task = s.main_task, script = s.script, "
            "opening_b = s.opening_b, settings_overrides = s.settings_overrides, "
            "extraction_fields = s.extraction_fields, "
            "updated_at = now() FROM campaigns AS s WHERE t.id = :t AND s.id = :s"
        ),
        {"t": target_id, "s": source_id},
    )
    copied = _script(
        (
            await session.execute(
                text("SELECT script FROM campaigns WHERE id = :t"), {"t": target_id}
            )
        ).scalar()
    )
    if copied is not None:
        # The copy's put-back follows the source's: owner-made only when the source's
        # newest version was the owner's own.
        source_latest = await script_history.versions(session, "campaign", source_id)
        await script_history.record(
            session,
            tenant_id=tenant_id,
            kind="campaign",
            holder_id=target_id,
            script=copied,
            author="copied",
            owner_made=bool(source_latest and source_latest[0].owner_made),
        )
    for kb_source_id in (await read_picks(session, CAMPAIGN_PICKS, [source_id]))[source_id]:
        await add_pick(
            session,
            CAMPAIGN_PICKS,
            tenant_id=tenant_id,
            holder_id=target_id,
            kb_source_id=kb_source_id,
            created_by=None,
        )


#: The most scripts "Start from another script" lists.
COPY_SOURCES_MAX: Final = 50

CopySourceKind = Literal["campaign", "inbound_line"]


@dataclass(frozen=True, slots=True)
class CopySource:
    kind: CopySourceKind
    id: UUID
    name: str
    steps: int


def _steps_of(script: CallScript) -> int:
    return len(script.stages) or len(script.steps)


async def copy_sources(session: AsyncSession, campaign_id: UUID) -> list[CopySource]:
    """This account's other campaigns and inbound lines that have a script, newest first
    (W6.4). RLS decides whose."""
    from apps.api.inbound.lines import list_lines

    await _campaign_row(session, campaign_id)
    rows = (
        await session.execute(
            text(
                "SELECT id, name, script FROM campaigns WHERE id <> :cid AND script IS NOT NULL "
                "AND archived_at IS NULL ORDER BY updated_at DESC, id LIMIT :n"
            ),
            {"cid": campaign_id, "n": COPY_SOURCES_MAX},
        )
    ).all()
    found: list[CopySource] = []
    for row in rows:
        script = _script(row.script)
        if script is not None:
            found.append(CopySource("campaign", row.id, str(row.name), _steps_of(script)))
    for line in await list_lines(session):
        if line.script is not None:
            found.append(CopySource("inbound_line", line.id, line.name, _steps_of(line.script)))
    return found[:COPY_SOURCES_MAX]


async def read_copy_source(
    session: AsyncSession, kind: CopySourceKind, holder_id: UUID
) -> tuple[str, CallScript]:
    """The name and script of one of this account's campaigns or inbound lines."""
    from apps.api.inbound.lines import read_line

    if kind == "inbound_line":
        line = await read_line(session, holder_id)
        if line.script is None:
            raise ProblemError.not_found("Script")
        return line.name, line.script
    row = await _campaign_row(session, holder_id)
    script = _script(row.script)
    if script is None:
        raise ProblemError.not_found("Script")
    name = (
        await session.execute(
            text("SELECT name FROM campaigns WHERE id = :cid"), {"cid": holder_id}
        )
    ).scalar_one()
    return str(name), script


def for_a_new_job(script: CallScript) -> CallScript:
    """A script copied from another job, as this campaign's draft. The notice words woven into
    the source's opening belong to that job's line (D-971), so they are dropped here and the
    notice writer weaves them again once this campaign keeps it; until then the stored
    notice sentences are said beside the opening, as for any new opening."""
    return script.model_copy(
        update={
            "opening_notices": OpeningNotices(),
            "outbound_opening_notices": OpeningNotices(),
        }
    )


async def offer_script(
    session: AsyncSession,
    campaign_id: UUID,
    script: CallScript,
    *,
    origin: str,
    requested_by: UUID | None,
) -> CampaignProposal:
    """Put a copied or pasted script in front of the owner as a draft to review (W6.4): the
    same review, Keep and Discard as Pip's draft, so nothing is live until it is kept, and
    Keep saves it through the same checks as any save. Refused while Pip is writing."""
    row = await _campaign_row(session, campaign_id, lock=True)
    now = datetime.now(UTC)
    pending = _proposal(row.script_proposal, now=now)
    if pending is not None and pending.status == "drafting":
        raise ProblemError.conflict(
            "campaign_script_in_progress",
            "Pip is still writing this campaign's script.",
            remediation="Wait for it to appear, or press Stop first.",
        )
    record: dict[str, Any] = {
        "id": str(uuid7()),
        "status": "ready",
        "requested_at": now.isoformat(),
        "requested_by": None if requested_by is None else str(requested_by),
        "base_script": row.script,
        "script": for_a_new_job(script).model_dump(mode="json"),
        "disclosure": f"{origin}. Nothing changes until you keep it.",
        COPIED_KEY: origin,
    }
    await session.execute(
        text("UPDATE campaigns SET script_proposal = CAST(:p AS jsonb) WHERE id = :cid"),
        {"p": json.dumps(record), "cid": campaign_id},
    )
    proposal = _proposal(record, now=now)
    assert proposal is not None
    return proposal


async def offered_copy(session: AsyncSession, campaign_id: UUID, proposal_id: UUID) -> bool:
    """Is this draft one the owner copied or pasted rather than one Pip wrote? Kept as
    `copied` in the script's history when it is kept."""
    found = (
        await session.execute(
            text(
                "SELECT script_proposal ? :key FROM campaigns WHERE id = :cid "
                "AND script_proposal->>'id' = :pid"
            ),
            {"key": COPIED_KEY, "cid": campaign_id, "pid": str(proposal_id)},
        )
    ).scalar()
    return bool(found)


CALLER_NAME_KEY: Final = STANDARD_VARIABLES[0][0]

#: The key a copied or pasted draft carries in `script_proposal`.
COPIED_KEY: Final = "copied_from"


def script_details(script: CallScript | None) -> list[str]:
    """The list columns this script speaks, in the order it uses them: what the People tab
    shows as chips before an upload ("This script uses: name, village"). The caller's name
    is `name`; the platform's own variables are filled by us and are left out."""
    if script is None:
        return []
    out: list[str] = []
    for key in extract_variable_names(script.model_dump_json()):
        if key == CALLER_NAME_KEY:
            out.append("name")
        elif key not in PLATFORM_CALL_VARIABLES:
            out.append(key.replace("_", " "))
    return list(dict.fromkeys(out))


async def holds_engine_agent(session: AsyncSession, campaign_id: UUID) -> bool:
    """The campaign has its own engine agent and is still going, so an edit reaches its
    calls now (`put_campaign_live`) rather than at its next Start or test call."""
    return bool(
        (
            await session.execute(
                text(
                    "SELECT engine_agent_ref IS NOT NULL AND status = ANY(:holding) "
                    "FROM campaigns WHERE id = :c"
                ),
                {"c": campaign_id, "holding": list(CAMPAIGN_HOLDING_STATUSES)},
            )
        ).scalar_one_or_none()
    )


__all__ = [
    "CAMPAIGN_SCRIPT_JOB",
    "COPIED_KEY",
    "COPY_SOURCES_MAX",
    "MAIN_TASK_MAX",
    "SCRIPT_DIGEST_SQL",
    "CampaignProposal",
    "CopySource",
    "CopySourceKind",
    "Workspace",
    "add_link",
    "add_note",
    "clear_proposal",
    "copy_sources",
    "for_a_new_job",
    "holds_engine_agent",
    "offer_script",
    "offered_copy",
    "pick_source",
    "read_call_script",
    "read_copy_source",
    "read_script_proposal",
    "read_workspace",
    "request_proposal",
    "restore_version",
    "save_main_task",
    "save_script",
    "script_details",
    "set_sources",
]
