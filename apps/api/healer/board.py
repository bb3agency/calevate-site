"""What the operator's healer screen and Pip say about each problem, and what came of the
healer's work: who it is about, where, how often, why it stopped, and the one thing to press.

`heal_incidents` holds ids and codes. The names, the line or campaign, the calls and the
script line are read here inside each client's own tenant session, one session per client
however many problems it has, so the ops list never needs a session that sees every tenant.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.core.platform_config import is_secret_key
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.healer import incidents, wording
from apps.api.healer.incidents import Incident
from apps.api.healer.playbooks import (
    AGENT_LINE_BROKEN,
    AGENT_REPEAT_HANGUPS,
    CALL_MISTAKE_FIX,
    CALL_MISTAKE_REACHING,
    OWN_CALL_SERVICE,
    PLAYBOOK_BY_KEY,
    PLAYBOOKS,
    SPEECH_HABIT_FIX,
    STATUS_POST,
    may_run,
)

#: Where a problem stands for the person reading: `needs_person` is theirs to act on now,
#: `waiting` waits for something outside the healer, `working` is the healer's, `closed` is over.
Bucket = Literal["needs_person", "waiting", "working", "closed"]
PlaceKind = Literal["inbound_line", "campaign"]
ActionKind = Literal[
    "open_script",
    "open_agent",
    "open_client_ai",
    "open_mistakes",
    "open_jobs",
    "open_engine",
    "open_voices",
    "open_credential",
    "open_setting",
    "close",
]
ResultKind = Literal["repaired", "undone", "came_back", "closed"]
CheckState = Literal["ok", "failed", "off"]

#: A call this short was over before a conversation, as the line's scorer counts it.
_SHORT_CALL_S: Final = 10
#: Script lines named under one problem; the rest are counted.
SCRIPT_LINES_MAX: Final = 2
_SCRIPT_LINE_CHARS: Final = 160
#: `workers/mistake_fix` writes the faulted lines' paths at the end of a step's detail.
_PATHS: Final = re.compile(r"line\(s\): (?P<paths>[\w., -]+)$")


# --- the life-cycle columns ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LifeCycle:
    waiting_for: str | None = None
    closed_reason: str | None = None
    seen_count: int = 1
    last_seen_at: datetime | None = None


async def life_cycles(session: AsyncSession, ids: Sequence[UUID]) -> dict[UUID, LifeCycle]:
    """What each incident waits for, why it closed and how often it was seen (D-1135).

    Read through `to_jsonb`, so a database whose migration has not added these columns yet
    answers null for them instead of failing the whole screen."""
    if not ids:
        return {}
    rows = (
        await session.execute(
            text(
                "SELECT i.id, to_jsonb(i)->>'waiting_for', to_jsonb(i)->>'closed_reason', "
                "CAST(to_jsonb(i)->>'seen_count' AS integer), "
                "CAST(to_jsonb(i)->>'last_seen_at' AS timestamptz), i.last_outcome "
                "FROM heal_incidents i WHERE i.id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"ids": [str(i) for i in ids]},
        )
    ).all()
    return {
        r[0]: LifeCycle(
            waiting_for=r[1],
            closed_reason=r[2] or wording.closed_reason_of(r[5]),
            seen_count=r[3] or 1,
            last_seen_at=r[4],
        )
        for r in rows
    }


# --- who and where ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Client:
    id: UUID
    name: str
    slug: str


@dataclass(frozen=True, slots=True)
class Place:
    """The Inbound line or campaign a mistake was spoken from."""

    kind: PlaceKind
    id: UUID
    name: str
    archived: bool
    has_script: bool
    #: The lines at fault, as the Script tab numbers them, with their words.
    script_lines: tuple[str, ...] = ()
    more_lines: int = 0


@dataclass(frozen=True, slots=True)
class Action:
    """The one main button. The screen turns `kind` into an address."""

    kind: ActionKind
    label: str
    #: The stored key, the setting, the mistake or the engine to open, where the kind takes one.
    target: str | None = None


@dataclass(frozen=True, slots=True)
class Facts:
    """Everything a problem is about, beyond its own row."""

    life: LifeCycle = field(default_factory=LifeCycle)
    client: Client | None = None
    agent_name: str | None = None
    agent_gone: bool = False
    #: The mistake's kind, for a mistake on real calls.
    mistake: str | None = None
    ended_because: str | None = None
    attempts: int = 0
    place: Place | None = None
    calls: int | None = None
    last_call_at: datetime | None = None
    #: The healer's own note beside the newest step that waited or handed over.
    note: str | None = None


@dataclass(frozen=True, slots=True)
class _About:
    """One row to find the facts of: an incident, or a ledger step that belongs to none."""

    key: UUID
    tenant_id: UUID
    agent_id: UUID | None
    playbook: str = ""
    trigger_code: str = ""
    opened_at: datetime | None = None
    resolved_at: datetime | None = None
    paths: tuple[str, ...] = ()
    note: str | None = None


def _text_at(script: Any, path: str) -> str | None:
    """The words at a script path ("stages.1.examples.te-IN.turns.0"), or None."""
    found = script
    for part in path.split("."):
        if isinstance(found, list) and part.isdigit() and int(part) < len(found):
            found = found[int(part)]
        elif isinstance(found, dict) and part in found:
            found = found[part]
        else:
            return None
    return found if isinstance(found, str) and found.strip() else None


def _script_lines(script: Any, paths: Sequence[str]) -> tuple[str, ...]:
    from apps.api.agents.script_lint import plain

    named = []
    for path in paths[:SCRIPT_LINES_MAX]:
        said = _text_at(script, path) or ""
        if len(said) > _SCRIPT_LINE_CHARS:
            said = said[:_SCRIPT_LINE_CHARS].rstrip() + "…"
        named.append(plain(f"{path}: {said}").removesuffix(": "))
    return tuple(named)


async def _places(
    session: AsyncSession, wanted: dict[UUID, tuple[PlaceKind, UUID, tuple[str, ...]]]
) -> dict[UUID, Place]:
    from apps.api.agents.mistake_fixes import holder_table

    found: dict[UUID, Place] = {}
    kinds: tuple[PlaceKind, ...] = ("inbound_line", "campaign")
    for kind in kinds:
        ids = sorted({str(h) for k, h, _ in wanted.values() if k == kind})
        if not ids:
            continue
        rows = (
            await session.execute(
                text(
                    "SELECT id, name, script, archived_at IS NOT NULL FROM "
                    f"{holder_table(kind)} WHERE id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"ids": ids},
            )
        ).all()
        held = {r[0]: r for r in rows}
        for key, (wanted_kind, holder_id, paths) in wanted.items():
            row = held.get(holder_id)
            if wanted_kind != kind or row is None:
                continue
            found[key] = Place(
                kind=kind,
                id=holder_id,
                name=str(row[1] or ""),
                archived=bool(row[3]),
                has_script=bool(row[2]),
                script_lines=_script_lines(row[2], paths) if row[2] else (),
                more_lines=max(0, len(paths) - SCRIPT_LINES_MAX) if row[2] else 0,
            )
    return found


async def _mistakes(
    session: AsyncSession, rows: Sequence[_About], facts: dict[UUID, Facts]
) -> None:
    """The mistake, its calls and its line or campaign, for each mistake fix."""
    from apps.api.campaigns.notes import CALL_CAMPAIGN_SQL

    fix_rows = (
        await session.execute(
            text(
                "SELECT DISTINCT ON (incident_id) incident_id, kind, ended_because, attempts, "
                "inbound_line_id, campaign_id, agent_id FROM agent_mistake_fixes "
                "WHERE incident_id = ANY(CAST(:ids AS uuid[])) "
                "ORDER BY incident_id, created_at DESC, id DESC"
            ),
            {"ids": [str(r.key) for r in rows]},
        )
    ).all()
    fixes = {f[0]: f for f in fix_rows}
    if not fixes:
        return
    agents = {"a": sorted({str(f[6]) for f in fix_rows})}
    counted = (
        await session.execute(
            text(
                "SELECT agent_id, kind, count(DISTINCT call_id), max(call_started_at) "
                "FROM call_mistakes WHERE agent_id = ANY(CAST(:a AS uuid[])) "
                "GROUP BY agent_id, kind"
            ),
            agents,
        )
    ).all()
    calls = {(c[0], c[1]): (int(c[2]), c[3]) for c in counted}
    newest_rows = (
        await session.execute(
            text(
                "SELECT DISTINCT ON (m.agent_id, m.kind) m.agent_id, m.kind, "
                f"c.inbound_line_id, {CALL_CAMPAIGN_SQL} FROM call_mistakes m "
                "JOIN calls c ON c.id = m.call_id WHERE m.agent_id = ANY(CAST(:a AS uuid[])) "
                "ORDER BY m.agent_id, m.kind, m.call_started_at DESC, m.id DESC"
            ),
            agents,
        )
    ).all()
    newest = {(n[0], n[1]): (n[2], n[3]) for n in newest_rows}
    wanted: dict[UUID, tuple[PlaceKind, UUID, tuple[str, ...]]] = {}
    for row in rows:
        fix = fixes.get(row.key)
        if fix is None:
            continue
        shown = (fix[6], fix[1])
        count, last = calls.get(shown, (None, None))
        facts[row.key] = replace(
            facts[row.key],
            mistake=str(fix[1]),
            ended_because=fix[2],
            attempts=int(fix[3]),
            calls=count,
            last_call_at=last,
        )
        line, campaign = fix[4], fix[5]
        if line is None and campaign is None:
            line, campaign = newest.get(shown, (None, None))
        if line is not None:
            wanted[row.key] = ("inbound_line", line, row.paths)
        elif campaign is not None:
            wanted[row.key] = ("campaign", campaign, row.paths)
    for key, place in (await _places(session, wanted)).items():
        facts[key] = replace(facts[key], place=place)


async def _line_calls(
    session: AsyncSession, rows: Sequence[_About], facts: dict[UUID, Facts]
) -> None:
    """The failed and cut-short calls behind a broken line: from the day before it was found."""
    for row in rows:
        count, last = (
            await session.execute(
                text(
                    "SELECT count(*), max(created_at) FROM calls WHERE agent_id = :a "
                    "AND NOT trial_call AND created_at >= CAST(:since AS timestamptz) "
                    "- interval '1 day' AND (CAST(:until AS timestamptz) IS NULL "
                    "OR created_at <= :until) AND (status = 'failed' OR (status = 'completed' "
                    "AND coalesce(duration_s, 0) < :short))"
                ),
                {
                    "a": row.agent_id,
                    "since": row.opened_at,
                    "until": row.resolved_at,
                    "short": _SHORT_CALL_S,
                },
            )
        ).one()
        if count:
            facts[row.key] = replace(facts[row.key], calls=int(count), last_call_at=last)


async def _facts(rows: Sequence[_About]) -> dict[UUID, Facts]:
    by_tenant: dict[UUID, list[_About]] = defaultdict(list)
    for row in rows:
        by_tenant[row.tenant_id].append(row)
    facts = {row.key: Facts(note=row.note) for row in rows}
    for tenant_id, about in by_tenant.items():
        async with tenant_session(tenant_id) as session:
            org = (
                await session.execute(
                    text("SELECT id, name, slug FROM organizations WHERE id = :t"),
                    {"t": tenant_id},
                )
            ).first()
            client = Client(org[0], str(org[1]), str(org[2])) if org else None
            agent_rows = (
                await session.execute(
                    text(
                        "SELECT id, name, status = 'archived' OR deleted_at IS NOT NULL "
                        "FROM agents WHERE id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": sorted({str(r.agent_id) for r in about if r.agent_id})},
                )
            ).all()
            agents = {a[0]: a for a in agent_rows}
            for row in about:
                agent = agents.get(row.agent_id)
                facts[row.key] = replace(
                    facts[row.key],
                    client=client,
                    agent_name=str(agent[1]) if agent else None,
                    agent_gone=bool(agent[2]) if agent else row.agent_id is not None,
                )
            mistakes = [r for r in about if r.playbook == CALL_MISTAKE_FIX]
            if mistakes:
                await _mistakes(session, mistakes, facts)
            broken = [
                r
                for r in about
                if r.agent_id and r.trigger_code in (AGENT_LINE_BROKEN, AGENT_REPEAT_HANGUPS)
            ]
            await _line_calls(session, broken, facts)
    return facts


async def facts_of(session: AsyncSession, rows: Sequence[Incident]) -> dict[UUID, Facts]:
    """The facts of each incident, keyed by its id."""
    lives = await life_cycles(session, [i.id for i in rows])
    notes: dict[UUID, str] = {}
    paths: dict[UUID, tuple[str, ...]] = {}
    told = {i.id: i.playbook for i in rows if i.playbook in (CALL_MISTAKE_FIX, OWN_CALL_SERVICE)}
    if told:
        steps = (
            await session.execute(
                text(
                    "SELECT incident_id, step, outcome, detail FROM heal_actions "
                    "WHERE incident_id = ANY(CAST(:ids AS uuid[])) AND detail IS NOT NULL "
                    "ORDER BY at DESC, id DESC"
                ),
                {"ids": [str(i) for i in told]},
            )
        ).all()
        for incident_id, step, outcome, detail in steps:
            waited = outcome == "skipped" and told[incident_id] == CALL_MISTAKE_FIX
            if step == "escalate" or waited:
                notes.setdefault(incident_id, str(detail))
            named = _PATHS.search(str(detail))
            if named:
                paths.setdefault(incident_id, tuple(named["paths"].split(", ")))
    found = await _facts(
        [
            _About(
                key=i.id,
                tenant_id=i.tenant_id,
                agent_id=i.agent_id,
                playbook=i.playbook,
                trigger_code=i.trigger_code,
                opened_at=i.opened_at,
                resolved_at=i.resolved_at,
                paths=paths.get(i.id, ()),
                note=notes.get(i.id),
            )
            for i in rows
            if i.tenant_id is not None
        ]
    )
    return {
        i.id: replace(
            found.get(i.id, Facts(note=notes.get(i.id))), life=lives.get(i.id, LifeCycle())
        )
        for i in rows
    }


# --- what to say and press --------------------------------------------------------------------


def waiting_for(incident: Incident, facts: Facts) -> str | None:
    """What an open problem waits for: the healer's own record of it, else what its last
    outcome says for one opened before that was recorded."""
    if incident.resolved_at is not None:
        return None
    if facts.life.waiting_for:
        return facts.life.waiting_for
    if incident.last_outcome == "fix_proposed":
        return "owner_draft"
    if incident.last_outcome == "waiting":
        return wording.waiting_code(facts.note)
    if incident.last_outcome == "voice_waiting":
        return "line_held"
    playbook = PLAYBOOK_BY_KEY.get(incident.playbook)
    if playbook is not None and playbook.automatic and not may_run(playbook.key):
        return "switched_off"
    return None


def bucket(incident: Incident, waits: str | None) -> Bucket:
    """An escalated problem is the person's whatever it waits for: the healer has told them."""
    if incident.resolved_at is not None:
        return "closed"
    if incident.state == "escalated":
        return "needs_person"
    return "waiting" if waits else "working"


