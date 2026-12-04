"""The questions an account's agents need answered, in one list (D-893, PIP-AGENT-PLAN §5).

Three kinds of question, merged by topic key so one subject is asked once:

1. **Callers asked it** (`callers`): open knowledge gaps, every agent's gaps on one topic
   together, ranked by the calls they cost. The quote is the caller's redacted words.
2. **Practice callers need it** (`practice`): a fact callers commonly ask for that nothing
   the business gave has (`test_conversations.missing_facts`, today prices), the same
   reading that writes "Add your prices first" above a practice run.
3. **Setup leaves it open** (`setup`): opening hours and the address, which the after-hours
   branch and every "where are you?" depend on (`business_profile.BLOCKER_STEPS`), while
   neither the profile nor a fact gives them; and each fact the business type asks for
   (`verticals.json` `facts`) that the profile does not hold yet, so a shop is asked where it
   delivers and a coaching centre when its batches run, never the other way round.

A question is answered through the teach path: the answer becomes a fact every agent searches
(`facts.add_facts`, D-821's store), the topic's open gaps close as taught, and the facts
source is republished so the next call carries it. "Not something we answer" closes the
gaps as dismissed. A practice or setup question has no gap to close, so its settlement is
kept in `teach_questions`; a later gap on the same topic asks it again, because a caller did.

A practice or setup question is left out once a grounded draft for its current inputs exists:
the business already said it, and the model reads any language where `_HOURS_PATTERN` and
`_ADDRESS_PATTERN` read only English and the founder's word lists. They stay as the free
first pass, so a covered question is not drafted at all.

DRAFTS. Where what the business already gave us (its profile, its facts, its earlier answers,
its files) answers a question, Pip drafts the answer and names that source; a draft without
a source is never offered. Drafting calls a model, so it runs in the worker
(`workers/teach_questions.py`), never here. A read queues at most `MAX_DRAFTS_PER_READ`
drafts, each once per change of its inputs (the `teach_questions` row), and a cached draft
is reused until those inputs change.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from calevate_shared.call_words import Live as _Live
from calevate_shared.call_words import extend as _extend
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.test_conversations import PRICE_PATTERN, missing_facts
from apps.api.core.errors import ProblemError
from apps.api.db.base import uuid7
from apps.api.insights.detection import withheld_topics
from apps.api.reliability.service import enqueue_outbox
from apps.api.retrieval.query_terms import expanded
from apps.api.retrieval.query_terms import words as query_words
from apps.api.teach import facts as fact_store
from apps.api.teach.models import MAX_DISMISS_REASON_CHARS, MAX_QUESTION_KEY_CHARS
from apps.api.tenancy.business_copy import Capabilities, capabilities_for
from apps.api.tenancy.business_profile import (
    Profile,
    fact_slots,
    fact_words,
    load_profile,
    profile_fact_lines,
)

#: The worker job that drafts one question's answer (`workers/teach_questions.py`).
DRAFT_JOB: Final = "draft_teach_question"
MAX_QUESTIONS: Final = 50
#: Drafts one read may queue: the top of the list is what the owner answers first.
MAX_DRAFTS_PER_READ: Final = 10
#: Minutes a draft may stay `queued` before the list stops showing it as being written. A
#: run that died outright (no try left, a worker lost) never settles its row, and the job is
#: queued once per inputs, so without this the question shimmered "drafting" for ever. The
#: draft is one model call, well inside the worker's 5-minute job limit.
DRAFT_STALE_MINUTES: Final = 15

Why = Literal["callers", "practice", "setup"]
SourceKind = Literal["profile", "fact", "answer", "file"]

#: The plain question for each canonical gap topic (`insights/detection._TOPICS`). A topic
#: made from a caller's own words is asked in those (redacted) words instead.
TOPIC_QUESTIONS: Final[dict[str, str]] = {
    "pricing": "What do your products or services cost?",
    "refund": "Do you give refunds or take returns?",
    "warranty": "Is there a warranty?",
    "delivery": "Do you deliver, and where?",
    "timings": "When are you open?",
    "location": "Where are you, and how do callers find you?",
    "availability": "What do you have in stock?",
    "booking": "How can callers book?",
    "offers": "Do you have any offers or discounts now?",
    "payment": "How can customers pay?",
    "documents": "What documents do customers need?",
}

#: Something that reads as opening times in a fact or a document. Postgres regex.
#: The Indian-language words of both are the founder's (`call_words.json`).
_HOURS_PATTERN: Final = _Live(
    lambda: _extend(
        r"\m[0-9]{1,2}(:[0-9]{2})?\s*(am|pm)\M|o'?clock|\mopen(s|ing)?\M|\mclosed\M|\mtimings?\M"
        r"|\mhours\M",
        "teach_questions._HOURS_PATTERN",
    ),
    postgres=True,
)
#: Something that reads as an address.
_ADDRESS_PATTERN: Final = _Live(
    lambda: _extend(
        r"\maddress|\mroad\M|\mstreet|nagar\M|\mnear\M|\mopposite\M|\mlocated|\mbranch",
        "teach_questions._ADDRESS_PATTERN",
    ),
    postgres=True,
)

_WHY_ORDER: Final[dict[Why, int]] = {"callers": 0, "practice": 1, "setup": 2}


@dataclass(frozen=True, slots=True)
class Question:
    key: str
    question: str
    topic: str
    why: Why
    #: Calls on which a caller asked it; 0 for practice and setup questions.
    callers: int
    times: int
    agent_ids: tuple[UUID, ...]
    latest_call_id: UUID | None
    latest_at: datetime | None
    #: What a caller said, redacted (hard rule 6); None for practice and setup questions.
    example: str | None
    draft: str | None = None
    draft_source_kind: SourceKind | None = None
    draft_source_label: str | None = None
    drafting: bool = False


@dataclass(frozen=True, slots=True)
class QuestionList:
    items: list[Question]
    open_count: int


_GAPS_SQL: Final = (
    "SELECT g.topic_key, min(g.topic_label) AS label, sum(g.call_count) AS calls, "
    "  sum(g.occurrence_count) AS times, array_agg(DISTINCT g.agent_id) AS agents, "
    "  max(g.last_seen_at) AS last_seen, "
    "  (array_agg(g.example_question_redacted ORDER BY g.last_seen_at DESC))[1] AS example, "
    "  (SELECT o.call_id FROM knowledge_gap_occurrences o WHERE o.topic_key = g.topic_key "
    "   AND (CAST(:aid AS uuid) IS NULL OR o.agent_id = CAST(:aid AS uuid)) "
    "   ORDER BY o.created_at DESC LIMIT 1) AS last_call "
    "FROM knowledge_gaps g WHERE g.status = 'open' "
    "  AND (CAST(:aid AS uuid) IS NULL OR g.agent_id = CAST(:aid AS uuid)) "
    "GROUP BY g.topic_key ORDER BY calls DESC, last_seen DESC LIMIT :limit"
)

#: A topic is covered when the facts, the live documents, or an agent's own script says it
#: (A-20): an owner whose script states the hours was being asked for the hours again.
_COVERED_SQL: Final = (
    "SELECT EXISTS (SELECT 1 FROM kb_facts WHERE removed_at IS NULL AND text ~* :pattern) "
    "OR EXISTS (SELECT 1 FROM kb_documents d JOIN kb_sources s ON s.id = d.source_id "
    "WHERE s.is_active AND s.published_at IS NOT NULL AND d.content ~* :pattern) "
    "OR EXISTS (SELECT 1 FROM agents a JOIN prompt_versions pv "
    "ON pv.id = COALESCE(a.system_prompt_id, a.live_prompt_id) "
    "WHERE a.deleted_at IS NULL AND pv.body ~* :pattern)"
)

#: What a draft is written from, as change markers: any edit to the facts, the profile, the
#: live knowledge or the earlier answers moves it, and nothing else does.
_INPUTS_SQL: Final = (
    "SELECT concat_ws('|', "
    "(SELECT COALESCE(max(updated_at)::text, '-') || ':' || count(*) FROM kb_facts "
    " WHERE removed_at IS NULL), "
    "(SELECT COALESCE(max(updated_at)::text, '-') FROM business_profiles), "
    "(SELECT COALESCE(max(updated_at)::text, '-') || ':' || count(*) FROM kb_sources "
    " WHERE is_active), "
    "(SELECT COALESCE(max(resolved_at)::text, '-') || ':' || count(*) FROM knowledge_gaps "
    " WHERE status = 'taught'))"
)


def _gap_question(
    key: str, label: str, example: str | None, withheld: frozenset[str] = frozenset()
) -> str:
    """The question for a gap. A canonical topic this business cannot have (an old gap filed
    before its capability profile, `detection.withheld_topics`) is asked in the caller's own
    words: "What do your products cost?" to a business that sells nothing is a wrong
    question, while what the caller asked is still worth an answer."""
    asked = None if key in withheld else TOPIC_QUESTIONS.get(key)
    if asked is not None:
        return asked
    return (example or "").strip() or label


async def _covered(session: AsyncSession, pattern: str) -> bool:
    return bool((await session.execute(text(_COVERED_SQL), {"pattern": pattern})).scalar())


async def _open_questions(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID | None
) -> list[Question]:
    rows = (await session.execute(text(_GAPS_SQL), {"aid": agent_id, "limit": MAX_QUESTIONS})).all()
    caps = await capabilities_for(session, tenant_id)
    withheld = withheld_topics(caps)
    found: dict[str, Question] = {}
    for r in rows:
        key = str(r.topic_key)
        found[key] = Question(
            key=key,
            question=_gap_question(key, str(r.label), r.example, withheld),
            topic=str(r.label),
            why="callers",
            callers=int(r.calls),
            times=int(r.times),
            agent_ids=tuple(sorted(r.agents)),
            latest_call_id=r.last_call,
            latest_at=r.last_seen,
            example=(r.example or None),
        )

    # The setup questions ask only for what this business has: no price list from one that
    # quotes none, no address from one callers never visit (`Capabilities`, False only).
    extra: list[Question] = []
    quotes_prices = (await fact_words(session, tenant_id=tenant_id)).quotes_prices
    if (
        quotes_prices
        and "prices" in await missing_facts(session)
        and not await _covered(session, PRICE_PATTERN())
    ):
        extra.append(_asked("pricing", "Pricing", "practice"))
    profile = await load_profile(session, tenant_id=tenant_id)
    if not profile.hours and not await _covered(session, _HOURS_PATTERN()):
        extra.append(_asked("timings", "Opening hours", "setup"))
    has_premises = caps.has_premises.applies is not False
    if has_premises and not profile.branches and not await _covered(session, _ADDRESS_PATTERN()):
        extra.append(_asked("location", "Location & directions", "setup"))
    extra.extend(
        await _slot_questions(
            session, tenant_id=tenant_id, answered=profile, withheld=withheld, caps=caps
        )
    )
    settled = await _settled_keys(session, [q.key for q in extra])
    for question in extra:
        if question.key not in found and question.key not in settled:
            found[question.key] = question

    return sorted(
        found.values(),
        key=lambda q: (
            -q.callers,
            _WHY_ORDER[q.why],
            -(q.latest_at.timestamp() if q.latest_at else 0.0),
            q.key,
        ),
    )


#: The key of a business-type fact question that answers no caller topic: `fact.<slot>`.
SLOT_KEY_PREFIX: Final = "fact."


async def _slot_questions(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    answered: Profile,
    withheld: frozenset[str],
    caps: Capabilities,
) -> list[Question]:
    """One setup question per fact the business type asks for that the profile does not
    hold. A slot that answers a caller topic is asked under that topic's key, so a caller's
    question and the slot are one question; a topic this business cannot have is skipped,
    and so is a slot every capability it needs is judged False for (`FactSlot.needs`)."""
    held = {fact.slot for fact in answered.facts if fact.slot is not None}
    out: list[Question] = []
    for slot in await fact_slots(session, tenant_id=tenant_id):
        if slot.key in held or (slot.topic is not None and slot.topic in withheld):
            continue
        if slot.needs and all(getattr(caps, need).applies is False for need in slot.needs):
            continue
        out.append(
            replace(
                _asked_as(slot.topic or f"{SLOT_KEY_PREFIX}{slot.key}", slot.label, "setup"),
                question=slot.question,
            )
        )
    return out


def _asked(key: str, topic: str, why: Why) -> Question:
    return replace(_asked_as(key, topic, why), question=TOPIC_QUESTIONS[key])


def _asked_as(key: str, topic: str, why: Why) -> Question:
    return Question(
        key=key,
        question=topic,
        topic=topic,
        why=why,
        callers=0,
        times=0,
        agent_ids=(),
        latest_call_id=None,
        latest_at=None,
        example=None,
    )


async def _settled_keys(session: AsyncSession, keys: list[str]) -> set[str]:
    if not keys:
        return set()
    rows = await session.execute(
        text(
            "SELECT question_key FROM teach_questions "
            "WHERE question_key = ANY(:keys) AND settled IS NOT NULL"
        ),
        {"keys": keys},
    )
    return {str(r[0]) for r in rows}


async def inputs_marker(session: AsyncSession) -> str:
    return str((await session.execute(text(_INPUTS_SQL))).scalar_one())


def inputs_hash(marker: str, question: Question) -> str:
    """The fingerprint of what one question's draft is written from."""
    return hashlib.sha256(f"{marker}\n{question.key}\n{question.question}".encode()).hexdigest()


