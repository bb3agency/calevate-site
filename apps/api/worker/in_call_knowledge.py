"""What the business's own knowledge says, asked by its agent in the middle of a call (D-1097).

No engine keeps the business's knowledge, so an agent asks here for what its instructions do not
hold, and the answer comes from our own store in the caller's own tenant session. It always
searches `kb_chunks`, whatever the dashboard's store setting says (D-1142).

THE CALLER HEARS THIS AS SILENCE. Two searches start together: the full one, which asks a model
for the question's meaning, and the words alone, which asks nobody. The full one answers if it
is back inside `FULL_SEARCH_S`; otherwise the words do. What an account may not or cannot ask by
meaning (Pip is off, no price recorded) is answered by the words at once, with no wait.

The question's vector is bought with no transaction open, and paid for on our books afterwards in
a transaction of its own: the books hold one row for the whole platform's month, and a caller
must not wait for whoever is holding it. A search that missed its moment is left to finish for
`ABANDON_S`, because its vector is kept for the next time somebody asks the same thing.

HARD RULE 6: counts and an outcome word in logs; never the question, which is the caller's, and
never a passage.
"""

from __future__ import annotations

import array
import asyncio
import base64
import hashlib
import time
from collections.abc import Coroutine
from typing import Any, Final
from uuid import UUID

from redis.exceptions import RedisError
from whyb_shared.engine import neutralise_markers
from whyb_shared.retrieval import RetrievalRequest, RetrievalResult

from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.retrieval.cache import QuestionNotCacheableError, normalise
from apps.api.retrieval.embedding import (
    ASSIST_FEATURE_KB_SEARCH,
    EMBEDDING_DIMS,
    EMBEDDING_MODEL,
    NO_VECTOR,
    QuestionVector,
    buy_question_vector,
    question_leg,
    record_question_vector,
)
from apps.api.retrieval.pgvector import PgVectorRetriever
from apps.api.teach.facts import FACTS_SOURCE_NAME

log = get_logger(__name__)

#: How long the caller waits for the better answer.
FULL_SEARCH_S: Final = 0.9
#: How long after that the words alone may still take: about a second in all. How long Bolna
#: waits for a tool no page of its docs says (`runbooks/bolna.md`, what only a real account can
#: prove).
WORDS_SEARCH_S: Final = 0.6
#: When a search nobody is waiting for any more gives its database connection back.
ABANDON_S: Final = 4.0
QUESTION_CHARS: Final = 300

#: How long a question's vector is kept. It is the question's alone, so no change to the
#: knowledge can make it wrong; this only bounds the memory.
_VECTOR_TTL_S: Final = 24 * 3600
#: Searches by meaning in a row, over every account, that were allowed and came to nothing in
#: time before an operator is told.
MISSES_BEFORE_ALARM: Final = 5
_MISSES_KEY: Final = "whyb:in-call-meaning-misses"
_MISSES_TTL_S: Final = 3600

FOUND_SAY: Final = (
    "Answer from 'facts' only, in one or two short sentences, in the caller's language. If "
    "'facts' does not answer what they asked, treat it as not known: do NOT guess."
)
NOT_FOUND_SAY: Final = (
    "This business's knowledge does not answer that. Do NOT guess. Tell the caller you do not "
    "have that detail, and do what your instructions say for a question you cannot answer."
)
UNAVAILABLE_SAY: Final = (
    "The knowledge search could not be reached just now. Answer only from what your "
    "instructions already give you, and do NOT guess the rest."
)

#: Work still finishing after its caller was answered: held so it is not collected.
_finishing: set[asyncio.Task[Any]] = set()


def _vector_key(tenant_id: UUID, question: str) -> str | None:
    """None for a question that carries something personal (`retrieval/cache.normalise`)."""
    try:
        digest = hashlib.sha256(normalise(question).encode()).hexdigest()[:32]
    except QuestionNotCacheableError:
        return None
    return f"retrieval:v:v1:{tenant_id}:{EMBEDDING_MODEL}:{EMBEDDING_DIMS}:{digest}"


