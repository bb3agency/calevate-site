"""The words the checks of 0.9.0 and 0.9.1 read are data, and their tunable numbers console
settings (D-1086; founder, 30 Nov 2026: "please dont hardcode anything at all").

FAILS IF: a guarded module gains a string literal holding three or more `|`-separated plain
words (a word regex) or a set, list or tuple literal of five or more lowercase words, beyond
the exact count `ALLOWED` names for it, or a count shrinks while the table does not (the
table only shrinks); an entry those checks read is missing from `call_words.json`, has no
note, fails the Ops editor's own checks or is no longer named by its module; the device data
stops naming browsers and set-up places; or a moved number stops being read from its
console setting, or its default moves.

The detector is narrow on purpose: markdown marks, a web address's scheme, digit and clock
patterns hold no run of three plain words, so the structural regexes that stay in code are
not counted.
"""

from __future__ import annotations

import ast
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final
from uuid import uuid4

import pytest
from apps.api.core.errors import ProblemError
from apps.api.core.platform_config import LIVE, applies_rule
from apps.api.core.settings import get_settings
from apps.api.ops.config_catalog import FIELD_META
from apps.api.ops.config_service import validated_value
from calevate_shared import call_words, device_paths

ROOT = Path(__file__).resolve().parents[1]

#: The modules 0.9.0 and 0.9.1 added or grew word checks in.
GUARDED = (
    "apps/api/agents/draft_checks.py",
    "apps/api/agents/owner_words.py",
    "apps/api/agents/owner_plan_shapes.py",
    "apps/api/agents/script_shape.py",
    "apps/api/agents/script_lint.py",
    "apps/api/copilot/grounding.py",
    "apps/api/kb/figures.py",
    "apps/api/kb/gloss.py",
    "apps/api/retrieval/query_terms.py",
    "apps/workers/business_outcomes_draft.py",
    "apps/workers/call_language.py",
    "apps/workers/caller_evidence.py",
    "apps/workers/insight_check.py",
    "apps/workers/reading_truth.py",
    "apps/workers/redaction.py",
    "apps/workers/script_writer.py",
    "apps/workers/step_writer.py",
    "packages/shared/src/calevate_shared/spoken_guard.py",
)

_BEFORE: Final = (
    "in 0.8.0 (29b4ad619) already, outside D-1086's scope of what 0.9.0 and 0.9.1 added; a few "
    "are field names or key paths rather than words"
)
#: {file: (literals the detector counts, why they are still in code)}. Each predates 0.9.0;
#: none may be added.
ALLOWED: dict[str, tuple[int, str]] = {
    "apps/api/agents/owner_words.py": (7, _BEFORE),
    "apps/api/agents/owner_plan_shapes.py": (18, _BEFORE),
    "apps/api/agents/script_shape.py": (6, _BEFORE),
    "apps/api/agents/script_lint.py": (60, _BEFORE),
    "apps/workers/redaction.py": (2, _BEFORE),
    "apps/workers/script_writer.py": (4, _BEFORE),
    "apps/workers/step_writer.py": (2, _BEFORE),
    "packages/shared/src/calevate_shared/spoken_guard.py": (6, _BEFORE),
}

#: Every entry moved out of code, by the module that reads it.
MOVED: dict[str, str] = {
    "draft_checks.GENERIC_WORDS": "apps/api/agents/draft_checks.py",
    "draft_checks._SENSITIVE_ASK": "apps/api/agents/draft_checks.py",
    "owner_plan_shapes._DANGLING": "apps/api/agents/owner_plan_shapes.py",
    "owner_words._KEEP_LEAD": "apps/api/agents/owner_words.py",
    "owner_words._TASK_GERUND": "apps/api/agents/owner_words.py",
    "owner_words._NOT_A_STEP": "apps/api/agents/owner_words.py",
    "owner_words._PART_AND": "apps/api/agents/owner_words.py",
    "owner_words._TRAILING_KEEP": "apps/api/agents/owner_words.py",
    "owner_words._LIST_JOINER": "apps/api/agents/owner_words.py",
    "owner_words._RULE_PART": "apps/api/agents/owner_words.py",
    "script_lint._LEFT_TO_TEAM": "apps/api/agents/script_lint.py",
    "script_lint._ANSWER_FILLER": "apps/api/agents/script_lint.py",
    "script_shape._ITEM_VERBS": "apps/api/agents/script_shape.py",
    "script_shape._ASKS_DEVICE": "apps/api/agents/script_shape.py",
    "script_shape._STATES": "apps/api/agents/script_shape.py",
    "script_shape._ONLY_SAID": "apps/api/agents/script_shape.py",
    "business_outcomes_draft._SYSTEM_MEANING": "apps/workers/business_outcomes_draft.py",
    "insight_check._NUMBER_WORDS": "apps/workers/insight_check.py",
    "insight_check._SPOKEN_PERCENT": "apps/workers/insight_check.py",
    "reading_truth._NOT_A_CLAIM": "apps/workers/reading_truth.py",
    "reading_truth._BOOKED_VERB": "apps/workers/reading_truth.py",
    "reading_truth._CALLBACK_NOUN": "apps/workers/reading_truth.py",
    "reading_truth._BOOKING_NOUN": "apps/workers/reading_truth.py",
    "reading_truth._HANDOVER_CLAIM": "apps/workers/reading_truth.py",
    "reading_truth._CALL_BACK_STEP": "apps/workers/reading_truth.py",
    "reading_truth._WHEN_WORDS": "apps/workers/reading_truth.py",
    "reading_truth._WHEN_TOKEN": "apps/workers/reading_truth.py",
    "reading_truth._LEADS_IN": "apps/workers/reading_truth.py",
    "redaction._REPEATS": "apps/workers/redaction.py",
    "script_writer._HAS_THEM_DO": "apps/workers/script_writer.py",
    "step_writer._COMMON": "apps/workers/step_writer.py",
    "query_terms.CONCEPTS": "apps/api/retrieval/query_terms.py",
}

