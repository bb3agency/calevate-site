"""WHAT A CLIENT CHOOSES IS A TIER, NEVER A MODEL (D-680, under D-679's white label).

A client reads "Standard", "Plus" or "Pro". Which company's model answers each tier is ours:
three live settings an operator sets in the ops console (`Settings.llm_tier_*_model`). The
client realm's wire carries the tier and never a model id or a provider; the admin realm
keeps the real models (`llm_routes.LlmDefaultsOut`).

THE TIER IS RESOLVED AT THE MOMENT OF CHOOSING AND THE MODEL IS WHAT IS STORED. The columns
(`agents.llm_model`, `organizations.default_llm_model`), the publish path, metering and the
surcharge rule (`billing/rates.is_surchargeable_llm_model`) all keep reading a model, so hard
rule 7 and D-455 apply to the resolved model exactly as they did before tiers. The rejected
alternative was storing the tier and resolving it at publish: re-pointing a tier would then
move every account on it — what they run and, through the surcharge rule, what they are
billed — without any of them choosing. Storing the model means a re-point moves the next
choice and nothing else.

DISPLAY RUNS THE OTHER WAY. A stored model is shown as the tier currently pointed at it, or —
for a model no tier points at (a choice made before tiers existed, or one an operator set in
the admin console) — as the tier its price falls in (`cost_tier`). Re-saving the tier an
account is already shown as keeps its stored model (`resolve_tier_choice`), so opening the
screen and pressing Save never changes what anybody runs or pays.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Literal, get_args
from uuid import UUID

from calevate_shared.config import OWN_KEY_ENGINES
from calevate_shared.engine import GOOGLE_DIRECT_MODELS, LLM_MODELS, LlmTier
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.llm_models import (
    LlmReasonAudience,
    offerable_models,
    platform_default_model,
    unofferable_reason,
)
from apps.api.agents.own_model import own_model_choice_id
from apps.api.billing.rates import is_surchargeable_llm_model
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.engine import get_engine
from apps.api.engine.catalogue import EngineCatalogue, HoldsCatalogue

#: Cheapest first; the order every picker renders in.
LLM_TIERS: Final[tuple[LlmTier, ...]] = get_args(LlmTier)

LLM_TIER_LABELS: Final[Mapping[LlmTier, str]] = {
    "standard": "Standard",
    "plus": "Plus",
    "pro": "Pro",
}

#: Capability and cost, never a vendor: the sentence under each tier on the client picker.
LLM_TIER_DESCRIPTIONS: Final[Mapping[LlmTier, str]] = {
    "standard": "Quick, natural replies for everyday calls. Our lowest-cost option.",
    "plus": "Stronger reasoning for longer calls and detailed questions.",
    "pro": "Our most capable option, for the most involved conversations.",
}

#: What a client reads for a model no tier describes — an id outside the catalogue. Every
#: catalogue model has a tier through `cost_tier`, so this is reached only by a value an
#: operator wrote by hand.
UNTIERED_LABEL: Final = "Custom"

#: The input price at and above which a model is "pro". Input is the axis that decides the
#: in-call bill: the whole conversation is resent on every turn (TRD §6.1), so most of a
#: minute's language cost is input. `gpt-5.4-mini` lists at $0.75 (`LLM_MODELS`).
PRO_INPUT_USD_PER_MTOK: Final = Decimal("0.75")


def cost_tier(model: str) -> LlmTier | None:
    """The tier a catalogue model's PRICE puts it in, independent of what any tier points at.

    Standard is exactly the set the plan surcharge never applies to (`is_surchargeable_llm_
    model` is False: at or below the base rate on a leg), so a client shown "Standard" is never
    surprised by an upgrade line. Derived from the catalogue rather than listed, so a model
    added to `LLM_MODELS` is classified the day it lands.
    """
    spec = LLM_MODELS.get(model)
    if spec is None:
        return None
    if not is_surchargeable_llm_model(model):
        return "standard"
    if spec.price.input_usd_per_mtok >= PRO_INPUT_USD_PER_MTOK:
        return "pro"
    return "plus"


def tier_models() -> dict[LlmTier, str]:
    """Which model each tier resolves to right now — the live settings, read per call."""
    settings = get_settings()
    return {
        "standard": settings.llm_tier_standard_model,
        "plus": settings.llm_tier_plus_model,
        "pro": settings.llm_tier_pro_model,
    }


def tier_model(tier: LlmTier) -> str:
    return tier_models()[tier]


def tier_of_model(model: str | None) -> LlmTier | None:
    """The tier a stored model is SHOWN as: the first tier pointed at it, else its price class.

    The pointed-at tier wins so that a choice made through a tier reads back as that tier even
    when an operator has pointed a tier outside the model's price class. `None` only for an
    id outside the catalogue.
    """
    if model is None:
        return None
    for tier, mapped in tier_models().items():
        if mapped == model:
            return tier
    return cost_tier(model)


def tier_label(tier: LlmTier | None) -> str:
    return LLM_TIER_LABELS[tier] if tier is not None else UNTIERED_LABEL


def client_model_label(model: str | None, *, unclassified: str = UNTIERED_LABEL) -> str:
    """What a client reads in place of a model id anywhere it would otherwise appear — a
    statement line, a usage panel, a quality report. `unclassified` is the word for an id
    outside the catalogue, which a caller naming a non-conversation model can make fit."""
    tier = tier_of_model(model)
    return LLM_TIER_LABELS[tier] if tier is not None else unclassified


def client_model_labels(models: Sequence[str]) -> list[str]:
    """`client_model_label` over several models, de-duplicated in order — two models can
    share a tier, and a statement naming "Plus, Plus" says nothing twice."""
    labels: list[str] = []
    for model in models:
        label = client_model_label(model)
        if label not in labels:
            labels.append(label)
    return labels


@dataclass(frozen=True)
class TierOption:
    """One row of the client's picker. Carries the resolved model for the SERVER's use (the
    surcharge and the offer check); the route never puts it on the client's wire."""

    tier: LlmTier
    model: str
    is_surcharged: bool
    is_platform_default: bool
    unavailable_reason: str | None

    @property
    def is_available(self) -> bool:
        return self.unavailable_reason is None