async def open_counts(session: AsyncSession, *, limit: int) -> dict[Bucket, int]:
    """How many open problems stand in each bucket, by the rule the list itself uses."""
    rows = await incidents.list_incidents(session, days=1, limit=limit, open_only=True)
    lives = await life_cycles(session, [i.id for i in rows])
    counts: dict[Bucket, int] = {"needs_person": 0, "waiting": 0, "working": 0, "closed": 0}
    for incident in rows:
        facts = Facts(life=lives.get(incident.id, LifeCycle()))
        counts[bucket(incident, waiting_for(incident, facts))] += 1
    return counts


def mistake_words(kind: str) -> str:
    from apps.api.agents.call_mistakes import LESSONS

    lesson = LESSONS.get(kind)
    return lesson.label if lesson else kind.replace("_", " ").capitalize()


def _reaching(incident: Incident) -> str | None:
    """The mistake a platform-wide `call_mistake_reaching` problem is about, from the end of
    its key (`call_mistake_reaching:<kind>`)."""
    if incident.trigger_code != CALL_MISTAKE_REACHING:
        return None
    return incident.dedupe_key.partition(":")[2] or None


def problem(incident: Incident, facts: Facts) -> str:
    """The problem's title: the mistake itself where it is one, else its kind's."""
    if facts.mistake is not None:
        return mistake_words(facts.mistake)
    title = wording.incident_kind(incident.trigger_code).title
    kind = _reaching(incident)
    return f"{title}: {mistake_words(kind)}" if kind else title


