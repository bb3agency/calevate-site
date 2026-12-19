"""Known facts: what an agent knows by heart from the client's knowledge (D-896, D-1142).

WHY. A question the instructions do not answer costs a knowledge search in the middle of a
call, and a search is a second model pass before the caller hears a word. The founder's rule
(27 Oct 2026): facts in the instructions "when they fit", chosen per client, never hard-coded.
This is the one way published knowledge reaches an agent's instructions; the business profile
is the [T0 FACTS] block (`agents/t0.py`) and the pinned facts are [QUICK FACTS].

WHEN IT ALL FITS the console's `hot_facts_max_chars`, every live paragraph goes in, in the
client's own order. Nothing is ranked, so a new client with no calls is served at once.

WHEN IT DOES NOT, whole items are ranked per agent, deterministically and without a model:

1. Candidates: every paragraph of the client's LIVE knowledge (`kb.service.live_chunks`, which
   carries the taught facts as one paragraph each). One longer than `ITEM_MAX_CHARS` stays
   searchable, and so does a web page's read copy.
2. Demand, each piece weighted by age (half-life `HALF_LIFE_DAYS`) and by whether the call
   was this agent's (1) or another agent of the client's (`OTHER_AGENT_WEIGHT`):
   * callers' redacted lines from the last `WINDOW_DAYS` (and their English translation,
     which matches English facts across scripts);
   * the questions the agents could not answer (`knowledge_gaps`), weighted up because an
     unanswered question is proven demand;
   * the agent's own script, a small prior.
   Matching is the gap detector's topic vocabulary (`insights.detection.topics_in`) and
   the T0 retriever's content tokens (`retrieval.compiled_facts.tokens`), each token
   discounted by how many candidates carry it, so the business's own name ranks nothing.
3. The list is filled by demand per character, whole items. What nobody has asked about yet
   takes the room that is left, so a client just over the ceiling is not left with a handful.
   A fact already known keeps a `STICKINESS` bonus, so two near-equal facts do not swap places
   on every run.

AT PUBLISH (`with_known_facts`) the set is spliced into the script after the quick facts and
before anything that changes per call, so the model's cached prefix covers it. An agent nobody
has chosen for yet carries everything when it fits (`carried_texts`).

COST. Every character is re-read on every reply. 6,000 characters is about 1,500 tokens
(ESTIMATE, ~4 characters a token); at ~5 replies a minute (ESTIMATE) and gemini-3.1-flash-lite's
$0.25 per 1M input and $0.025 cached (aistudio.google.com/docs/pricing, read 19 Dec 2026) that
is about Rs 0.18 a minute uncached and Rs 0.02 cached, against about Rs 0.14-0.19 for each
search avoided (a second pass over a 6-8k token prompt).

Chosen again with every knowledge change (`refresh_agent`, inside the change), and nightly by
`apps/workers/hot_facts.py` because what callers ask moves with the calls. An agent is
republished only when what it carries changed.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.call_script import KNOWN_FACTS_LEAD, splice_known_facts
from whyb_shared.engine import AgentConfig

from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7

if TYPE_CHECKING:
    from apps.api.kb.service import LiveChunk

log = get_logger(__name__)

#: The worker job that chooses every agent's known facts for one client
#: (`apps/workers/hot_facts.recompute_hot_facts`).
RECOMPUTE_JOB: Final = "recompute_hot_facts"

#: How far back callers' lines are read, and how fast their weight halves.
WINDOW_DAYS: Final = 30
HALF_LIFE_DAYS: Final = 14.0
#: Knowledge gaps older than this no longer count.
GAP_WINDOW_DAYS: Final = 90
#: Caller lines read per choice, newest first. A bound, not a sample size: at ~10 caller
#: lines a call it covers a few hundred recent calls.
MAX_CALLER_TURNS: Final = 4000
#: A line from another agent of the same client counts this much (the facts are the
#: client's, D-689, but each agent's callers ask their own things).
OTHER_AGENT_WEIGHT: Final = 0.5
#: An unanswered question counts this many times a caller's line.
GAP_WEIGHT: Final = 2.0
#: The agent's own script, read as one line at this weight.
SCRIPT_PRIOR: Final = 0.5
#: While ranking, an item longer than this is not chosen; it stays searchable whole.
ITEM_MAX_CHARS: Final = 500
#: The bonus a fact already known keeps, so near-equal facts do not swap on every run.
STICKINESS: Final = 1.2
#: Density floor, so a five-character item does not outrank a full answer on length alone.
MIN_DENSITY_CHARS: Final = 60
#: The most ranked facts one agent carries: a list a model scans every turn.
MAX_ITEMS: Final = 60

_MASKS = re.compile(r"\[[^\]]*\]")
_PARAGRAPHS = re.compile(r"\n\s*\n")


@dataclass(frozen=True, slots=True)
class Candidate:
    """One fact the agent could know by heart: the client's approved words, whole."""

    key: str
    text: str
    #: An English rendering used as a second matching key, never said.
    gloss: str | None = None
    written_at: datetime | None = None


