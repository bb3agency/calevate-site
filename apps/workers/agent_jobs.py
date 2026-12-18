"""What an agent's work is, read where it is written: on its inbound lines and campaigns.

An agent is the voice; the script a call speaks and the reason for the call belong to the
line or campaign it was made for (D-1019, D-1028). A pass that judges "what this agent does"
from `agents` alone reads nothing for almost every agent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

#: The newest open jobs read for one agent. More would crowd its scripts out of the prompt.
MAX_JOBS: Final = 5

#: The most steps an outline names, and how long each may be: it is context, not the script.
OUTLINE_MAX_STEPS: Final = 10
OUTLINE_STEP_CHARS: Final = 80

#: How a direction reads in a sentence about the agent.
DIRECTION_WORDS: Final = {"inbound": "answers calls", "outbound": "places calls"}
BOTH_WAYS: Final = "answers and places calls"


@dataclass(frozen=True, slots=True)
class AgentJob:
    kind: Literal["campaign", "line"]
    name: str
    main_task: str
    purpose: str
    goal: str
    script: dict[str, Any] | None

    def brief(self) -> str:
        """One line on what the job is for, or "" when its owner has not said."""
        said = [
            f"{lead}: {' '.join(value.split())}"
            for lead, value in (
                ("what it does", self.main_task),
                ("why it calls", self.purpose),
                ("a good call ends with", self.goal),
            )
            if value.strip()
        ]
        noun = "Campaign" if self.kind == "campaign" else "Inbound line"
        return f"{noun} '{self.name}': " + "; ".join(said) if said else ""


_JOBS_SQL: Final = (
    "SELECT kind, name, main_task, purpose, goal, script FROM ("
    "SELECT 'campaign' AS kind, name, main_task, purpose, goal, script, created_at "
    "FROM campaigns WHERE agent_id = :aid AND archived_at IS NULL "
    "UNION ALL SELECT 'line', name, main_task, NULL, NULL, script, created_at "
    "FROM inbound_lines WHERE agent_id = :aid AND archived_at IS NULL) jobs "
    "ORDER BY created_at DESC LIMIT :n"
)


async def agent_jobs(session: AsyncSession, agent_id: UUID) -> list[AgentJob]:
    """The agent's newest open campaigns and lines. RLS scopes both to the session's tenant."""
    rows = (await session.execute(text(_JOBS_SQL), {"aid": agent_id, "n": MAX_JOBS})).all()
    return [
        AgentJob(
            kind="campaign" if r[0] == "campaign" else "line",
            name=str(r[1]),
            main_task=r[2] or "",
            purpose=r[3] or "",
            goal=r[4] or "",
            script=r[5] if isinstance(r[5], dict) else None,
        )
        for r in rows
    ]


@dataclass(frozen=True, slots=True)
class ScriptOutline:
    business_line: str = ""
    goal: str = ""
    steps: tuple[str, ...] = ()


def _line(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    line = " ".join(value.split())
    return line if len(line) <= limit else line[: limit - 1].rsplit(" ", 1)[0] + "…"


def script_outline(script: Any) -> ScriptOutline:
    """A stored script's business line, goal and step names. Read defensively from the JSON,
    so an older script shape costs a line, never the caller."""
    if not isinstance(script, dict):
        return ScriptOutline()
    stages, steps = script.get("stages"), script.get("steps")
    named: list[str] = []
    if isinstance(stages, list) and stages:
        named = [_line(s.get("name"), OUTLINE_STEP_CHARS) for s in stages if isinstance(s, dict)]
    elif isinstance(steps, list):
        named = [
            _line(s.get("instruction"), OUTLINE_STEP_CHARS) for s in steps if isinstance(s, dict)
        ]
    return ScriptOutline(
        business_line=_line(script.get("business_line"), 200),
        goal=_line(script.get("goal"), 300) or _line(script.get("outbound_purpose"), 300),
        steps=tuple(name for name in named if name)[:OUTLINE_MAX_STEPS],
    )


__all__ = [
    "BOTH_WAYS",
    "DIRECTION_WORDS",
    "AgentJob",
    "ScriptOutline",
    "agent_jobs",
    "script_outline",
]
