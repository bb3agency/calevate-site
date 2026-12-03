"""Bolna served over HTTP, for the running system to call (`scripts/walk_bolna.py`).

`BolnaDouble` answers at `api.bolna.ai`, checked against Bolna's own reference. Around it is what
only a running system needs: calls that live and end when the walk says so, deliveries posted to
the address the agent holds in any order and any number of times, an agent's tools asked the way
Bolna asks them, and recordings behind a redirect to a signed link that expires. Sarvam and
Cartesia are here only as far as the API asks them outside a call.

A request nobody here answers is kept in `strangers`, and the walk fails on any.
"""

from __future__ import annotations

import copy
import io
import json
import secrets
import time
import uuid
import wave
from datetime import UTC, datetime
from typing import Any, Final

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from tests.engine_subjects.bolna import BolnaDouble, begun_now, completed_call
from tests.engine_subjects.bolna_contract import execution_problems

API_HOST: Final = "api.bolna.ai"
RECORDINGS_HOST: Final = "bolna-recordings-india.s3.ap-south-1.amazonaws.com"
#: Figures Bolna fills only when the call is over (`post-call/execution-payload.md`, "Nothing is
#: final until the status is terminal").
_NOT_YET: Final[dict[str, Any]] = {
    "termination_reason": None,
    "conversation_duration": 0,
    "total_cost": 0,
    "transcript": "",
    "latency_data": None,
    "usage_breakdown": None,
    "cost_breakdown": None,
}


def _silence(seconds: int) -> bytes:
    held = io.BytesIO()
    with wave.open(held, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"\0\0" * 8000 * seconds)
    return held.getvalue()


def _filled(schema: Any, wanted: Any, defs: dict[str, Any]) -> Any:
    """A value the schema accepts: what the walk said, else the emptiest one."""
    if "$ref" in schema:
        return _filled(defs[schema["$ref"].rsplit("/", 1)[-1]], wanted, defs)
    if inner := schema.get("properties"):
        said = wanted if isinstance(wanted, dict) else {}
        return {key: _filled(value, said.get(key), defs) for key, value in inner.items()}
    if wanted is not None:
        return wanted
    if choices := schema.get("anyOf"):
        if any(choice.get("type") == "null" for choice in choices):
            return None
        return _filled(choices[0], None, defs)
    if options := schema.get("enum"):
        return None if None in options else options[0]
    kinds = schema.get("type")
    kinds = kinds if isinstance(kinds, list) else [kinds]
    if "null" in kinds:
        return None
    empty: dict[Any, Any] = {"array": [], "boolean": False, "integer": 0, "number": 0, "object": {}}
    return empty.get(kinds[0], "")


def _with_values(param: Any, values: dict[str, Any]) -> Any:
    """`{"$var": name}` as the value, as Bolna's `substitute_var_markers` fills it: a name the
    model left out stays as the marker."""
    if isinstance(param, dict):
        if set(param) == {"$var"}:
            return values.get(param["$var"], param)
        return {key: _with_values(item, values) for key, item in param.items()}
    return param