def available_tiers(*, audience: LlmReasonAudience = "client") -> tuple[TierOption, ...]:
    """Every tier, each through the SAME offer predicate as a model (`unofferable_reason`):
    a tier is available exactly when the model it resolves to is offerable."""
    default_tier = tier_of_model(platform_default_model())
    mapping = tier_models()
    return tuple(
        TierOption(
            tier=tier,
            model=mapping[tier],
            is_surcharged=is_surchargeable_llm_model(mapping[tier]),
            is_platform_default=tier == default_tier,
            unavailable_reason=unofferable_reason(mapping[tier], audience=audience),
        )
        for tier in LLM_TIERS
    )


#: Refused when a client names a tier on an engine that runs its own models (D-750).
TIER_NOT_CHOSEN_HERE: Final = "llm_tier_not_chosen_here"

#: What a client reads in place of the tier picker there. No vendor and no model (D-679).
TIER_INCLUDED_NOTE: Final = "The language model is included in your per-minute price."


def tiers_choosable() -> bool:
    """May a client choose a tier at all? Not where our keys run the call
    (`OWN_KEY_ENGINES`): every agent answers on the model an operator set
    (`own_model.own_model_for`). And not on an engine that runs its own models
    (ThinnestAI): the tier settings point at models that engine never runs, and Calevate
    offers there only the engine's models included in the per-minute price, chosen by an
    operator (founder, 11 Oct 2026, D-750). Refusing a choice, rather than storing one that
    changes nothing, keeps the screen from claiming a control it does not have. Clearing a
    choice (`None`) stays allowed so an old one can be removed."""
    return model_chosen_on() == "account"


#: Where the model a call answers with is chosen on the engine in use: for every agent at once on
#: the engine's own page, agent by agent, or by the account's default.
ModelChosenOn = Literal["engine", "agent", "account"]


def model_chosen_on() -> ModelChosenOn:
    engine = get_engine()
    if engine.name in OWN_KEY_ENGINES:
        return "engine"
    return "agent" if isinstance(engine, HoldsCatalogue) else "account"


def refuse_unused_account_model(model: str | None) -> None:
    """An operator's account default changes no call where the model is chosen elsewhere, so it is
    refused rather than stored. Clearing an old one stays allowed."""
    if model is None or tiers_choosable():
        return
    raise ProblemError(
        kind="business_rule",
        code=TIER_NOT_CHOSEN_HERE,
        title="The language model is not chosen for a client here",
        detail="On the engine in use, a client's own model changes none of its calls.",
        remediation="Choose the model on the engine's page."
        if model_chosen_on() == "engine"
        else "Choose the model on each agent's page.",
    )


