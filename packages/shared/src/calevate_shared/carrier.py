"""Telephony names shared by the deployables: who holds a number.

The platform carries no telephony of its own: the engine places and answers every call on
its own numbers (D-678). What remains here is the vocabulary rows and logs still use.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal, get_args

from calevate_shared.config import SELECTABLE_ENGINES

#: Who holds a recorded calling number (`phone_numbers.provider`), from which its CHECK
#: constraint is built: the engine whose account it answers and calls on, or a client's own
#: Plivo connection. `pipecat` is a number on the carrier account our own call loop runs on,
#: whichever carrier that is (`Settings.carrier`); its handle says which.
NumberProvider = Literal["plivo", "thinnest", "bolna", "pipecat"]

#: The providers an operator may record a NEW number under: a client's own Plivo connection
#: (Model B) or a number held on an engine we run. `thinnest` stays in `NumberProvider` while
#: rows a retired engine left may hold it (D-1124); it is never recorded again.
RecordableNumberProvider = Literal["plivo", "bolna", "pipecat"]

#: Providers whose numbers only the retired platform could act on. Nothing may be sent to any
#: engine about them: a release or a hold settles in our records alone.
RETIRED_NUMBER_PROVIDERS: Final[frozenset[str]] = frozenset(get_args(NumberProvider)) - frozenset(
    get_args(RecordableNumberProvider)
)

#: The provider a number must carry to be presented, or answered, on an engine: each dials and
#: answers on its own account, so a number one of them holds does nothing on another (D-678,
#: D-1097).
ENGINE_NUMBER_PROVIDER: Final[Mapping[str, NumberProvider]] = {
    name: name for name in get_args(NumberProvider) if name in SELECTABLE_ENGINES
}


def engine_holding(provider: str | None) -> str | None:
    """The engine whose account holds a number recorded under `provider`, or None when it is
    held outside every engine (a client's own connection)."""
    return next((e for e, held in ENGINE_NUMBER_PROVIDER.items() if held == provider), None)


#: The query parameter that carried a shared callback secret on the URLs registered with a
#: carrier (D-673). Kept so the log redactor (`core/logging._URL_SECRET_PARAMS`) still masks
#: it in any URL that arrives carrying one.
CALLBACK_SECRET_PARAM: Final = "callback_key"


#: What a caller hears when nobody of ours takes the call: an agent stopped for want of credit says
#: it, and the phone company does when our own loop never had the call.
NOT_TAKEN_MESSAGE: Final = "Sorry, we cannot take your call right now. Please try again later."


__all__ = [
    "CALLBACK_SECRET_PARAM",
    "ENGINE_NUMBER_PROVIDER",
    "NOT_TAKEN_MESSAGE",
    "RETIRED_NUMBER_PROVIDERS",
    "NumberProvider",
    "RecordableNumberProvider",
    "engine_holding",
]
