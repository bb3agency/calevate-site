"""Which of our Google models an agent answers with (D-764, D-1097).

On Bolna and on our own call loop every call answers on our Gemini, on our Google key. Which
model: the Google models of `agents/llm_models.own_model_offerable_models` (permitted on the
in-call leg, not limited by Google to earlier users, our Google key installed, price attested:
hard rule 7), chosen per agent by an operator as `byok:<model>` in `agents.engine_model_id`,
else the console's `Settings.in_call_model_default`. A choice no longer offerable falls back to
the default rather than failing a republish; the default itself is checked when it is saved
(`assert_own_model_default_offerable`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import OWN_KEY_ENGINES
from whyb_shared.engine import VoiceEngine
from whyb_shared.model_lifecycle import MODEL_LIFECYCLE

from apps.api.agents.llm_models import (
    ACCESS_RESTRICTED_REASON,
    own_model_offerable_models,
    unofferable_reason,
)
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.ops.model_pricing import in_call_permitted_providers

log = get_logger(__name__)

#: The provider of our in-call model: Google Gemini.
OWN_MODEL_PROVIDER: Final = "google"
#: How an agent's model choice is stored in `agents.engine_model_id`, as `byok:<id>`.
OWN_MODEL_CHOICE_PREFIX: Final = "byok:"

OWN_MODEL_NOT_OFFERED: Final = "own_model_not_offered"


def own_model_on(engine: VoiceEngine) -> bool:
    """Do agents on `engine` answer on our model? On every engine that runs a call; the fake
    runs none."""
    return engine.name in OWN_KEY_ENGINES


def offerable_own_models() -> tuple[str, ...]:
    """The Google models an agent may run on our key right now, sorted."""
    return tuple(sorted(own_model_offerable_models()))


def own_model_choice_id(model: str) -> str:
    return f"{OWN_MODEL_CHOICE_PREFIX}{model}"


def own_model_of_choice(value: str | None) -> str | None:
    """The Google model an `engine_model_id` names, or None when it names none."""
    if value is None or not value.startswith(OWN_MODEL_CHOICE_PREFIX):
        return None
    return value.removeprefix(OWN_MODEL_CHOICE_PREFIX)


def own_model_label(model: str) -> str:
    """An operator's name for a Google model id: `gemini-2.5-flash-lite` is "Gemini 2.5
    Flash-Lite (our key)"."""
    family, _, rest = model.partition("-")
    version, _, variant = rest.partition("-")
    words = "-".join(part.capitalize() for part in variant.split("-")) if variant else ""
    return f"{family.capitalize()} {version} {words} (our key)".replace("  ", " ")


def own_model_for(choice: str | None) -> str:
    """The model an agent answers with: its own offerable choice, else the console default."""
    chosen = own_model_of_choice(choice)
    if chosen is not None and chosen in offerable_own_models():
        return chosen
    return get_settings().in_call_model_default


def refuse_own_model_choice(engine: VoiceEngine, choice: str) -> None:
    """Refuse an agent's choice of one of our models (`byok:<id>`) unless calls on `engine`
    answer on our model and the model is offerable."""
    model = own_model_of_choice(choice)
    if model is None:
        return
    if not own_model_on(engine):
        raise ProblemError(
            kind="business_rule",
            code=OWN_MODEL_NOT_OFFERED,
            title="This language model cannot be used",
            detail="This language model is not available on this account.",
            remediation="Choose another model, or clear the choice to use the default.",
        )
    refuse_unofferable_own_model(model)


def refuse_unofferable_own_model(model: str) -> None:
    """Refuse a model our key may not run here, in a client's words (hard rule 7)."""
    if model in offerable_own_models():
        return
    log.warning("own_model_not_offered", extra={"model": model})
    raise ProblemError(
        kind="business_rule",
        code=OWN_MODEL_NOT_OFFERED,
        title="This language model cannot be used",
        detail=unofferable_reason(model, audience="client", own_model_call=True)
        or "This language model is not available on this account.",
        remediation="Choose another model, or clear the choice to use the default.",
    )


