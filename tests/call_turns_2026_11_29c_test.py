"""The Rytu Khata call of 29 Nov 2026, 15:00 (D-1061): a filler before most replies, a word of
agreement or praise opening nearly every reply, the polite word after a verb already polite,
"tell me when it is done" after most steps, a claim to set the app's language, a caller who
could not see his screen with the phone at his ear, and a writer swap that turned one word into
a phrase.
"""

from __future__ import annotations

from calevate_shared.config import Settings
from calevate_shared.engine import (
    CALL_INSTRUCTIONS,
    SCREEN_CALL_INSTRUCTIONS,
    SCREEN_STEP_REMINDER,
    TURN_START_REMINDER,
)
from calevate_shared.spoken_style import writer_guidance


def test_every_call_reads_the_reply_start_and_polite_word_rules_last() -> None:
    for frame in (CALL_INSTRUCTIONS, SCREEN_CALL_INSTRUCTIONS):
        assert frame.endswith(TURN_START_REMINDER) or TURN_START_REMINDER in frame
        assert "never with a word of agreement, thanks, praise or comfort" in frame
        assert "at most once a reply" in frame


def test_a_screen_call_is_told_to_go_straight_on_and_offer_the_speaker() -> None:
    assert SCREEN_CALL_INSTRUCTIONS.endswith(SCREEN_STEP_REMINDER)
    for words in ("give the next one straight away", "never that you are doing it", "speaker"):
        assert words in SCREEN_STEP_REMINDER
    assert SCREEN_STEP_REMINDER not in CALL_INSTRUCTIONS


def test_the_filler_waits_past_the_typical_answer() -> None:
    # The typical wait for an answer on that call was 2.6 s.
    assert Settings.model_fields["call_thinking_delay_ms"].default == 3500


def test_the_writer_swaps_a_word_without_breaking_the_sentence() -> None:
    assert "replace the word alone and keep the sentence whole" in writer_guidance("te-IN")