@dataclass(slots=True)
class _Scored:
    candidate: Candidate
    score: float = 0.0
    calls: set[UUID] = field(default_factory=set)
    gap_calls: int = 0


@dataclass(frozen=True, slots=True)
class Chosen:
    key: str
    text: str
    #: Calls on which callers asked about it, within the window (and gaps' calls).
    asks: int


@dataclass(frozen=True, slots=True)
class Choice:
    items: tuple[Chosen, ...]
    budget_chars: int
    used_chars: int
    candidates: int
    calls_read: int


def key_of(value: str) -> str:
    return hashlib.sha256(_one_line(value).encode()).hexdigest()[:16]


def digest_of(texts: Sequence[str], *, searchable: bool) -> str:
    """What an agent's instructions hold of the knowledge: the facts, and whether they name
    the search (`searchable`), because either changing is a reason to republish."""
    payload = json.dumps({"searchable": searchable, "items": list(texts)}, ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def _one_line(value: str) -> str:
    return " ".join(value.split())


def block_chars(texts: Sequence[str]) -> int:
    """What `texts` add to the script as the known-facts section, separator included."""
    if not texts:
        return 0
    return len("\n".join([KNOWN_FACTS_LEAD, *(f"- {t}" for t in texts)])) + 2


# --- candidates -------------------------------------------------------------------------


def _paragraphs_of(chunk: LiveChunk) -> list[str]:
    flat = [_flat(p) for p in _PARAGRAPHS.split(chunk.content) if p.strip()]
    return [p for p in flat if _states_something(p)]


#: A paragraph that names its subject does it this early: "Delivery: within two days".
_SUBJECT_WITHIN: Final = 60


def _line_of(source: str, paragraph: str) -> str:
    """The paragraph as an agent carries it. One that does not say what it is about takes the
    name its owner gave the source: "We are open from 10 to 7" is "Timings: We are open..."."""
    # Imported here: `teach.facts` imports `kb.service`, which imports this module.
    from apps.api.teach.facts import FACTS_SOURCE_NAME

    line, name = _one_line(paragraph), _one_line(source)
    if source == FACTS_SOURCE_NAME or ":" in line[:_SUBJECT_WITHIN]:
        return line
    return line if line.casefold().startswith(name.casefold()) else f"{name}: {line}"


def candidates_of(chunks: Sequence[LiveChunk], *, excluded: Iterable[str] = ()) -> list[Candidate]:
    """Whole items, de-duplicated, in the client's own order. `excluded` are lines the
    instructions already hold, or that state nothing (the empty facts source's sentence)."""
    seen = {_one_line(e).casefold() for e in excluded}
    out: list[Candidate] = []
    for chunk in chunks:
        paragraphs = _paragraphs_of(chunk)
        # A chunk's gloss renders the whole chunk; it keys its paragraphs only when the
        # chunk is one paragraph, so a gloss never lends one paragraph another's words.
        gloss = chunk.gloss if len(paragraphs) == 1 else None
        for paragraph in paragraphs:
            said = _one_line(paragraph).casefold()
            if said in seen:
                continue
            seen.add(said)
            line = _line_of(chunk.source, paragraph)
            out.append(
                Candidate(key=key_of(line), text=line, gloss=gloss, written_at=chunk.written_at)
            )
    return out


@dataclass(frozen=True, slots=True)
class SearchKey:
    """What finds a fact besides its own words; neither is ever said."""

    #: The name its owner gave the source, then the heading it stands under, which its line
    #: leaves out: "what are your charges" finds "Blouse: Rs 450" in the source "Charges", and
    #: "shop timings" finds "We are open from 10 am" under the heading "Shop timings".
    headings: str
    #: The English line of the passage it is from, which an English question finds it by.
    gloss: str | None


def search_keys(chunks: Sequence[LiveChunk]) -> dict[str, SearchKey]:
    """Each live paragraph, as an agent carries it, to what the dashboard's search may find
    it by."""
    keys: dict[str, SearchKey] = {}
    for chunk in chunks:
        headings = chunk.source
        for paragraph in (_flat(p) for p in _PARAGRAPHS.split(chunk.content) if p.strip()):
            if _states_something(paragraph):
                keys[_line_of(chunk.source, paragraph)] = SearchKey(headings, chunk.gloss)
            else:
                headings = f"{chunk.source} {paragraph}"
    return keys


_ENDS_CLAUSE: Final = re.compile(r"[.:;,?!।]$")
_ENDS_STATEMENT: Final = re.compile(r"[.?!।]$")
#: A short line with no closing mark is a document's heading or caption, not a fact.
_HEADING_MAX_WORDS: Final = 8


def _states_something(paragraph: str) -> bool:
    """Whether a knowledge paragraph says something on its own. A document's headings and
    lead-ins ("On an Android phone", "The message tells you which of the two things is
    wrong:") are not facts, and carried by heart they crowd out the lines they introduce.
    A label with its value ("Support: 98xx", digits or a colon inside) stays: it is a fact
    with no full stop."""
    line = paragraph.rstrip()
    if line.endswith(":"):
        return False
    if _ENDS_STATEMENT.search(line):
        return True
    return ":" in line or any(c.isdigit() for c in line) or len(line.split()) > _HEADING_MAX_WORDS


def _flat(paragraph: str) -> str:
    """A paragraph's lines as one line the model reads as separate statements: a line with
    no closing mark gets a full stop, so "App address: x" and "Support: y" do not run
    together into "x Support". A section's title line already ends in its colon."""
    lines = [line.strip() for line in paragraph.split("\n") if line.strip()]
    return " ".join(
        line if n == len(lines) - 1 or _ENDS_CLAUSE.search(line) else f"{line}."
        for n, line in enumerate(lines)
    )


async def gather_candidates(session: AsyncSession, *, tenant_id: UUID) -> list[Candidate]:
    # Imported here: `kb.service` and `teach` import `agents`, which imports this module.
    from apps.api.kb.service import live_chunks
    from apps.api.teach.facts import NO_FACTS_BODY
    from apps.api.teach.pinned import list_pinned

    pinned = await list_pinned(session)
    return candidates_of(
        await live_chunks(session, tenant_id=tenant_id),
        excluded=(NO_FACTS_BODY, *(fact.answer for fact in pinned)),
    )


# --- demand -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Evidence:
    """One piece of demand: words, how much they weigh, and the call they came from."""

    words: str
    weight: float
    call_id: UUID | None = None
    #: An unanswered question's calls, counted as asks.
    gap_calls: int = 0


def decay(at: datetime | None, *, now: datetime) -> float:
    if at is None:
        return 1.0
    age_days = max((now - at).total_seconds(), 0.0) / 86400.0
    return float(0.5 ** (age_days / HALF_LIFE_DAYS))


async def gather_demand(
    session: AsyncSession, *, agent_id: UUID, now: datetime, script: str | None
) -> tuple[list[Evidence], int]:
    """The evidence for one agent, and how many calls it came from. Redacted text only
    (hard rule 6): `text_redacted` and its translation `text_en`, which is made from it."""
    evidence: list[Evidence] = []
    rows = (
        await session.execute(
            text(
                "SELECT t.text_redacted, t.text_en, c.id, c.agent_id, "
                "COALESCE(c.started_at, c.created_at) "
                "FROM transcript_turns t JOIN calls c ON c.id = t.call_id "
                "WHERE t.speaker = 'caller' AND COALESCE(c.started_at, c.created_at) >= :since "
                "ORDER BY COALESCE(c.started_at, c.created_at) DESC, t.idx LIMIT :cap"
            ),
            {"since": now - timedelta(days=WINDOW_DAYS), "cap": MAX_CALLER_TURNS},
        )
    ).all()
    calls: set[UUID] = set()
    for redacted, english, call_id, call_agent, at in rows:
        words = " ".join(part for part in (redacted, english) if part)
        if not words.strip():
            continue
        calls.add(call_id)
        own = 1.0 if call_agent == agent_id else OTHER_AGENT_WEIGHT
        evidence.append(Evidence(words=words, weight=own * decay(at, now=now), call_id=call_id))
    gaps = (
        await session.execute(
            text(
                "SELECT topic_key, topic_label, example_question_redacted, occurrence_count, "
                "call_count, last_seen_at, agent_id FROM knowledge_gaps "
                "WHERE last_seen_at >= :since ORDER BY last_seen_at DESC LIMIT 500"
            ),
            {"since": now - timedelta(days=GAP_WINDOW_DAYS)},
        )
    ).all()
    for key, label, question, occurrences, call_count, seen_at, gap_agent in gaps:
        own = 1.0 if gap_agent == agent_id else OTHER_AGENT_WEIGHT
        evidence.append(
            Evidence(
                words=f"{key.replace('_', ' ')} {label} {question or ''}",
                weight=GAP_WEIGHT * int(occurrences or 1) * own * decay(seen_at, now=now),
                gap_calls=int(call_count or 0),
            )
        )
    if script:
        evidence.append(Evidence(words=script, weight=SCRIPT_PRIOR))
    return evidence, len(calls)


# --- ranking ----------------------------------------------------------------------------


def _keys_of(value: str, withheld: Collection[str] = ()) -> tuple[frozenset[str], frozenset[str]]:
    from apps.api.insights.detection import topics_in
    from apps.api.retrieval.compiled_facts import tokens

    cleaned = _MASKS.sub(" ", value)
    return tokens(cleaned), topics_in(cleaned, withheld)


def rank(
    candidates: Sequence[Candidate],
    evidence: Sequence[Evidence],
    *,
    known: Iterable[str] = (),
    withheld: Collection[str] = (),
) -> list[_Scored]:
    """Every candidate with its demand score, most wanted first per character.

    A candidate's score is the sum over evidence of weight x match, where match is 1 for a
    shared topic plus the idf-weighted share of the candidate's content tokens the evidence
    names. Items nothing asked about score 0 and come last.
    """
    keyed: list[tuple[_Scored, frozenset[str], frozenset[str]]] = []
    by_token: dict[str, list[int]] = defaultdict(list)
    by_topic: dict[str, list[int]] = defaultdict(list)
    for i, candidate in enumerate(candidates):
        toks, topics = _keys_of(f"{candidate.text} {candidate.gloss or ''}", withheld)
        keyed.append((_Scored(candidate), toks, topics))
        for tok in toks:
            by_token[tok].append(i)
        for topic in topics:
            by_topic[topic].append(i)
    total = max(len(candidates), 1)
    idf = {tok: math.log(1.0 + total / len(hits)) for tok, hits in by_token.items()}
    norm = [math.sqrt(sum(idf[t] for t in toks)) or 1.0 for _s, toks, _p in keyed]

    for piece in evidence:
        toks, topics = _keys_of(piece.words, withheld)
        hit: dict[int, float] = defaultdict(float)
        for topic in topics:
            for i in by_topic.get(topic, ()):
                hit[i] += 1.0
        for tok in toks:
            for i in by_token.get(tok, ()):
                hit[i] += idf[tok] / norm[i]
        for i, match in hit.items():
            scored = keyed[i][0]
            scored.score += piece.weight * match
            if piece.call_id is not None:
                scored.calls.add(piece.call_id)
            scored.gap_calls += piece.gap_calls

    held = set(known)
    for scored, _toks, _topics in keyed:
        if scored.candidate.key in held:
            scored.score *= STICKINESS
    out = [scored for scored, _t, _p in keyed]
    out.sort(
        key=lambda s: (
            -s.score / max(len(s.candidate.text), MIN_DENSITY_CHARS),
            -s.score,
            s.candidate.key,
        )
    )
    return out


def choose(ranked: Sequence[_Scored], *, budget_chars: int) -> list[Chosen]:
    """Whole items in rank order while they fit; one that does not is skipped, never cut."""
    picked: list[Chosen] = []
    texts: list[str] = []
    for scored in ranked:
        if len(picked) >= MAX_ITEMS:
            break
        value = scored.candidate.text
        if len(value) > ITEM_MAX_CHARS or block_chars([*texts, value]) > budget_chars:
            continue
        texts.append(value)
        picked.append(
            Chosen(key=scored.candidate.key, text=value, asks=len(scored.calls) + scored.gap_calls)
        )
    return picked


def everything(candidates: Sequence[Candidate], *, budget_chars: int) -> list[Chosen] | None:
    """Every candidate, when they all fit; None when they have to be ranked."""
    if block_chars([c.text for c in candidates]) > budget_chars:
        return None
    return [Chosen(key=c.key, text=c.text, asks=0) for c in candidates]


# --- publish time -----------------------------------------------------------------------


def ceiling() -> int:
    settings = get_settings()
    return settings.hot_facts_max_chars if settings.hot_facts_enabled else 0


def fit(texts: Sequence[str], *, ceiling: int) -> list[str]:
    """The longest prefix of `texts` (rank order) whose section fits `ceiling`."""
    kept: list[str] = []
    for value in texts:
        if block_chars([*kept, value]) > ceiling:
            break
        kept.append(value)
    return kept


def with_known_facts(cfg: AgentConfig, texts: Sequence[str]) -> AgentConfig:
    """`cfg` with the agent's known facts in its script, cut by whole items from the
    least-asked end to the console ceiling, which may have come down since they were chosen."""
    kept = fit(texts, ceiling=ceiling())
    if not kept:
        return cfg
    return cfg.model_copy(update={"system_prompt": splice_known_facts(cfg.system_prompt, kept)})


# --- storage ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Stored:
    items: tuple[Chosen, ...]
    digest: str
    budget_chars: int
    used_chars: int
    candidates: int
    calls_read: int
    computed_at: datetime


async def load(session: AsyncSession, *, agent_id: UUID) -> Stored | None:
    row = (
        await session.execute(
            text(
                "SELECT items, digest, budget_chars, used_chars, candidates, calls_read, "
                "computed_at FROM agent_hot_facts WHERE agent_id = :aid"
            ),
            {"aid": agent_id},
        )
    ).first()
    if row is None:
        return None
    items = tuple(
        Chosen(key=str(i["key"]), text=str(i["text"]), asks=int(i.get("asks", 0)))
        for i in (row[0] or [])
    )
    return Stored(
        items=items,
        digest=str(row[1]),
        budget_chars=int(row[2]),
        used_chars=int(row[3]),
        candidates=int(row[4]),
        calls_read=int(row[5]),
        computed_at=row[6],
    )


async def carried_texts(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID
) -> tuple[str, ...]:
    """What a publish of this agent now puts in its instructions, for
    `agents/service._load_agent`: its stored choice, less anything that is no longer live, or
    everything when it fits and nobody has chosen yet (an agent just made)."""
    stored = await load(session, agent_id=agent_id)
    candidates = await gather_candidates(session, tenant_id=tenant_id)
    if stored is None:
        return tuple(i.text for i in everything(candidates, budget_chars=ceiling()) or ())
    live = {c.key for c in candidates}
    return tuple(item.text for item in stored.items if item.key in live)


async def _save(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID, choice: Choice, digest: str
) -> None:
    await session.execute(
        text(
            "INSERT INTO agent_hot_facts (id, tenant_id, agent_id, items, digest, budget_chars, "
            "used_chars, candidates, calls_read, computed_at, created_at, updated_at) VALUES "
            "(:id, :tid, :aid, CAST(:items AS jsonb), :digest, :budget, :used, :cands, :calls, "
            "now(), now(), now()) ON CONFLICT (agent_id) DO UPDATE SET items = EXCLUDED.items, "
            "digest = EXCLUDED.digest, budget_chars = EXCLUDED.budget_chars, "
            "used_chars = EXCLUDED.used_chars, candidates = EXCLUDED.candidates, "
            "calls_read = EXCLUDED.calls_read, computed_at = now(), updated_at = now()"
        ),
        {
            "id": uuid7(),
            "tid": tenant_id,
            "aid": agent_id,
            "items": json.dumps(
                [{"key": c.key, "text": c.text, "asks": c.asks} for c in choice.items],
                ensure_ascii=False,
            ),
            "digest": digest,
            "budget": choice.budget_chars,
            "used": choice.used_chars,
            "cands": choice.candidates,
            "calls": choice.calls_read,
        },
    )


# --- one agent's choice -----------------------------------------------------------------


async def request_recompute(session: AsyncSession, *, tenant_id: UUID) -> None:
    """Queue the choice for every agent of the client, in the caller's transaction, so the
    knowledge change and the promise to act on it commit together."""
    from apps.api.reliability.service import enqueue_outbox

    await enqueue_outbox(session, job=RECOMPUTE_JOB, payload={"tenant_id": str(tenant_id)})


async def request_daily(session: AsyncSession, *, tenant_id: UUID, day: str) -> None:
    """The nightly sweep's queueing: at most once per client per IST `day`, so a retried
    tick queues nothing twice."""
    from apps.api.reliability.service import enqueue_outbox_once

    await enqueue_outbox_once(
        session,
        job=RECOMPUTE_JOB,
        payload={"tenant_id": str(tenant_id), "trigger": "daily"},
        dedupe_key=f"hot-facts:{tenant_id}:{day}",
    )


Outcome = Literal["unchanged", "changed", "republished", "not_applicable"]


@dataclass(frozen=True, slots=True)
class Refreshed:
    outcome: Outcome
    #: The knowledge did not all fit and the calls were not read (`by_demand=False`): the
    #: ranked choice is still owed.
    ranking_owed: bool = False
    #: Nobody had chosen for this agent before.
    first: bool = False


async def _ranked(
    session: AsyncSession,
    candidates: Sequence[Candidate],
    stored: Stored | None,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    budget: int,
    now: datetime,
) -> tuple[list[Chosen], int]:
    # Imported here for the import cycle `gather_candidates` names.
    from apps.api.insights.detection import withheld_topics
    from apps.api.tenancy.business_copy import capabilities_for

    script = (
        await session.execute(
            text(
                "SELECT pv.body FROM agents a JOIN prompt_versions pv "
                "ON pv.id = COALESCE(a.live_prompt_id, a.system_prompt_id) WHERE a.id = :aid"
            ),
            {"aid": agent_id},
        )
    ).scalar()
    evidence, calls_read = await gather_demand(session, agent_id=agent_id, now=now, script=script)
    ranked = rank(
        candidates,
        evidence,
        known=[i.key for i in stored.items] if stored else (),
        # The gap detector's topics, less those this business cannot have.
        withheld=withheld_topics(await capabilities_for(session, tenant_id)),
    )
    return choose(ranked, budget_chars=budget), calls_read


async def refresh_agent(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    by_demand: bool = True,
    now: datetime | None = None,
) -> Refreshed:
    """Bring one agent up to the client's knowledge: choose and store its known facts,
    recompile its facts block, and republish it once if it is published and either changed.

    Idempotent: the same knowledge and calls choose the same set, and an unchanged set
    writes no version and republishes nothing. The caller holds the tenant's knowledge lock
    (`kb.service.lock_tenant_knowledge`), the order every publish path keeps.

    `by_demand` False leaves the calls unread, for a change somebody is waiting on: what is
    no longer live goes at once, and the ranked choice is left to the worker."""
    from apps.api.agents.t0 import recompile_t0
    from apps.api.kb.service import has_searchable_knowledge

    known = (
        await session.execute(
            text(
                "SELECT 1 FROM agents WHERE id = :aid AND deleted_at IS NULL "
                "AND status <> 'archived'"
            ),
            {"aid": agent_id},
        )
    ).first()
    if known is None:
        return Refreshed("not_applicable")
    stored = await load(session, agent_id=agent_id)
    candidates = await gather_candidates(session, tenant_id=tenant_id)
    budget = ceiling()
    searchable = await has_searchable_knowledge(session)
    calls_read, owed = 0, False
    chosen = everything(candidates, budget_chars=budget)
    if chosen is None and budget == 0:
        chosen = []
    if chosen is None and by_demand:
        chosen, calls_read = await _ranked(
            session,
            candidates,
            stored,
            tenant_id=tenant_id,
            agent_id=agent_id,
            budget=budget,
            now=now or datetime.now(UTC),
        )
    elif chosen is None:
        live = {c.key for c in candidates}
        chosen = [item for item in stored.items if item.key in live] if stored else []
        calls_read, owed = stored.calls_read if stored else 0, True
    texts = [c.text for c in chosen]
    digest = digest_of(texts, searchable=searchable)
    # What an agent nobody has chosen for was last published with is not on record, so it is
    # published once more unless there is nothing to know and nothing to search.
    before = stored.digest if stored else digest_of((), searchable=False)
    changed = before != digest
    if stored is None or changed or stored.candidates != len(candidates) or by_demand:
        await _save(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            choice=Choice(
                items=tuple(chosen),
                budget_chars=budget,
                used_chars=block_chars(texts),
                candidates=len(candidates),
                calls_read=calls_read,
            ),
            digest=digest,
        )
    version = await recompile_t0(
        session, tenant_id=tenant_id, agent_id=agent_id, facts_changed=changed
    )
    if changed:
        # Counts only: the facts are the client's own words (hard rule 6).
        log.info(
            "hot_facts_chosen",
            extra={
                "agent_id": str(agent_id),
                "items": len(chosen),
                "used_chars": block_chars(texts),
                "budget_chars": budget,
                "candidates": len(candidates),
                "calls_read": calls_read,
            },
        )
    published = (changed or version is not None) and await _is_published(session, agent_id)
    outcome: Outcome = (
        "republished" if published else "changed" if changed or version is not None else "unchanged"
    )
    return Refreshed(outcome, ranking_owed=owed, first=stored is None)


async def _is_published(session: AsyncSession, agent_id: UUID) -> bool:
    from apps.api.agents.models import is_published

    status = (
        await session.execute(text("SELECT status FROM agents WHERE id = :aid"), {"aid": agent_id})
    ).scalar_one()
    return is_published(status)


# --- what the owner sees ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class KnownFactsView:
    enabled: bool
    by_heart: tuple[Chosen, ...]
    looked_up: tuple[str, ...]
    looked_up_total: int
    used_chars: int
    budget_chars: int
    calls_read: int
    computed_at: datetime | None


#: Looked-up facts listed on the agent's Training tab; the rest are counted.
LOOKED_UP_SHOWN: Final = 20


async def view(session: AsyncSession, *, tenant_id: UUID, agent_id: UUID) -> KnownFactsView:
    """What this agent knows by heart and what it looks up, for the Training tab and Pip.
    The by-heart list is the stored choice; the looked-up list is every other live fact."""
    stored = await load(session, agent_id=agent_id)
    candidates = await gather_candidates(session, tenant_id=tenant_id)
    live = {c.key for c in candidates}
    chosen = (
        tuple(i for i in stored.items if i.key in live)
        if stored
        else tuple(everything(candidates, budget_chars=ceiling()) or ())
    )
    held = set(fit([i.text for i in chosen], ceiling=ceiling()))
    by_heart = tuple(i for i in chosen if i.text in held)
    rest = [c.text for c in candidates if c.text not in held]
    return KnownFactsView(
        enabled=get_settings().hot_facts_enabled,
        by_heart=by_heart,
        looked_up=tuple(rest[:LOOKED_UP_SHOWN]),
        looked_up_total=len(rest),
        used_chars=block_chars([i.text for i in by_heart]),
        budget_chars=ceiling(),
        calls_read=stored.calls_read if stored else 0,
        computed_at=stored.computed_at if stored else None,
    )


__all__ = [
    "HALF_LIFE_DAYS",
    "ITEM_MAX_CHARS",
    "LOOKED_UP_SHOWN",
    "MAX_ITEMS",
    "RECOMPUTE_JOB",
    "STICKINESS",
    "WINDOW_DAYS",
    "Candidate",
    "Choice",
    "Chosen",
    "Evidence",
    "KnownFactsView",
    "Outcome",
    "Refreshed",
    "SearchKey",
    "Stored",
    "block_chars",
    "candidates_of",
    "carried_texts",
    "ceiling",
    "choose",
    "decay",
    "digest_of",
    "everything",
    "fit",
    "gather_candidates",
    "gather_demand",
    "key_of",
    "load",
    "rank",
    "refresh_agent",
    "request_daily",
    "request_recompute",
    "search_keys",
    "view",
    "with_known_facts",
]
