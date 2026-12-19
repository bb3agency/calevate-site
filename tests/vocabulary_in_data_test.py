"""The words the script, plan and call checks read are data, and their tunable numbers console
settings (D-1086, D-1119; founder, 30 Nov 2026: "please dont hardcode anything at all").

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
from whyb_shared import call_words, device_paths

ROOT = Path(__file__).resolve().parents[1]

#: Modules whose word checks read the data file, and the ones added since (D-1119).
GUARDED = (
    "apps/api/agents/draft_checks.py",
    "apps/api/agents/owner_words.py",
    "apps/api/agents/owner_plan_shapes.py",
    "apps/api/agents/script_shape.py",
    "apps/api/agents/script_lint.py",
    "packages/shared/src/whyb_shared/spoken_moves.py",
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
    "packages/shared/src/whyb_shared/spoken_guard.py",
    # The engines of D-1097 and D-1098, the switch between them, and our own call loop.
    "apps/api/campaigns/new_number_papers.py",
    "apps/api/campaigns/new_number_routes.py",
    "apps/api/campaigns/new_numbers.py",
    "apps/api/engine/acting.py",
    "apps/api/engine/agent_lock.py",
    "apps/api/engine/bolna.py",
    "apps/api/engine/bolna_actions.py",
    "apps/api/engine/carriers.py",
    "apps/api/engine/cartesia_voices.py",
    "apps/api/engine/hosted_platform.py",
    "apps/api/engine/in_call_client.py",
    "apps/api/engine/loop_health.py",
    "apps/api/engine/number_papers.py",
    "apps/api/engine/own_stack.py",
    "apps/api/engine/pipecat.py",
    "apps/api/engine/pipecat_actions.py",
    "apps/api/engine/sarvam_voices.py",
    "apps/api/engine/voice_parts.py",
    "apps/api/engine/voice_records.py",
    "apps/api/engine/voice_sessions.py",
    "apps/api/agents/engine_moves.py",
    "apps/api/copilot/owner_words.py",
    "apps/api/healer/protection.py",
    "apps/api/healer/voice.py",
    "apps/api/ops/engine_gone.py",
    "apps/api/ops/engine_setup_routes.py",
    "apps/api/ops/engine_switch.py",
    "apps/api/ops/engine_switch_routes.py",
    "apps/api/ops/voice_lines_routes.py",
    "apps/api/reliability/agent_calls.py",
    "apps/api/reliability/call_claims.py",
    "apps/api/worker/engine_actions.py",
    "apps/api/worker/engine_lookups.py",
    "apps/api/worker/in_call_knowledge.py",
    "apps/api/worker/in_call_tools.py",
    "apps/api/worker/voice_routes.py",
    "apps/api/worker/voice_service.py",
    "apps/voice-runtime/carrier_routes.py",
    "apps/voice-worker/serve.py",
    "apps/voice-worker/voice_worker/ambience.py",
    "apps/voice-worker/voice_worker/api_client.py",
    "apps/voice-worker/voice_worker/call.py",
    "apps/voice-worker/voice_worker/carrier.py",
    "apps/voice-worker/voice_worker/guard.py",
    "apps/voice-worker/voice_worker/ledger.py",
    "apps/voice-worker/voice_worker/letters.py",
    "apps/voice-worker/voice_worker/lines.py",
    "apps/voice-worker/voice_worker/manners.py",
    "apps/voice-worker/voice_worker/providers.py",
    "apps/voice-worker/voice_worker/recorder.py",
    "apps/voice-worker/voice_worker/stages.py",
    "apps/voice-worker/voice_worker/tools.py",
    "apps/voice-worker/voice_worker/turn_taking.py",
    "apps/workers/bolna_keys.py",
    "apps/workers/engine_switch.py",
    "apps/workers/new_numbers.py",
    "apps/workers/voice_calls.py",
    "apps/workers/voice_fallback.py",
    "apps/workers/voice_loop_watch.py",
    "packages/shared/src/whyb_shared/voice_lines.py",
    "packages/shared/src/whyb_shared/voice_session.py",
    # The checks on scripts, calls, owners' requests and lead details written before them.
    "apps/api/agents/call_rules.py",
    "apps/api/agents/fix_guard.py",
    "apps/api/agents/owner_plan.py",
    "apps/api/agents/owner_plan_text.py",
    "apps/api/agents/script_builder.py",
    "apps/api/agents/script_checks.py",
    "apps/api/agents/script_plan.py",
    "apps/api/agents/script_structure.py",
    "apps/api/agents/test_conversations.py",
    "packages/shared/src/whyb_shared/turn_checks.py",
    "apps/api/crm/review_words.py",
    "apps/api/first_run/questions.py",
    "apps/api/insights/detection.py",
    "apps/api/kb/structured_text.py",
    "apps/api/retrieval/compiled_facts.py",
    "apps/api/retrieval/routing.py",
    "apps/api/tenancy/business_copy.py",
    "apps/workers/call_sim/scorecard.py",
    "apps/workers/campaign_script_ask.py",
    "apps/workers/extraction.py",
    "apps/workers/field_suggestions.py",
    "apps/workers/lead_fields_draft.py",
    "apps/workers/moments.py",
    "apps/workers/step_truth.py",
    "packages/shared/src/whyb_shared/call_script.py",
    "packages/shared/src/whyb_shared/extraction.py",
    "packages/shared/src/whyb_shared/lead_fields.py",
)

#: {file: (literals the detector counts, why they are in code)}. None may be added.
ALLOWED: dict[str, tuple[int, str]] = {
    "apps/workers/redaction.py": (
        2,
        "one-time codes and payment addresses masked before a transcript is shown: an edit on "
        "the console must never unmask a caller's details (hard rule 5)",
    ),
    "apps/api/engine/bolna.py": (2, "call states and language codes as Bolna's API writes them"),
    "apps/api/engine/voice_records.py": (1, "how the phone companies say a person was not reached"),
    "apps/api/agents/script_checks.py": (4, "field names and kinds of our own data, not words"),
    "packages/shared/src/whyb_shared/turn_checks.py": (
        2,
        "names of our own checks and of lookup tools, not words",
    ),
    "apps/api/first_run/questions.py": (1, "endings of web addresses"),
    "apps/api/retrieval/compiled_facts.py": (
        1,
        "endings an English plural drops, read by position",
    ),
    "apps/api/tenancy/business_copy.py": (
        1,
        "the medical words the copy writer's reviewed prompt lists one by one",
    ),
    "apps/workers/call_sim/scorecard.py": (1, "names of lookup tools"),
    "apps/workers/extraction.py": (2, "field names, and the speaker labels our transcripts print"),
    "apps/workers/field_suggestions.py": (3, "field names and kinds of our own data, not words"),
    "apps/workers/lead_fields_draft.py": (3, "field names and kinds of our own data, not words"),
    "packages/shared/src/whyb_shared/extraction.py": (
        1,
        "the speaker labels our transcripts print",
    ),
    "apps/workers/script_writer.py": (2, "field names and paths of our own script, not words"),
}

#: The do-not-call, promotional-wording and notice detectors, and the check that Pip never says
#: whose model it is, keep their English in code on purpose: emptying an entry on the console
#: must never stop a caller's "do not call me" from being heard, a notice from being checked or a
#: false claim from being caught (hard rule 5). With the count each may not pass.
DETECTORS: Final[dict[str, int]] = {
    "apps/api/compliance/call_purpose.py": 16,
    "apps/api/copilot/identity.py": 7,
    "apps/api/compliance/optout.py": 5,
    "packages/shared/src/whyb_shared/opening_notices.py": 1,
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
    "reading_truth._WHEN_CLAUSE": "apps/workers/reading_truth.py",
    "reading_truth._PURPOSE_OPENS": "apps/workers/reading_truth.py",
    "redaction._REPEATS": "apps/workers/redaction.py",
    "script_writer._HAS_THEM_DO": "apps/workers/script_writer.py",
    "step_writer._COMMON": "apps/workers/step_writer.py",
    "query_terms.CONCEPTS": "apps/api/retrieval/query_terms.py",
}

#: The older lists, moved by D-1119, by the module that reads them.
_MOVED_LATER: Final[dict[str, tuple[str, str]]] = {
    "owner_plan_shapes": (
        "apps/api/agents/owner_plan_shapes.py",
        "_ADOPTION _ASKING _ASKS_WHETHER _CATCH_ALL _CHOICE_TAIL _DETAIL_STOP _GUIDES "
        "_HAS_THEM_ACT _HOW_IT_GOES _NEGATION _NOT_WAY _PITCH_STEP _REASONS_LEAD "
        "_REASON_ANSWERS.forgot _REASON_ANSWERS.starting _REASON_ANSWERS.store "
        "_REASON_ANSWERS.unclear _REASON_SUBJECT _SET_UP _SET_UP_NAME _STATUS_STEP "
        "_STEP_NAME_STOP _USING_WAY _WHY_STEP",
    ),
    "owner_words": (
        "apps/api/agents/owner_words.py",
        "_ABOUT_CALLING _CONDITIONAL _INSTRUCTION_START _RULE_START _STATEMENT "
        "_TASK_LEAD _TASK_VERB _WINDOW",
    ),
    "script_lint": (
        "apps/api/agents/script_lint.py",
        "INDIAN_STATES _ACTION_FIRST _ACTION_NEGATED _ASKED_ABOUT "
        "_ASKED_FOR_ADDRESS _ASKS_A_TIME _ASKS_EXPERIENCE _ASKS_STATUS "
        "_ASKS_TO_CALL_US.english _ASKS_WHETHER_USES _ASSURES.english "
        "_BOOKING_RULE _CALLS_AT_THEIR_TIME.english _CALL_US _CLOCK_SAID.day_parts "
        "_CONDITION_FIRST _DENIES _DISCOUNT _FREE_FACT _GENERIC_WORDS _GUARANTEE "
        "_HELPS _HELP_FACT _HOUR_WORDS.english _INVITES_CONTACT.english "
        "_MESSAGE_US _NAMED_PLACE _NOT_A_LABEL _NOT_A_SCREEN _NO_DETAIL "
        "_OFFERS_HELP.english _OFFER_GLUE _OFFER_SUBJECT_STOP _ONLY_IF_USES "
        "_OWN_OFFERING _PLACEHOLDER _PLACE_AFTER _PRESUMES_USE _PRICE_RULE "
        "_PRICE_SAID _PROHIBITION _REACH_FACT _REDOES_OPENING _REFUND _SAYS_PAID "
        "_SAYS_USES _SELF_NAMED _SETS_UP _STATES_REASON.english _STOP _STREET "
        "_TIME_NAMED _TIME_WORD _TOPICS.cost _TOPICS.hours _TOPICS.place "
        "_TWO_FIELDS_SPLIT _WAY_OUT_ACTIONS.call_back _WAY_OUT_ACTIONS.end_call "
        "_WAY_OUT_ACTIONS.hand_over",
    ),
    "script_shape": (
        "apps/api/agents/script_shape.py",
        "_AGENT_RECORDS _ASK_NEGATED _ASK_VERB _PLAIN_WORDS _POSSESSIVES _RECORDS_CLAIM",
    ),
    "script_writer": (
        "apps/workers/script_writer.py",
        "_ALL_DONE _CHANNELS.call _CHANNELS.email _CHANNELS.message _FINDING",
    ),
    "spoken_guard": (
        "packages/shared/src/whyb_shared/spoken_guard.py",
        "_EMPTY_TITLE.titles.english _ENGLISH_WORDS _GREETING_HEAD.greetings.english "
        "_GREETING_HEAD.honorifics.english",
    ),
    "step_writer": ("apps/workers/step_writer.py", "_DEVICE_WORDS _SCREEN_WORDS"),
    "call_rules": (
        "apps/api/agents/call_rules.py",
        "_OFFER_MORE_RULE _SAYS_WHY_CALLED",
    ),
    "call_scorecard": (
        "apps/workers/call_sim/scorecard.py",
        "_AMOUNT_AFTER _LATIN_ACK",
    ),
    "call_script": (
        "packages/shared/src/whyb_shared/call_script.py",
        "_ADDS _ENDING_UNIT _ENDS _EVERY",
    ),
    "campaign_script_ask": (
        "apps/workers/campaign_script_ask.py",
        "_NAME_TAIL",
    ),
    "compiled_facts": (
        "apps/api/retrieval/compiled_facts.py",
        "_STOPWORDS",
    ),
    "detection": (
        "apps/api/insights/detection.py",
        "_ASKED_FOR_A_PERSON_RE dont_know.english later_by_a_person.english",
    ),
    "extraction": (
        "packages/shared/src/whyb_shared/extraction.py",
        "_CALL_AGAIN_LABEL_RE _CALL_LEVEL_DETAIL _CLAUSE_SPLIT_RE _FEELING_RE "
        "_FELT_RE _FELT_REASON_RE _GENDERED_PRONOUN_RE _HAS_SUBJECT_RE "
        "_NULL_PLACEHOLDERS _NUMBER _PHONE_NUMBER_RE _PHONE_WORDS "
        "_THIRD_PERSON_STEP_RE _WHOLE_CALL_DETAIL no_words yes_words",
    ),
    "field_suggestions": (
        "apps/workers/field_suggestions.py",
        "_DEVICE_DETAIL",
    ),
    "first_run_questions": (
        "apps/api/first_run/questions.py",
        "_ASKS_SERVICE_AREA _NAMES_TIME _SAYS_BASED _SAYS_OPEN _SAYS_SERVES",
    ),
    "fix_guard": (
        "apps/api/agents/fix_guard.py",
        "_ACTION_WORDS.calendar _ACTION_WORDS.payment_link _ACTION_WORDS.whatsapp "
        "_CALL_BACK _EVERY_CASE _FIRST_PERSON _HAND_OVER_WORDS _NARROWS _NOT_CONTENT "
        "_NUMBERS _ONLY_HOW _REFUSES",
    ),
    "lead_fields": (
        "packages/shared/src/whyb_shared/lead_fields.py",
        "_CORE_MEANINGS.language _CORE_MEANINGS.name _CORE_MEANINGS.other_number "
        "_CORE_MEANINGS.preferred_time",
    ),
    "moments": (
        "apps/workers/moments.py",
        "ANSWER_WORDS _FUNCTION_WORDS",
    ),
    "offline_extractor": (
        "apps/workers/extraction.py",
        "_LABEL_STATE_WORDS _NEGATIVE callback.english negation.english",
    ),
    "owner_plan": (
        "apps/api/agents/owner_plan.py",
        "_CANNOT _CLOSING_LABEL _END_POINT_NAME _END_WORDS _GO_TO_NAME _GO_TO_NUMBER "
        "_OPENING_ACTS _OPENING_STEP_NAME _PLACING_WORDS",
    ),
    "owner_plan_text": (
        "apps/api/agents/owner_plan_text.py",
        "_ANSWERS _ASKS_CHOICE _BARE_ANSWER _CHECKS.they_see _CHECKS.to_tell "
        "_CHECKS.what_they_see _DETAILS_HEADING _DETAILS_INLINE _DOES_VERBS "
        "_EVERY_STEP _IF_ROUTE _IF_SAY _LEAD _NOTES _OTHERWISE _POINTS _REFINES "
        "_SAYS_FIRST _STOP",
    ),
    "review_words": (
        "apps/api/crm/review_words.py",
        "_QUESTION",
    ),
    "routing": (
        "apps/api/retrieval/routing.py",
        "booking explanatory hours location policy services_pricing staff staff.health",
    ),
    "script_builder": (
        "apps/api/agents/script_builder.py",
        "_PERSON_NAME _PHONE_NUMBER",
    ),
    "script_plan": (
        "apps/api/agents/script_plan.py",
        "_REDOES_OPENING",
    ),
    "script_structure": (
        "apps/api/agents/script_structure.py",
        "_PRICE",
    ),
    "step_truth": (
        "apps/workers/step_truth.py",
        "_ABSENCE _CLAUSE _DONE _GENERAL _NOT_DONE _PENDING _YES",
    ),
    "structured_text": (
        "apps/api/kb/structured_text.py",
        "_AGENT_VERBS _CONDITIONAL _INSTRUCTION_HEADING _SAY_HEADER _is_index_cell",
    ),
    "test_conversations": (
        "apps/api/agents/test_conversations.py",
        "_PRETENDS_TO_CONNECT.english _TASK_FAULT _WORDING_ONLY",
    ),
    "turn_checks": (
        "packages/shared/src/whyb_shared/turn_checks.py",
        "_ABBREVIATION _ASKS_REPEAT.english _CALL_ME_BACK _CLAUSES "
        "_COUNTED.not_things _COUNTED.numbers _DIGIT_WORDS.english "
        "_EN_ACKNOWLEDGEMENTS _EN_ASKS_DONE _EN_ASKS_TO_BE_TOLD _EN_ASKS_TO_WAIT "
        "_EN_AUXILIARIES _EN_INTERROGATIVES _EN_NEXT_WORDS _EN_NUMBER _EN_OPENERS "
        "_EN_QUESTION _EN_REQUEST _EN_SUBJECTS _EN_WH _GENERIC_NAMES "
        "_HOUR_SAID.english _MONEY_DIGITS _NUMBER_VALUES.english "
        "_OFFERS_TO_GO_ON.english _PLACES.not_a_side _PLACE_BOTTOM.english "
        "_PLACE_LEFT.english _PLACE_RIGHT.english _PLACE_TOP.english _STUCK.english "
        "_WANTS_THIS.english _YOUR_CHOICE.english",
    ),
    "business_copy": (
        "apps/api/tenancy/business_copy.py",
        "VENDOR_WORDS _PAYMENT_NAMES _EARLIER_CONTACT",
    ),
    "turn_taking": (
        "apps/api/engine/voice_sessions.py",
        "english_digits listening stop more_to_come",
    ),
    "copilot_owner_words": ("apps/api/copilot/owner_words.py", "PROVIDERS"),
    "carrier_routes": ("apps/voice-runtime/carrier_routes.py", "_LEG_OVER"),
}
MOVED.update({f"{m}.{n}": path for m, (path, names) in _MOVED_LATER.items() for n in names.split()})
#: Entries of `script_lint`'s that our call loop reads too, so the module that reads them is shared.
MOVED.update(
    dict.fromkeys(
        (
            f"script_lint.{name}"
            for name in [
                "_AFTER_CLAUSE.english",
                "_ASKS_WHEN_DONE.english",
                "_BOOKS.english",
                "_CALL_BACK.english",
                "_CLAUSE_BREAK.english",
                "_CONDITIONAL",
                "_EN_CALLER_ACTION",
                "_HANDS_OVER.english",
                "_LEAD_IN",
                "_NEGATED.english",
                "_SENDS.english",
                "_SMS.english",
                "_STEP_VERB",
                "_TWO_FIELDS.english",
                "_WHATSAPP.english",
            ]
        ),
        "packages/shared/src/whyb_shared/spoken_moves.py",
    )
)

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
        "A word list or word regex in code. Put it in whyb_shared/call_words.json under "
        "'<module>.<name>' with a note, and read it through call_words.Live / LivePattern "
        "(device names: device_paths.json):\n" + "\n".join(held)
    )


@pytest.mark.parametrize(("relative", "count"), sorted(DETECTORS.items()))
def test_a_detector_kept_in_code_gains_no_word_list(relative: str, count: int) -> None:
    held = vocabulary_literals((ROOT / relative).read_text(encoding="utf-8"))
    assert len(held) == count, (
        f"{relative} holds {len(held)} word lists in code, not {count}. A new one goes in "
        "whyb_shared/call_words.json:\n" + "\n".join(held)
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
    # An entry read by a computed key is named by its family (`_TOPICS.<topic>`).
    computed = key.startswith(("script_lint._TOPICS.", "routing."))
    name = key.rpartition(".")[0] + "." if computed else key
    name = name.split(".", 1)[1]
    assert name in (ROOT / relative).read_text(encoding="utf-8")


def test_an_edit_keeps_the_parts_its_check_reads() -> None:
    """A check that reads what a pattern captured would raise on an edit without the brackets,
    so the save refuses it; an emptied entry is the check switched off and stays allowed."""
    named = "script_lint._CONDITION_FIRST"
    assert call_words.problems(named, r"^if (?P<cond>.+), (?P<act>.+)$") == []
    assert "(?P<cond>…)" in call_words.problems(named, r"^if (.+), (.+)$")[0]
    assert "1 part in plain brackets" in call_words.problems("script_lint._SELF_NAMED", "i am")[0]
    assert call_words.problems("script_lint._SELF_NAMED", "") == []


def test_only_words_that_are_optional_by_design_may_match_empty_text() -> None:
    from apps.api.agents.owner_words import owner_tasks

    assert call_words.problems("owner_words._TASK_LEAD", r"(?:then\s+)?") == []
    assert call_words.problems("owner_words._TASK_VERB", r"(?:tap)?")
    assert owner_tasks("Help them to install it, then open it.") == ["install it", "open it"]


def test_emptying_the_english_leaves_the_other_languages(monkeypatch: pytest.MonkeyPatch) -> None:
    from whyb_shared import spoken_moves

    assert spoken_moves._SMS.search("I'll send a text message")
    before = call_words.shipped()
    monkeypatch.setattr(
        call_words,
        "_installed",
        {**before, "script_lint._SMS.english": "", "script_lint._SMS": "zzq"},
    )
    monkeypatch.setattr(call_words, "_generation", call_words.generation() + 1)
    assert not spoken_moves._SMS.search("I'll send a text message")
    assert spoken_moves._SMS.search("zzq")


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
    ("own_loop_ring_seconds", 30, 45, 14),
    ("hand_over_ring_seconds", 30, 45, 9),
    ("own_loop_opening_wait_ms", 4000, 6000, 499),
    ("own_loop_goodbye_wait_ms", 1500, 3000, 10_100),
    ("own_loop_nudge_answer_ms", 4000, 8000, 900),
    ("own_loop_wrap_up_seconds", 30, 60, 121),
    ("own_loop_unfinished_wait_ms", 1200, 2000, 5001),
    ("own_loop_number_wait_ms", 2500, 3000, 8001),
    ("own_loop_noise_wait_ms", 2000, 3000, 499),
    ("own_loop_speech_threshold_percent", 30, 50, 96),
    ("own_loop_min_speech_ms", 250, 400, 49),
    ("stopped_agent_call_seconds", 60, 120, 29),
    ("stopped_agent_silence_seconds", 8, 15, 2),
    ("in_call_knowledge_passages", 4, 6, 11),
    ("in_call_knowledge_chars", 2400, 4000, 499),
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


@pytest.mark.parametrize(
    ("key", "default"),
    [
        ("bolna_backup_stt_model", "gemini-3.5-transcribe-live"),
        ("bolna_backup_llm_model", "sarvam-105b-conversations"),
    ],
)
def test_the_backup_models_are_settings_that_republish(key: str, default: str) -> None:
    from apps.api.core.platform_config import LIVE_AGENTS

    assert getattr(get_settings(), key) == default
    assert applies_rule(key).applies == LIVE_AGENTS
    assert key in FIELD_META
    with pytest.raises(ProblemError):
        validated_value(key, "")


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
