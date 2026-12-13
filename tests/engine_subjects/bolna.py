"""Bolna for the conformance suite: the adapter over its documented REST surface, in memory.

Every request is checked against Bolna's own reference (`bolna_contract`) before it is answered,
and so is every answer, so an adapter that sent a field in the wrong form fails here rather than
on a first real publish. What the reference says in prose only is refused by `_check`. It answers
404 for anything it never issued.

Used by the adapter's own tests as well (`tests/bolna_adapter_test.py`) and served over HTTP to
the running system by `bolna_stand.py`, which is why the store is a class with its contents on
show.
"""

from __future__ import annotations

import copy
import json
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import httpx
from apps.api.engine.bolna import _MAX_PAGES, _PAGE_SIZE, BASE_URL, BolnaEngine
from tests.engine_subjects.bolna_contract import (
    answer_problems,
    request_problems,
    route_of,
)
from tests.engine_subjects.subject import Subject

SATURATED_AGENT: Final = "0d1f6c7e-0000-4000-8000-000000000001"
#: More calls than the adapter reads for one agent before it stops.
SATURATED_ROWS: Final = _PAGE_SIZE * _MAX_PAGES + 1

_SARVAM: Final = "9e675bdf-00e5-5bd5-b858-f1b088a48dbd"
_CARTESIA: Final = "0cf1a6a0-6a52-4f2f-9f6f-2b2c3d4e5f60"
#: `(provider slug, provider id, model id, internal model id, voices)`.
_VOICES: Final[tuple[tuple[str, str, str, str, tuple[tuple[str, str, str], ...]], ...]] = (
    (
        "sarvam",
        _SARVAM,
        "bulbul:v3",
        "5d82c5f4-458f-5ff6-ae2b-a5e692b77a2c",
        (("priya", "Priya", "female"), ("shubh", "Shubh", "male")),
    ),
    (
        "sarvam",
        _SARVAM,
        "bulbul:v4-flash",
        "6d82c5f4-458f-5ff6-ae2b-a5e692b77a2d",
        (("kavitha_te_conversation", "Kavitha (Conversation)", "female"),),
    ),
    (
        "cartesia",
        _CARTESIA,
        "sonic-3.6",
        "7d82c5f4-458f-5ff6-ae2b-a5e692b77a2e",
        (("cv-female", "Asha", "female"), ("cv-male", "Arjun", "male")),
    ),
)


def _error(status: int, message: str) -> httpx.Response:
    return httpx.Response(status, json={"error": status, "message": message})


#: `sarvam-transcriber.md`, "Supported languages": the rest of Sarvam's fail the save here.
_HEARD_BY_SARVAM: Final = frozenset(
    ["en", "hi", "bn", "ta", "te", "gu", "kn", "ml", "mr", "pa", "od", "as"]
)


