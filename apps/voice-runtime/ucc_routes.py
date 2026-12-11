"""The phone company's complaint callback: one address per carrier account, set by hand on
Plivo's UCC dashboard (`runbooks/carriers.md`, UCC complaints).

Admitted exactly as every other Plivo request (`carrier_routes._admit`: our key in the address
and Plivo's V3 signature over it), then the minimal event row and one job (hard rule 3); the
worker (`workers/carrier_complaints`) finds the business and stops calls to the complainant.

Plivo wants a 200 within five seconds, delivers at least once and out of order, and names a
delivery by `UCCReferenceID` + `Status` + `ResourceUpdatedTime` (plivo.com/docs/numbers/ucc.md,
"Delivery and Retries", read 11 Dec 2026): that triple is the inbox key, so a repeat is
acknowledged and dropped and each transition runs once. Hard rule 6: the two numbers in it travel
only inside the sealed delivery.
"""

from __future__ import annotations

import json
import time
from typing import Any, Final

from apps.api.core.alerting import alert
from apps.api.core.queue import job_id_for
from apps.api.reliability.call_claims import CARRIER_PATH
from apps.api.reliability.engine_intake_keys import seal_delivery
from apps.api.reliability.service import body_hash, inbox_fast_path_key
from carrier_routes import ENGINE, _admit, carrier_fields
from engine_intake import keyable, scalar_hint
from fastapi import APIRouter, Request, Response
from webhook_routes import (
    WEBHOOK_ACK,
    InboxWork,
    WebhookAckOut,
    acknowledge_ignored,
    measured,
    settle,
)

router = APIRouter(prefix=CARRIER_PATH, tags=["carrier-callbacks"])

#: `workers/carrier_complaints.settle_carrier_complaint`. A literal so `scripts/check_job_wiring`
#: reads it.
COMPLAINT_JOB: Final = "settle_carrier_complaint"


def _word(fields: dict[str, Any], name: str) -> str:
    value = scalar_hint(fields.get(name))
    return (keyable(value) or "") if value else ""


@router.post(
    "/plivo/ucc",
    status_code=200,
    response_model=WebhookAckOut,
    response_model_exclude_none=True,
    include_in_schema=False,
)
async def plivo_ucc(request: Request, response: Response) -> dict[str, str]:
    started = time.perf_counter()

    async def receive() -> dict[str, str]:
        await _admit(request, "plivo")
        fields = await carrier_fields(request)
        ref = _word(fields, "UCCReferenceID")
        status = _word(fields, "Status").lower()
        changed = _word(fields, "ResourceUpdatedTime")
        if not ref or not status:
            alert("ROUTE_HANDLER", "webhook_unkeyable", engine=ENGINE)
            return acknowledge_ignored(
                response, started, ENGINE, reason="unusable complaint key", meter=WEBHOOK_ACK
            )
        key_id = f"plivo:{ref}"
        event_name = f"ucc:{status}:{changed}"
        return await settle(
            InboxWork(
                provider=ENGINE,
                key_id=key_id,
                event_name=event_name,
                payload_hash=body_hash(
                    {"engine": ENGINE, "execution_id": key_id, "raw_status": event_name}
                ),
                redis_key=inbox_fast_path_key(ENGINE, f"{key_id}:{event_name}"),
                job=COMPLAINT_JOB,
                job_id=job_id_for(COMPLAINT_JOB, ENGINE, key_id, event_name),
                job_payload={
                    "key_id": key_id,
                    "delivery": seal_delivery(
                        json.dumps(fields),
                        engine=ENGINE,
                        execution_id=key_id,
                        event_name=event_name,
                    ),
                },
            ),
            json.dumps(fields, sort_keys=True).encode(),
            response=response,
            started=started,
            meter=WEBHOOK_ACK,
            signed=True,
        )

    return await measured(started, ENGINE, receive(), meter=WEBHOOK_ACK)


__all__ = ["COMPLAINT_JOB", "router"]
