"""Saved test cases: "Make this call a test" (founder decision 11, 10 Oct 2026).

A test case is caller lines plus the behaviour the owner expects, for one agent. It is
usually made from a real call: the caller's turns come from `transcript_turns.text_redacted`
(hard rule 5: never the raw text), and the owner edits them before saving. A run sends the
lines, in one conversation, to the LIVE agent through the engine's test chat (the same
harness as the pre-launch test conversations, `agents/test_conversations.py`) and keeps the
agent's replies on the row for the owner to compare with what they expected. There is no
machine verdict: whether a reply does what the owner wanted is theirs to judge.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.test_conversations import TESTS_UNAVAILABLE, readiness
from apps.api.agents.test_titles import MAX_TITLE_WORDS, short_title
from apps.api.core.errors import ProblemError
from apps.api.db.base import uuid7
from apps.api.reliability.service import enqueue_outbox
from apps.api.teach.models import (
    MAX_CASE_EXPECTED_CHARS,
    MAX_CASE_LINE_CHARS,
    MAX_CASE_LINES,
    MAX_CASE_TITLE_CHARS,
)

#: The worker job (`apps/workers/agent_test_cases.JOB_NAME`).
RUN_CASES_JOB: Final = "run_agent_test_cases"

#: The most saved tests one agent keeps; each run sends every line of every test.
MAX_CASES_PER_AGENT: Final = 20
MAX_TITLE_CHARS: Final = MAX_CASE_TITLE_CHARS
#: A test with no title of its own, when there is nothing to name it from.
UNTITLED: Final = "Test from a call"
#: What Pip's tools say about a title. A strict tool schema takes no length bound, so the
#: words ask for it and `written_title` holds it.
TITLE_HINT: Final = f"The caller's need in {MAX_TITLE_WORDS} words or fewer, or null."

#: A test still queued or running this long after its last write lost its job (the worker
#: runs one test per job, well inside the 300 s job limit, and a timed-out job is not
#: retried). The next "Run" queues it again instead of reporting the agent busy forever.
STALE_RUN_MINUTES: Final = 15


@dataclass(frozen=True, slots=True)
class CaseDraft:
    """What the "Make this call a test" form starts from."""

    call_id: UUID
    agent_id: UUID
    agent_name: str | None
    caller_lines: list[str]
    title: str


@dataclass(frozen=True, slots=True)
class TestCase:
    id: UUID
    agent_id: UUID
    source_call_id: UUID | None
    title: str
    caller_lines: list[str]
    expected: str
    status: str
    last_result: list[dict[str, Any]] | None
    last_error: str | None
    last_run_at: datetime | None
    last_prompt_version: int | None
    created_at: datetime


_COLUMNS = (
    "id, agent_id, source_call_id, title, caller_lines, expected, status, last_result, "
    "last_error, last_run_at, last_prompt_version, created_at"
)


def _case_of(row: Any) -> TestCase:
    return TestCase(
        id=row.id,
        agent_id=row.agent_id,
        source_call_id=row.source_call_id,
        title=row.title,
        caller_lines=[str(line) for line in row.caller_lines or []],
        expected=row.expected,
        status=row.status,
        last_result=list(row.last_result) if row.last_result is not None else None,
        last_error=row.last_error,
        last_run_at=row.last_run_at,
        last_prompt_version=row.last_prompt_version,
        created_at=row.created_at,
    )


def written_title(value: str | None) -> str | None:
    """A title WE write, from a call's headline, a first caller line or Pip's words: the
    card's short form (`test_titles.short_title`), or None when there is nothing to say.
    A title the owner sends is kept whole instead; the card shortens it when served."""
    return short_title(" ".join((value or "").split())[:MAX_TITLE_CHARS]) or None


def clean_lines(lines: list[str]) -> list[str]:
    cleaned = [" ".join(line.split())[:MAX_CASE_LINE_CHARS] for line in lines]
    cleaned = [line for line in cleaned if line]
    if not cleaned:
        raise ProblemError.business_rule(
            "test_case_no_lines", "Keep at least one thing the caller says."
        )
    if len(cleaned) > MAX_CASE_LINES:
        raise ProblemError.business_rule(
            "test_case_too_many_lines",
            f"A test sends at most {MAX_CASE_LINES} caller lines.",
            remediation="Keep the lines where the agent went wrong.",
        )
    return cleaned


def clean_expected(value: str) -> str:
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ProblemError.business_rule(
            "test_case_no_expectation", "Say what the agent should do instead."
        )
    return cleaned[:MAX_CASE_EXPECTED_CHARS]


async def draft_from_call(session: AsyncSession, call_id: UUID) -> CaseDraft:
    """The call's caller lines, redacted, as the starting point of a test."""
    call = (
        await session.execute(
            text(
                "SELECT c.id, c.agent_id, a.name, c.headline FROM calls c "
                "LEFT JOIN agents a ON a.id = c.agent_id "
                "WHERE c.id = :id AND c.erased_subject_ref IS NULL "
                "AND c.forwarding_test_id IS NULL"
            ),
            {"id": call_id},
        )
    ).first()
    if call is None:
        raise ProblemError.not_found("Call")
    turns = (
        await session.execute(
            text(
                "SELECT text_redacted FROM transcript_turns "
                "WHERE call_id = :id AND speaker = 'caller' AND text_redacted IS NOT NULL "
                "AND btrim(text_redacted) <> '' ORDER BY idx LIMIT :limit"
            ),
            {"id": call_id, "limit": MAX_CASE_LINES},
        )
    ).scalars()
    lines = [" ".join(str(t).split())[:MAX_CASE_LINE_CHARS] for t in turns]
    title = written_title(call[3]) or UNTITLED
    return CaseDraft(
        call_id=call[0], agent_id=call[1], agent_name=call[2], caller_lines=lines, title=title
    )


