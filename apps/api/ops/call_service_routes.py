"""One button that proves our call service can take a call, with no call (D-1146).

    POST /v1/ops/call-service/test    wake the loop on Pipecat Cloud and ask it what our API says

Reading Pipecat Cloud's own account of the loop proves neither that a copy starts, nor that it holds
our secret, nor that it can reach our API. This starts one the way the phone company does, has it
ask our API as it would for a caller, and says how long that took (`engine/loop_wake`). Pipecat
Cloud bills the minute it runs.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.audit import write_audit
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import global_db
from apps.api.core.rbac import permission_meta
from apps.api.core.settings import get_settings
from apps.api.engine.loop_wake import Tried, try_the_call_service
from apps.api.engine.pipecat_cloud import deployment

router = APIRouter(prefix="/v1/ops/call-service", tags=["ops"])

GlobalSession = Annotated[AsyncSession, Depends(global_db, scope="function")]
Operator = Annotated[Principal, Depends(requires("ops:manage", realm="admin"))]


class CallServiceTestOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: `ready`: the next call is answered. `starting`: not awake yet, press again. `problem`: no
    #: call would be answered.
    verdict: Literal["ready", "starting", "problem"]
    #: Seconds from the press until it was awake; null when it was not.
    awake_in_s: float | None
    #: It had been resting, so a caller would have waited that long. Null when not known.
    was_resting: bool | None
    #: What our API answered it; null when it did not get that far.
    our_api: Literal["ok", "refused", "unreachable", "unknown"] | None
    #: What to do next, in plain words.
    said: str


def _verdict(tried: Tried) -> tuple[Literal["ready", "starting", "problem"], str]:
    knock = tried.knock
    if knock.state == "slow":
        return "starting", (
            f"It is still starting after {knock.seconds:.0f} seconds. Press again in a minute."
        )
    if knock.state == "full":
        return "problem", "Every copy it may run is on a call. Raise Most at once, or wait."
    if knock.state == "unreachable":
        return "problem", (
            "It did not answer at its address. Check the region, the name and the last deploy."
        )
    if knock.ours is False:
        return "problem", "It holds another secret than the one saved here. Press Sync secret."
    if knock.ours is None:
        return "problem", "It runs an older version that cannot be tested. Deploy it again."
    if knock.api == "ok":
        return "ready", "Ring within four minutes and it answers at its normal speed."
    if knock.api == "refused":
        # Its secret is the one saved here, so our API is not what turned it away.
        return "problem", (
            "Something in front of our own service turned it away, so it would take no call. "
            "Check that Cloudflare lets /v1/worker/ through without a challenge."
        )
    return "problem", (
        "It is awake and cannot reach our own service, so it would take no call. Check that "
        "our API is up, then Cloudflare."
    )


@router.post(
    "/test",
    response_model=CallServiceTestOut,
    openapi_extra=permission_meta("ops:manage"),
    summary="Wake our call service and check it can take a call (audited)",
    description="Places no call. Starts a copy on Pipecat Cloud, which bills the minute it runs.",
)
async def run_call_service_test(
    session: GlobalSession, request: Request, principal: Operator
) -> CallServiceTestOut:
    cfg = get_settings()
    where = deployment(cfg)
    await write_audit(
        session,
        action="platform.call_service_tested",
        actor=principal,
        object_type="pipecat_cloud_agent",
        object_id=where.agent,
        ip=client_request_ip(request),
        summary={"region": where.region},
    )
    # The audit chain's lock ends here: the copy may take most of a minute to start.
    await session.commit()
    tried = await try_the_call_service(cfg)
    awake = tried.knock.state == "awake"
    verdict, said = _verdict(tried)
    return CallServiceTestOut(
        verdict=verdict,
        awake_in_s=round(tried.knock.seconds, 1) if awake else None,
        was_resting=tried.was_cold,
        our_api=tried.knock.api if awake else None,
        said=said,
    )


__all__ = ["router"]