async def assert_own_model_default_offerable(value: object) -> None:
    """The console default must be a Google model our key may run here."""
    if isinstance(value, str) and value not in offerable_own_models():
        raise ProblemError(
            kind="validation",
            code=OWN_MODEL_NOT_OFFERED,
            title="That model cannot answer calls on our key",
            detail=unofferable_reason(value, own_model_call=True)
            or "This model is not offered on this deployment.",
            remediation="Install the Google key and attest the model's price first, or choose "
            "another Gemini model.",
        )


def second_model_refused(model: str) -> str | None:
    """Why `model` may not answer in the place of a slow or failing one on a call, or None. The
    permission is the one our text legs have (`off_call`): it answers one reply a caller would
    otherwise wait for or lose, and no agent is put on it."""
    if MODEL_LIFECYCLE[model].access_restriction:
        return ACCESS_RESTRICTED_REASON
    return unofferable_reason(model, off_call=True)


async def assert_second_model_offerable(value: object) -> None:
    """A second model costs money on the calls it answers, so its price comes first."""
    if not isinstance(value, str):
        return
    refused = second_model_refused(value)
    if refused is not None:
        raise ProblemError(
            kind="validation",
            code=OWN_MODEL_NOT_OFFERED,
            title="That model cannot stand in on calls",
            detail=refused,
            remediation="Install the Google key and attest the model's price first, or choose "
            "another Gemini model.",
        )


@dataclass(frozen=True, slots=True)
class OwnModelReadiness:
    """Whether calls can answer on our model, and what is missing."""

    default_model: str
    google_key: bool
    #: The default model is `own_model_offerable_models`.
    default_offerable: bool
    #: Why it is not, for an operator; None when it is.
    default_reason: str | None
    #: The latest IN-CALL data-use attestation for our Google project (D-839, OPERATIONS §2
    #: gate 41) confirms the paid tier with log sharing off: raw caller speech goes through
    #: this key on every turn.
    data_use_attested: bool
    offerable_models: tuple[str, ...] = ()

    @property
    def ready(self) -> bool:
        return self.google_key and self.default_offerable and self.data_use_attested

    def missing(self) -> list[str]:
        """What an operator still has to do, in order."""
        steps = []
        if not self.google_key:
            steps.append("Save the Google (Gemini) API key in the ops console Secrets panel.")
        if not self.default_offerable:
            steps.append(
                f"Make {self.default_model} offerable: {self.default_reason or 'not offered'}."
            )
        if not self.data_use_attested:
            steps.append(
                "Attest that our Google project is on the paid tier with log sharing off "
                "for caller speech (Language models, In-call data use: google; OPERATIONS "
                "gate 41)."
            )
        return steps


async def own_model_readiness(session: AsyncSession) -> OwnModelReadiness:
    settings = get_settings()
    default = settings.in_call_model_default
    reason = unofferable_reason(default, own_model_call=True)
    return OwnModelReadiness(
        default_model=default,
        google_key=bool(settings.gemini_api_key),
        default_offerable=reason is None,
        default_reason=reason,
        data_use_attested=OWN_MODEL_PROVIDER in await in_call_permitted_providers(session),
        offerable_models=offerable_own_models(),
    )


__all__ = [
    "OWN_MODEL_CHOICE_PREFIX",
    "OWN_MODEL_NOT_OFFERED",
    "OWN_MODEL_PROVIDER",
    "OwnModelReadiness",
    "assert_own_model_default_offerable",
    "assert_second_model_offerable",
    "offerable_own_models",
    "own_model_choice_id",
    "own_model_for",
    "own_model_label",
    "own_model_of_choice",
    "own_model_on",
    "own_model_readiness",
    "refuse_own_model_choice",
    "refuse_unofferable_own_model",
    "second_model_refused",
]