class BolnaDouble:
    """Bolna's account, in memory."""

    def __init__(self, *, saturated: bool = False) -> None:
        self.agents: dict[str, dict[str, Any]] = {}
        #: agent id -> its saved versions, newest first; a save gets a new id (`versions/
        #: overview.md`).
        self.versions: dict[str, list[dict[str, Any]]] = {}
        self.executions: dict[str, dict[str, Any]] = {}
        self.providers: dict[str, str] = {}
        self.numbers: dict[str, dict[str, Any]] = {}
        self.requests: list[tuple[str, str, Any]] = []
        #: What our side sent that Bolna's reference does not describe. In a test that is the end
        #: of the test, because a refusal can be retried past; served over HTTP it is a 400.
        self.undescribed: list[str] = []
        self.in_memory = True
        #: Get Agent's answer with the configuration under `agent_config`, the shape the prose of
        #: `versions/get.md` names while its schema shows it flat.
        self.wrapped = False
        #: Leave out of Get Agent what its schema does not list.
        self.bare_agents = False
        self.wallet = 42.17
        #: A placed call waits to be moved on by hand instead of being over at once.
        self.live = False
        #: Answer this to the next requests of a route template, then carry on.
        self.next_answers: dict[str, list[httpx.Response]] = {}
        #: Refuse a save that lists a backup of any kind, as a region that cannot serve one does.
        self.refuse_backups = False
        #: language -> the providers listed as not speaking it (`voice/get_providers.md`).
        self.unspoken: dict[str, tuple[str, ...]] = {}
        self.saturated = saturated
        if saturated:
            self.agents[SATURATED_AGENT] = {"id": SATURATED_AGENT, "agent_name": "Busy"}
        #: The compliance applications on the account (`compliance/list.md`): ours first, the one
        #: the suite buys under (`contract_test.ACCEPTED_APPLICATION`).
        self.applications: list[dict[str, Any]] = [
            {
                "id": "a3f1c2d4-5e6b-4c7d-8e9f-0a1b2c3d4e5f",
                "status": "accepted",
                "company_name": "WHYB Voice",
                "gst_number": "36AAAAA0000A1Z5",
            }
        ]
        #: What the number search answers (`phone-numbers/search.md`); a bought one leaves it.
        self.offers: list[dict[str, Any]] = [
            {"phone_number": "+918035739299", "price": 5, "region": "Karnataka"}
        ]
        #: The number the suite binds (`contract_test.LINKED_NUMBER`).
        self.number = "0d1f6c7e-0000-4000-8000-0000000000aa"
        self.numbers[self.number] = {
            "id": self.number,
            "phone_number": "+918035739222",
            "agent_id": None,
            "price": "$5.0",
            "telephony_provider": "plivo",
            "rented": True,
        }

    # --- what a test reads ------------------------------------------------------------

    def sent(self, method: str, path: str) -> list[Any]:
        return [b for m, p, b in self.requests if m == method and p == path]

    def tools(self, agent: str) -> dict[str, Any]:
        config = self.agents[agent]["tasks"][0]["tools_config"]
        return config["api_tools"] or {"tools": [], "tools_params": {}}

    def placed(self, agent: str) -> dict[str, Any]:
        return next(v for v in self.versions[agent] if v["version_name"] == "calevate-placed")

    # --- the routes -------------------------------------------------------------------

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, path, body))
        route = route_of(request.method, path)
        if route is None:
            self.undescribed.append(f"{request.method} {path}: not a route Bolna describes")
            assert not self.in_memory, self.undescribed
            return _error(404, "Not Found")
        if queued := self.next_answers.get(route.template):
            return queued.pop(0)
        wrong = request_problems(route, dict(request.url.params), body)
        # An id nobody issued is an id we were handed, not a request we built wrongly.
        mistakes = [one for one in wrong if one.split(":", 1)[0] not in route.values]
        self.undescribed += [f"{request.method} {route.template}: {one}" for one in mistakes]
        assert not (mistakes and self.in_memory), self.undescribed
        if mistakes:
            return _error(400, "; ".join(mistakes))
        answer = self._answer(request, path, body)
        if answer.is_success:
            invented = answer_problems(route, answer.status_code, answer.json())
            assert not invented, f"the stand-in answered what the docs do not show: {invented}"
        return answer

    def _answer(self, request: httpx.Request, path: str, body: Any) -> httpx.Response:
        parts = path.strip("/").split("/")
        query = request.url.params
        if parts[:2] == ["v2", "agent"]:
            return self._agents(request.method, parts[2:], body, query)
        if path == "/call":
            return self._call(body)
        if parts[0] == "call":
            return self._stop(parts[1])
        if parts[0] == "executions":
            held = self.executions.get(parts[1])
            return httpx.Response(200, json=held) if held else _error(404, "Execution not found")
        if parts[0] == "providers":
            return self._providers(request.method, parts[1:], body)
        if parts[0] in ("phone-numbers", "inbound", "compliance"):
            return self._numbers(request.method, path, body, query)
        if path == "/api/v1/voice-config/tts":
            return self._voice_providers(query)
        if path == "/api/v1/voice-config/tts/voices":
            return self._voice_rows(query)
        if path == "/user/me":
            return httpx.Response(
                200, json={"wallet": self.wallet, "concurrency": {"max": 10, "current": 0}}
            )
        return _error(404, "Not Found")

    def _check(self, body: Any) -> httpx.Response | None:
        """What the docs refuse in words (`create.md`, `fallback-models.md`,
        `sarvam-transcriber.md`) and their schema does not."""
        task = body["agent_config"]["tasks"][0]
        tools = task["tools_config"]
        if task["toolchain"]["pipelines"] != [["transcriber", "llm", "synthesizer"]]:
            return _error(400, "toolchain.pipelines must be array of arrays")
        hearing = tools["transcriber"]
        switch = tools.get("multilingual_config") or {}
        spoken = (switch.get("languages") or {}) if switch.get("enabled") else {}
        if switch.get("enabled") and (
            len(spoken) < 2 or switch.get("active_language") not in spoken
        ):
            return _error(400, "Invalid multilingual config")
        for heard in (hearing, *(one["transcriber"] for one in spoken.values())):
            if heard["provider"] == "sarvam" and heard["language"] not in _HEARD_BY_SARVAM:
                return _error(400, f"Provided language: {heard['language']} is not available")
        terms = (hearing.get("keywords") or "").split(",")
        if len(terms) > 50 or any(len(term) > 64 for term in terms):
            return _error(400, "keyterms over the limit")
        speaking = [tools["synthesizer"], *(one["synthesizer"] for one in spoken.values())]
        voices = [one for leg in speaking for one in (leg, *(leg.get("fallbacks") or []))]
        for voice in voices:
            chosen = voice["provider_config"]
            known = any(
                slug == voice["provider"]
                and model == chosen["model"]
                and any(row[0] == chosen["voice_id"] for row in rows)
                for slug, _pid, model, _mid, rows in _VOICES
            )
            if not known:
                name = chosen["voice_id"]
                return _error(400, f"Provided voice: {name} is not available for the provider")
        model = tools["llm_agent"]["llm_config"]
        for backup in model.get("fallbacks") or []:
            if backup["provider"] not in (
                "openai",
                "azure",
                "bedrock",
                "sarvam",
                "custom",
                "bolna",
            ):
                return _error(400, f"LLM fallback provider '{backup['provider']}' is not supported")
        backups = (model, hearing, tools["synthesizer"])
        if self.refuse_backups and any(part.get("fallbacks") for part in backups):
            return _error(400, "No region can serve this fallback")
        held = tools.get("api_tools") or {}
        names = [tool["name"] for tool in held.get("tools") or []]
        if len(set(names)) != len(names) or set(names) != set(held.get("tools_params") or {}):
            return _error(400, "tools_params keys must match the tools' names")
        if "task_1" not in body["agent_prompts"]:
            return _error(400, "agent_prompts is required")
        return None

    def _agents(
        self, method: str, rest: list[str], body: Any, query: httpx.QueryParams
    ) -> httpx.Response:
        stamp = datetime.now(UTC).isoformat()
        if not rest and method == "POST":
            refused = self._check(body)
            if refused is not None:
                return refused
            agent = str(uuid.uuid4())
            self.agents[agent] = self._document(agent, body)
            self.versions[agent] = [
                {"id": str(uuid.uuid4()), "version_name": "v1", "is_current": True, "body": body}
            ]
            return httpx.Response(201, json={"agent_id": agent, "state": "created"})
        if rest == ["all"] and method == "GET":
            return httpx.Response(200, json=[self._shown(one) for one in self.agents.values()])
        agent = rest[0]
        if agent not in self.agents:
            return _error(404, "Agent not found")
        held = self.agents[agent]
        if len(rest) == 1:
            if method == "GET":
                return httpx.Response(200, json=self._shown(held))
            if method == "PUT":
                refused = self._check(body)
                if refused is not None:
                    return refused
                self.agents[agent] = self._document(agent, body)
                return httpx.Response(200, json={"agent_id": agent, "status": "updated"})
            if method == "PATCH":
                for key in ("agent_welcome_message", "agent_name", "webhook_url"):
                    if key in body.get("agent_config", {}):
                        held[key] = body["agent_config"][key]
                held["agent_prompts"] = {**held["agent_prompts"], **body.get("agent_prompts", {})}
                return httpx.Response(200, json={"message": "success", "state": "updated"})
            if method == "DELETE":
                del self.agents[agent], self.versions[agent]
                return httpx.Response(200, json={"message": "success", "state": "deleted"})
        if rest[1] == "versions":
            return self._versions(method, agent, rest[2:], body, stamp, query)
        if rest[1] == "executions" and method == "GET":
            return self._listing(agent, query)
        return _error(404, "Not Found")

    def _document(self, agent: str, body: Any) -> dict[str, Any]:
        """Get Agent's shape: the config flat, beside its prompts (`agent/v2/get.md`)."""
        return {
            "id": agent,
            **copy.deepcopy(body["agent_config"]),
            "agent_prompts": copy.deepcopy(body["agent_prompts"]),
            "agent_status": "processed",
            "created_at": "2026-12-02T10:00:00Z",
            "updated_at": datetime.now(UTC).isoformat(),
        }

    def _shown(self, held: dict[str, Any]) -> dict[str, Any]:
        shown = copy.deepcopy(held)
        if self.bare_agents:
            shown.pop("webhook_url", None)
        if self.wrapped:
            beside = ("id", "agent_status", "created_at", "updated_at", "agent_prompts")
            top = {key: shown.pop(key) for key in beside if key in shown}
            shown = {**top, "agent_config": shown}
        return shown

    def _versions(
        self,
        method: str,
        agent: str,
        rest: list[str],
        body: Any,
        stamp: str,
        query: httpx.QueryParams,
    ) -> httpx.Response:
        held = self.versions[agent]
        if not rest and method == "GET":
            rows = [{k: v for k, v in row.items() if k != "body"} for row in held]
            return httpx.Response(
                200, json={"versions": rows, "total": len(rows), "has_more": False}
            )
        if method in ("POST", "PUT"):
            refused = self._check(body)
            if refused is not None:
                return refused
            name = body.get("version_name") if method == "POST" else None
            if method == "PUT":
                current = next((row for row in held if row["id"] == rest[0]), None)
                if current is None:
                    return _error(404, "Agent version not found")
                name = current["version_name"]
                held.remove(current)
            row = {
                "id": str(uuid.uuid4()),
                "version_name": name,
                "is_current": False,
                "created_at": stamp,
                "updated_at": stamp,
                "body": body,
            }
            held.insert(0, row)
            return httpx.Response(
                200,
                json={
                    "agent_id": agent,
                    "version_id": row["id"],
                    "version_name": name,
                    "state": "saved" if method == "POST" else "updated",
                },
            )
        saved = next((r for r in held if r["id"] == rest[0]), None)
        if saved is None:
            return _error(404, "Agent version not found")
        document = self._shown(self._document(agent, saved["body"]))
        return httpx.Response(200, json={**document, "version_name": saved["version_name"]})

    # --- calls ------------------------------------------------------------------------

    def _call(self, body: Any) -> httpx.Response:
        agent = body.get("agent_id")
        if agent not in self.agents:
            return _error(400, "agent_id is required")
        if not re.fullmatch(r"\+[1-9]\d{7,14}", body.get("recipient_phone_number") or ""):
            return _error(400, "recipient_phone_number is required")
        version = body.get("agent_version_id")
        if version is not None and version not in {v["id"] for v in self.versions[agent]}:
            return _error(404, "Agent version not found.")
        execution = str(uuid.uuid4())
        self.executions[execution] = completed_call(
            execution,
            agent=agent,
            to=body["recipient_phone_number"],
            frm=body.get("from_phone_number"),
            user_data=body.get("user_data"),
            **({"agent_version_id": version} if version else {}),
        )
        if self.live:
            # An empty wallet is an execution that never rings (`errors.md`, `balance-low`).
            empty = self.wallet <= 0
            self.executions[execution] |= {
                **begun_now(),
                "status": "balance-low" if empty else "queued",
                "termination_reason": "insufficient_balance" if empty else None,
                "conversation_duration": 0,
                "total_cost": 0,
                "transcript": "",
                "usage_breakdown": None,
                "latency_data": None,
            }
            self.executions[execution]["telephony_data"] |= {"recording_url": None, "duration": "0"}
        return httpx.Response(
            200, json={"message": "done", "status": "queued", "execution_id": execution}
        )

    def _stop(self, execution: str) -> httpx.Response:
        held = self.executions.get(execution)
        if held is None:
            return _error(400, "Execution not found")
        # "cancel pending calls before they are executed" (`calls/stop_call.md`); the page
        # describes no answer but `400` for any other.
        if held["status"] not in ("scheduled", "prepared", "queued", "rescheduled"):
            return _error(400, "Only a queued or scheduled call can be stopped")
        held["status"] = "stopped"
        return httpx.Response(
            200, json={"message": "done", "status": held["status"], "execution_id": execution}
        )

    def _listing(self, agent: str, query: httpx.QueryParams) -> httpx.Response:
        start, end = (datetime.fromisoformat(query[name]) for name in ("from", "to"))
        if end - start > timedelta(days=7):
            return _error(400, "The range cannot exceed 7 days")
        page, size = int(query["page_number"]), int(query["page_size"])
        assert size <= 50, "`page_size` is at most 50"
        rows = [
            row
            for row in self.executions.values()
            if row["agent_id"] == agent
            and start <= datetime.fromisoformat(row["created_at"]) <= end
        ]
        if query.get("call_type"):
            kind = query["call_type"]
            rows = [row for row in rows if row["telephony_data"]["call_type"] == kind]
        if query.get("status"):
            rows = [row for row in rows if row["status"] == query["status"]]
        if self.saturated:
            rows = [
                completed_call(f"exec_{page}_{i}", agent=agent, to="+919876543210", frm=None)
                for i in range(size)
            ]
            return httpx.Response(
                200,
                json={"page_number": page, "total": SATURATED_ROWS, "has_more": True, "data": rows},
            )
        offset = (page - 1) * size
        kept = ("id", "agent_id", "status", "termination_reason", "conversation_duration")
        trimmed = [
            {
                **{key: row[key] for key in (*kept, "created_at")},
                "telephony_data": {
                    key: row["telephony_data"][key]
                    for key in ("call_type", "to_number", "from_number", "duration")
                },
            }
            for row in rows[offset : offset + size]
        ]
        return httpx.Response(
            200,
            json={
                "page_number": page,
                "page_size": size,
                "total": len(rows),
                "has_more": offset + size < len(rows),
                "data": trimmed,
            },
        )

    # --- keys, numbers, voices ---------------------------------------------------------

    def _providers(self, method: str, rest: list[str], body: Any) -> httpx.Response:
        if method == "GET":
            rows = [
                {
                    "provider_id": str(uuid.uuid5(uuid.NAMESPACE_URL, name)),
                    "provider_name": name,
                    "provider_value": f"xxxxxxx{value[-2:]}",
                }
                for name, value in self.providers.items()
            ]
            return httpx.Response(200, json=rows)
        if method == "POST":
            if body["provider_name"] in self.providers:
                return _error(400, "Provider already exists")
            self.providers[body["provider_name"]] = body["provider_value"]
            return httpx.Response(200, json={"message": "successful", "status": "added"})
        self.providers.pop(rest[0], None)
        return httpx.Response(200, json={"message": "successful", "status": "removed"})

    def _numbers(
        self, method: str, path: str, body: Any, query: httpx.QueryParams
    ) -> httpx.Response:
        if path == "/phone-numbers/all":
            # The list names a number without the dashes that buying it and mapping it carry
            # (`phone-numbers/get_all.md` against `buy.md` and `inbound/agent.md`).
            rows = [
                {key: value for key, value in row.items() if (key, value) != ("agent_id", None)}
                for row in self.numbers.values()
            ]
            return httpx.Response(
                200, json=[{**row, "id": uuid.UUID(row["id"]).hex} for row in rows]
            )
        if path == "/phone-numbers/search":
            return httpx.Response(200, json=copy.deepcopy(self.offers))
        if path == "/compliance/list":
            return httpx.Response(200, json=copy.deepcopy(self.applications))
        if path == "/phone-numbers/buy":
            accepted = {a["id"] for a in self.applications if a["status"] == "accepted"}
            if body["country"] == "IN" and body.get("compliance_application_id") not in accepted:
                return _error(400, "An approved compliance application is required")
            self.offers = [o for o in self.offers if o["phone_number"] != body["phone_number"]]
            number = str(uuid.uuid4())
            self.numbers[number] = {
                "id": number,
                "phone_number": body["phone_number"],
                "agent_id": None,
                "price": "$5.0",
                "telephony_provider": body.get("provider"),
                "rented": True,
            }
            return httpx.Response(
                200,
                json={
                    "id": number,
                    "phone_number": body["phone_number"],
                    "telephony_provider": body.get("provider"),
                    "bolna_owned": True,
                    "price": 500,
                },
            )
        if path in ("/inbound/setup", "/inbound/unlink"):
            row = self.numbers.get(body["phone_number_id"])
            if row is None:
                return _error(404, "Phone number not found")
            if path.endswith("setup") and body["agent_id"] not in self.agents:
                return _error(400, "Agent not found")
            row["agent_id"] = body.get("agent_id")
            return httpx.Response(
                200, json={"id": uuid.UUID(row["id"]).hex, "phone_number": row["phone_number"]}
            )
        number = path.rsplit("/", 1)[-1]
        if method == "DELETE":
            if self.numbers.pop(number, None) is None:
                return _error(404, "Phone number not found")
            return httpx.Response(200, json={"message": "success", "state": "deleted"})
        return _error(404, "Not Found")

    def _voice_providers(self, query: httpx.QueryParams) -> httpx.Response:
        providers: dict[str, dict[str, Any]] = {}
        for slug, provider, model, internal, _rows in _VOICES:
            row = providers.setdefault(
                slug,
                {
                    "id": provider,
                    "slug": slug,
                    "name": slug.title(),
                    "is_supported": slug not in self.unspoken.get(query["language"], ()),
                    "models": [],
                },
            )
            row["models"].append({"id": internal, "model_id": model, "is_supported": True})
        return httpx.Response(
            200, json={"language": query["language"], "providers": list(providers.values())}
        )

    def _voice_rows(self, query: httpx.QueryParams) -> httpx.Response:
        rows = [
            {
                "id": str(uuid.uuid5(uuid.NAMESPACE_URL, voice)),
                "provider_id": provider,
                "voice_id": voice,
                "name": name,
                "gender": gender,
                "accent": "standard",
                "is_native": True,
                "preview_url": None,
                "source": "platform",
            }
            for _slug, provider, _model, internal, voices in _VOICES
            if provider == query["provider_id"] and internal == query["model_id"]
            for voice, name, gender in voices
        ]
        return httpx.Response(200, json={"items": rows if query.get("page", "1") == "1" else []})


