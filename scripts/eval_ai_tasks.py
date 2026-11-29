"""Score any generation task offline: recorded model answers through the real ladder.

    uv run python -m scripts.eval_ai_tasks                    # every case, exit 1 on a failure
    uv run python -m scripts.eval_ai_tasks --cases lead_fields_clean,standby_strict
    uv run python -m scripts.eval_ai_tasks --format json

WHAT A CASE IS (`tests/fixtures/ai_task_cases/*.json`, a list of cases per file). A task name
from `workers/generation.TASKS`, the instruction and request it is asked with, the reader
that turns the model's JSON into the task's value (a real parse function named
`module:attribute`, or `require:<key>,<key>` for a generic one that sends missing keys back),
optionally a strict schema (`module:attribute` naming a dict, or the schema itself), and per
leg the answers that leg gives, in order: `{"content": ..., "finish": "stop"}` or
`{"status": 400}`.

WHAT IS SCORED. The case runs through `script_assist.ask_json` unchanged, with the HTTP
transport replaced by the recorded answers (`httpx.MockTransport` under `chat.complete`), so
the request bodies are the real ones: the structured-output format each leg was asked for,
the thinking value and temperature that reached the wire, the repair turn, the degrade, the
standby. `expect` lists what must hold: `outcome` (`answered` or the refusal's problem code),
`provider`, `repairs`, `output_format`, a per-request list (`requests`, each key compared
with the recorded body; `"absent"` means the key was not sent) and `value_contains`, strings
the answer's value must hold once serialised. Each failed expectation is one line naming the
case and the key; no answer text is printed.

NEVER A REAL MODEL, NEVER CLIENT DATA. The transport refuses any request it has no recorded
answer for, and every fixture text is written for the fixture. A live run belongs to the
task's own harness (`scripts/eval_script_writer.py --live`, `scripts/eval.py --provider`).
`tests/eval_ai_tasks_test.py` runs every case on every test run.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import importlib
import json
import sys
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest import mock

import httpx
from calevate_shared.engine import COPILOT_FAST_MODEL_DEFAULT

CASES_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "ai_task_cases"
GEMINI_MODEL = COPILOT_FAST_MODEL_DEFAULT


@dataclass
class CaseResult:
    case_id: str
    task: str
    failures: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failures


def _resolve(dotted: str) -> Any:
    module, _, attribute = dotted.partition(":")
    return getattr(importlib.import_module(module), attribute)


def _require_reader(keys: list[str]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    from apps.workers.script_assist import UnusableAnswerError

    def read(raw: dict[str, Any]) -> dict[str, Any]:
        missing = [k for k in keys if raw.get(k) in (None, "", [])]
        if missing:
            raise UnusableAnswerError("; ".join(f"{k}: must be given" for k in missing))
        return raw

    return read


def reader_for(spec: str) -> Callable[[dict[str, Any]], Any]:
    if spec.startswith("require:"):
        return _require_reader([k for k in spec.removeprefix("require:").split(",") if k])
    reader: Callable[[dict[str, Any]], Any] = _resolve(spec)
    return reader


def _plain(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value


class _Recorded:
    """The recorded answers per leg, and every request body that reached the transport."""

    def __init__(self, legs: Mapping[str, list[dict[str, Any]]]) -> None:
        self._turns = {leg: list(turns) for leg, turns in legs.items()}
        self.requests: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        from apps.workers.extraction import SARVAM_CHAT_URL

        leg = "sarvam" if str(request.url) == SARVAM_CHAT_URL else "google"
        body = json.loads(request.content)
        self.requests.append((leg, body))
        turns = self._turns.get(leg) or []
        if not turns:
            return httpx.Response(503, json={"error": "no recorded answer"})
        turn = turns.pop(0)
        if "status" in turn:
            return httpx.Response(int(turn["status"]), json={"error": "recorded refusal"})
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"role": "assistant", "content": turn["content"]},
                        "finish_reason": turn.get("finish", "stop"),
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            },
        )


@contextlib.contextmanager
def _offline(recorded: _Recorded) -> Iterator[None]:
    """Gemini and Sarvam keyed, no Azure, health counters quiet, the transport recorded."""
    from apps.api.core import provider_health
    from apps.api.core.settings import get_settings
    from apps.workers import chat

    settings = get_settings()
    client = httpx.AsyncClient(transport=httpx.MockTransport(recorded))

    async def quiet(*args: Any, **kwargs: Any) -> None:
        return None

    with contextlib.ExitStack() as stack:
        for name, value in (
            ("gemini_api_key", "offline-gemini"),
            ("sarvam_api_key", "offline-sarvam"),
            ("azure_openai_resource", None),
            ("azure_openai_api_key", None),
            ("azure_openai_deployment", None),
        ):
            stack.enter_context(mock.patch.object(settings, name, value))
        stack.enter_context(mock.patch.object(provider_health, "note_failure", quiet))
        stack.enter_context(mock.patch.object(provider_health, "note_success", quiet))
        stack.enter_context(mock.patch.object(chat, "pooled_client", lambda: client))
        yield


def _wire(body: Mapping[str, Any], key: str) -> Any:
    if key == "response_format":
        fmt = body.get("response_format")
        return fmt.get("type") if isinstance(fmt, dict) else "absent"
    if key == "repair_turn":
        return any(m.get("role") == "assistant" for m in body.get("messages", []))
    return body.get(key, "absent")


def _check_requests(case: Mapping[str, Any], recorded: _Recorded, result: CaseResult) -> None:
    wanted = case["expect"].get("requests")
    if wanted is None:
        return
    if len(wanted) != len(recorded.requests):
        result.failures.append(
            f"requests: {len(recorded.requests)} sent, {len(wanted)} expected "
            f"({[leg for leg, _ in recorded.requests]})"
        )
        return
    for index, (expected, (leg, body)) in enumerate(zip(wanted, recorded.requests, strict=True)):
        for key, value in expected.items():
            got = leg if key == "leg" else _wire(body, key)
            if got != value:
                result.failures.append(f"requests[{index}].{key}: {got!r}, expected {value!r}")


async def run_case(case: Mapping[str, Any]) -> CaseResult:
    from apps.api.core.errors import ProblemError
    from apps.workers.extraction import TenantModelLeg
    from apps.workers.script_assist import ask_json

    result = CaseResult(case["id"], case["task"])
    recorded = _Recorded(case["legs"])
    schema = case.get("schema")
    azure_format = (
        {
            "type": "json_schema",
            "json_schema": {
                "name": case["task"],
                "strict": True,
                "schema": _resolve(schema) if isinstance(schema, str) else schema,
            },
        }
        if schema
        else None
    )
    expect = case["expect"]
    with _offline(recorded):
        try:
            answer = await ask_json(
                case["request"],
                case["instruction"],
                task=case["task"],
                parse=reader_for(case["reader"]),
                azure_format=azure_format,
                tenant_leg=TenantModelLeg(
                    model=case.get("model", GEMINI_MODEL), provider="google", serves_dashboard=True
                ),
                max_tokens=int(case.get("max_tokens", 1_000)),
                gemini_only=bool(case.get("gemini_only", False)),
                repair_rounds=int(case.get("repair_rounds", 1)),
            )
        except ProblemError as refused:
            outcome, answer = refused.code, None
        else:
            outcome = "answered"
    if outcome != expect["outcome"]:
        result.failures.append(f"outcome: {outcome!r}, expected {expect['outcome']!r}")
    record = answer.generation if answer is not None else None
    for key in ("provider", "repairs", "output_format", "thinking", "temperature"):
        if key not in expect:
            continue
        got = getattr(record, key, None)
        if got != expect[key]:
            result.failures.append(f"{key}: {got!r}, expected {expect[key]!r}")
    if answer is not None:
        written = json.dumps(_plain(answer.value), ensure_ascii=False, default=str)
        for needle in expect.get("value_contains", []):
            if needle not in written:
                result.failures.append(f"value_contains: {needle!r} missing")
    _check_requests(case, recorded, result)
    return result


def load_cases(only: set[str] | None = None) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for path in sorted(CASES_DIR.glob("*.json")):
        for case in json.loads(path.read_text(encoding="utf-8")):
            if only is None or case["id"] in only:
                cases.append(case)
    return cases


async def run_all(only: set[str] | None = None) -> list[CaseResult]:
    return [await run_case(case) for case in load_cases(only)]


def render(results: list[CaseResult]) -> str:
    lines = [f"{'PASS' if r.passed else 'FAIL'}  {r.task:<28} {r.case_id}" for r in results]
    for r in results:
        lines += [f"      {r.case_id}: {failure}" for failure in r.failures]
    passed = sum(r.passed for r in results)
    lines.append(f"{passed}/{len(results)} cases pass")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", help="comma-separated case ids (default: every case)")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args()
    only = set(args.cases.split(",")) if args.cases else None
    results = asyncio.run(run_all(only))
    if args.format == "json":
        print(json.dumps([dataclasses.asdict(r) for r in results], indent=2))
    else:
        print(render(results))
    return 0 if results and all(r.passed for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
