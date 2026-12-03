"""Bolna's published REST contract, read out of the pinned copy of its docs.

Every page of `bolna-findings/snapshots/2026-12-02/pages/docs/api-reference/` carries the
OpenAPI fragment of its own route. This module merges the ones for the routes we use and checks
a request, and an answer, against them: an unknown route, query, body or field is refused, and
so is a value of the wrong type, format or enumeration. A stand-in for Bolna built on it finds a
wrong guess in the adapter, where one written from the adapter would agree with it.

Three additions, because the fragments are narrower than the rest of the same docs:

* `_ADDED` holds request fields only the prose or Bolna's own clients describe, each with the
  place it was read. This is the whole list of what we send on that footing.
* `_ANSWERED` holds fields Bolna's own clients read from an answer whose schema omits them.
* An answer may also carry any field the docs print in an example for it, with the type the
  example has (`post-call/execution-payload.md` shows many nulls its schema forbids).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

import yaml

DOCS: Final = (
    Path(__file__).resolve().parents[2] / "bolna-findings" / "snapshots" / "2026-12-02" / "pages"
) / "docs"

_PAGES: Final = (
    "agent/v2/create",
    "agent/v2/get",
    "agent/v2/get_all",
    "agent/v2/update",
    "agent/v2/patch_update",
    "agent/v2/delete",
    "agent/v2/versions/create",
    "agent/v2/versions/list",
    "agent/v2/versions/get",
    "agent/v2/versions/update",
    "calls/make",
    "calls/stop_call",
    "executions/get_execution",
    "executions/get_executions",
    "providers/add",
    "providers/get",
    "providers/remove",
    "voice/get_providers",
    "voice/get_all",
    "phone-numbers/get_all",
    "phone-numbers/search",
    "phone-numbers/buy",
    "phone-numbers/delete",
    "inbound/agent",
    "inbound/unlink",
    "compliance/list",
    "trunks/list",
    "trunks/assign_agent",
    "user/info",
)

_TEXT_BY_LANGUAGE: Final = {
    "oneOf": [
        {"type": "string"},
        {"type": "object", "additionalProperties": {"type": "string"}},
    ]
}
_TOOL_PARAMETERS: Final = {
    "type": "object",
    "required": ["type", "properties"],
    "properties": {
        "type": {"type": "string", "enum": ["object"]},
        "properties": {"type": "object", "additionalProperties": True},
        "required": {"type": "array", "items": {"type": "string"}},
    },
}
#: Schemas replaced whole. `ApiTools` in the fragment describes the transfer tool and no other,
#: and calls `param` a string beside an object of the same name.
_ADDED: Final[dict[str, Any]] = {
    "ApiTools": {
        "type": "object",
        "default": None,
        "required": ["tools", "tools_params"],
        "properties": {
            "tools": {
                "type": "array",
                "items": {
                    "type": "object",
                    # `tool-calling/custom-function-schema.md` §"Complete schema".
                    "required": ["name", "key", "description", "parameters"],
                    "properties": {
                        "name": {"type": "string", "pattern": "^[A-Za-z0-9_]+$"},
                        "key": {"type": "string", "enum": ["custom_task", "transfer_call"]},
                        "description": {"type": "string"},
                        "parameters": _TOOL_PARAMETERS,
                        # One text, or one per language: `bolna-ai/skills@6e9ff01`,
                        # `setup-inbound/references/auto-switch-messages.md`.
                        "pre_call_message": _TEXT_BY_LANGUAGE,
                    },
                },
            },
            "tools_params": {
                "type": "object",
                "additionalProperties": {
                    "type": "object",
                    "required": ["method", "param"],
                    "properties": {
                        "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH"]},
                        "url": {"type": "string", "format": "uri", "nullable": True},
                        # An object in every page's example; a value is `"%(name)s"` there, and
                        # `{"$var": name}` only in Bolna's source (`bolna-ai/bolna@2bbeddaa`,
                        # `helpers/function_calling_helpers.py`, `substitute_var_markers`).
                        "param": {"type": "object", "additionalProperties": True},
                        "api_token": {"type": "string", "nullable": True},
                        "headers": {"type": "object", "additionalProperties": {"type": "string"}},
                        # In the source and no page: `bolna/llms/types.py`, `APIParams`.
                        "pre_call_message": _TEXT_BY_LANGUAGE,
                    },
                },
            },
        },
    },
}
#: `(schema, field) -> its schema` for request fields only the prose names.
_ADDED_FIELDS: Final[dict[tuple[str, str], Any]] = {
    # `customizations/auto-switch-multilingual-messages.md`, the agent's "Still there" message.
    ("ConversationConfig", "check_user_online_message"): _TEXT_BY_LANGUAGE,
    # `customizations/multilingual-config-reference.md`, "Top-level fields".
    ("MultilingualConfig", "language_switch_trigger"): {
        "type": "string",
        "enum": ["requested_or_auto_detected", "caller_requested"],
    },
}
#: One language's hearing and voice may carry every field the agent's own may, backups included
#: (the same page, "Per-language entry"; `customizations/fallback-models.md`, "Multilingual
#: agents"). Their schema names only the few it needs.
_PER_LANGUAGE: Final = {"transcriber": "Transcriber", "synthesizer": "Synthesizer"}
#: `(schema, field) -> its schema` for what Get Agent answers beyond its own schema.
#: `bolna-ai/mcp@71b83e1` `src/tools/graph-agents.ts` reads `agent_welcome_message` from the
#: flat answer and puts everything but five fields back, so the rest of the body is there too.
_ANSWERED: Final[dict[tuple[str, str], Any]] = {
    ("AgentV2", "agent_welcome_message"): {"type": "string"},
    ("AgentV2", "webhook_url"): {"type": "string", "nullable": True},
    ("AgentV2", "version_name"): {"type": "string"},
    # `versions/get.md`: "send the returned `agent_config` and `agent_prompts`".
    ("AgentV2", "agent_config"): {"$ref": "#/components/schemas/AgentConfigV2"},
}
#: Pages whose printed JSON shows what an execution carries.
_EXECUTION_EXAMPLES: Final = (
    "post-call/execution-payload.md",
    "api-reference/executions/get_execution.md",
)
#: `customizations/fallback-models.md`, "What you see on the execution", and the prose field
#: list of `execution-payload.md` ("Usage", "Latency").
_EXECUTION_EXTRAS: Final[dict[str, Any]] = {
    "usage_breakdown": {
        "fallback_usage": [
            {
                "component": "",
                "provider": "",
                "model": "",
                "reason": "",
                "usage": {
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cached_tokens": 0,
                    "turns": 0,
                    "audio_s": 0,
                    "characters": 0,
                },
            }
        ],
        "llm_usage_breakdown": {"conversation": {"cached_tokens": 0}},
    },
    "latency_data": {"llm": {"turns": [{"turn": 1, "time_to_first_token": 0}]}},
}
#: The synthesizer settings each provider we use takes (`create.md`, "pick the tab matching
#: your `provider`"); the schema's `oneOf` alone would let one provider's fields into another's.
_VOICE_CONFIG: Final = {"sarvam": "SarvamTtsConfig", "cartesia": "CartesiaConfig"}

_METHODS: Final = frozenset({"get", "post", "put", "patch", "delete"})
_FRAGMENT: Final = re.compile(r"^````yaml [^\n]*\n(.*?)^````", re.S | re.M)
_PRINTED: Final = re.compile(r"^```json[^\n]*\n(.*?)^```", re.S | re.M)
_UUID: Final = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


def _merge(into: dict[str, Any], more: Mapping[str, Any]) -> None:
    for key, value in more.items():
        if isinstance(into.get(key), dict) and isinstance(value, dict):
            _merge(into[key], value)
        else:
            into.setdefault(key, value)


@lru_cache(maxsize=1)
def _document() -> dict[str, Any]:
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    merged: dict[str, Any] = {"paths": {}, "components": {}}
    for page in _PAGES:
        text = (DOCS / "api-reference" / f"{page}.md").read_text(encoding="utf8")
        found = _FRAGMENT.search(text)
        assert found, f"{page}.md carries no OpenAPI fragment"
        fragment = yaml.load(found.group(1), Loader=loader)
        _merge(merged["paths"], fragment.get("paths") or {})
        _merge(merged["components"], fragment.get("components") or {})
    schemas = merged["components"]["schemas"]
    schemas.update(_ADDED)
    for (name, field), schema in {**_ADDED_FIELDS, **_ANSWERED}.items():
        schemas[name]["properties"].setdefault(field, schema)
    for field, name in _PER_LANGUAGE.items():
        entry = schemas["MultilingualLanguageEntry"]["properties"]
        entry[field] = {"$ref": f"#/components/schemas/{name}"}
    return merged


def _shape(value: Any, path: str, into: dict[str, set[str]]) -> None:
    into.setdefault(path, set()).add(_json_type(value))
    if isinstance(value, dict):
        for key, item in value.items():
            _shape(item, f"{path}.{key}", into)
    elif isinstance(value, list):
        for item in value:
            _shape(item, f"{path}[]", into)


@lru_cache(maxsize=1)
def _printed_execution() -> dict[str, set[str]]:
    """Every path an execution has in the docs' own examples, with the types it had."""
    seen: dict[str, set[str]] = {}
    for page in _EXECUTION_EXAMPLES:
        for block in _PRINTED.findall((DOCS / page).read_text(encoding="utf8")):
            example = json.loads(block)
            if "telephony_data" in example:
                _shape(example, "", seen)
    _shape(_EXECUTION_EXTRAS, "", seen)
    return seen


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "array" if isinstance(value, list) else "object"


