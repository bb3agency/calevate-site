"""Names said as they were taught (`whyb_shared.spoken_names`)."""

from __future__ import annotations

import pytest
from whyb_shared.spoken_names import Names, name_pattern, names_together

TAUGHT = [("Sri Estates", "Shree Estates"), ("Sri", "Shree"), ("రామ", "రామా"), (".Com", "dot com")]


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("Sri-Estates and sri_estates", "Shree Estates and Shree Estates"),
        ("Sri met Srinivas", "Shree met Srinivas"),
        ("Sriకి చెప్పండి", "Shreeకి చెప్పండి"),
        ("రామ వచ్చాడు, రాముడు వచ్చాడు", "రామా వచ్చాడు, రాముడు వచ్చాడు"),
        ("shop com", "shop dot com"),
        ("nobody here", "nobody here"),
    ],
)
def test_a_name_is_found_whole_and_never_inside_another_word(written: str, said: str) -> None:
    names = Names(TAUGHT)
    assert names.put_back(names.hold(written)) == said


def test_what_stands_for_a_name_is_not_mistaken_for_one() -> None:
    assert Names([]).hold("Sri") == "Sri"
    assert Names(TAUGHT).put_back(f"a{chr(0xE000 + 99)}b") == "ab"


def test_the_first_list_to_teach_a_name_wins() -> None:
    theirs = [("SRI", "Sree"), ("Asha", "Aasha"), (" - ", "x"), ("Empty", " ")]
    assert names_together([("Sri", "Shree")], theirs) == [("Sri", "Shree"), ("Asha", "Aasha")]
    assert name_pattern(" - ") is None
