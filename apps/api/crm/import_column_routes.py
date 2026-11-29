"""`/v1/contact-import/columns`: what each contact-file column holds, saved per business.

    GET  /v1/contact-import/columns   the columns this business has mapped before
    PUT  /v1/contact-import/columns   one file's choices, merged into the saved ones

`leads:dispatch`, the permission that uploads a contact list (`campaigns/routes.
add_contacts`): the map is only ever read and written while building one.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import db
from apps.api.core.rbac import permission_meta
from apps.api.crm import import_columns as service
from apps.api.crm.import_columns import ColumnRole

#: The audit action a save writes.
IMPORT_COLUMNS_AUDIT: Final = "organization.contact_import_columns_set"

router = APIRouter(prefix="/v1/contact-import", tags=["campaigns"])

Session = Annotated[AsyncSession, Depends(db)]
Dispatcher = Annotated[Principal, Depends(requires("leads:dispatch", realm="client"))]


class ImportColumnIO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The column's header. Sent as the file has it; served folded (`import_columns.fold`).
    header: str = Field(min_length=1, max_length=service.HEADER_MAX_CHARS)
    role: ColumnRole


class ImportColumnsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    columns: list[ImportColumnIO] = Field(min_length=1, max_length=service.MAX_COLUMNS_PER_SAVE)


class ImportColumnsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Oldest choice first.
    columns: list[ImportColumnIO] = Field(max_length=service.MAX_SAVED_COLUMNS)


def _out(columns: dict[str, ColumnRole]) -> ImportColumnsOut:
    return ImportColumnsOut(
        columns=[ImportColumnIO(header=header, role=role) for header, role in columns.items()]
    )


@router.get(
    "/columns",
    response_model=ImportColumnsOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="The contact-file columns this business has mapped before",
)
async def get_columns(session: Session, principal: Dispatcher) -> ImportColumnsOut:
    assert principal.tenant_id is not None
    return _out(await service.read_columns(session, tenant_id=principal.tenant_id))


@router.put(
    "/columns",
    response_model=ImportColumnsOut,
    openapi_extra=permission_meta("leads:dispatch"),
    summary="Save what each column of a contact file holds, for the next file",
    description=(
        "Merged into the business's saved columns by header, newest choice last. The phone "
        "and name columns, the details kept for the agent and the columns left out are all "
        "remembered; headers only, never a cell."
    ),
)
async def put_columns(
    payload: ImportColumnsIn, session: Session, request: Request, principal: Dispatcher
) -> ImportColumnsOut:
    assert principal.tenant_id is not None
    saved = await service.save_columns(
        session,
        tenant_id=principal.tenant_id,
        chosen=[(column.header, column.role) for column in payload.columns],
    )
    await write_audit(
        session,
        action=IMPORT_COLUMNS_AUDIT,
        actor=principal,
        tenant_id=principal.tenant_id,
        object_type="organization",
        object_id=str(principal.tenant_id),
        ip=client_request_ip(request),
        # Counts only: a header can be a business's own word for its customers' details.
        summary={"columns": len(payload.columns), "saved": len(saved)},
    )
    return _out(saved)


__all__ = ["IMPORT_COLUMNS_AUDIT", "ImportColumnsIn", "ImportColumnsOut", "router"]