async def list_questions(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent_id: UUID | None = None,
    queue_drafts: bool = False,
) -> QuestionList:
    """The open questions, most-asked first, each with its cached draft.

    `queue_drafts` lets this read queue the worker for questions whose draft is missing or
    was written from inputs that have since changed. A view-as read passes False: an
    operator looking must not spend the client's AI allowance."""
    questions = await _open_questions(session, tenant_id=tenant_id, agent_id=agent_id)
    if not questions:
        return QuestionList(items=[], open_count=0)
    marker = await inputs_marker(session)
    cached = {
        str(r.question_key): r
        for r in await session.execute(
            text(
                "SELECT question_key, inputs_hash, draft_status, draft, draft_source_kind, "
                "draft_source_label, "
                "updated_at < now() - make_interval(mins => :stale) AS draft_stale "
                "FROM teach_questions WHERE question_key = ANY(:keys)"
            ),
            {"keys": [q.key for q in questions], "stale": DRAFT_STALE_MINUTES},
        )
    }
    out: list[Question] = []
    queued = 0
    for question in questions:
        fingerprint = inputs_hash(marker, question)
        row = cached.get(question.key)
        if row is not None and row.inputs_hash == fingerprint:
            if row.draft_status == "ready" and question.why != "callers":
                # What the business already gave us answers it, in whatever language it
                # was written: the patterns above hear only English and the founder's
                # word lists. A caller's question stays, its draft offered, because
                # answering it closes the caller's gaps.
                continue
            if row.draft_status == "ready":
                question = replace(
                    question,
                    draft=row.draft,
                    draft_source_kind=row.draft_source_kind,
                    draft_source_label=row.draft_source_label,
                )
            elif row.draft_status == "queued" and not row.draft_stale:
                question = replace(question, drafting=True)
        elif queue_drafts and queued < MAX_DRAFTS_PER_READ:
            await _queue_draft(
                session, tenant_id=tenant_id, key=question.key, fingerprint=fingerprint
            )
            queued += 1
            question = replace(question, drafting=True)
        out.append(question)
    return QuestionList(items=out, open_count=len(out))


