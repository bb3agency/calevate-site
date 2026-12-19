"""The healer page's plain words (`apps/api/healer/wording.py`), without a database.

The catalogue must cover every code an incident can be opened with, so a new playbook
trigger or a new `open_incident` caller fails here until it has words.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import get_args

import pytest
from apps.api.healer import incidents, wording
from apps.api.healer.playbooks import (
    CALL_MISTAKE_REACHING,
    PLAYBOOK_BY_KEY,
    PLAYBOOK_BY_TRIGGER,
    PLAYBOOKS,
    STATUS_POST,
)
from apps.workers import own_loop_heal

ROOT = Path(__file__).resolve().parents[1]


def _openable_codes() -> set[str]:
    return set(PLAYBOOK_BY_TRIGGER) | {STATUS_POST, CALL_MISTAKE_REACHING} | own_loop_heal.CODES


def test_every_openable_code_has_plain_words() -> None:
    missing = _openable_codes() - set(wording.INCIDENT_KINDS)
    assert not missing, f"no plain words for {sorted(missing)}: add them to healer/wording.py"


def test_the_catalogue_holds_nothing_the_healer_cannot_open() -> None:
    assert set(wording.INCIDENT_KINDS) == _openable_codes()


def _literal_trigger_codes() -> set[str]:
    """Every string literal passed as `trigger_code=` to `open_incident` anywhere in apps/."""
    found: set[str] = set()
    for path in (ROOT / "apps").rglob("*.py"):
        if "open_incident(" not in path.read_text(encoding="utf-8"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "attr", getattr(node.func, "id", None))
            if name != "open_incident":
                continue
            for kw in node.keywords:
                if kw.arg == "trigger_code" and isinstance(kw.value, ast.Constant):
                    found.add(str(kw.value.value))
    return found


def test_no_incident_is_opened_with_a_code_outside_the_registry() -> None:
    """Callers name codes through the registry, so the equality above is the whole set."""
    assert _literal_trigger_codes() <= _openable_codes()


def test_every_kind_is_documented_in_a_runbook() -> None:
    """The lines restate the alarm index, or the healer's runbook for a problem that raises no
    alarm (the index lists only raised ones); a code neither has is a line with no source."""
    index = (ROOT / "runbooks" / "alarm-index.md").read_text(encoding="utf-8")
    healer = (ROOT / "runbooks" / "auto-healer.md").read_text(encoding="utf-8")
    sections = "\n".join(line for line in healer.splitlines() if line.startswith("### "))
    for code in wording.INCIDENT_KINDS:
        assert f"| `{code}` |" in index or f"(`{code}`)" in sections, f"{code} is in no runbook"


def test_every_wait_and_every_close_has_words() -> None:
    waits = set(get_args(incidents.WaitingFor))
    assert waits <= set(wording.WAITING) and waits == set(incidents.WAITING_WORDS)
    assert set(get_args(incidents.ClosedReason)) == set(wording.CLOSED)


@pytest.mark.parametrize("code", sorted(wording.INCIDENT_KINDS))
def test_kind_words_are_plain(code: str) -> None:
    kind = wording.INCIDENT_KINDS[code]
    for text in (kind.title, kind.meaning):
        assert "_" not in text, f"{code}: a code leaked into {text!r}"
        assert "—" not in text
    assert len(kind.title) <= 60
    assert not kind.title.endswith(".")
    assert kind.meaning.endswith(".") and kind.next_step.endswith(".")


def test_an_unknown_code_still_renders() -> None:
    kind = wording.incident_kind("some_new_code")
    assert kind.title == "Some new code"


def test_playbook_titles_are_plain() -> None:
    for playbook in PLAYBOOKS:
        assert "_" not in playbook.title
        assert playbook.title != playbook.key.replace("_", " ")


#: Every `last_outcome` `apps/workers/healer.py` writes, by the state it is written with.
_OUTCOMES = (
    (None, "open"),
    ("signal:short_calls", "open"),
    ("acted", "mitigated"),
    ("act_failed", "mitigated"),
    ("repaired", "mitigated"),
    ("held", "mitigated"),
    ("restoring", "mitigated"),
    ("held:paused", "mitigated"),
    ("held:forwarded", "mitigated"),
    ("held:held", "mitigated"),
    ("held:unsupported", "mitigated"),
    ("probation", "mitigated"),
    ("paused", "mitigated"),
    ("escalated", "escalated"),
    ("held_for_person", "escalated"),
    ("verified", "resolved"),
    ("restored_by_person", "resolved"),
    # The script fix of a mistake on real calls (D-985, `apps/workers/mistake_fix.py`).
    ("waiting", "open"),
    ("fix_requested", "mitigated"),
    ("fix_live", "mitigated"),
    ("fix_proposed", "mitigated"),
    ("no_job", "resolved"),
    ("reviewed", "resolved"),
    ("rolled_back", "escalated"),
    ("undone", "resolved"),
    # The voice fallback (D-987, `apps/workers/voice_fallback.py`) and dry run.
    ("voice_waiting", "open"),
    ("voice_switched", "mitigated"),
    ("voice_probation", "mitigated"),
    ("stood_down", "resolved"),
    ("shadow", "resolved"),
    # Our own call service and the mistakes that still reach callers, by their own watches.
    ("passing", "mitigated"),
    ("no_longer_judged", "resolved"),
)


def test_the_worker_writes_no_outcome_this_test_does_not_know() -> None:
    source = "".join(
        (ROOT / "apps" / "workers" / name).read_text(encoding="utf-8")
        for name in (
            "healer.py",
            "mistake_fix.py",
            "voice_fallback.py",
            "own_loop_heal.py",
            "call_mistake_watch.py",
        )
    )
    written = set(re.findall(r'outcome="([a-z_]+)"', source)) | set(
        re.findall(r"last_outcome = '([a-z_]+)'", source)
    )
    ledger_outcomes = {"ok", "failed", "skipped", "refused", "shadow"}
    known = {o for o, _ in _OUTCOMES if o} | ledger_outcomes
    assert written <= known, f"progress() has no words for {sorted(written - known)}"


@pytest.mark.parametrize(("outcome", "state"), _OUTCOMES)
@pytest.mark.parametrize("playbook", sorted(PLAYBOOK_BY_KEY))
def test_progress_is_plain(outcome: str | None, state: str, playbook: str) -> None:
    line = wording.progress(
        playbook=playbook,
        automatic=PLAYBOOK_BY_KEY[playbook].automatic,
        state=state,
        attempts=2,
        last_outcome=outcome,
    )
    assert line and "_" not in line and "signal" not in line


def test_progress_reads_the_founders_examples() -> None:
    assert (
        wording.progress(
            playbook="money_review",
            automatic=False,
            state="escalated",
            attempts=0,
            last_outcome="escalated",
        )
        == "Not fixable automatically, handed to you"
    )
    assert (
        wording.progress(
            playbook="outbox_replay",
            automatic=True,
            state="resolved",
            attempts=3,
            last_outcome="verified",
        )
        == "Fixed automatically after 3 tries"
    )
