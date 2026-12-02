"""The last check on a refusal before a client reads it.

Raise sites write their own sentences, and `tests/plain_language_guard_test.py` and
`tests/client_problem_text_test.py` hold the literal ones to the plain-language rules. What
those cannot see is text assembled at run time: an f-string carrying a vendor's field name,
an engine adapter's diagnostic, a status value spelled the way the database spells it, an
ID. This module is the net under them, applied once in `core/errors.problem_response`.

On a CLIENT path, a `title`, `detail` or `remediation` that names something behind the
product (`calevate_shared/backstage_words.json`, D-679), carries an ID, or carries a
`snake_case` machine name is replaced by the plain line for its kind, and the replacement is
logged with the problem's code so the raise site gets fixed. Admin-realm paths are left
alone: an operator needs "ThinnestAI /customers returned ..." and the client never sees
it. Machine paths (`/hooks`, `/v1/worker/`) are left alone because their reader is a
vendor's retry loop.

Replacing rather than editing: cutting a vendor's name out of a sentence leaves a sentence
about nothing, and a half-sentence is worse than an honest generic one.
"""

from __future__ import annotations

import json
import re
from functools import cache
from importlib import resources
from typing import Any, Final

from apps.api.core.console_links import ADMIN_ORIGIN_PREFIXES

#: Paths whose caller is a program on the other side of a webhook or a worker call.
MACHINE_PREFIXES: Final[tuple[str, ...]] = ("/hooks", "/v1/worker/")

#: An ID in any of the shapes this API mints (uuid v4/v7, with or without hyphens).
_UUID: Final = re.compile(
    r"\b[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}\b", re.IGNORECASE
)

#: A `snake_case` name: a code, a column, a status as stored. Not a file name
#: (`price_list.pdf`), not an email (`asha_k@shop.in`), not a web address path, and not
#: anything a message quotes in backticks or quotation marks on purpose.
_MACHINE_NAME: Final = re.compile(
    r"(?<![\w`'\"{@./-])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?![\w`'\"}@/]|\.[A-Za-z0-9])"
)

#: What a client reads instead, by the problem's `kind`. Each one is about the reader and
#: gives one thing to do; none names a cause, because the cause is what was removed.
_PLAIN: Final[dict[str, tuple[str, str, str]]] = {
    "validation": (
        "Check what you entered",
        "Something here needs changing.",
        "Fix what is marked, then try again.",
    ),
    "auth": (
        "Please sign in",
        "You need to be signed in to do this.",
        "Sign in again, then try once more.",
    ),
    "permission": (
        "You do not have access",
        "This account cannot do that.",
        "Ask an owner of the account to give you access.",
    ),
    "not_found": (
        "Not found",
        "We could not find that.",
        "Check that you are in the right account. It may also have been deleted.",
    ),
    "conflict": (
        "We could not complete that",
        "Something changed since you opened this.",
        "Reload the page, then try again.",
    ),
    "transient": (
        "Please wait a moment",
        "We are busy just now.",
        "Wait a few seconds, then try again.",
    ),
}
_PLAIN_DEFAULT: Final = (
    "We could not finish that",
    "Something on our side stopped this from going through.",
    "Try again in a moment. If it keeps happening, contact us.",
)


@cache
def _backstage() -> re.Pattern[str]:
    raw = json.loads(
        resources.files("calevate_shared")
        .joinpath("backstage_words.json")
        .read_text(encoding="utf-8")
    )
    words = [*raw["names"], *raw["phrases"]]
    if not words or not all(isinstance(w, str) and w.strip() for w in words):
        raise ValueError("backstage_words.json must list non-empty names and phrases")
    alternatives = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    return re.compile(rf"\b(?:{alternatives})\b", re.IGNORECASE)


def backstage_words() -> re.Pattern[str]:
    """The pattern of names a client must not read. One list, shared with the guard test."""
    return _backstage()


def leak_in(text: str) -> str | None:
    """What in `text` a client must not read, as a class name; None when it is clean.

    The class, never the matched text: the caller logs it, and the text may be anything.
    """
    if backstage_words().search(text):
        return "backstage_name"
    if _UUID.search(text):
        return "id"
    if _MACHINE_NAME.search(text):
        return "machine_name"
    return None


def is_client_path(path: str) -> bool:
    """A path a client's browser (or an integrator's program on their behalf) calls."""
    return not path.startswith(ADMIN_ORIGIN_PREFIXES) and not path.startswith(MACHINE_PREFIXES)


def for_client(body: dict[str, Any], path: str | None) -> tuple[dict[str, Any], str | None]:
    """`body` as a client may read it, and the class of what was replaced (None if nothing).

    Field-level messages are checked too: one that leaks is replaced by a plain line and
    keeps its `field`, so the screen still marks the right input.
    """
    if path is None or not is_client_path(path):
        return body, None
    leaked = next(
        (
            found
            for key in ("title", "detail", "remediation")
            if isinstance(body.get(key), str) and (found := leak_in(body[key]))
        ),
        None,
    )
    fields = body.get("fields")
    field_leak = None
    if isinstance(fields, list):
        clean_fields = []
        for entry in fields:
            message = entry.get("message") if isinstance(entry, dict) else None
            found = leak_in(message) if isinstance(message, str) else None
            if found:
                field_leak = field_leak or found
                entry = {**entry, "message": "Check this and try again."}
            clean_fields.append(entry)
        if field_leak:
            body = {**body, "fields": clean_fields}
    if leaked:
        title, detail, remediation = _PLAIN.get(str(body.get("kind")), _PLAIN_DEFAULT)
        body = {**body, "title": title, "detail": detail, "remediation": remediation}
    return body, leaked or field_leak


__all__ = ["MACHINE_PREFIXES", "backstage_words", "for_client", "is_client_path", "leak_in"]