async def _queue_draft(
    session: AsyncSession, *, tenant_id: UUID, key: str, fingerprint: str
) -> None:
    """Mark the draft as being written for these inputs, and queue the worker when this call
    moved the row onto them. A draft from older inputs is cleared, so it is never offered stale.

    The row is the dedupe, not an outbox key: a key per fingerprint was spent for good, so
    inputs that went A, B and back to A left the row `queued` for A with no job ever coming.
    The upsert only writes when the fingerprint differs, and a concurrent read waits on the
    row lock and then writes nothing, so one move queues one job."""
    moved = await session.execute(
        text(
            "INSERT INTO teach_questions (id, tenant_id, question_key, inputs_hash, "
            "draft_status, created_at, updated_at) VALUES (:id, :tid, :key, :hash, 'queued', "
            "now(), now()) ON CONFLICT (tenant_id, question_key) DO UPDATE SET "
            "inputs_hash = EXCLUDED.inputs_hash, draft_status = 'queued', draft = NULL, "
            "draft_source_kind = NULL, draft_source_label = NULL, updated_at = now() "
            "WHERE teach_questions.inputs_hash IS DISTINCT FROM EXCLUDED.inputs_hash "
            "RETURNING id"
        ),
        {"id": uuid7(), "tid": tenant_id, "key": key, "hash": fingerprint},
    )
    if moved.first() is None:
        return
    await enqueue_outbox(
        session,
        job=DRAFT_JOB,
        payload={"tenant_id": str(tenant_id), "question_key": key, "inputs_hash": fingerprint},
    )


