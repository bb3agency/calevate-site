"""`/v1/worker/voice`: the routes our own call loop calls (D-1097).

`apps/voice-worker` runs on another machine and holds one standing secret. It opens a call's
session when the audio arrives, reports the call once when it ends, and asks for a caller to be
put through. Nothing here takes a tenant, an agent or a person from the request: the call is
known from a claim we signed (`worker/voice_service`). The wire shapes are
`calevate_shared.voice_session`.
"""

from __future__ import annotations

from typing import Annotated, Any, Final

from calevate_shared.voice_session import SESSIONS_PATH, CallReport, OpenSession
from fastapi import APIRouter, Header, Path
from fastapi.responses import JSONResponse
from pydantic import BaseModel, SecretStr

from apps.api.core.errors import ProblemError
from apps.api.worker import voice_service as service

router = APIRouter(prefix=SESSIONS_PATH, tags=["voice-worker"])

_Ref = Annotated[str, Path(max_length=200)]
_Bearer = Annotated[str | None, Header(alias="Authorization")]
#: A session carries provider keys: nothing between us and the loop may keep it.
_NO_STORE: Final = {"Cache-Control": "no-store"}


def _require_loop(authorization: str | None) -> None:
    if not service.verify_loop(authorization):
        raise ProblemError.unauthorized("This request is not from our call service.")


def _revealed(value: Any) -> Any:
    """A session as the loop must receive it, its keys readable. Only this answer reveals them;
    every other rendering of the model shows asterisks."""
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    if isinstance(value, dict):
        return {key: _revealed(inner) for key, inner in value.items()}
    if isinstance(value, list):
        return [_revealed(inner) for inner in value]
    return value


def session_json(answer: BaseModel) -> dict[str, Any]:
    revealed = _revealed(answer.model_dump())
    assert isinstance(revealed, dict)
    return revealed


@router.post("/open", include_in_schema=False)
async def open_call(body: OpenSession, authorization: _Bearer = None) -> JSONResponse:
    _require_loop(authorization)
    return JSONResponse(session_json(await service.open_session(body)), headers=_NO_STORE)


@router.post("/{engine_call_id}/end", include_in_schema=False)
async def end_call(
    engine_call_id: _Ref, body: CallReport, authorization: _Bearer = None
) -> JSONResponse:
    _require_loop(authorization)
    await service.record_report(engine_call_id, body)
    return JSONResponse({"status": "recorded"})


@router.post("/{engine_call_id}/hand-over", include_in_schema=False)
async def hand_over(engine_call_id: _Ref, authorization: _Bearer = None) -> JSONResponse:
    """200 once the phone company is moving the caller; 409 when nobody can take them, with what
    the agent says instead."""
    _require_loop(authorization)
    answer = await service.hand_over(engine_call_id)
    return JSONResponse(
        {"status": answer.status, "say": answer.say},
        status_code=200 if answer.status == "connecting" else 409,
    )


__all__ = ["router", "session_json"]
