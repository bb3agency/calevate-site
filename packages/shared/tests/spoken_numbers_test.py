"""Figures written out before a voice has them (`whyb_shared.spoken_numbers`)."""

from __future__ import annotations

import pytest
from whyb_shared.spoken_numbers import figures_in_words, goes_on, spoken_figures, whole_in_words


@pytest.mark.parametrize(
    ("n", "said"),
    [
        (0, "zero"),
        (15, "fifteen"),
        (70, "seventy"),
        (105, "one hundred five"),
        (120, "one twenty"),
        (250, "two fifty"),
        (300, "three hundred"),
        (1500, "fifteen hundred"),
        (2000, "two thousand"),
        (2500, "two thousand five hundred"),
        (12_345, "twelve thousand three hundred forty five"),
        (125_000, "one lakh twenty five thousand"),
        (12_500_000, "one crore twenty five lakh"),
    ],
)
def test_a_number_is_said_the_way_people_say_it(n: int, said: str) -> None:
    assert whole_in_words(n) == said


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("దీని price ₹1,25,000 అండి.", "దీని price one lakh twenty five thousand rupees అండి."),
        ("₹500కి", "five hundred rupees కి"),
        ("2.5 lakhs వరకు", "two point five lakhs వరకు"),
        ("2 lakh rupees, 1 crore", "two lakh rupees, one crore"),
        ("₹45,00,000-₹60,00,000", "forty five lakhs to sixty lakhs"),
        ("₹45-60 lakhs", "forty five to sixty lakhs"),
        ("₹500-600", "five hundred to six hundred rupees"),
        ("₹45L - ₹1.5Cr", "forty five lakhs to one point five crores"),
        ("₹1,00,000, ₹1,00,00,000, ₹2,00,00,000", "one lakh rupees, one crore rupees, two crores"),
        ("₹1,50,00,000", "one crore fifty lakhs"),
        ("Rs. 1200/- only", "twelve hundred rupees only"),
        (
            "₹99.50, ₹0.50, ₹99.00, ₹1.255, ₹1",
            "ninety nine rupees fifty paise, fifty paise, "
            "ninety nine rupees, one point two five five rupees, one rupee",
        ),
        ("₹5k", "five thousand rupees"),
        (
            "₹15,000/month, ₹5,500/sq.ft.",
            "fifteen thousand rupees per month, five thousand five hundred rupees per square foot.",
        ),
        (
            "20% or 12.5%, 10-15% off",
            "twenty percent or twelve point five percent, ten to fifteen percent off",
        ),
        (
            "5 kg, 1200 sq. ft. flat, 2BHK, 10-15 km.",
            "five kg, twelve hundred square feet flat, two BHK, ten to fifteen kilometres.",
        ),
        ("1200 sq. ft.", "twelve hundred square feet."),
        ("రేపు 5-6 మధ్య", "రేపు five to six మధ్య"),
        ("Total 12,50,000 in all", "Total twelve lakh fifty thousand in all"),
    ],
)
def test_an_amount_is_said_in_words(written: str, said: str) -> None:
    assert spoken_figures(written, "te-IN") == said


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("9848012345", "9 8 4 8 0, 1 2 3 4 5"),
        ("+91 98480-12345", "9 8 4 8 0, 1 2 3 4 5"),
        ("9848 012 345", "9 8 4 8 0, 1 2 3 4 5"),
        ("040-23456789", "0 4 0, 2 3 4 5, 6 7 8 9"),
        ("(040) 2345 6789", "0 4 0, 2 3 4 5, 6 7 8 9"),
        ("08554-234567", "0 8 5 5 4, 2 3 4, 5 6 7"),
        ("+91 40 23456789", "0 4 0, 2 3 4 5, 6 7 8 9"),
        ("1800 425 1234", "1 8 0 0, 4 2 5, 1 2 3 4"),
        ("OTP 4821, PIN: 500081", "OTP 4 8 2 1, PIN: 5 0 0, 0 8 1"),
        ("123412341234", "1 2 3 4, 1 2 3 4, 1 2 3 4"),
    ],
)
def test_phone_numbers_and_codes_are_said_digit_by_digit_in_any_language(
    written: str, said: str
) -> None:
    assert spoken_figures(written, "te-IN") == spoken_figures(written, "hi-IN") == said


@pytest.mark.parametrize(
    "written",
    [
        "25/12/2026 న 10:30 AM కి",
        "25-12-2026, 05-12, 2025-26, 1999-2000",
        "5-6 pm, 9am-6pm, 24/7, 9-5",
        "Flat 1204, Plot No. 5-6, 12-3-45/6, 30x40",
        "₹ 5 లక్షలు, 500 రూపాయలు, 12500000 రూపాయలు",
        "₹500/నెల, ₹10-5, ₹1,2,3, 1,2,3",
        "₹45 lakhs-60",
        "Order id 15",
        "040 234 567, 1800 42 123, 5L, 5k run",
        "₹1234567890123",
        "no figures here",
    ],
)
def test_a_figure_that_may_be_something_else_is_left_as_it_is(written: str) -> None:
    assert spoken_figures(written, "te-IN") == written


def test_amounts_are_written_out_only_where_the_founder_has_said_how() -> None:
    assert figures_in_words("te-IN") and figures_in_words("en-IN")
    assert spoken_figures("₹1,25,000 और 20%", "hi-IN") == "₹1,25,000 और 20%"


def test_an_abbreviation_is_not_the_end_of_a_sentence() -> None:
    assert goes_on("It is 1200 Sq.") and not goes_on("It is done.") and not goes_on("")