async def find_question(session: AsyncSession, *, tenant_id: UUID, key: str) -> Question:
    """One open question by key, or a 409 that says it is no longer waiting."""
    if not key or len(key) > MAX_QUESTION_KEY_CHARS:
        raise ProblemError.not_found("Question")
    for question in await _open_questions(session, tenant_id=tenant_id, agent_id=None):
        if question.key == key:
            return question
    raise ProblemError.conflict(
        "question_not_open",
        "This question was already answered or dismissed.",
        remediation="Reload the list of questions to answer.",
    )


@dataclass(frozen=True, slots=True)
class Settled:
    key: str
    #: The fact the answer became; None when the agents already knew those exact words.
    fact_id: UUID | None
    gaps_closed: int


async def _settle(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    key: str,
    settled: Literal["answered", "dismissed"],
    reason: str | None,
    by: UUID | None,
) -> None:
    await session.execute(
        text(
            "INSERT INTO teach_questions (id, tenant_id, question_key, settled, settled_reason, "
            "settled_by, settled_at, created_at, updated_at) VALUES (:id, :tid, :key, :settled, "
            ":reason, :by, now(), now(), now()) ON CONFLICT (tenant_id, question_key) DO UPDATE "
            "SET settled = EXCLUDED.settled, settled_reason = EXCLUDED.settled_reason, "
            "settled_by = EXCLUDED.settled_by, settled_at = now(), updated_at = now()"
        ),
        {
            "id": uuid7(),
            "tid": tenant_id,
            "key": key,
            "settled": settled,
            "reason": reason,
            "by": by,
        },
    )