_WORD = r"[A-Za-z][A-Za-z']+\??"
#: Three or more plain words joined by `|`: an English word regex.
WORD_ALTERNATION = re.compile(rf"(?<![\w\\]){_WORD}(?:\|{_WORD}){{2,}}(?![\w])")
_LOWER_WORD = re.compile(r"[a-z][a-z'.]*")
#: A collection literal this long, all lowercase words, is a word list.
WORD_LIST_MIN = 5


def _docstrings(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def _skipped(tree: ast.AST) -> set[int]:
    """`__all__` and type annotations: names and `Literal[...]` choices, not vocabularies."""
    ids = _docstrings(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets
        ):
            ids.update(id(n) for n in ast.walk(node.value))
        if isinstance(node, ast.Subscript):
            ids.update(id(n) for n in ast.walk(node.slice))
        if isinstance(node, ast.AnnAssign):
            ids.update(id(n) for n in ast.walk(node.annotation))
    return ids


def vocabulary_literals(source: str) -> list[str]:
    """Each string literal holding a word regex and each word-list literal in `source`."""
    tree = ast.parse(source)
    skip = _skipped(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if WORD_ALTERNATION.search(node.value):
                found.append(f"{node.lineno}: {node.value[:70]}")
        elif isinstance(node, ast.Set | ast.List | ast.Tuple):
            words = [
                e.value
                for e in node.elts
                if isinstance(e, ast.Constant)
                and isinstance(e.value, str)
                and _LOWER_WORD.fullmatch(e.value)
            ]
            if len(words) >= WORD_LIST_MIN:
                found.append(f"{node.lineno}: {', '.join(words[:6])}")
    return found


@pytest.mark.parametrize("relative", GUARDED)
def test_no_word_list_is_written_in_code(relative: str) -> None:
    held = vocabulary_literals((ROOT / relative).read_text(encoding="utf-8"))
    allowed = ALLOWED.get(relative, (0, ""))[0]
    assert len(held) == allowed, (
        "A word list or word regex in code. Put it in calevate_shared/call_words.json under "
        "'<module>.<name>' with a note, and read it through call_words.Live / LivePattern "
        "(device names: device_paths.json):\n" + "\n".join(held)
    )


def test_the_guard_sees_what_it_guards() -> None:
    assert vocabulary_literals('X = re.compile(r"\\b(?:booked|scheduled|reserved)\\b")\n')
    assert vocabulary_literals('X = frozenset({"the", "and", "for", "you", "with"})\n')
    assert vocabulary_literals('X = ("am|pm|st")\n')
    # Structure is not a vocabulary: markdown, a scheme, digits, one optional word.
    for structural in (
        'X = re.compile(r"(\\*\\*|__)(?=\\S)(.+?)(?<=\\S)\\1")\n',
        'X = re.compile(r"\\b(?:https?://)(?:www\\.)?|\\bwww\\.")\n',
        'X = re.compile(r"(?<!\\d)([01]?\\d|2[0-3]):[0-5]\\d(?!\\d)")\n',
        '__all__ = ["alpha", "beta", "gamma", "delta", "epsilon"]\n',
        'Mode = Literal["whole", "steps", "lines", "outcomes", "opening"]\n',
    ):
        assert vocabulary_literals(structural) == [], structural


def test_every_allowance_is_still_needed() -> None:
    for relative, (count, why) in ALLOWED.items():
        held = vocabulary_literals((ROOT / relative).read_text(encoding="utf-8"))
        assert len(held) == count, f"{relative}: allowed {count}, holds {len(held)} ({why})"


@pytest.mark.parametrize(("key", "relative"), sorted(MOVED.items()))
def test_each_moved_entry_loads_passes_the_editor_and_is_read(key: str, relative: str) -> None:
    shipped = call_words.shipped()
    assert key in shipped
    assert call_words.problems(key, shipped[key]) == []
    assert key in call_words.entry_notes()
    name = key.split(".", 1)[1]
    assert name in (ROOT / relative).read_text(encoding="utf-8")


def test_the_moved_checks_still_hear_their_words() -> None:
    from apps.api.agents.draft_checks import asks_sensitive, is_filler
    from apps.api.agents.owner_words import named_items
    from apps.api.agents.script_shape import finishes
    from apps.api.retrieval.query_terms import expansion
    from apps.workers.insight_check import spelled_numbers
    from apps.workers.reading_truth import BookedFacts, checked
    from apps.workers.redaction import said_digits

    assert is_filler("Customer details") and not is_filler("Visit day")
    assert asks_sensitive("Aadhaar number")
    assert named_items("Keep every part of it: installing the app, choosing the language")
    assert finishes("The item is saved", 'Tap "Save"') is True
    assert finishes("said whether it is installed", "Open it") is None
    assert "price" in expansion("deluxe gadi entha")
    assert spelled_numbers("twelve calls", {}) == ["twelve"]
    softened = checked("Booked a visit for Saturday.", BookedFacts()).casefold()
    assert "agreed a visit for saturday" in softened and "booked" not in softened
    assert said_digits("double nine eight") == ["998"]


def test_an_edit_on_the_console_reaches_a_moved_check(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.api.agents.draft_checks import asks_sensitive

    assert not asks_sensitive("Shoe size")
    monkeypatch.setattr(
        call_words,
        "_installed",
        {**call_words.shipped(), "draft_checks._SENSITIVE_ASK": r"\bshoe\s+size\b"},
    )
    monkeypatch.setattr(call_words, "_generation", call_words.generation() + 1)
    assert asks_sensitive("Shoe size")


def test_device_and_browser_names_are_device_data() -> None:
    from apps.api.agents.script_lint import two_devices_problem

    assert device_paths.named_browsers("open Chrome or Safari") == {"chrome", "safari"}
    assert device_paths.names_setup_place("Open the Play Store")
    assert device_paths.names_setup_place("go to example.com")
    assert not device_paths.names_setup_place("Tap Save")
    assert two_devices_problem("x", "Open Chrome or Safari and tap Install.")


#: Each new setting, the value the code held before it, a value inside its range, one
#: outside, and its reader (D-1064's pattern).
SETTINGS = (
    ("script_outline_repair_rounds", 2, 5, 6),
    ("copilot_number_check_retries", 1, 0, 4),
    ("copilot_number_check_floor", 10, 1000, 0),
    ("weekly_summary_repairs", 1, 3, 4),
    ("campaign_best_false_chance", 0.05, 0.01, 0.5),
    ("business_copy_change_settle_seconds", 120, 3600, 29),
)


@pytest.mark.parametrize(("key", "default", "inside", "outside"), SETTINGS)
def test_each_number_is_a_console_setting_with_the_old_default(
    key: str, default: object, inside: object, outside: object
) -> None:
    assert getattr(get_settings(), key) == default
    validated_value(key, inside)
    with pytest.raises(ProblemError):
        validated_value(key, outside)
    assert applies_rule(key).applies == LIVE
    assert key in FIELD_META


def test_the_readers_follow_the_console(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.api.campaigns.account_improve import HolderFigures, best_verdict
    from apps.api.copilot.grounding import ungrounded_numbers
    from apps.api.tenancy.business_copy import change_bucket

    settings = get_settings()
    assert ungrounded_numbers("You have 12 leads", frozenset()) == ("12",)
    monkeypatch.setattr(settings, "copilot_number_check_floor", 100)
    assert ungrounded_numbers("You have 12 leads", frozenset()) == ()

    at = datetime(2026, 11, 30, 10, 0, 30, tzinfo=UTC)
    index, _due = change_bucket(at)
    monkeypatch.setattr(settings, "business_copy_change_settle_seconds", 600)
    wide, due = change_bucket(at)
    assert wide != index
    assert due - timedelta(seconds=30) == datetime(2026, 11, 30, 10, 10, tzinfo=UTC)

    def holder(name: str, answered: int, goals: int) -> HolderFigures:
        return HolderFigures(
            kind="campaign",
            id=uuid4(),
            name=name,
            placed=answered,
            answered=answered,
            goals=goals,
            early=0,
            judged=0,
            dropped=0,
            spend_inr=None,
            opening_words=None,
            steps=None,
            calling_hours=None,
        )

    pair = [holder("A", 40, 10), holder("B", 40, 4)]
    assert best_verdict(pair).chance_needed == pytest.approx(1 - 0.05 / 2)
    monkeypatch.setattr(settings, "campaign_best_false_chance", 0.4)
    assert best_verdict(pair).chance_needed == pytest.approx(1 - 0.4 / 2)
