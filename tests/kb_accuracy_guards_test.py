"""The deterministic guards on what a model writes from a business's knowledge, and on how a
question is read before it is searched.

FAILS IF: a number the business wrote can vanish from its English gloss or from the teach box's
sorted facts, or a sorted fact can carry a number the owner never said; a fact over the limit
is cut mid-word or loses its tail; an Indian-script word is split at its vowel signs; or a
romanised or native-script question word stops adding the English a business's knowledge uses.

Indian-language words are read from `call_words.json` (founder rule: none written in code).
"""

from __future__ import annotations

import pytest
from apps.api.kb.figures import figures, missing_figures
from apps.api.kb.gloss import gloss_key
from apps.api.retrieval import query_terms
from apps.api.retrieval.compiled_facts import tokens
from apps.api.teach.models import MAX_FACT_CHARS
from apps.workers import kb_teach
from whyb_shared import call_words


def _native(language: str, concept: str) -> str:
    """The first word of `concept` written in the language's own letters."""
    listed = call_words.table(query_terms.EXPANSIONS_ENTRY)[language][concept]
    return next(word for word in listed if not word.isascii())


# --- numbers ------------------------------------------------------------------------------


def test_figures_compare_by_value_across_formats() -> None:
    assert figures("Open 09:00 to 18:30, Rs 1,500 or Rs 1,50,000") == {9, 0, 18, 30, 1500, 150000}
    assert missing_figures("Rs 450 and Rs 600", "costs 450") == ["600"]
    assert missing_figures("Rs 450", "Rupees 450 only") == []


def test_a_gloss_that_drops_a_price_gets_it_back() -> None:
    source = f"{_native('te', 'price')} 950, 120"
    assert gloss_key(source, "The price is ninety five", max_chars=900).endswith("950 120")
    assert gloss_key(source, "Price 950 and 120", max_chars=900) == "Price 950 and 120"


def test_a_long_gloss_is_cut_on_a_word_and_still_keeps_every_number() -> None:
    source = "Rs 950 and Rs 1200"
    key = gloss_key(source, "word " * 400, max_chars=60)
    assert len(key) <= 60
    assert key.endswith("950 1200")
    assert "wor " not in f"{key} "


# --- the teach box's sorted facts -----------------------------------------------------------


def test_a_sorted_fact_with_a_number_the_owner_never_said_is_dropped_and_their_line_kept() -> None:
    words = "Masala dosa is 80 rupees.\nWe close at 10 pm."
    items = kb_teach.items_from_model(
        {
            "items": [
                {"kind": "fact", "text": "Masala dosa is 90 rupees."},
                {"kind": "fact", "text": "We close at 10 pm."},
            ]
        },
        words=words,
    )
    texts = [item["text"] for item in items]
    assert "Masala dosa is 90 rupees." not in texts
    assert "Masala dosa is 80 rupees." in texts
    assert "We close at 10 pm." in texts


def test_a_price_the_model_left_out_comes_back_as_the_owner_wrote_it() -> None:
    words = "Plain dosa 60. Ghee roast 110."
    items = kb_teach.items_from_model(
        {"items": [{"kind": "fact", "text": "Plain dosa is 60."}]}, words=words
    )
    assert any("110" in item["text"] for item in items)


def test_a_fact_over_the_limit_is_split_whole_never_cut() -> None:
    long_fact = " ".join(f"Delivery to zone {n} is free on weekdays." for n in range(1, 25))
    assert len(long_fact) > MAX_FACT_CHARS
    items = kb_teach.items_from_model(
        {"items": [{"kind": "fact", "text": long_fact}]}, words=long_fact
    )
    assert all(len(i["text"]) <= MAX_FACT_CHARS and i["text"].endswith(".") for i in items)
    assert " ".join(item["text"] for item in items).split() == long_fact.split()


def test_a_run_on_line_with_no_sentence_end_is_wrapped_on_a_space() -> None:
    line = "turmeric " * 120
    pieces = kb_teach.fact_pieces(line.strip())
    assert all(len(p) <= MAX_FACT_CHARS and not p.endswith(" ") for p in pieces)
    assert " ".join(pieces).split() == line.split()


# --- reading a question -------------------------------------------------------------------


@pytest.mark.parametrize("language", ["te", "hi"])
def test_an_indian_script_word_is_one_word(language: str) -> None:
    word = _native(language, "room")
    assert query_terms.words(f"{word} 2500") == [word, "2500"]
    assert word in tokens(word)


def test_a_romanised_question_word_adds_the_english_knowledge_uses() -> None:
    assert {"price", "room"} <= set(query_terms.expansion("deluxe gadi entha"))
    assert "tuesday" in query_terms.expansion("mangalvar ko khula hai kya")
    assert query_terms.expansion("What is the deluxe room price?") == ()


@pytest.mark.parametrize(("language", "concept"), [("te", "price"), ("hi", "time")])
def test_a_native_word_with_an_ending_joined_on_still_names_its_concept(
    language: str, concept: str
) -> None:
    word = _native(language, concept)
    assert concept in query_terms.concepts_in(word + word[-1])


def test_a_short_latin_word_matches_only_whole() -> None:
    assert "tomorrow" in query_terms.concepts_in("kal aana")
    assert "tomorrow" not in query_terms.concepts_in("kalamkari saree")


def test_filler_words_are_left_out_of_what_is_ranked() -> None:
    assert query_terms.content("shaam ko class kab hai") == "shaam class kab"
    widened = query_terms.expanded("shaam ko class kab hai")
    assert widened.startswith("shaam class kab ") and "evening" in widened


def test_an_edit_on_the_console_reaches_search_without_a_restart() -> None:
    """Ops > How agents speak installs revisions over the file; emptying the lists switches the
    widening and the filler off in the running process."""
    shipped = call_words.shipped()
    emptied = {
        query_terms.EXPANSIONS_ENTRY: {
            lang: {concept: [] for concept in table}
            for lang, table in shipped[query_terms.EXPANSIONS_ENTRY].items()
        },
        query_terms.FILLER_ENTRY: {lang: [] for lang in shipped[query_terms.FILLER_ENTRY]},
    }
    assert all(not call_words.problems(k, v) for k, v in emptied.items())
    try:
        call_words.install(emptied)
        assert query_terms.expansion("deluxe gadi entha") == ()
        assert query_terms.content("shaam ko class") == "shaam ko class"
    finally:
        call_words.install(None)
    assert query_terms.expansion("deluxe gadi entha") != ()
