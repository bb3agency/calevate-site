"""`/v1/worker/voice`: the routes our own call loop calls (D-1097).

`apps/voice-worker` runs on another machine and holds one standing secret. It opens a call's
session when the audio arrives, reports the call once when it ends, and asks for a caller to be
put through. Nothing here takes a tenant, an agent or a person from the request: the call is
known from a claim we signed (`worker/voice_service`). The wire shapes are
`whyb_shared.voice_session`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Final

from fastapi import APIRouter, Body, Depends, Header, Path, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, SecretStr, ValidationError
from whyb_shared.voice_session import (
    SESSIONS_PATH,
    CallReport,
    HandOverAsk,
    MeasureRequest,
    OpenSession,
)

from apps.api.core.errors import ProblemError
from apps.api.reliability.loop_reading import note_secret_refused
from apps.api.reliability.voice_server import ServerReport, keep_report
from apps.api.worker import voice_service as service
from apps.api.worker.voice_measure import measure_session

_Ref = Annotated[str, Path(max_length=200)]
_Bearer = Annotated[str | None, Header(alias="Authorization")]
#: A session carries provider keys: nothing between us and the loop may keep it.
_NO_STORE: Final = {"Cache-Control": "no-store"}


async def _require_loop(authorization: _Bearer = None) -> None:
    """A dependency of the whole router, so it is answered before any body is read: a stranger
    is told 401, never which fields a call report has."""
    if not service.verify_loop(authorization):
        if authorization:
            await note_secret_refused()
        raise ProblemError.unauthorized("Only our own call service can use this.")


router = APIRouter(
    prefix=SESSIONS_PATH, tags=["voice-worker"], dependencies=[Depends(_require_loop)]
)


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


def _from_the_loop[M: BaseModel](model: type[M]) -> Callable[[dict[str, Any]], M]:
    """A body from the loop, unknown fields ignored. The loop may be a newer build than this API,
    and FastAPI's own reading would answer 422 to a report with one field more, which is the
    call's transcript lost."""

    def read(body: Annotated[dict[str, Any], Body()]) -> M:
        try:
            return model.model_validate(body, extra="ignore")
        except ValidationError as exc:
            raise RequestValidationError(exc.errors()) from exc

    return read


_Opened = Annotated[OpenSession, Depends(_from_the_loop(OpenSession))]
_Reported = Annotated[CallReport, Depends(_from_the_loop(CallReport))]
_Measured = Annotated[MeasureRequest, Depends(_from_the_loop(MeasureRequest))]


@router.get("", include_in_schema=False)
async def standing() -> JSONResponse:
    """Whether the loop's secret is ours. The loop asks between calls, so a wrong one is seen on
    its `/healthz` and raises an alarm before anybody rings (`workers/voice_loop_watch`)."""
    return JSONResponse({"status": "ok"}, headers=_NO_STORE)


@router.post("/open", include_in_schema=False)
async def open_call(body: _Opened) -> JSONResponse:
    try:
        answer = await service.open_session(body)
    except service.NotYetError:
        return JSONResponse({"status": "not_yet"}, status_code=503, headers=_NO_STORE)
    return JSONResponse(session_json(answer), headers=_NO_STORE)


@router.post("/measure", include_in_schema=False)
async def measure(body: _Measured) -> JSONResponse:
    """A session for the loop's delay measure, which plays a made-up caller to the loop's own
    pipeline (`worker/voice_measure`). Refused unless the console's switch is on."""
    return JSONResponse(session_json(await measure_session(body)), headers=_NO_STORE)


_ServerSaid = Annotated[ServerReport, Depends(_from_the_loop(ServerReport))]


@router.post("/server", include_in_schema=False)
async def server_report(body: _ServerSaid) -> JSONResponse:
    """How the loop's own server stands, from its five-minute timer. Never about a call."""
    await keep_report(body)
    return JSONResponse({"status": "kept"})


@router.post("/{engine_call_id}/end", include_in_schema=False)
async def end_call(engine_call_id: _Ref, body: _Reported) -> JSONResponse:
    await service.record_report(engine_call_id, body)
    return JSONResponse({"status": "recorded"})


@router.post("/{engine_call_id}/so-far", include_in_schema=False)
async def so_far(
    engine_call_id: _Ref, body: _Reported, authorization: _Bearer = None
) -> JSONResponse:
    """The report as it would be if the call ended now."""
    await _require_loop(authorization)
    await service.keep_so_far(engine_call_id, body)
    return JSONResponse({"status": "kept"})


@router.post("/{engine_call_id}/leaving", include_in_schema=False)
async def leaving(
    engine_call_id: _Ref,
    part: Annotated[int, Query(ge=0, le=20)] = 0,
    authorization: _Bearer = None,
) -> JSONResponse:
    """Asked before the loop closes a caller's stream of its own accord."""
    await _require_loop(authorization)
    await service.leaving(engine_call_id, part)
    return JSONResponse({"status": "ok"})


@router.post("/{engine_call_id}/cannot-begin", include_in_schema=False)
async def cannot_begin(
    engine_call_id: _Ref,
    part: Annotated[int, Query(ge=0, le=20)] = 0,
    authorization: _Bearer = None,
) -> JSONResponse:
    """Asked before the loop closes the stream of a call it could not begin."""
    await _require_loop(authorization)
    await service.cannot_begin(engine_call_id, part)
    return JSONResponse({"status": "ok"})


def _asked(body: Annotated[dict[str, Any] | None, Body()] = None) -> HandOverAsk:
    """A loop built before the reason was asked sends no body at all."""
    return _from_the_loop(HandOverAsk)(body or {})


@router.post("/{engine_call_id}/hand-over", include_in_schema=False)
async def hand_over(
    engine_call_id: _Ref, asked: Annotated[HandOverAsk, Depends(_asked)]
) -> JSONResponse:
    """200 once the phone company is moving the caller; 409 when nobody can take them, with what
    the agent says instead."""
    answer = await service.hand_over(engine_call_id, reason=asked.reason)
    return JSONResponse(
        {"status": answer.status, "say": answer.say, "close": answer.close},
        status_code=200 if answer.status == "connecting" else 409,
    )


__all__ = ["router", "session_json"]
