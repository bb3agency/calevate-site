"""What the business's own knowledge says, asked by its agent in the middle of a call (D-1097).

ThinnestAI keeps a copy of a client's knowledge and searches it inside the call. Bolna's takes
only files and web addresses and our own call loop has none, so on both the agent asks here and
the answer comes from the store the dashboard already searches (`retrieval/service.look_up`),
in the caller's own tenant session.

THE CALLER HEARS THIS AS SILENCE. Two searches start together: the full one, which asks a model
for the question's meaning, and the words alone, which asks nobody. The full one answers if it
is back inside `FULL_SEARCH_S` with something from the documents; otherwise the words do. A full
search that missed its moment is left to finish for `ABANDON_S`, because it has been paid for and
its answer is cached for the next time somebody asks the same thing.

HARD RULE 6: counts and an outcome word in logs; never the question, which is the caller's, and
never a passage.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any, Final
from uuid import UUID

from calevate_shared.engine import neutralise_markers
from calevate_shared.retrieval import RetrievalRequest, RetrievalResult

from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.api.retrieval.pgvector import PgVectorRetriever
from apps.api.retrieval.service import look_up

log = get_logger(__name__)

#: How long the caller waits for the better answer.
FULL_SEARCH_S: Final = 0.9
#: How long after that the words alone may still take: about a second in all, inside ThinnestAI's
#: ten seconds for an action. How long Bolna waits for a tool no page of its docs says
#: (`runbooks/bolna.md`, what only a real account can prove).
WORDS_SEARCH_S: Final = 0.6
#: When a search nobody is waiting for any more gives its database connection back.
ABANDON_S: Final = 4.0
QUESTION_CHARS: Final = 300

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

#: Searches still finishing after their caller was answered: held so they are not collected.
_finishing: set[asyncio.Task[RetrievalResult]] = set()


async def _full(tenant_id: UUID, question: str) -> RetrievalResult:
    async with asyncio.timeout(ABANDON_S), tenant_session(tenant_id) as session:
        _, result = await look_up(
            session,
            tenant_id=tenant_id,
            question=question,
            k=get_settings().in_call_knowledge_passages,
            tier="t3",
        )
        return result


async def _words(tenant_id: UUID, question: str) -> RetrievalResult:
    async with asyncio.timeout(ABANDON_S), tenant_session(tenant_id) as session:
        return await PgVectorRetriever(session, words_only=True).retrieve(
            RetrievalRequest(
                tenant_id=tenant_id,
                question=question,
                k=get_settings().in_call_knowledge_passages,
                tier="t3",
                allow_degrade=True,
            )
        )


def _start(
    search: Coroutine[Any, Any, RetrievalResult], *, kind: str
) -> asyncio.Task[RetrievalResult]:
    task = asyncio.create_task(search)
    _finishing.add(task)

    def done(finished: asyncio.Task[RetrievalResult]) -> None:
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


async def _answer(task: asyncio.Task[RetrievalResult], within: float) -> RetrievalResult | None:
    """The search's result inside `within` seconds; None when it is late or failed (the
    failure is logged by `_start`'s callback)."""
    # `asyncio.wait` neither raises the search's failure nor cancels it when time runs out.
    done, _ = await asyncio.wait({task}, timeout=within)
    if not done or task.cancelled() or task.exception() is not None:
        return None
    return task.result()


def _facts(result: RetrievalResult) -> str:
    """The passages as one bounded text, whole passages only past the first. A client's own
    words are read by the model as an answer, so they pass the prompt's one marker gate."""
    kept: list[str] = []
    used = 0
    most = get_settings().in_call_knowledge_chars
    for passage in result.passages:
        words = neutralise_markers(" ".join(passage.text.split()))
        if kept and used + len(words) > most:
            break
        kept.append(words[:most])
        used += len(words)
    return "\n\n".join(kept)


async def search_knowledge(*, tenant_id: UUID, question: str) -> dict[str, str]:
    """The answer an agent gets: what was found, and what to do with it."""
    asked = question.strip()[:QUESTION_CHARS]
    if not asked:
        return {"status": "nothing_found", "say": NOT_FOUND_SAY}
    full = _start(_full(tenant_id, asked), kind="full")
    words = _start(_words(tenant_id, asked), kind="words")
    result = await _answer(full, FULL_SEARCH_S)
    searched = "full"
    if result is None or not result.passages or result.served_tier != "t3":
        # Late, or answered without the documents: a deployment with no meaning search serves
        # only the facts the agent already carries, while the words reach every document.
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
    "NOT_FOUND_SAY",
    "UNAVAILABLE_SAY",
    "WORDS_SEARCH_S",
    "search_knowledge",
]