async def create_case(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    call_id: UUID | None,
    agent_id: UUID | None,
    title: str,
    caller_lines: list[str],
    expected: str,
    created_by: UUID | None,
) -> TestCase:
    if call_id is not None:
        draft = await draft_from_call(session, call_id)
        if agent_id is not None and agent_id != draft.agent_id:
            raise ProblemError.business_rule(
                "test_case_wrong_agent", "A test made from a call belongs to that call's agent."
            )
        agent_id = draft.agent_id
    if agent_id is None:
        raise ProblemError.business_rule("test_case_needs_agent", "Choose the agent to test.")
    exists = (
        await session.execute(
            text("SELECT 1 FROM agents WHERE id = :id AND deleted_at IS NULL FOR UPDATE"),
            {"id": agent_id},
        )
    ).scalar()
    if exists is None:
        raise ProblemError.not_found("Agent")
    if await saved_count(session, agent_id) >= MAX_CASES_PER_AGENT:
        raise ProblemError.business_rule(
            "test_cases_full",
            f"This agent already has {MAX_CASES_PER_AGENT} saved tests.",
            remediation="Delete a test that no longer matters, then save this one.",
        )
    lines = clean_lines(caller_lines)
    clean_title = " ".join(title.split())[:MAX_TITLE_CHARS] or written_title(lines[0]) or UNTITLED
    row = (
        await session.execute(
            text(
                "INSERT INTO agent_test_cases (id, tenant_id, agent_id, source_call_id, title, "
                "caller_lines, expected, status, created_by, created_at, updated_at) VALUES "
                "(:id, :tid, :aid, :call, :title, CAST(:lines AS jsonb), :expected, 'idle', "
                f":by, now(), now()) RETURNING {_COLUMNS}"
            ),
            {
                "id": uuid7(),
                "tid": tenant_id,
                "aid": agent_id,
                "call": call_id,
                "title": clean_title,
                "lines": json.dumps(lines),
                "expected": clean_expected(expected),
                "by": created_by,
            },
        )
    ).one()
    if call_id is not None and created_by is not None:
        # Saving the form is how a test Pip prepared is kept (D-822): it is done with.
        await discard_pending(session, call_id=call_id, user_id=created_by)
    return _case_of(row)


async def saved_count(session: AsyncSession, agent_id: UUID) -> int:
    return int(
        (
            await session.execute(
                text("SELECT count(*) FROM agent_test_cases WHERE agent_id = :aid"),
                {"aid": agent_id},
            )
        ).scalar()
        or 0
    )


# --- a test Pip prepared, waiting on the call page (D-822) ----------------------------


@dataclass(frozen=True, slots=True)
class PendingCase:
    """What Pip prepared for one person from one call: the form on the call page opens with
    it, and nothing is saved until that person saves the form. The caller's lines are not
    here; the form reads them redacted from the call (`draft_from_call`)."""

    expected: str | None
    title: str | None


def clean_pending_text(value: str | None, limit: int) -> str | None:
    cleaned = " ".join((value or "").split())[:limit]
    return cleaned or None


async def read_pending(
    session: AsyncSession, *, call_id: UUID, user_id: UUID, lock: bool = False
) -> PendingCase | None:
    row = (
        await session.execute(
            text(
                "SELECT expected, title FROM call_test_case_drafts "
                "WHERE call_id = :call AND requested_by = :by" + (" FOR UPDATE" if lock else "")
            ),
            {"call": call_id, "by": user_id},
        )
    ).first()
    return None if row is None else PendingCase(expected=row[0], title=row[1])


