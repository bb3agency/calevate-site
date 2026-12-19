"""Figures written out before a voice has them.

The in-call model is told to write amounts in words, and copies digits out of the business's own
facts all the same. What a voice does with those is the vendor's choice: Cartesia reads a range
like `5-6` in no promised way (`own-loop-findings/2026-12-03/cartesia/text-normalization.md`), and
Sarvam reads a price in the language of the call (`language_code` "drives number, date and entity
reading rules", docs.sarvam.ai text-to-speech best-practices, 19 Dec 2026), where the founder's rule
for Telugu is the English way.

A figure is written out only where what it is cannot be mistaken: a rupee mark, a scale, a unit, a
percent sign, a label in front of a code, the shape of an Indian phone number. Everything else,
dates and clock times among it, is left as it was written, because a wrong reading is worse than
the vendor's. The words are data (`spoken_numbers.json`).
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable, Mapping
from decimal import Decimal
from functools import cache
from importlib import resources
from typing import Any, Final

from whyb_shared.indian_mobile import is_indian_mobile

_LAKH: Final = 100_000
_CRORE: Final = 10_000_000
#: More than this many digits is no amount anybody says.
_MOST_DIGITS: Final = 12
_LONG: Final = 7
_IN_A_BREATH: Final = 4

_NUM: Final = r"\d+(?:,\d+)*(?:\.\d+)?"
#: 1,25,000 as India groups it, or 125,000.
_GROUPED: Final = re.compile(r"\d{1,2}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+|\d+")
_DASH: Final = r"\s?[-\N{EN DASH}]\s?"
#: A figure begins here: not inside a word, a date, a time, a decimal or a longer number.
_FREE: Final = r"(?<![\w.,/:\-\N{EN DASH}])"
#: And is over here.
_OVER: Final = r"(?![A-Za-z0-9]|[.,/:\-\N{EN DASH}]\d)"


@cache
def _data() -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(
        resources.files(__package__).joinpath("spoken_numbers.json").read_text(encoding="utf-8")
    )
    return raw


def _any_of(words: Iterable[str]) -> str:
    return "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))


def _by_word(table: Mapping[str, list[str]]) -> dict[str, str]:
    return {written.casefold(): said for said, forms in table.items() for written in forms}


# --- a number in words ---------------------------------------------------------------------


def _below_hundred(n: int) -> str:
    ones, tens = _data()["ones"], _data()["tens"]
    if n < len(ones):
        return str(ones[n])
    return f"{tens[n // 10]} {ones[n % 10]}" if n % 10 else str(tens[n // 10])


def _below_thousand(n: int) -> str:
    if n < 100:
        return _below_hundred(n)
    hundreds = f"{_below_hundred(n // 100)} {_data()['hundred']}"
    return f"{hundreds} {_below_hundred(n % 100)}" if n % 100 else hundreds


def whole_in_words(n: int) -> str:
    """`n` as it is said on the phone: 120 "one twenty", 1500 "fifteen hundred", 125000 "one lakh
    twenty five thousand"."""
    if 100 < n < 1000 and n % 100 >= 10:
        return f"{_below_hundred(n // 100)} {_below_hundred(n % 100)}"
    if 1000 < n < 2000 and n % 100 == 0:
        return f"{_below_hundred(n // 100)} {_data()['hundred']}"
    parts = []
    for size, name in (
        (_CRORE, _data()["crore"][0]),
        (_LAKH, _data()["lakh"][0]),
        (1000, _data()["thousand"]),
    ):
        if n >= size:
            parts.append(f"{whole_in_words(n // size)} {name}")
            n %= size
    if n or not parts:
        parts.append(_below_thousand(n))
    return " ".join(parts)


def _in_words(value: Decimal) -> str:
    whole, _, after = f"{value:f}".partition(".")
    said = whole_in_words(int(whole))
    if not after:
        return said
    digits = " ".join(_data()["ones"][int(digit)] for digit in after)
    return f"{said} {_data()['point']} {digits}"