def why(incident: Incident, facts: Facts, *, waits: str | None) -> str:
    """Why it stopped, waits or closed, in a sentence or two."""
    if incident.resolved_at is not None and facts.life.closed_reason:
        return wording.closed_words(facts.life.closed_reason)
    if incident.resolved_at is None and incident.trigger_code == CALL_MISTAKE_REACHING:
        return "Our own call rule has to change, not a client's script."
    if incident.state == "escalated" and incident.playbook == OWN_CALL_SERVICE:
        found = wording.own_service_why(waits, facts.note)
        if found is not None:
            return found
    if incident.state == "escalated" and facts.mistake is not None and facts.ended_because:
        return wording.stopped_words(facts.ended_because, attempts=facts.attempts, note=facts.note)
    if waits:
        said = wording.waiting_words(waits)
        return f"{said} It has waited too long." if incident.state == "escalated" else said
    playbook = PLAYBOOK_BY_KEY.get(incident.playbook)
    line = wording.progress(
        playbook=incident.playbook,
        automatic=playbook.automatic if playbook is not None else False,
        state=incident.state,
        attempts=incident.attempts,
        last_outcome=incident.last_outcome,
        escalated=incident.escalated_at is not None,
    )
    return f"{line}."


def _unset(names: Iterable[str]) -> str | None:
    cfg = get_settings()
    return next((n for n in names if not str(getattr(cfg, n, None) or "").strip()), None)