async def write_pending(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    call_id: UUID,
    user_id: UUID,
    pending: PendingCase,
) -> PendingCase:
    """Create or replace this person's prepared test for this call. One per call and
    person: asking again replaces what the form will open with, it does not stack."""
    expected = clean_pending_text(pending.expected, MAX_CASE_EXPECTED_CHARS)
    title = clean_pending_text(pending.title, MAX_TITLE_CHARS)
    await session.execute(
        text(
            "INSERT INTO call_test_case_drafts (id, tenant_id, call_id, requested_by, "
            "expected, title, created_at, updated_at) VALUES (:id, :tid, :call, :by, "
            ":expected, :title, now(), now()) ON CONFLICT (call_id, requested_by) DO UPDATE "
            "SET expected = EXCLUDED.expected, title = EXCLUDED.title, updated_at = now()"
        ),
        {
            "id": uuid7(),
            "tid": tenant_id,
            "call": call_id,
            "by": user_id,
            "expected": expected,
            "title": title,
        },
    )
    return PendingCase(expected=expected, title=title)


async def discard_pending(session: AsyncSession, *, call_id: UUID, user_id: UUID) -> bool:
    result = await session.execute(
        text(
            "DELETE FROM call_test_case_drafts WHERE call_id = :call AND requested_by = :by "
            "RETURNING id"
        ),
        {"call": call_id, "by": user_id},
    )
    return result.first() is not None


async def list_cases(session: AsyncSession, agent_id: UUID) -> list[TestCase]:
    rows = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM agent_test_cases WHERE agent_id = :aid "
                "ORDER BY created_at DESC, id DESC LIMIT :limit"
            ),
            {"aid": agent_id, "limit": MAX_CASES_PER_AGENT},
        )
    ).all()
    return [_case_of(row) for row in rows]


async def delete_case(session: AsyncSession, *, agent_id: UUID, case_id: UUID) -> None:
    result = await session.execute(
        text("DELETE FROM agent_test_cases WHERE id = :id AND agent_id = :aid RETURNING id"),
        {"id": case_id, "aid": agent_id},
    )
    if result.first() is None:
        raise ProblemError.not_found("Saved test")


async def request_run(session: AsyncSession, *, tenant_id: UUID, agent_id: UUID) -> list[TestCase]:
    """Queue every saved test of this agent for one run against the live agent."""
    ready = await readiness(session, agent_id)
    if not ready.available:
        raise ProblemError.business_rule(
            "agent_tests_unavailable", ready.reason or TESTS_UNAVAILABLE
        )
    await session.execute(
        text("SELECT 1 FROM agents WHERE id = :aid FOR UPDATE"), {"aid": agent_id}
    )
    queued = (
        await session.execute(
            text(
                "UPDATE agent_test_cases SET status = 'queued', updated_at = now() "
                "WHERE agent_id = :aid AND (status = 'idle' OR (status IN ('queued', "
                "'running') AND updated_at < now() - make_interval(mins => :stale))) "
                "RETURNING id"
            ),
            {"aid": agent_id, "stale": STALE_RUN_MINUTES},
        )
    ).all()
    if not queued:
        busy = (
            await session.execute(
                text(
                    "SELECT 1 FROM agent_test_cases WHERE agent_id = :aid "
                    "AND status IN ('queued', 'running') LIMIT 1"
                ),
                {"aid": agent_id},
            )
        ).scalar()
        if busy is None:
            raise ProblemError.business_rule(
                "test_cases_none", "There are no saved tests for this agent yet."
            )
    else:
        await queue_run(session, tenant_id=tenant_id, agent_id=agent_id)
    return await list_cases(session, agent_id)


async def queue_run(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID, chained: bool = False
) -> None:
    """The run job for this agent's queued tests, in the caller's transaction. `chained`
    when the worker queues the next test behind the one it just sent."""
    payload: dict[str, Any] = {"tenant_id": str(tenant_id), "agent_id": str(agent_id)}
    if chained:
        payload["chained"] = True
    await enqueue_outbox(session, job=RUN_CASES_JOB, payload=payload)


__all__ = [
    "MAX_CASES_PER_AGENT",
    "MAX_TITLE_CHARS",
    "RUN_CASES_JOB",
    "CaseDraft",
    "PendingCase",
    "TestCase",
    "clean_expected",
    "clean_lines",
    "clean_pending_text",
    "create_case",
    "delete_case",
    "discard_pending",
    "draft_from_call",
    "list_cases",
    "queue_run",
    "read_pending",
    "request_run",
    "saved_count",
    "write_pending",
]
