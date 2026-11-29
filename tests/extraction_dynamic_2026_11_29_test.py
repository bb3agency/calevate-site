"""The after-call reading follows the business, its agent and the call, not one client.

FAILS IF: the reader's prompt teaches a Tamil agent's calls on Telugu and Hindi words
instead of the agent's own languages' examples from `call_words.json`; a founder's edit to
those examples does not reach the next prompt; a call the business placed is summarised
as if the person rang to ask for something; or the offline reader takes a caller's name
only under a fixed list of keys rather than by what the field means.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from apps.workers.extraction import OfflineExtractor
from calevate_shared import call_words
from calevate_shared.extraction import (
    ExtractionField,
    ExtractionSchemaSpec,
    build_extraction_prompt,
)

SPEC = ExtractionSchemaSpec(
    fields=[ExtractionField(key="when", label="When", type="text", reason="when they want it")]
)


@pytest.fixture
def _file_alone() -> Iterator[None]:
    call_words.install(None)
    yield
    call_words.install(None)


def test_a_telugu_agents_examples_come_from_the_data_file(_file_alone: None) -> None:
    """Telugu, then Hindi (what a Telugu call is mixed with), then English digits."""
    rows = call_words.table("extraction.spoken_examples")
    prompt = build_extraction_prompt(SPEC, "caller: repu", languages=["te-IN"])
    te, hi = rows["te"], rows["hi"]
    assert f'own words ("{te["relative_time"]}", "{hi["relative_time"]}")' in prompt
    assert f'"{te["spoken_digits"]} ...", "nine eight seven ..."' in prompt


def test_a_tamil_agents_examples_are_not_another_languages_words(_file_alone: None) -> None:
    """No Tamil row yet: the examples are the English ones, never Telugu's or Hindi's."""
    prompt = build_extraction_prompt(SPEC, "caller: naalai", languages=["ta-IN"])
    assert 'time in the caller\'s own words ("tomorrow morning")' in prompt
    assert 'aloud as words — "nine eight seven ..." — is' in prompt


def test_a_founder_edit_to_the_examples_reaches_the_next_prompt(_file_alone: None) -> None:
    shipped = call_words.table("extraction.spoken_examples")
    edited = {code: dict(row) for code, row in shipped.items()}
    edited["ta"] = {"relative_time": "naalai kaalai", "spoken_digits": "onbadhu ettu"}
    call_words.install({"extraction.spoken_examples": edited})
    prompt = build_extraction_prompt(SPEC, "caller: naalai", languages=["ta-IN"])
    assert 'own words ("naalai kaalai")' in prompt
    assert '"onbadhu ettu ...", "nine eight seven ..."' in prompt


def test_a_call_the_business_placed_is_summarised_as_one() -> None:
    """The person rang about nothing: the summary and headline say what the call was about
    and how they answered. An inbound call keeps the enquiry shape."""
    outbound = build_extraction_prompt(SPEC, "caller: hello", direction="outbound")
    inbound = build_extraction_prompt(SPEC, "caller: hello", direction="inbound")
    assert "what the business rang about" in outbound
    assert '"<what the call was about>: <what they said or want next>"' in outbound
    assert "of what the caller wanted and what happened." in inbound
    assert '"Asked <what they asked>; wants <what they want next>"' in inbound


@pytest.mark.parametrize(
    ("key", "label"),
    [("name", "Name"), ("contact_name", "Customer name"), ("who", "Caller's name")],
)
async def test_the_offline_reader_finds_a_name_by_what_the_field_means(
    key: str, label: str
) -> None:
    spec = ExtractionSchemaSpec(fields=[ExtractionField(key=key, label=label, type="text")])
    result = await OfflineExtractor().run(spec, "agent: Your name?\ncaller: My name is Ravi Kumar.")
    assert result[key] == "Ravi Kumar"