#: The phone carriers' stored secrets, by the names Credentials and keys lists them under.
CARRIER_KEYS: Final = ("plivo_auth_token", "exotel_api_key", "exotel_api_token")
OWN_KEYS: Final = ("sarvam_voice_api_key", "gemini_api_key", "cartesia_api_key")


def _key_action(waits: str) -> Action:
    """Open the first key that is missing: the phone carrier's secret, or one the engine in
    use calls with."""
    cfg = get_settings()
    if waits == "carrier_keys":
        names = tuple(n for n in CARRIER_KEYS if n.startswith(cfg.carrier))
    else:
        names = ("bolna_api_key", *OWN_KEYS) if cfg.engine == "bolna" else OWN_KEYS
    return Action("open_credential", "Open Credentials and keys", target=_unset(names))


#: The key at fault, in the healer's own note beside a problem of our call service.
_KEY_NAMED: Final = re.compile(r"^(?:not saved|refused): (\w+)")


def _own_service_action(note: str | None) -> Action:
    """Open the key at fault where it is one kept under Credentials, else the service's set-up,
    which holds its address, its state, Pipecat Cloud and Plivo's balance."""
    named = _KEY_NAMED.match(note or "")
    key = named[1].lower() if named else ""
    if is_secret_key(key):
        return Action("open_credential", "Open Credentials and keys", target=key)
    return Action("open_engine", "Open the call service's set-up", target="pipecat")