class Stand:
    def __init__(self, key: str) -> None:
        self.key = key
        self.vendor = BolnaDouble()
        self.vendor.in_memory = False
        self.vendor.live = True
        self.vendor.numbers.clear()
        self.strangers: list[str] = []
        self.unauthorised = 0
        #: Every payload each call has had, oldest first, so an old one can be delivered late.
        self.history: dict[str, list[dict[str, Any]]] = {}
        self.deliveries: list[dict[str, Any]] = []
        self.model_asked: list[dict[str, Any]] = []
        self.model_fields: dict[str, Any] = {}
        self.links: dict[str, float] = {}
        self.link_life_s = 24 * 3600.0
        #: The next calls it places and never says so.
        self.lose_calls = 0
        self.http = httpx.AsyncClient(timeout=30)

    # --- what Bolna answers ------------------------------------------------------------

    async def bolna(self, request: Request) -> Response:
        if request.headers.get("authorization") != f"Bearer {self.key}":
            self.unauthorised += 1
            return JSONResponse({"error": 401, "message": "Access denied"}, status_code=401)
        path = request.url.path
        if path.startswith("/recordings/"):
            return self._recording_link(path)
        asked = httpx.Request(request.method, str(request.url), content=await request.body())
        before = set(self.vendor.executions)
        answered = self.vendor(asked)
        for made in set(self.vendor.executions) - before:
            self.history[made] = [copy.deepcopy(self.vendor.executions[made])]
            if self.lose_calls:
                self.lose_calls -= 1
                return JSONResponse({"message": "Gateway Timeout"}, status_code=504)
        return Response(
            answered.content,
            answered.status_code,
            headers=dict(answered.headers),
        )

    def _recording_link(self, path: str) -> Response:
        """ "Permanent" address, a redirect to a link that is not (`changelog/may-2026.md`)."""
        _blank, _recordings, kind, call = path.split("/")
        held = self.vendor.executions.get(call)
        if held is None or not (held.get("telephony_data") or {}).get("recording_url"):
            return JSONResponse({"error": 404, "message": "Recording not found"}, status_code=404)
        signature = secrets.token_hex(8)
        self.links[signature] = time.time() + self.link_life_s
        where = f"https://{RECORDINGS_HOST}/{kind}/{call}.wav?X-Amz-Signature={signature}"
        return Response(status_code=302, headers={"location": where})

    def bucket(self, request: Request) -> Response:
        if request.headers.get("authorization"):
            # S3 refuses a request carrying two kinds of proof.
            return Response("Only one auth mechanism allowed", status_code=400)
        until = self.links.get(request.query_params.get("X-Amz-Signature", ""), 0)
        if time.time() > until:
            return Response("Request has expired", status_code=403)
        return Response(_silence(2), media_type="audio/wav")

    # --- what happens on a call ----------------------------------------------------------

    def _agent_of(self, call: str) -> dict[str, Any]:
        return self.vendor.agents[self.vendor.executions[call]["agent_id"]]

    def model_of(self, call: str) -> str:
        """What answered the call, as the agent names it."""
        task = self._agent_of(call)["tasks"][0]["tools_config"]["llm_agent"]["llm_config"]
        return str(task["model"])

    def change(self, call: str, **changes: Any) -> dict[str, Any]:
        held = self.vendor.executions[call]
        held.update(changes, updated_at=datetime.now(UTC).isoformat())
        wrong = execution_problems(held)
        assert not wrong, f"a payload the docs do not show: {wrong}"
        self.history[call].append(copy.deepcopy(held))
        return held

    async def deliver(self, call: str, status: str | None = None) -> int:
        """One webhook: the call as it is, or as it was when it had `status`."""
        payload = self.vendor.executions[call]
        if status is not None:
            payload = next(p for p in reversed(self.history[call]) if p["status"] == status)
        where = self._agent_of(call).get("webhook_url")
        if not where:
            self.deliveries.append({"call": call, "status": payload["status"], "answer": None})
            return 0
        answered = await self.http.post(where, json=payload)
        self.deliveries.append(
            {"call": call, "status": payload["status"], "answer": answered.status_code}
        )
        return answered.status_code

    async def ring(self, number: str, caller: str) -> dict[str, Any]:
        """Somebody rings a number: Bolna asks who they are, then the agent answers."""
        row = next((n for n in self.vendor.numbers.values() if n["phone_number"] == number), None)
        if row is None or not row.get("agent_id"):
            return {"answered": False}
        agent = row["agent_id"]
        call = str(uuid.uuid4())
        self.vendor.executions[call] = completed_call(
            call, agent=agent, to=caller, frm=number, **_NOT_YET, status="in-progress"
        )
        held = self.vendor.executions[call]
        held |= begun_now()
        # The caller is `from_number` on an inbound call and `user_number` either way.
        held["telephony_data"] |= {
            "call_type": "inbound",
            "from_number": caller,
            "to_number": number,
            "recording_url": None,
            "duration": "0",
        }
        self.history[call] = [copy.deepcopy(held)]
        told: dict[str, Any] | None = None
        source = self.vendor.agents[agent].get("ingest_source_config")
        if source:
            asked = await self.http.get(
                source["source_url"],
                params={"contact_number": caller, "agent_id": agent, "execution_id": call},
                headers={"Authorization": f"Bearer {source['source_auth_token']}"},
            )
            told = asked.json() if asked.is_success else {"status": asked.status_code}
            held["context_details"]["recipient_data"] |= told if asked.is_success else {}
        return {"answered": True, "call": call, "told": told}

    async def use_tool(self, call: str, name: str, values: dict[str, Any]) -> dict[str, Any]:
        """The model calls a tool and Bolna makes its request."""
        tools = self.vendor.tools(self.vendor.executions[call]["agent_id"])
        version = self.vendor.executions[call].get("agent_version_id")
        if version:
            rows = self.vendor.versions[self.vendor.executions[call]["agent_id"]]
            body = next(r for r in rows if r["id"] == version)["body"]
            tools = body["agent_config"]["tasks"][0]["tools_config"]["api_tools"]
        request = tools["tools_params"][name]
        # Whatever the model sent, the engine puts the running call's own id there.
        param = _with_values(request["param"], {**values, "execution_id": call})
        answered = await self.http.request(
            request["method"], request["url"], json=param, headers=request["headers"]
        )
        return {"status": answered.status_code, "said": answered.json()}

    def state(self) -> dict[str, Any]:
        return {
            "strangers": self.strangers,
            "undescribed": self.vendor.undescribed,
            "unauthorised": self.unauthorised,
            "agents": self.vendor.agents,
            "versions": self.vendor.versions,
            "numbers": self.vendor.numbers,
            "providers": sorted(self.vendor.providers),
            "calls": self.vendor.executions,
            "deliveries": self.deliveries,
            "requests": [[m, p, b] for m, p, b in self.vendor.requests],
            "model_asked": self.model_asked,
        }