async def _close_gaps(
    session: AsyncSession,
    *,
    key: str,
    status: Literal["taught", "dismissed"],
    resolution: str | None,
    by: UUID | None,
) -> int:
    # Every agent's open gap on this topic closes: the answer is a fact every agent carries
    # (D-689). `status = 'open'` in the WHERE is the compare-and-set that `insights.service.
    # _claim_gap` keeps for one gap: a gap settled meanwhile keeps its own resolution.
    rows = await session.execute(
        text(
            "UPDATE knowledge_gaps SET status = :status, resolution = :resolution, "
            "resolved_by = :by, resolved_at = now(), updated_at = now() "
            "WHERE topic_key = :key AND status = 'open' RETURNING id"
        ),
        {"key": key, "status": status, "resolution": resolution, "by": by},
    )
    return len(rows.all())


async def answer_question(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    key: str,
    answer: str,
    saved_by: UUID | None,
    client_user_id: UUID | None,
    auto_approve: bool,
) -> Settled:
    """Save the owner's answer as a fact every agent searches, and close the question. The
    facts lock is taken before the question is read, so of two people answering at once the
    second is told it was answered instead of adding a second answer."""
    await fact_store.lock_facts(session, tenant_id)
    question = await find_question(session, tenant_id=tenant_id, key=key)
    added = await fact_store.add_facts(
        session,
        tenant_id=tenant_id,
        texts=[answer],
        origin="call_gap" if question.why == "callers" else "taught",
        teaching_id=None,
        created_by=saved_by,
        auto_approve=auto_approve,
    )
    closed = await _close_gaps(
        session,
        key=key,
        status="taught",
        resolution=fact_store.clean_fact(answer),
        by=client_user_id,
    )
    await _settle(
        session, tenant_id=tenant_id, key=key, settled="answered", reason=None, by=client_user_id
    )
    return Settled(key=key, fact_id=added[0] if added else None, gaps_closed=closed)