def _value(written: str) -> Decimal | None:
    """The number `written`, or None for one not grouped as a number is."""
    whole, _, after = written.partition(".")
    if not _GROUPED.fullmatch(whole) or len(whole.replace(",", "")) > _MOST_DIGITS:
        return None
    return Decimal(whole.replace(",", "") + (f".{after}" if after else ""))


# --- amounts ---------------------------------------------------------------------------------


def _rupees(value: Decimal) -> str:
    one, many = _data()["rupee"]
    whole, _, after = f"{value:f}".partition(".")
    n = int(whole)
    if after and after.strip("0"):
        if len(after) != 2:
            return f"{_in_words(value)} {many}"
        paise = f"{_below_hundred(int(after))} {_data()['paise']}"
        return f"{whole_in_words(n)} {one if n == 1 else many} {paise}" if n else paise
    if n > _LAKH and n % _LAKH == 0 and n != _CRORE:
        # "seventy lakhs", "one crore fifty lakhs": round ones are said without the rupees.
        size, names = (_CRORE, "crore") if n % _CRORE == 0 else (_LAKH, "lakh")
        above = f"{whole_in_words(n // _CRORE)} {_data()['crore'][0]} " if size != _CRORE else ""
        left = n // size if size == _CRORE else n % _CRORE // _LAKH
        return f"{above if n > _CRORE else ''}{whole_in_words(left)} {_data()[names][left != 1]}"
    return f"{whole_in_words(n)} {one if n == 1 else many}"


def _scaled(value: Decimal, scale: str, *, rupees: bool) -> str:
    """`rupees`: the word follows, which makes it "two lakh rupees" and not "two lakhs"."""
    name = _data()[scale]
    if not isinstance(name, str):
        name = name[value != 1 and not rupees]
    return f"{_in_words(value)} {name}" + (f" {_data()['rupee'][1]}" if rupees else "")


@cache
def _money() -> re.Pattern[str]:
    data = _data()
    mark = rf"(?:(?<![A-Za-z])(?:{_any_of(data['rupee_marks'])}))\s*"
    scales = [
        *_by_word(data["scales"]),
        *_by_word(data["scales_after_a_rupee_mark"]),
    ]
    scale = rf"(?:{_any_of(scales)})(?![A-Za-z])"
    return re.compile(
        rf"(?:(?P<mark>{mark})|{_FREE})(?P<a>{_NUM})(?:\s*(?P<a_scale>{scale}))?"
        rf"(?:{_DASH}(?P<b_mark>{mark})?(?P<b>{_NUM})(?:\s*(?P<b_scale>{scale}))?)?"
        rf"(?P<tail>\s*/-|\s*(?:{_any_of(data['rupee_words'])})(?![A-Za-z]))?"
        rf"(?:\s*/\s*(?P<per>{_any_of(_by_word(data['per_one']))})(?![A-Za-z]))?",
        re.IGNORECASE,
    )


def _money_said(found: re.Match[str]) -> str:
    data, whole = _data(), found[0]
    marked = bool(found["mark"] or found["b_mark"])
    known = _by_word(data["scales"])
    if marked:
        known |= _by_word(data["scales_after_a_rupee_mark"])
    scales = [found["a_scale"], found["b_scale"]]
    if any(scale and scale.casefold() not in known for scale in scales):
        return whole
    a_scale, b_scale = (known[scale.casefold()] if scale else None for scale in scales)
    if not (marked or found["tail"] or a_scale or b_scale) or _left_alone(found, "/"):
        return whole
    a = _value(found["a"])
    b = _value(found["b"]) if found["b"] else None
    if a is None or (found["b"] and b is None):
        return whole
    rupees = bool(found["tail"]) or "thousand" in (a_scale, b_scale)
    if b is None:
        said = _scaled(a, a_scale, rupees=rupees) if a_scale else _rupees(a)
    elif a_scale is None and b_scale is not None:
        if a >= b:
            return whole
        said = f"{_in_words(a)} {data['to']} {_scaled(b, b_scale, rupees=rupees)}"
    elif a_scale is None:
        if a >= b:
            return whole
        first = _rupees(a).removesuffix(f" {data['rupee'][1]}")
        said = f"{first} {data['to']} {_rupees(b)}"
    elif b_scale is not None:
        first = _scaled(a, a_scale, rupees=False)
        said = f"{first} {data['to']} {_scaled(b, b_scale, rupees=rupees)}"
    else:
        return whole
    if found["per"]:
        said += f" {data['per']} {_by_word(data['per_one'])[found['per'].casefold()]}"
    return _joined(found, said)