_PLATFORM_ACTIONS: Final[dict[str, Action]] = {
    "outbox_replay": Action("open_jobs", "Open failed jobs"),
    "engine_outage": Action("open_engine", "Open the voice engine"),
    "voice_domain_outage": Action("open_voices", "Open Voices"),
}


def _switch_action(label: str) -> Action:
    on = get_settings().healer_enabled
    return Action(
        "open_setting", label, target="healer_paused_playbooks" if on else "healer_enabled"
    )


def main_action(incident: Incident, facts: Facts, *, waits: str | None) -> Action | None:
    """The one thing to press, or None where the healer is working and nothing is asked."""
    if incident.resolved_at is not None:
        return None
    if incident.playbook == STATUS_POST:
        return Action("close", "Mark as handled")
    if incident.trigger_code == CALL_MISTAKE_REACHING:
        return Action("open_mistakes", "Open Call mistakes", target=_reaching(incident))
    if incident.playbook == OWN_CALL_SERVICE:
        return _own_service_action(facts.note) if incident.state == "escalated" else None
    if facts.agent_gone:
        return Action("close", "Close")
    script = facts.place is not None and facts.place.has_script and not facts.place.archived
    if waits in ("engine_keys", "carrier_keys"):
        return _key_action(waits)
    if waits == "client_allowance":
        return Action("open_client_ai", "Open their AI allowance")
    if waits == "switched_off":
        return _switch_action("Turn the repair on")
    if waits in ("agent_not_live", "line_held"):
        return Action("open_agent", "Open the agent")
    if incident.playbook == CALL_MISTAKE_FIX:
        if facts.place is not None and script:
            kind = "campaign" if facts.place.kind == "campaign" else "line"
            return Action("open_script", f"Open the {kind}")
        return Action("close", "Close") if incident.state == "escalated" else None
    if incident.state != "escalated":
        return None
    if incident.agent_id is not None:
        return Action("open_agent", "Open the agent")
    return _PLATFORM_ACTIONS.get(incident.playbook) or Action("close", "Mark as handled")