async def dismiss_question(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    key: str,
    reason: str | None,
    client_user_id: UUID | None,
) -> Settled:
    """ "Not something we answer": the question leaves the list; occurrences stay, so a gap
    that keeps being asked still counts its calls."""
    await find_question(session, tenant_id=tenant_id, key=key)
    note = " ".join((reason or "").split())[:MAX_DISMISS_REASON_CHARS] or None
    closed = await _close_gaps(
        session, key=key, status="dismissed", resolution=note, by=client_user_id
    )
    await _settle(
        session,
        tenant_id=tenant_id,
        key=key,
        settled="dismissed",
        reason=note,
        by=client_user_id,
    )
    return Settled(key=key, fact_id=None, gaps_closed=closed)


# --- what a draft is written from (read by the worker) -----------------------------


@dataclass(frozen=True, slots=True)
class Source:
    kind: SourceKind
    #: How the owner reads the source beside the draft.
    label: str
    text: str


MAX_SOURCES: Final = 40
MAX_FILES: Final = 3
MAX_FILE_EXCERPT: Final = 1500
MAX_ANSWERS: Final = 20


_STOPWORDS: Final = frozenset(
    {
        "what",
        "when",
        "where",
        "how",
        "your",
        "you",
        "the",
        "and",
        "are",
        "any",
        "can",
        "for",
        "have",
        "now",
        "with",
        "there",
        "they",
        "this",
        "that",
        "callers",
        "find",
        "give",
        "take",
    }
)


def search_words(value: str) -> str:
    """`value`'s content words joined with `or`, for `websearch_to_tsquery`: a file that
    names any of them is a candidate, ranked by how many it names. Only letters and digits
    pass, so nothing in the question can be read as query syntax."""
    words: list[str] = []
    for word in query_words(expanded(value)):
        if len(word) >= 3 and word not in _STOPWORDS and word not in words:
            words.append(word)
    return " or ".join(words[:12])


#: A file's words and its English gloss, so a question asked in English finds a passage the
#: business wrote in its own script. The excerpt shown is always the business's own words.
_DRAFT_TSV: Final = "to_tsvector('simple', d.content || ' ' || coalesce(d.gloss, ''))"


async def draft_sources(
    session: AsyncSession, *, tenant_id: UUID, question: Question
) -> list[Source]:
    """Everything the business gave us that could answer `question`, bounded: its profile,
    its facts, its earlier answers to callers' questions, and the files whose words best
    match the question. The owner's own content (tenant-authored); no caller's words."""
    sources: list[Source] = [
        Source("profile", "Your business profile", line)
        for line in await profile_fact_lines(session, tenant_id=tenant_id)
    ]
    sources.extend(
        Source("fact", "What you taught", fact.text)
        for fact in await fact_store.list_facts(session)
    )
    answers = await session.execute(
        text(
            "SELECT topic_label, resolution FROM knowledge_gaps WHERE status = 'taught' "
            "AND COALESCE(resolution, '') <> '' ORDER BY resolved_at DESC NULLS LAST LIMIT :limit"
        ),
        {"limit": MAX_ANSWERS},
    )
    sources.extend(
        Source("answer", f"Your answer about {r.topic_label}", str(r.resolution)) for r in answers
    )
    files = await session.execute(
        text(
            "SELECT s.name, left(d.content, :excerpt) AS excerpt FROM kb_documents d "
            "JOIN kb_sources s ON s.id = d.source_id "
            "WHERE s.is_active AND s.published_at IS NOT NULL AND s.name <> :facts "
            f"AND {_DRAFT_TSV} @@ websearch_to_tsquery('simple', :q) "
            f"ORDER BY ts_rank({_DRAFT_TSV}, "
            "websearch_to_tsquery('simple', :q)) DESC LIMIT :limit"
        ),
        {
            "excerpt": MAX_FILE_EXCERPT,
            "facts": fact_store.FACTS_SOURCE_NAME,
            "q": search_words(f"{question.topic} {question.question}"),
            "limit": MAX_FILES,
        },
    )
    sources.extend(Source("file", str(r.name), str(r.excerpt)) for r in files)
    return sources[:MAX_SOURCES]


__all__ = [
    "DRAFT_JOB",
    "MAX_DRAFTS_PER_READ",
    "MAX_QUESTIONS",
    "SLOT_KEY_PREFIX",
    "TOPIC_QUESTIONS",
    "Question",
    "QuestionList",
    "Settled",
    "Source",
    "answer_question",
    "dismiss_question",
    "draft_sources",
    "find_question",
    "inputs_hash",
    "inputs_marker",
    "list_questions",
]