def _serve_controls(app: FastAPI, stand: Stand) -> None:
    @app.get("/control/state")
    async def state() -> dict[str, Any]:
        return stand.state()

    @app.post("/control/set")
    async def put(request: Request) -> dict[str, bool]:
        body = await request.json()
        stand.model_fields = body.pop("model_fields", stand.model_fields)
        stand.link_life_s = body.pop("link_life_s", stand.link_life_s)
        stand.lose_calls = body.pop("lose_calls", stand.lose_calls)
        for number in body.pop("numbers", ()):
            made = str(uuid.uuid4())
            stand.vendor.numbers[made] = {
                "id": made,
                "phone_number": number,
                "agent_id": None,
                "price": "$5.0",
                "telephony_provider": "plivo",
                "rented": False,
            }
        for name in body.pop("drop_providers", ()):
            stand.vendor.providers.pop(name, None)
        for template, answers in body.pop("next_answers", {}).items():
            stand.vendor.next_answers[template] = [
                httpx.Response(one["status"], json=one["json"], headers=one.get("headers"))
                for one in answers
            ]
        for name, value in body.items():
            assert hasattr(stand.vendor, name), name
            setattr(stand.vendor, name, value)
        return {"ok": True}

    @app.post("/control/spoil")
    async def spoil(request: Request) -> dict[str, bool]:
        """Somebody edits the agent behind this number on Bolna's own screen."""
        body = await request.json()
        number = body["number"]
        row = next(n for n in stand.vendor.numbers.values() if n["phone_number"] == number)
        agent = stand.vendor.agents[row["agent_id"]]
        if prompt := body.get("prompt"):
            agent["agent_prompts"]["task_1"]["system_prompt"] = prompt
            return {"ok": True}
        agent["webhook_url"] = None
        agent["tasks"][0]["tools_config"]["api_tools"] = None
        agent.pop("ingest_source_config", None)
        return {"ok": True}

    @app.post("/control/ring")
    async def ring(request: Request) -> dict[str, Any]:
        return await stand.ring(**await request.json())

    @app.post("/control/calls/{call}/change")
    async def change(call: str, request: Request) -> dict[str, Any]:
        return stand.change(call, **await request.json())

    @app.post("/control/calls/{call}/finish")
    async def finish(call: str, request: Request) -> dict[str, Any]:
        """The figures land. What the walk does not say is a plain call of 92 seconds."""
        body = await request.json()
        held = stand.vendor.executions[call]
        kept = held["telephony_data"]
        line = {
            **completed_call(call, agent=held["agent_id"], to="", frm=None)["telephony_data"],
            **{key: kept[key] for key in ("call_type", "from_number", "to_number")},
            **body.pop("telephony_data", {}),
        }
        whole = completed_call(
            call, agent=held["agent_id"], to=held["user_number"], frm=held["agent_number"]
        )
        figures = {key: whole[key] for key in (*_NOT_YET, "status") if key in whole}
        spent = figures["usage_breakdown"]["llm_usage_breakdown"]["conversation"]
        spent["model"] = stand.model_of(call)
        return stand.change(call, **{**figures, **body, "telephony_data": line})

    @app.post("/control/calls/{call}/deliver")
    async def deliver(call: str, request: Request) -> dict[str, int]:
        return {"answer": await stand.deliver(call, **await request.json())}

    @app.post("/control/post")
    async def post(request: Request) -> dict[str, int]:
        """Anything at all, from the address Bolna's events come from."""
        body = await request.json()
        return {"answer": (await stand.http.post(body["url"], json=body["json"])).status_code}

    @app.post("/control/calls/{call}/tool")
    async def tool(call: str, request: Request) -> dict[str, Any]:
        return await stand.use_tool(call, **await request.json())