# --- what came of it --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Result:
    id: UUID
    kind: ResultKind
    at: datetime
    #: The problem, and what was done about it, each one line.
    problem: str
    outcome: str
    client: Client | None
    agent_id: UUID | None
    agent_name: str | None
    place: Place | None
    incident_id: UUID | None
    #: The healer's draft post-incident summary (D-987), once written.
    postmortem: str | None


@dataclass(frozen=True, slots=True)
class Check:
    """One scheduled check over the window, as one line."""

    playbook: str
    title: str
    state: CheckState
    runs: int
    failed: int
    line: str
    last_at: datetime
    #: Why the newest run failed or was skipped, and what to press; null while it runs.
    reason: str | None
    action: Action | None
    what: str


#: A row per thing that came of the healer's work. A repair is an incident its own check
#: cleared after an automatic step went through; one handed to a person first, or cleared
#: with nothing done, is only closed. An undo that also closed its incident is one row.
_RESULTS: Final = (
    "WITH came AS ("
    "SELECT i.id AS id, i.id AS incident_id, CASE WHEN i.last_outcome IN ('undone', "
    "'rolled_back') THEN 'undone' WHEN i.last_outcome = 'verified' AND i.escalated_at IS NULL "
    "AND to_jsonb(i)->>'closed_reason' IS NULL AND EXISTS (SELECT 1 FROM heal_actions a "
    "WHERE a.incident_id = i.id AND a.outcome = 'ok' AND a.step IN ('act', 'protect', "
    "'restore')) THEN 'repaired' ELSE 'closed' END AS kind, i.resolved_at AS at, i.playbook, "
    "i.tenant_id, i.agent_id, CAST(NULL AS text) AS detail FROM heal_incidents i "
    "WHERE i.resolved_at > now() - make_interval(days => :d) "
    "AND coalesce(i.last_outcome, '') <> 'shadow' "
    "UNION ALL SELECT i.id, i.id, 'came_back', i.opened_at, i.playbook, i.tenant_id, "
    "i.agent_id, NULL FROM heal_incidents i WHERE i.opened_at > now() - "
    "make_interval(days => :d) AND EXISTS (SELECT 1 FROM heal_incidents p WHERE "
    "p.dedupe_key = i.dedupe_key AND p.id <> i.id AND p.resolved_at <= i.opened_at "
    "AND p.resolved_at > i.opened_at - make_interval(days => :d)) "
    "UNION ALL SELECT a.id, a.incident_id, CASE WHEN a.step = 'undo' THEN 'undone' ELSE "
    "'repaired' END, a.at, a.playbook, a.tenant_id, a.agent_id, a.detail FROM heal_actions a "
    "LEFT JOIN heal_incidents i ON i.id = a.incident_id WHERE a.outcome = 'ok' "
    "AND a.at > now() - make_interval(days => :d) AND ((a.step = 'undo' AND "
    "coalesce(i.last_outcome, '') NOT IN ('undone', 'rolled_back')) OR (a.incident_id IS NULL "
    "AND a.actor_type = 'healer' AND a.step IN ('act', 'protect', 'restore')))) "
)