def _left_alone(found: re.Match[str], also: str = "") -> bool:
    """What comes next says the figure is something else, or says the amount in another language's
    words, which the figure in front of it then belongs to."""
    rest = found.string[found.end() :]
    if rest[:1].isascii() and rest[:1].isalnum():
        return True
    if rest[:1] and rest[0] in also:
        return True
    if re.match(r"[.,/:\-\N{EN DASH}]\d", rest):
        return True
    return rest.lstrip().startswith(tuple(_data()["money_words_left_alone"]))


def _joined(found: re.Match[str], said: str) -> str:
    """`said` in the place of `found`: apart from a suffix written against the figure, and with the
    full stop a unit's own dot stood for at the end of a sentence."""
    rest = found.string[found.end() :]
    if rest and not rest[0].isascii() and unicodedata.category(rest[0])[0] in "LM":
        return f"{said} "
    return f"{said}." if found[0].endswith(".") and not rest.strip() else said


# --- percent, units, ranges and grouped figures -------------------------------------------------


@cache
def _measured() -> re.Pattern[str]:
    data = _data()
    units = _any_of(_by_word(data["units"]))
    return re.compile(
        rf"{_FREE}(?P<a>{_NUM})(?:{_DASH}(?P<b>{_NUM}))?\s*"
        rf"(?:(?P<percent>%|{re.escape(data['percent'])}(?![A-Za-z]))"
        rf"|(?P<unit>{units})(?![A-Za-z0-9]))",
        re.IGNORECASE,
    )


def _measured_said(found: re.Match[str]) -> str:
    said = _span(found["a"], found["b"])
    if said is None:
        return found[0]
    name = (
        _data()["percent"]
        if found["percent"]
        else _by_word(_data()["units"])[found["unit"].casefold()]
    )
    return _joined(found, f"{said} {name}")


def _span(a: str, b: str | None) -> str | None:
    first, last = _value(a), _value(b) if b else None
    if first is None or (b and (last is None or first >= last)):
        return None
    said = _in_words(first)
    return said if last is None else f"{said} {_data()['to']} {_in_words(last)}"


@cache
def _bare_range() -> re.Pattern[str]:
    return re.compile(
        rf"{_FREE}(?P<a>\d{{1,2}}){_DASH}(?P<b>\d{{1,2}}){_OVER}"
        r"(?!\s*(?:[ap]\.?m\b|[-/:\N{EN DASH}]))",
        re.IGNORECASE,
    )


def _bare_range_said(found: re.Match[str]) -> str:
    before = re.findall(r"[^\W\d_]+", found.string[: found.start()])
    if before and before[-1].casefold() in _data()["not_a_range_after"]:
        return found[0]
    # "05-12" is a date's shape.
    said = None if "0" in (found["a"][0], found["b"][0]) else _span(found["a"], found["b"])
    return found[0] if said is None or _left_alone(found) else _joined(found, said)


#: 1,25,000 with nothing to say of what: the commas say it is an amount and not a code.
_GROUPED_ALONE: Final = re.compile(rf"{_FREE}\d{{1,3}}(?:,\d{{2,3}})+{_OVER}")


def _grouped_said(found: re.Match[str]) -> str:
    value = _value(found[0])
    if value is None or _left_alone(found, "%"):
        return found[0]
    return _joined(found, _in_words(value))


# --- digit by digit ------------------------------------------------------------------------------


def _by_digit(*groups: str) -> str:
    return ", ".join(" ".join(group) for group in groups)


def _cut(digits: str, *sizes: int) -> list[str]:
    out, at = [], 0
    for size in sizes:
        out.append(digits[at : at + size])
        at += size
    return out


