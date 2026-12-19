"""Guardrail: an amount read from another company names its currency where it is read (D-1138).

Plivo's API said `12.5`, our code took it for rupees, and an operator was paged about an account
holding ₹1,000. Nothing in a bare `Decimal` says which of the two it is, so the rule is at the
read: a vendor's money field goes through `core/vendor_money.vendor_amount(..., currency=...)`,
or through one of the readers in `NAMING`, whose own name states the unit.

WHAT IT SEES. Every string that spells a money field (`MONEY_WORDS`, by whole words of the key:
`billed_amount`, `TotalCost`, `cash_credits`), where it is read off a mapping (`x["..."]`,
`x.get("...")`, `x.pop("...")`) anywhere in the deployed Python, or passed to any function in
`apps/api/engine`, where vendors' answers are read and a field can be reached by a path helper.

WHAT PASSES: the read sits inside a call to a naming reader; or the key itself names the unit
(`amount_inr`, `wallet_usd`); or `ACCEPTED` says what else it is, one reviewed line per file and
key. `currency=None` written out is refused: an unconfirmed unit comes from the console setting
that confirms it, never from a reader that gave up.

WHAT IT CANNOT SEE: a field reached through a variable, or declared on a Pydantic model. No
vendor answer carrying money is read either way today; keep it so.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

ROOT: Final = Path(__file__).resolve().parent.parent
SCANNED: Final = (
    "apps/api",
    "apps/workers",
    "apps/voice-runtime",
    "apps/voice-worker/voice_worker",
    "packages/shared/src",
)
#: Where a vendor's field may be passed by name to a helper, so any argument counts.
VENDOR_READERS: Final = "apps/api/engine/"

MONEY_WORDS: Final = frozenset(
    {
        "amount",
        "balance",
        "billed",
        "charge",
        "charged",
        "charges",
        "cost",
        "costs",
        "credit",
        "credits",
        "fee",
        "fees",
        "price",
        "prices",
        "rate",
        "rates",
        "rent",
        "rental",
        "wallet",
    }
)
#: A word that makes the key a rate of something else, not money.
NOT_MONEY: Final = frozenset(
    {
        "sample",
        "frame",
        "bit",
        "speaking",
        "duration",
        "pickup",
        "connect",
        "answer",
        "qualify",
        "goal",
    }
)
#: A word by which the key states its own unit.
UNIT_WORDS: Final = frozenset({"inr", "usd", "paise", "cents", "pct"})

#: The readers whose result says what it is in, and what that is.
NAMING: Final[Mapping[str, str]] = {
    "vendor_amount": "the currency passed to it",
    "paise_to_inr": "Razorpay's paise, after the payload's own currency was checked",
    "_usd": "Bolna's dollars (`engine/bolna`)",
}

#: `(file, key)` read without a naming reader: how many times, and what it is. The count is exact,
#: so one more read of an accepted key is refused, and one fewer is stale and fails too.
ACCEPTED: Final[Mapping[tuple[str, str], tuple[int, str]]] = {
    # Razorpay: paise, held in fields that say so, with the payment's own currency beside them.
    ("apps/api/billing/payments.py", "amount"): (2, "paise echoed back, compared with paise sent"),
    ("apps/api/billing/razorpay_api.py", "amount"): (3, "paise, kept as `amount_paise`"),
    # Bolna: what a call was billed is only asked whether it is above nothing.
    ("apps/api/engine/bolna.py", "cost_breakdown"): (1, "the block; its parts go to `_usd`"),
    ("apps/api/engine/bolna.py", "cost"): (1, "whether a part was billed at all, never how much"),
    # Plivo: the name of a setting's figure, not a field of an answer.
    ("apps/api/engine/plivo_reads.py", "price_list"): (1, "which confirmed unit to read"),
    ("apps/api/engine/carriers.py", "price_list"): (1, "which confirmed unit to read"),
    # The published exchange rate itself: rupees for one dollar, its pair checked on each read.
    ("apps/workers/fx_pull.py", "rate"): (2, "rupees for one dollar, pair checked beside it"),
    # Our own records, in rupees.
    ("apps/api/billing/credit_hold.py", "credits"): (2, "our own credit ledger"),
    ("apps/api/billing/lots.py", "credits_total"): (1, "our own credit lots"),
    ("apps/api/billing/lots.py", "credits_remaining"): (1, "our own credit lots"),
    ("apps/api/billing/refund_hold.py", "credits"): (1, "our own credit ledger"),
    ("apps/api/billing/terms.py", "setup_fee"): (1, "a client's plan terms, ours"),
    ("apps/api/billing/terms.py", "monthly_fee"): (1, "a client's plan terms, ours"),
    ("apps/api/billing/terms.py", "overage_rate"): (1, "a client's plan terms, ours"),
    ("apps/api/billing/terms.py", "overage_rate_second"): (1, "a client's plan terms, ours"),
    # A client's own price, in the words it typed.
    ("apps/api/tenancy/profile_wording.py", "price_label"): (2, "a client's own price text"),
    ("apps/api/tenancy/profile_wording.py", "offer_price"): (1, "a client's own price text"),
}

_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")


def words_of(key: str) -> frozenset[str]:
    return frozenset(word.lower() for word in _WORD.findall(key))


def is_money_field(key: str) -> bool:
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", key) is None:
        return False
    words = words_of(key)
    return bool(words & MONEY_WORDS) and not words & (NOT_MONEY | UNIT_WORDS)


@dataclass(frozen=True, slots=True)
class Read:
    file: str
    line: int
    key: str
    #: Why it is refused; None when a naming reader takes it.
    refused: str | None


def _called(node: ast.Call) -> str:
    return node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")


def _naming_refusal(call: ast.Call) -> str | None:
    """Why a naming call does not name anything, or None when it does."""
    if _called(call) != "vendor_amount":
        return None
    given = next((k.value for k in call.keywords if k.arg == "currency"), None)
    if given is None:
        return "`vendor_amount` is given no `currency=`"
    if isinstance(given, ast.Constant) and given.value is None:
        return "`currency=None` is written out; read the setting that confirms it"
    return None


def _key_read(node: ast.AST, *, any_call: bool) -> Iterator[tuple[ast.Constant, str]]:
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
        # `Literal["prices"]` is a type, not a read.
        literal = isinstance(node.value, ast.Name) and node.value.id == "Literal"
        found: list[ast.expr] = [] if literal else [node.slice]
    elif isinstance(node, ast.Call) and (any_call or _called(node) in {"get", "pop"}):
        found = list(node.args) if any_call else node.args[:1]
    else:
        return
    for expr in found:
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            yield expr, expr.value


def reads_in(source: str, file: str) -> list[Read]:
    """Every money field `source` reads, with the reason it is refused or None."""
    any_call = file.startswith(VENDOR_READERS)
    found: list[Read] = []

    def visit(node: ast.AST, naming: ast.Call | None) -> None:
        if isinstance(node, ast.Call) and _called(node) in NAMING:
            naming = node
        for constant, key in _key_read(node, any_call=any_call):
            if is_money_field(key):
                refused = "its currency is not named" if naming is None else _naming_refusal(naming)
                found.append(Read(file, constant.lineno, key, refused))
        for child in ast.iter_child_nodes(node):
            visit(child, naming)

    visit(ast.parse(source), None)
    return found


def _sources() -> Iterator[tuple[str, str]]:
    for root in SCANNED:
        for path in sorted((ROOT / root).rglob("*.py")):
            if not path.name.endswith("_test.py") and ".venv" not in path.parts:
                yield path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8")


def failures(
    sources: Iterator[tuple[str, str]], accepted: Mapping[tuple[str, str], tuple[int, str]]
) -> tuple[list[str], int]:
    """The refusals, and how many money reads were looked at."""
    refused: dict[tuple[str, str], list[Read]] = {}
    looked_at = 0
    for file, source in sources:
        for read in reads_in(source, file):
            looked_at += 1
            if read.refused is not None:
                refused.setdefault((read.file, read.key), []).append(read)
    said: list[str] = []
    for where, reads in refused.items():
        if where not in accepted:
            said += [f"{r.file}:{r.line}: `{r.key}`: {r.refused}" for r in reads]
    for (file, key), (count, _) in accepted.items():
        seen = refused.get((file, key), [])
        if len(seen) != count:
            lines = ", ".join(str(r.line) for r in seen) or "none"
            said.append(f"{file}: `{key}` is accepted {count} time(s) and read on lines {lines}")
    return sorted(said), looked_at


def main() -> int:
    said, looked_at = failures(_sources(), ACCEPTED)
    if said:
        print("VENDOR AMOUNTS: FAIL\n")
        print("\n".join(said))
        print(
            "\nRead a vendor's money with `vendor_amount(raw, currency=...)` (core/vendor_money), "
            "naming the currency its documents state or the setting an operator confirmed it in. "
            "If the field is ours, or is not money, say so in `ACCEPTED`."
        )
        return 1
    if not looked_at:
        print("VENDOR AMOUNTS: FAIL: no money field was found, so the scan is broken")
        return 1
    print(f"VENDOR AMOUNTS: OK. {looked_at} money reads, each with its unit named.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