async def result_counts(session: AsyncSession, *, days: int) -> dict[ResultKind, int]:
    rows = (
        await session.execute(
            text(_RESULTS + "SELECT kind, count(*) FROM came GROUP BY kind"), {"d": days}
        )
    ).all()
    counts: dict[ResultKind, int] = {"repaired": 0, "undone": 0, "came_back": 0, "closed": 0}
    for kind, n in rows:
        counts[kind] = int(n)
    return counts


async def results(session: AsyncSession, *, days: int, limit: int) -> list[Result]:
    """What came of the healer's work in the window, newest first."""
    rows = (
        await session.execute(
            text(
                _RESULTS + "SELECT id, incident_id, kind, at, playbook, tenant_id, agent_id, "
                "detail FROM came ORDER BY at DESC, id DESC LIMIT :n"
            ),
            {"d": days, "n": limit},
        )
    ).all()
    ids = [r[1] for r in rows if r[1] is not None]
    owned = {i.id: i for i in await incidents.read_incidents(session, ids)}
    facts = await facts_of(session, list(owned.values()))
    loose = await _facts(
        [
            _About(key=r[0], tenant_id=r[5], agent_id=r[6])
            for r in rows
            if r[1] is None and r[5] is not None
        ]
    )
    found = []
    for row_id, incident_id, kind, at, playbook, _tenant, agent_id, detail in rows:
        incident = owned.get(incident_id)
        about = facts[incident.id] if incident is not None else loose.get(row_id, Facts())
        found.append(
            Result(
                id=row_id,
                kind=kind,
                at=at,
                problem=problem(incident, about)
                if incident is not None
                else _loose_problem(playbook, detail),
                outcome=_outcome(kind, playbook, incident, about),
                client=about.client,
                agent_id=agent_id,
                agent_name=about.agent_name,
                place=about.place,
                incident_id=incident_id,
                postmortem=incident.summary if incident is not None else None,
            )
        )
    return found


def _loose_problem(playbook: str, detail: str | None) -> str:
    """A step with no incident: the speech habits it names, else its playbook's title."""
    kinds = re.search(r"kinds=([a-z_,]+)", detail or "")
    if kinds:
        return "; ".join(mistake_words(k) for k in kinds[1].split(",") if k)
    book = PLAYBOOK_BY_KEY.get(playbook)
    return book.title if book is not None else playbook.replace("_", " ").capitalize()


def _outcome(kind: ResultKind, playbook: str, incident: Incident | None, facts: Facts) -> str:
    if kind == "undone":
        return wording.undone_words(playbook)
    if kind == "repaired" or incident is None:
        return wording.repaired_words(playbook)
    if kind == "came_back":
        if incident.resolved_at is None:
            return "Came back after it was closed. It is open again."
        return "Came back after it was closed, and has closed again."
    return why(incident, facts, waits=None)