async def _kept_vector(key: str | None) -> list[float] | None:
    if key is None:
        return None
    try:
        raw = await get_redis().get(key)
    except RedisError:
        return None
    if raw is None:
        return None
    held = array.array("f")
    held.frombytes(base64.b64decode(raw))
    return held.tolist() if len(held) == EMBEDDING_DIMS else None


async def _keep_vector(key: str | None, vector: list[float]) -> None:
    if key is None:
        return
    packed = base64.b64encode(array.array("f", vector).tobytes()).decode()
    try:
        await get_redis().set(key, packed, ex=_VECTOR_TTL_S)
    except RedisError as failure:
        log.warning("in_call_vector_not_kept", extra={"error": type(failure).__name__})


async def _settle(tenant_id: UUID, bought: QuestionVector) -> None:
    async with tenant_session(tenant_id) as session:
        await record_question_vector(
            session, tenant_id=tenant_id, bought=bought, feature=ASSIST_FEATURE_KB_SEARCH
        )


async def _note_meaning(*, in_time: bool) -> None:
    """Count searches by meaning that were allowed and were no use to the caller, so falling
    back to the words is seen by somebody. A provider that refuses also raises its own alarm
    (`provider_health`); this one covers an answer that always comes too late."""
    try:
        redis = get_redis()
        if in_time:
            await redis.delete(_MISSES_KEY)
            return
        misses = int(await redis.incr(_MISSES_KEY))
        await redis.expire(_MISSES_KEY, _MISSES_TTL_S)
    except RedisError:
        return
    if misses == MISSES_BEFORE_ALARM:
        alert(
            "CORE_LOGIC",
            "in_call_meaning_search_failing",
            detail=(
                f"{misses} searches by meaning in a row failed or came back after the "
                f"{FULL_SEARCH_S} s a caller is kept waiting, so agents on calls are answering "
                "from a search on words alone."
            ),
            episode="in_call_meaning_search",
        )


async def _vector(tenant_id: UUID, question: str) -> QuestionVector:
    key = _vector_key(tenant_id, question)
    async with tenant_session(tenant_id) as session:
        leg = await question_leg(session, tenant_id=tenant_id, feature=ASSIST_FEATURE_KB_SEARCH)
    if leg is None:
        return NO_VECTOR
    kept = await _kept_vector(key)
    if kept is not None:
        return QuestionVector(vector=kept)
    bought = await buy_question_vector(
        leg, question, feature=ASSIST_FEATURE_KB_SEARCH, timeout_s=ABANDON_S
    )
    _start(_settle(tenant_id, bought), kind="bill")
    if bought.vector is not None:
        _start(_keep_vector(key, bought.vector), kind="keep")
    return bought


async def _full(tenant_id: UUID, question: str, caller_words: str) -> RetrievalResult | None:
    """The search by meaning and words; None when this account's questions have no meaning to
    search by, or it could not be had."""
    started = time.monotonic()
    asked = NO_VECTOR
    found = False
    try:
        async with asyncio.timeout(ABANDON_S):
            asked = QuestionVector(vector=None, failed=True)
            asked = await _vector(tenant_id, question)
            if asked.vector is None:
                return None
            result = await _search(tenant_id, question, caller_words, asked=asked)
            found = True
            return result
    finally:
        if asked.vector is not None or asked.failed:
            in_time = found and time.monotonic() - started <= FULL_SEARCH_S
            _start(_note_meaning(in_time=in_time), kind="count")


async def _words(tenant_id: UUID, question: str, caller_words: str) -> RetrievalResult:
    async with asyncio.timeout(ABANDON_S):
        return await _search(tenant_id, question, caller_words, asked=None)


async def _search(
    tenant_id: UUID, question: str, caller_words: str, *, asked: QuestionVector | None
) -> RetrievalResult:
    async with tenant_session(tenant_id) as session:
        store = PgVectorRetriever(session, words_only=asked is None, asked=asked, also=caller_words)
        result = await store.retrieve(
            RetrievalRequest(
                tenant_id=tenant_id,
                question=question,
                k=get_settings().in_call_knowledge_passages,
                tier="t3",
                allow_degrade=True,
            )
        )
    if store.best_distance is not None:
        log.info(
            "in_call_knowledge_distance",
            extra={"tenant_id": str(tenant_id), "best_distance": round(store.best_distance, 4)},
        )
    return result


