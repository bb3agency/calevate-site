"""`/v1/lead-stages`: the business's own names for its lead stages.

    GET  /v1/lead-stages               every stage, by the name this business reads it
    PUT  /v1/lead-stages               the owner's names, every stage at once
    GET  /v1/lead-stages/suggestions   names the business's own goals and outcomes offer

Reading is `leads:read`, the permission of every screen that shows a stage; naming them is
`org:manage`, as naming the core lead details is (`agents/lead_fields_routes`).
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.crm import stage_labels as service
from apps.api.crm.lead_definition import (
    STAGE_KEYS,
    STAGE_LABEL_MAX_CHARS,
    clean_stage_labels,
    default_stage_name,
)

#: The audit action a save writes.
STAGE_LABELS_AUDIT: Final = "organization.stage_labels_set"

router = APIRouter(prefix="/v1/lead-stages", tags=["leads"])

Session = Annotated[AsyncSession, Depends(db)]
StageKey = Literal["new", "contacted", "interested", "hot", "won", "lost"]


class StageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: StageKey
    #: The name this business reads the stage by.
    label: str
    #: The platform's name, shown when the business has none of its own.
    default_label: str
    #: Whether `label` is the business's own.
    named: bool


class LeadStagesOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Every stage, in ladder order.
    stages: list[StageOut] = Field(max_length=len(STAGE_KEYS))


class LeadStagesIn(BaseModel):
    """The business's names for its stages, every one at once. A blank or omitted stage
    reads by the platform's name."""

    model_config = ConfigDict(extra="forbid")

    labels: dict[StageKey, Annotated[str, Field(max_length=STAGE_LABEL_MAX_CHARS)]]


class StageSuggestionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: StageKey
    names: list[str] = Field(max_length=service.MAX_SUGGESTIONS)


class StageSuggestionsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suggestions: list[StageSuggestionOut] = Field(max_length=len(STAGE_KEYS))


def stages_out(labels: dict[str, str]) -> LeadStagesOut:
    return LeadStagesOut(
        stages=[
            StageOut(
                key=key,  # type: ignore[arg-type]
                label=labels.get(key) or default_stage_name(key),
                default_label=default_stage_name(key),
                named=key in labels,
            )
            for key in STAGE_KEYS
        ]
    )


def checked_labels(labels: dict[str, str]) -> dict[str, str]:
    """Refuse two stages under one name rather than quietly keeping the platform's."""
    named = clean_stage_labels(labels)
    for key, raw in labels.items():
        wanted = " ".join(raw.split())
        if wanted and wanted != default_stage_name(key) and key not in named:
            raise ProblemError.business_rule(
                "stage_label_taken",
                f"“{wanted}” is already the name of another stage.",
                remediation="Give each stage its own name.",
            )
    return named


@router.get(
    "",
    response_model=LeadStagesOut,
    openapi_extra=permission_meta("leads:read"),
    summary="Every lead stage, by the name this business reads it",
)
async def get_stages(
    session: Session,
    principal: Annotated[Principal, Depends(requires("leads:read", realm="client"))],
) -> LeadStagesOut:
    assert principal.tenant_id is not None
    return stages_out(await service.stage_labels(session, tenant_id=principal.tenant_id))


@router.put(
    "",
    response_model=LeadStagesOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Name the lead stages in the business's own words",
    description=(
        "Only the name shown on this business's screens, alerts, summaries and exports "
        "changes; the stage key every rule, count and filter reads stays the platform's. A "
        "blank name shows the platform's again. Two stages may not share a name."
    ),
)
async def put_stages(
    payload: LeadStagesIn,
    session: Session,
    request: Request,
    principal: Annotated[Principal, Depends(requires("org:manage", realm="client"))],
) -> LeadStagesOut:
    assert principal.tenant_id is not None
    named = await service.save_stage_labels(
        session,
        tenant_id=principal.tenant_id,
        labels=checked_labels({str(k): v for k, v in payload.labels.items()}),
    )
    await write_audit(
        session,
        action=STAGE_LABELS_AUDIT,
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="organization",
        object_id=str(principal.tenant_id),
        ip=client_request_ip(request),
        # Which stages carry a name of the business's own; the names are its own words.
        summary={"named": sorted(named)},
    )
    return stages_out(named)


@router.get(
    "/suggestions",
    response_model=StageSuggestionsOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Stage names the business's own campaign goals and call outcomes offer",
)
async def get_suggestions(
    session: Session,
    principal: Annotated[Principal, Depends(requires("org:manage", realm="client"))],
) -> StageSuggestionsOut:
    assert principal.tenant_id is not None
    offered = await service.stage_suggestions(session)
    return StageSuggestionsOut(
        suggestions=[
            StageSuggestionOut(key=key, names=offered[key])  # type: ignore[arg-type]
            for key in STAGE_KEYS
            if offered.get(key)
        ]
    )


__all__ = ["STAGE_LABELS_AUDIT", "LeadStagesIn", "LeadStagesOut", "router", "stages_out"]