async def checks(session: AsyncSession, *, days: int) -> list[Check]:
    """Every scheduled check that ran in the window, each as one line, failing ones first."""
    rows = (
        await session.execute(
            text(
                "SELECT playbook, outcome, detail, count(*), max(at) FROM heal_actions "
                "WHERE step = 'schedule' AND at > now() - make_interval(days => :d) "
                "GROUP BY playbook, outcome, detail"
            ),
            {"d": days},
        )
    ).all()
    by_playbook: dict[str, list[Any]] = defaultdict(list)
    for row in rows:
        by_playbook[str(row[0])].append(row)
    speech_fixes = (
        await session.execute(
            text(
                "SELECT count(*) FROM heal_actions WHERE playbook = :p AND step = 'act' "
                "AND outcome = 'ok' AND at > now() - make_interval(days => :d)"
            ),
            {"p": SPEECH_HABIT_FIX, "d": days},
        )
    ).scalar_one()
    found = [
        await _check(session, p.key, by_playbook[p.key], speech_fixes=int(speech_fixes))
        for p in PLAYBOOKS
        if p.key in by_playbook
    ]
    return sorted(found, key=lambda c: c.state != "failed")


def _tally(rows: Iterable[Any]) -> int:
    return sum(int(r[3]) for r in rows)


async def _check(
    session: AsyncSession, key: str, rows: Sequence[Any], *, speech_fixes: int
) -> Check:
    playbook = PLAYBOOK_BY_KEY[key]
    newest = max(rows, key=lambda r: r[4])
    ok = [r for r in rows if r[1] == "ok"]
    failed = _tally(r for r in rows if r[1] == "failed")
    reason: str | None = None
    action: Action | None = None
    state: CheckState = "ok"
    if newest[1] == "skipped":
        state, reason = "off", "Switched off in configuration."
        action = _switch_action("Turn it on")
    elif newest[1] == "failed":
        state = "failed"
        reason, action = await _failure(session, newest[2])
    return Check(
        playbook=key,
        title=playbook.title,
        state=state,
        runs=_tally(rows),
        failed=failed,
        line=wording.check_line(
            runs=_tally(rows),
            failed=failed,
            # The speech sweep only queues agents; what it changed is each agent's own step.
            changed=speech_fixes
            if key == SPEECH_HABIT_FIX
            else _tally(r for r in ok if wording.check_found(r[2])),
            looked=any(wording.check_looked(r[2]) for r in ok),
        ),
        last_at=newest[4],
        reason=reason,
        action=action,
        what=playbook.action,
    )


#: The set-up steps whose missing part stops a check, of `engine_switch.readiness`'s.
_KEY_STEPS: Final = frozenset({"carrier", "engine_key", "own_keys", "stream_address"})


async def _failure(session: AsyncSession, detail: str | None) -> tuple[str, Action | None]:
    """Why a check's last run failed. A key the engine or phone company needs and does not
    have is named from the settings as they are now, because it is what to press first."""
    from apps.api.ops.engine_switch import readiness

    if wording.may_be_missing_keys(detail):
        for step in (await readiness(session, get_settings().engine)).checks:
            if step.ok or step.code not in _KEY_STEPS:
                continue
            unset = _unset(step.credentials)
            return f"{step.label}: {step.missing}", (
                Action("open_credential", "Open Credentials and keys", target=unset)
                if unset
                else Action("open_engine", "Open the engine set-up")
            )
    return wording.failure_words(detail), None


__all__ = [
    "Action",
    "ActionKind",
    "Bucket",
    "Check",
    "CheckState",
    "Client",
    "Facts",
    "LifeCycle",
    "Place",
    "PlaceKind",
    "Result",
    "ResultKind",
    "bucket",
    "checks",
    "facts_of",
    "life_cycles",
    "main_action",
    "mistake_words",
    "open_counts",
    "problem",
    "result_counts",
    "results",
    "waiting_for",
    "why",
]