#: An Indian mobile however it is spaced, with the country's code or a trunk zero in front.
_MOBILE: Final = re.compile(
    r"(?<![\w.,\-/])(?:\+?91[\s-]?|0[\s-]?)?"
    r"([6-9]\d{4}[\s-]?\d{5}|[6-9]\d{3}[\s-]\d{3}[\s-]\d{3}|[6-9]\d{2}[\s-]\d{3}[\s-]\d{4})" + _OVER
)
#: A number free to the caller: 1800 or 1860, then six or seven digits.
_FREE_CALL: Final = re.compile(r"(?<![\w.,\-/])(18[06]0)[\s-]?(\d{2,3})[\s-]?(\d{3,4})" + _OVER)
#: A landline: an area code of two to four digits after its zero, or after +91, eleven digits
#: in all with the zero.
_LANDLINE: Final = re.compile(
    r"(?<![\w.,\-/])(?:\(?0(?P<area>[1-9]\d{1,3})\)?|\+91[\s-]?(?P<abroad>[1-9]\d{1,3}))"
    r"[\s-]{1,2}(?P<rest>\d{3,4}[\s-]?\d{3,4})" + _OVER
)
_LONG_FIGURE: Final = re.compile(rf"(?<![\w.,₹$])(?<!\d[\s\-/])\d{{{_LONG},}}(?![\w]|[.,\-/]\d)")


def _mobile_said(found: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", found[1])
    return _by_digit(*_cut(digits, 5, 5)) if is_indian_mobile(digits) else found[0]


def _free_call_said(found: re.Match[str]) -> str:
    return _by_digit(*found.groups()) if len(found[2] + found[3]) in (6, 7) else found[0]


def _landline_said(found: re.Match[str]) -> str:
    area, rest = found["area"] or found["abroad"], re.sub(r"\D", "", found["rest"])
    if len(area) + len(rest) != 10:
        return found[0]
    half = (len(rest) + 1) // 2
    return _by_digit(f"0{area}", rest[:half], rest[half:])


def _long_said(found: re.Match[str]) -> str:
    """A figure too long to be an amount nobody grouped, unless the words after it say it is."""
    if _left_alone(found):
        return found[0]
    digits = found[0]
    return _by_digit(
        *(digits[at : at + _IN_A_BREATH] for at in range(0, len(digits), _IN_A_BREATH))
    )


@cache
def _code() -> re.Pattern[str]:
    labels = _any_of(_data()["code_labels"])
    return re.compile(
        rf"(?<![A-Za-z])(?P<label>(?:{labels})(?:\s+(?:is|number|no\.?))?\s*[:#]?\s*)"
        rf"(?P<code>\d{{4,8}}){_OVER}(?!\s*%)",
        re.IGNORECASE,
    )


def _code_said(found: re.Match[str]) -> str:
    code = found["code"]
    if _left_alone(found):
        return found[0]
    first = {6: 3, 7: 3, 8: 4}.get(len(code), len(code))
    groups = [code[:first], code[first:]] if code[first:] else [code]
    return found["label"] + _joined(found, _by_digit(*groups))


# --- the whole line ------------------------------------------------------------------------------


def figures_in_words(language: str) -> bool:
    return language.split("-")[0].lower() in _data()["languages"]


def spoken_figures(text: str, language: str) -> str:
    """`text` with its amounts in words, where the language says amounts the English way, and its
    phone numbers and codes digit by digit in any language."""
    if not any(ch.isdigit() for ch in text):
        return text
    out = text
    if figures_in_words(language):
        out = _money().sub(_money_said, out)
        out = _measured().sub(_measured_said, out)
        out = _bare_range().sub(_bare_range_said, out)
        out = _GROUPED_ALONE.sub(_grouped_said, out)
    out = _code().sub(_code_said, out)
    out = _MOBILE.sub(_mobile_said, out)
    out = _FREE_CALL.sub(_free_call_said, out)
    out = _LANDLINE.sub(_landline_said, out)
    return _LONG_FIGURE.sub(_long_said, out)


def goes_on(sentence: str) -> bool:
    """Whether what was cut as a sentence ends on an abbreviation in the middle of one."""
    words = sentence.split()
    return bool(words) and words[-1].casefold() in _data()["sentence_goes_on_after"]


__all__ = ["figures_in_words", "goes_on", "spoken_figures", "whole_in_words"]