def resolve_tier_choice(
    tier: LlmTier | None, *, current_model: str | None, field: str
) -> str | None:
    """The model a client's tier choice stores, or a refusal in tier words.

    `None` is INHERIT and passes through, as `validate_llm_model`'s does. Choosing the tier the
    current model is already shown as keeps that model — it is the no-op it looks like on the
    screen, even when the tier now points somewhere else.
    """
    if tier is None:
        return None
    if not tiers_choosable():
        raise ProblemError(
            kind="business_rule",
            code=TIER_NOT_CHOSEN_HERE,
            title="The language model is not chosen on this account",
            detail=TIER_INCLUDED_NOTE,
            remediation="Nothing to choose: every agent already runs the included model.",
            fields=[{"name": field, "reason": "not chosen on this account"}],
        )
    if current_model is not None and tier_of_model(current_model) == tier:
        return current_model
    model = tier_model(tier)
    offerable = offerable_models()
    if model in offerable:
        return model
    permitted = [LLM_TIER_LABELS[t] for t in LLM_TIERS if tier_model(t) in offerable]
    listed = ", ".join(permitted) or "none"
    label = LLM_TIER_LABELS[tier]
    raise ProblemError(
        kind="validation",
        code="llm_tier_not_available",
        title="That AI model tier is not switched on yet",
        detail=(
            f"{label} isn't switched on for your account yet. The tiers you can choose "
            f"are: {listed}."
        ),
        remediation=f"Choose one of {listed} for now, or ask your Calevate team to enable {label}.",
        fields=[{"name": field, "reason": "this tier is not switched on yet"}],
    )


async def resolve_agent_tier(
    session: AsyncSession,
    agent_id: UUID,
    tier: LlmTier | None,
    *,
    tenant_id: UUID,
    field: str = "llm_tier",
) -> str | None:
    """The model one agent's tier choice stores — `PATCH /v1/agents/{id}`'s `llm_tier` and
    Pip's `agent_settings_set`. The agent's current model is read LOCKED so "the tier it is
    already on" and the write that depends on it see one row (`lifecycle.update_agent`
    re-takes the same lock).

    The tenant's knowledge lock is taken before the row lock, in the order
    `lifecycle.update_agent` takes them: a knowledge publish holds it and then writes every
    agent row, so holding this row while `update_agent` waits for it is a deadlock."""
    # Imported here: `kb.service` imports `agents.t0`, which imports `agents.service`.
    from apps.api.kb.service import lock_tenant_knowledge

    await lock_tenant_knowledge(session, tenant_id=tenant_id)
    current = (
        await session.execute(
            text("SELECT llm_model FROM agents WHERE id = :aid AND deleted_at IS NULL FOR UPDATE"),
            {"aid": agent_id},
        )
    ).first()
    return resolve_tier_choice(
        tier, current_model=current[0] if current is not None else None, field=field
    )


# --- The engine's own catalogue (D-678) ---------------------------------------------------

#: Prefix of the opaque id a client is given for an engine catalogue model.
ENGINE_MODEL_TOKEN_PREFIX: Final = "m_"


def engine_model_token(model_id: str) -> str:
    """The id a client sees for one of the engine's own models. Deterministic, so the token in
    an agent's read-back matches the picker row; it names nothing a client could read."""
    digest = hashlib.sha256(model_id.encode("utf-8")).hexdigest()[:16]
    return f"{ENGINE_MODEL_TOKEN_PREFIX}{digest}"


def engine_model_for_token(catalogue: EngineCatalogue, token: str) -> str | None:
    """The engine model id behind a client's token, or `None` when the catalogue holds none."""
    return next(
        (m.model_id for m in catalogue.models if engine_model_token(m.model_id) == token), None
    )


async def engine_model_from_client(value: str | None) -> str | None:
    """The engine model id a client's token names, read off the live catalogue.

    Anything that is not a token, or a token the catalogue no longer holds, passes through
    unchanged — `engine_choice.require_engine_choice` then refuses it with the same
    not-in-catalogue (or incomplete-catalogue) answer it gives any unknown id, so this adds
    no second refusal path.
    """
    if value is None or not value.startswith(ENGINE_MODEL_TOKEN_PREFIX):
        return value
    # A model of OUR key (D-764) is named `byok:<id>` and checked by `agents/own_model`.
    own = next(
        (
            own_model_choice_id(model)
            for model in sorted(GOOGLE_DIRECT_MODELS)
            if engine_model_token(own_model_choice_id(model)) == value
        ),
        None,
    )
    if own is not None:
        return own
    engine = get_engine()
    if not isinstance(engine, HoldsCatalogue):
        return value
    return engine_model_for_token(await engine.read_catalogue(), value) or value


__all__ = [
    "ENGINE_MODEL_TOKEN_PREFIX",
    "LLM_TIERS",
    "LLM_TIER_DESCRIPTIONS",
    "LLM_TIER_LABELS",
    "PRO_INPUT_USD_PER_MTOK",
    "TIER_INCLUDED_NOTE",
    "TIER_NOT_CHOSEN_HERE",
    "UNTIERED_LABEL",
    "ModelChosenOn",
    "TierOption",
    "available_tiers",
    "client_model_label",
    "client_model_labels",
    "cost_tier",
    "engine_model_for_token",
    "engine_model_from_client",
    "engine_model_token",
    "model_chosen_on",
    "refuse_unused_account_model",
    "resolve_agent_tier",
    "resolve_tier_choice",
    "tier_label",
    "tier_model",
    "tier_models",
    "tier_of_model",
    "tiers_choosable",
]