def _start[T](work: Coroutine[Any, Any, T], *, kind: str) -> asyncio.Task[T]:
    task = asyncio.create_task(work)
    _finishing.add(task)

    def done(finished: asyncio.Task[T]) -> None:
        # Every failure is logged here, once, rather than where the caller waits: a search
        # the caller stopped waiting for (the usual way a stuck meaning search ends, at
        # `ABANDON_S`) fails after nobody is awaiting it.
        _finishing.discard(finished)
        if finished.cancelled():
            return
        failure = finished.exception()
        if failure is not None:
            log.warning(
                "in_call_knowledge_failed",
                extra={"search": kind, "error": type(failure).__name__},
            )

    task.add_done_callback(done)
    return task


async def _answer(
    task: asyncio.Task[RetrievalResult] | asyncio.Task[RetrievalResult | None], within: float
) -> RetrievalResult | None:
    """The search's result inside `within` seconds; None when it is late or failed (the
    failure is logged by `_start`'s callback)."""
    # `asyncio.wait` neither raises the search's failure nor cancels it when time runs out.
    done, _ = await asyncio.wait({task}, timeout=within)
    if not done or task.cancelled() or task.exception() is not None:
        return None
    return task.result()


def _facts(result: RetrievalResult) -> str:
    """The passages as one bounded text, whole passages only past the first. A client's own
    words are read by the model as an answer, so they pass the prompt's one marker gate.

    Each begins with the name its owner gave the source: a piece from the middle of a price list
    can be a figure with nothing saying what it is the price of."""
    kept: list[str] = []
    used = 0
    most = get_settings().in_call_knowledge_chars
    for passage in result.passages:
        name = " ".join(passage.provenance.label.split())
        words = " ".join(passage.text.split())
        if name != FACTS_SOURCE_NAME and not words.casefold().startswith(name.casefold()):
            words = f"{name}: {words}"
        words = neutralise_markers(words)
        if kept and used + len(words) > most:
            break
        kept.append(words[:most])
        used += len(words)
    return "\n\n".join(kept)


async def search_knowledge(
    *, tenant_id: UUID, question: str, caller_words: str = ""
) -> dict[str, str]:
    """The answer an agent gets: what was found, and what to do with it. `question` is in
    English; `caller_words` is how the caller put it, in their own language."""
    said = caller_words.strip()[:QUESTION_CHARS]
    asked = question.strip()[:QUESTION_CHARS] or said
    if not asked:
        return {"status": "nothing_found", "say": NOT_FOUND_SAY}
    full = _start(_full(tenant_id, asked, said), kind="full")
    words = _start(_words(tenant_id, asked, said), kind="words")
    result = await _answer(full, FULL_SEARCH_S)
    searched = "full"
    if result is None or not result.passages:
        by_words = await _answer(words, WORDS_SEARCH_S)
        if by_words is not None and (result is None or by_words.passages):
            result, searched = by_words, "words"
    if result is None:
        log.warning("in_call_knowledge_unavailable", extra={"tenant_id": str(tenant_id)})
        return {"status": "unavailable", "say": UNAVAILABLE_SAY}
    facts = _facts(result)
    log.info(
        "in_call_knowledge_answered",
        extra={
            "tenant_id": str(tenant_id),
            "searched": searched,
            "passages": len(result.passages),
        },
    )
    if not facts:
        return {"status": "nothing_found", "say": NOT_FOUND_SAY}
    return {"status": "found", "facts": facts, "say": FOUND_SAY}


__all__ = [
    "FOUND_SAY",
    "FULL_SEARCH_S",
    "MISSES_BEFORE_ALARM",
    "NOT_FOUND_SAY",
    "UNAVAILABLE_SAY",
    "WORDS_SEARCH_S",
    "search_knowledge",
]
