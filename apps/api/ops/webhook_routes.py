"""Every vendor webhook on one screen (`/admin/ops`, Webhooks).

    GET  /v1/ops/webhooks                where each is, set up or not, last heard, last refused
    POST /v1/ops/webhooks/{key}/test     one signed, empty report to our own public address
    POST /v1/ops/webhooks/resend/connect make or repair ours at Resend and save its secret;
                                         step-up `connect_webhook:resend`

Resend is the only vendor with a documented way to do this for us. Razorpay's webhooks are made
on its dashboard (razorpay.com/docs/webhooks/setup-edit-payments, read 19 Dec 2026; its webhook
API is for partners' sub-merchants), Meta's WhatsApp ones in the App Dashboard
(`whatsapp/webhooks.SUBSCRIBE_TO`), and Plivo's complaint address on its UCC page.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Path, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import global_db
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.settings import env_declares, env_var_for, get_settings
from apps.api.core.stepup import StepUpGate
from apps.api.notifications import resend_webhooks
from apps.api.ops.secret_routes import install_secret
from apps.api.ops.webhook_status import (
    BY_KEY,
    REASONS,
    HookKey,
    HookStatus,
    SetBy,
    State,
    TestOutcome,
    api_base,
    self_test,
    statuses,
)

router = APIRouter(prefix="/v1/ops/webhooks", tags=["ops"])

GlobalSession = Annotated[AsyncSession, Depends(global_db, scope="function")]
Operator = Annotated[Principal, Depends(requires("ops:manage", realm="admin"))]
SecretOperator = Annotated[Principal, Depends(requires("platform:secrets", realm="admin"))]

RESEND_SECRET: Final = "resend_webhook_secret"
CONNECT_RESEND_CONFIRMATION: Final = "connect_webhook:resend"


class WebhookOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: HookKey
    name: str
    purpose: str
    state: State
    #: Null when the platform does not know its public address; the console then uses its own.
    base: str | None
    path: str
    set_by: SetBy
    where: str
    #: Settings or credentials still to save, by name.
    missing: list[str]
    #: The events to tick at the vendor; empty where none are chosen.
    events: list[str]
    #: The credential a delivery is checked with, by name. Never its value.
    secret_key: str | None
    #: False when the record could not be read, which is not "never heard".
    heard_known: bool
    last_received_at: str | None
    last_refused_at: str | None
    last_refused_why: str | None
    refused_in_a_row: int
    quiet_since: str | None
    testable: bool


class WebhooksOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    webhooks: list[WebhookOut]


class WebhookTestOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: TestOutcome
    status: int | None
    detail: str


class ConnectResendIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: A Full access key for this one request. Left out, the key mail is sent with is tried,
    #: which a Sending key fails.
    full_access_key: str | None = Field(default=None, min_length=8, max_length=256)


class ConnectResendOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: `created` a new webhook at Resend, or `repaired` the one already at our address.
    result: Literal["created", "repaired"]
    address: str


def _out(status: HookStatus) -> WebhookOut:
    hook, notes = status.definition, status.notes
    why = notes.refused_reason
    return WebhookOut(
        key=hook.key,
        name=hook.name,
        purpose=hook.purpose,
        state=status.state,
        base=status.base,
        path=hook.path,
        set_by=hook.set_by,
        where=hook.where,
        missing=status.missing,
        events=list(hook.events),
        secret_key=hook.secret_key,
        heard_known=status.heard_known,
        last_received_at=notes.received_at.isoformat() if notes.received_at else None,
        last_refused_at=notes.refused_at.isoformat() if notes.refused_at else None,
        last_refused_why=REASONS.get(why, why) if why else None,
        refused_in_a_row=notes.refused_in_a_row,
        quiet_since=status.quiet_since.isoformat() if status.quiet_since else None,
        testable=hook.testable and not status.missing,
    )


@router.get(
    "",
    response_model=WebhooksOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Every vendor webhook: address, set up or not, last heard, last refused",
)
async def list_webhooks(session: GlobalSession, _: Operator) -> WebhooksOut:
    return WebhooksOut(webhooks=[_out(status) for status in await statuses(session)])


@router.post(
    "/resend/connect",
    response_model=ConnectResendOut,
    openapi_extra=permission_meta("platform:secrets"),
    summary="Make or repair our webhook at Resend and save its secret (step-up, audited)",
    description=(
        "Finds the webhook at our address in the Resend account, or makes it, with exactly the "
        "events we act on and switched on, then saves the signing secret Resend answers with. "
        "`full_access_key` is used for this request and never stored, logged or returned. "
        "Requires `X-Confirm-Action: connect_webhook:resend`."
    ),
)
async def connect_resend(
    payload: ConnectResendIn,
    session: GlobalSession,
    request: Request,
    tasks: BackgroundTasks,
    principal: SecretOperator,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> ConnectResendOut:
    step_up.require(x_confirm_action, CONNECT_RESEND_CONFIRMATION)
    if env_declares(RESEND_SECRET):
        raise ProblemError.business_rule(
            "secret_set_in_environment",
            "The webhook secret is set on the server, which always wins over this screen.",
            remediation=f"Remove {env_var_for(RESEND_SECRET)} from the server and restart.",
        )
    base = api_base()
    if base is None:
        raise ProblemError.business_rule(
            "webhook_address_unset",
            "The platform does not know its own public address.",
            remediation="Fill in 'In-call actions base URL' in Platform configuration.",
        )
    key = payload.full_access_key or get_settings().resend_api_key
    if not key:
        raise ProblemError.business_rule(
            "resend_key_missing",
            "No Resend key is available to do this with.",
            remediation="In Resend, API Keys, make a key with Full access and paste it here.",
        )
    address = f"{base}{BY_KEY['resend'].path}"
    registered = await resend_webhooks.register(api_key=key, endpoint=address)
    await install_secret(
        session,
        key=RESEND_SECRET,
        value=registered.signing_secret,
        reason="issued by Resend when our webhook was connected",
        principal=principal,
        request=request,
        tasks=tasks,
    )
    return ConnectResendOut(result="created" if registered.created else "repaired", address=address)


@router.post(
    "/{key}/test",
    response_model=WebhookTestOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Send one signed, empty report to our own public address (audited)",
)
async def test_webhook(
    session: GlobalSession,
    request: Request,
    principal: Operator,
    key: Annotated[HookKey, Path()],
) -> WebhookTestOut:
    """No step-up: nothing changes, and the receiver answers a self-test without queueing it."""
    result = await self_test(key)
    await write_audit(
        session,
        action="ops.webhook_tested",
        actor=principal,
        object_type="webhook",
        object_id=key,
        ip=client_request_ip(request),
        summary={"outcome": result.outcome, "status": result.status},
    )
    return WebhookTestOut(outcome=result.outcome, status=result.status, detail=result.detail)


__all__ = ["CONNECT_RESEND_CONFIRMATION", "router"]