def begun_now() -> dict[str, Any]:
    """The times of a call that starts now; `initiated_at` carries no zone in their example."""
    now = datetime.now(UTC)
    return {
        "created_at": now.isoformat(),
        "initiated_at": now.replace(tzinfo=None).isoformat(),
        "updated_at": now.isoformat(),
    }


def completed_call(
    execution: str,
    *,
    agent: str,
    to: str,
    frm: str | None,
    user_data: dict[str, Any] | None = None,
    **changes: Any,
) -> dict[str, Any]:
    """A finished call in the shape `post-call/execution-payload.md` prints."""
    started = datetime.now(UTC) - timedelta(minutes=5)
    return {
        "id": execution,
        "agent_id": agent,
        "status": "completed",
        "termination_reason": "user_hung_up",
        "error_message": None,
        "conversation_duration": 92,
        "answered_by_voice_mail": None,
        "created_at": started.isoformat(),
        "initiated_at": started.replace(tzinfo=None).isoformat(),
        "updated_at": (started + timedelta(seconds=120)).isoformat(),
        "user_number": to,
        "agent_number": frm or "+918035739222",
        "provider": "plivo",
        "transcript": (
            "assistant: Namaskaram, idi AI assistant.\nuser: Naaku appointment kavali.\n"
            "assistant: Sare andi.\n"
        ),
        "summary": None,
        "extracted_data": {},
        "telephony_data": {
            "duration": "92",
            "to_number": to,
            "from_number": frm or "+918035739222",
            "recording_url": f"https://api.bolna.ai/recordings/call/{execution}",
            "call_type": "outbound",
            "provider": "plivo",
            "hangup_by": "Caller",
        },
        "total_cost": 3,
        "usage_breakdown": {
            "synthesizer_characters": 217,
            "llm_usage_breakdown": {
                "conversation": {
                    "model": "gemini-2.5-flash-lite",
                    "provider": "google",
                    "input": 4100,
                    "output": 120,
                    "cached_tokens": 3000,
                },
                "hangup": {"model": "azure/gpt-4.1-mini", "input": 900, "output": 10},
            },
        },
        "latency_data": {
            "time_to_first_audio": 262.4,
            "llm": {"turns": [{"turn": 1, "time_to_first_token": 737.8}]},
            "interruption_stats": {"total_interruptions": 1},
        },
        "transfer_call_data": None,
        "context_details": {
            "recipient_phone_number": to,
            "recipient_data": {"timezone": "Asia/Kolkata", **(user_data or {})},
        },
        **changes,
    }


def over(handler: Callable[[httpx.Request], httpx.Response]) -> BolnaEngine:
    """The adapter on a transport of the caller's choosing."""
    return BolnaEngine(
        api_key="bn-test",
        client=httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(handler)),
    )


BOLNA: Final = Subject(
    engine_id="bolna",
    make=lambda saturated: over(BolnaDouble(saturated=saturated)),
    over=over,
)

__all__ = ["BOLNA", "BolnaDouble", "completed_call", "over"]