def _resolve(schema: Mapping[str, Any]) -> tuple[Mapping[str, Any], str | None]:
    name = None
    while "$ref" in schema:
        name = str(schema["$ref"]).rsplit("/", 1)[-1]
        schema = _document()["components"]["schemas"][name]
    return schema, name


def _fields(schema: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    """The named fields of an object, its `allOf` parts included, and whether others may come."""
    schema, _name = _resolve(schema)
    fields = dict(schema.get("properties") or {})
    extra = schema.get("additionalProperties")
    open_ = bool(extra) or (schema.get("type") == "object" and "properties" not in schema)
    for part in schema.get("allOf") or ():
        if "if" in part:
            continue
        more, also_open = _fields(part)
        fields.update(more)
        open_ = open_ or (also_open and bool(_resolve(part)[0].get("additionalProperties")))
    if schema.get("allOf") and "additionalProperties" not in schema:
        open_ = open_ and bool(extra)
    return fields, open_ and extra is not False


def _format_problem(name: str, value: str) -> str | None:
    if name == "uuid" and not _UUID.fullmatch(value):
        return "is not a uuid"
    if name == "uri" and not re.match(r"^https?://[^\s/]+", value):
        return "is not an address"
    if name == "date-time":
        try:
            datetime.fromisoformat(value)
        except ValueError:
            return "is not a date and time"
    return None


def _scalar_problems(schema: Mapping[str, Any], value: Any, at: str) -> Iterator[str]:
    if "enum" in schema and value not in schema["enum"]:
        yield f"{at}: {value!r} is not one of {schema['enum']}"
    if isinstance(value, str):
        # The fragments put `format: string` on plain strings.
        problem = _format_problem(str(schema.get("format")), value)
        if problem:
            yield f"{at}: {problem}"
        if "pattern" in schema and not re.search(schema["pattern"], value):
            yield f"{at}: does not match {schema['pattern']}"
        if len(value) > schema.get("maxLength", len(value)):
            yield f"{at}: longer than {schema['maxLength']}"
        if len(value) < schema.get("minLength", 0):
            yield f"{at}: shorter than {schema['minLength']}"
    if isinstance(value, int | float) and not isinstance(value, bool):
        if value < schema.get("minimum", value):
            yield f"{at}: below {schema['minimum']}"
        if value > schema.get("maximum", value):
            yield f"{at}: above {schema['maximum']}"


def _type_fits(schema: Mapping[str, Any], value: Any) -> bool:
    wanted = schema.get("type")
    if wanted is None:
        return True
    wants = wanted if isinstance(wanted, list) else [wanted]
    held = _json_type(value)
    if "integer" in wants and held == "number":
        return isinstance(value, int) or float(value).is_integer()
    if wanted == "number" and schema.get("format") == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    return held in wants


def _problems(schema: Mapping[str, Any], value: Any, at: str) -> Iterator[str]:
    """Every way `value` departs from `schema`."""
    schema, name = _resolve(schema)
    if value is None:
        if not (schema.get("nullable") or ("default" in schema and schema["default"] is None)):
            yield f"{at}: null is not described"
        return
    for branch in ("oneOf", "anyOf"):
        if branch in schema:
            answers = [list(_problems(option, value, at)) for option in schema[branch]]
            if answers and all(answers):
                yield from min(answers, key=len)
    if not _type_fits(schema, value):
        yield f"{at}: {_json_type(value)} where {schema['type']} is described"
        return
    yield from _scalar_problems(schema, value, at)
    if isinstance(value, dict):
        yield from _object_problems(schema, name, value, at)
    elif isinstance(value, list):
        if len(value) > schema.get("maxItems", len(value)):
            yield f"{at}: more than {schema['maxItems']} items"
        for item in value:
            yield from _problems(schema.get("items") or {}, item, f"{at}[]")


def _object_problems(
    schema: Mapping[str, Any], name: str | None, value: Mapping[str, Any], at: str
) -> Iterator[str]:
    fields, open_ = _fields(schema)
    required = set(schema.get("required") or ())
    for part in schema.get("allOf") or ():
        if "if" in part:
            condition = part["if"]["properties"]
            if all(value.get(key) == rule["const"] for key, rule in condition.items()):
                required |= set(part["then"].get("required") or ())
        else:
            required |= set(_resolve(part)[0].get("required") or ())
    for missing in sorted(required - set(value)):
        yield f"{at}.{missing}: required and missing"
    extra = schema.get("additionalProperties")
    choice = any(key in schema for key in ("oneOf", "anyOf"))
    for key, item in value.items():
        where = f"{at}.{key}"
        if name == "Synthesizer" and key == "provider_config":
            chosen = _VOICE_CONFIG.get(str(value.get("provider")))
            rule = {"$ref": f"#/components/schemas/{chosen}"} if chosen else fields[key]
            yield from _problems(rule, item, where)
        elif key in fields:
            yield from _problems(fields[key], item, where)
        elif isinstance(extra, dict):
            yield from _problems(extra, item, where)
        elif fields and not open_ and not choice:
            yield f"{where}: not a field Bolna describes"


@dataclass(frozen=True, slots=True)
class Route:
    template: str
    method: str
    operation: Mapping[str, Any]
    values: Mapping[str, str]


def route_of(method: str, path: str) -> Route | None:
    """The described route `method path` is, a literal segment before a placeholder."""
    parts = path.strip("/").split("/")
    best: Route | None = None
    for template, operations in _document()["paths"].items():
        pattern = template.strip("/").split("/")
        operation = operations.get(method.lower())
        if operation is None or len(pattern) != len(parts):
            continue
        values: dict[str, str] = {}
        for wanted, held in zip(pattern, parts, strict=True):
            if wanted.startswith("{"):
                values[wanted.strip("{}")] = held
            elif wanted != held:
                break
        else:
            if best is None or len(values) < len(best.values):
                best = Route(template, method.upper(), operation, values)
    return best


def _typed(schema: Mapping[str, Any], text: str) -> Any:
    wanted = _resolve(schema)[0].get("type")
    if wanted in ("integer", "number"):
        try:
            return int(text)
        except ValueError:
            return text
    if wanted == "boolean":
        return {"true": True, "false": False}.get(text, text)
    return text


def request_problems(route: Route, query: Mapping[str, str], body: Any) -> list[str]:
    """Everything in a request the docs do not describe, and everything they require that it
    lacks."""
    found: list[str] = []
    described = {p["name"]: p for p in route.operation.get("parameters") or ()}
    for name, rule in described.items():
        # The search page files its query parameters under `path`, which its path has no room
        # for (`phone-numbers/search.md`).
        held = route.values.get(name) if name in route.values else query.get(name)
        if held is None:
            if rule.get("required"):
                found.append(f"{name}: required and missing")
            continue
        found += _problems(rule.get("schema") or {}, _typed(rule.get("schema") or {}, held), name)
    found += [
        f"?{name}: not a parameter Bolna describes" for name in query if name not in described
    ]
    content = (route.operation.get("requestBody") or {}).get("content") or {}
    if "application/json" in content:
        if not isinstance(body, dict):
            found.append("body: required and missing")
        else:
            found += _problems(content["application/json"]["schema"], body, "body")
    elif body is not None:
        found.append("body: this route takes none")
    return found


def _printed(problem: str, value: Any, seen: Mapping[str, set[str]]) -> bool:
    """Does one of the docs' examples show exactly this departure from their schema?"""
    path = problem.split(":", 1)[0].removeprefix("answer")
    path = path.removeprefix(".data[]") if path.startswith(".data[]") else path
    held: Any = value
    for step in re.findall(r"[^.\[\]]+|\[\]", problem.split(":", 1)[0].removeprefix("answer")):
        if step == "[]":
            held = held[0] if held else None
        else:
            held = held.get(step) if isinstance(held, dict) else None
    # "`null`, `0` or empty until the call finishes" (`post-call/execution-payload.md`).
    return (held is None and path in seen) or _json_type(held) in seen.get(path, set())


def answer_problems(route: Route, status: int, value: Any) -> list[str]:
    """The same question of an answer, so a stand-in cannot invent a shape either."""
    responses = route.operation.get("responses") or {}
    described = responses.get(str(status)) or responses.get(status)
    if described is None:
        return [] if status >= 400 else [f"answer: {status} is not described"]
    content = (described.get("content") or {}).get("application/json") or {}
    schema = content.get("schema")
    if schema is None:
        shown = content.get("example")
        return [] if shown is None or set(value) <= set(shown) else [f"answer: {set(value)}"]
    found = list(_problems(schema, value, "answer"))
    if "executions" in route.template:
        found = [one for one in found if not _printed(one, value, _printed_execution())]
    return found


def execution_problems(payload: Mapping[str, Any]) -> list[str]:
    """A webhook's body: "the same structure" as Get Execution's answer
    (`post-call/polling-call-status-webhooks.md`)."""
    route = route_of("GET", f"/executions/{payload.get('id')}")
    assert route is not None
    return answer_problems(route, 200, payload)


__all__ = ["Route", "answer_problems", "execution_problems", "request_problems", "route_of"]