def _serve_models(app: FastAPI, stand: Stand) -> None:
    """Sarvam's model reads the raw transcript after a call; nothing else is asked here."""

    @app.post("/v1/chat/completions")
    async def complete(request: Request) -> Response:
        body = await request.json()
        stand.model_asked.append(body)
        stated = (body.get("response_format") or {}).get("json_schema") or {}
        schema = stated.get("schema")
        said = (
            _filled(schema, stand.model_fields, schema.get("$defs", {}))
            if schema
            else stand.model_fields
        )
        message = {"role": "assistant", "content": json.dumps(said)}
        return JSONResponse(
            {
                "id": "walk",
                "object": "chat.completion",
                "model": body.get("model"),
                "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 900, "completion_tokens": 60, "total_tokens": 960},
            }
        )

    app.add_api_route("/v1beta/openai/chat/completions", complete, methods=["POST"])

    @app.get("/voices")
    async def voices() -> dict[str, Any]:
        return {"data": [], "has_more": False}

    @app.get("/v1beta/openai/models")
    @app.get("/v1/models")
    async def models() -> dict[str, Any]:
        return {"object": "list", "data": [{"id": "sarvam-30b", "object": "model"}]}


def build_stand(key: str) -> FastAPI:
    stand = Stand(key)
    app = FastAPI()
    _serve_controls(app, stand)
    _serve_models(app, stand)

    @app.middleware("http")
    async def by_host(request: Request, rest: Any) -> Response:
        host = request.headers.get("host", "").split(":")[0]
        if host == API_HOST:
            return await stand.bolna(request)
        if host == RECORDINGS_HOST:
            return stand.bucket(request)
        answered: Response = await rest(request)
        return answered

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def unknown(path: str, request: Request) -> Response:
        stand.strangers.append(f"{request.method} {request.headers.get('host')}/{path}")
        return JSONResponse({"error": "nobody here answers this"}, status_code=404)

    return app


__all__ = ["API_HOST", "RECORDINGS_HOST", "build_stand"]


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(build_stand("walk-bolna-api-key"), host="0.0.0.0", port=9000)
