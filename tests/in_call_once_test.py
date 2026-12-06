"""An in-call action runs once per call, action and meaningful arguments: ThinnestAI's
backup model can re-run a turn and call the same action again (ThinnestAI's email of 11 Oct
2026, VENDOR-STATED). A repeat answers with the first answer; a booking, a message and a
payment link are each made once.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from apps.api.actions import in_call
from apps.api.actions.execution import CallFacts, ExecutionResult
from apps.api.reliability import in_call_once
from apps.api.reliability.in_call_once import IN_HAND_SAY, Family, once_key, once_per_call


def _ref() -> str:
    return f"out_{uuid.uuid4()}"


async def test_a_repeat_answers_with_the_first_answer_and_runs_nothing() -> None:
    ran: list[int] = []

    async def run() -> dict[str, Any]:
        ran.append(1)
        return {"status": "booked", "say": "Booked.", "at": str(len(ran))}

    call = _ref()
    first = await once_per_call(call_ref=call, action="callback", args={"t": "11:00"}, run=run)
    again = await once_per_call(call_ref=call, action="callback", args={"t": "11:00"}, run=run)
    assert first == again == {"status": "booked", "say": "Booked.", "at": "1"}
    assert ran == [1]


async def test_a_change_by_another_request_of_the_family_forgets_the_kept_answers() -> None:
    """Booked for four, moved to five, then four again: the third request books four rather
    than answering from the first one's kept "booked". A repeat of the request that made the
    latest change still answers from what was kept.

    FAILS IF: the third request answers from the first request's kept answer."""
    family = Family(name="callback", changed=lambda answer: answer.get("status") == "booked")
    ran: list[str] = []

    def run_for(at: str) -> Any:
        async def run() -> dict[str, Any]:
            ran.append(at)
            return {"status": "booked", "say": f"Booked for {at}."}

        return run

    call = _ref()

    async def ask(at: str) -> dict[str, Any]:
        return await once_per_call(
            call_ref=call, action="callback", args={"t": at}, run=run_for(at), family=family
        )

    await ask("16:00")
    await ask("17:00")
    assert (await ask("16:00"))["say"] == "Booked for 16:00."
    await ask("16:00")
    assert ran == ["16:00", "17:00", "16:00"]


async def test_an_answer_that_changed_nothing_keeps_the_others() -> None:
    family = Family(name="callback", changed=lambda answer: answer.get("status") == "booked")
    ran: list[str] = []

    async def booked() -> dict[str, Any]:
        ran.append("book")
        return {"status": "booked", "say": "Booked."}

    async def read_back() -> dict[str, Any]:
        ran.append("read")
        return {"status": "needs_confirmation", "say": "Read it back."}

    call = _ref()
    for args, run in (({"c": "yes"}, booked), ({"c": "no"}, read_back), ({"c": "yes"}, booked)):
        await once_per_call(call_ref=call, action="callback", args=args, run=run, family=family)
    assert ran == ["book", "read"]


def test_wording_case_and_spacing_do_not_make_a_new_request() -> None:
    call = _ref()
    assert once_key(call, "a", {"name": "Asha  Menon"}) == once_key(
        call, "a", {"name": "asha menon"}
    )
    assert once_key(call, "a", {"t": "11:00"}) != once_key(call, "a", {"t": "12:00"})
    assert once_key(call, "a", {}) != once_key(_ref(), "a", {})


async def test_an_answer_meaning_nothing_was_done_is_not_kept() -> None:
    answers = iter([{"status": "unavailable", "say": "no"}, {"status": "delivered", "say": "sent"}])

    async def run() -> dict[str, Any]:
        return next(answers)

    call = _ref()
    assert (await once_per_call(call_ref=call, action="w", args={}, run=run))["status"] == (
        "unavailable"
    )
    assert (await once_per_call(call_ref=call, action="w", args={}, run=run))["status"] == (
        "delivered"
    )


async def test_a_repeat_while_the_first_is_running_waits_for_its_answer() -> None:
    release = asyncio.Event()
    ran: list[int] = []

    async def slow() -> dict[str, Any]:
        ran.append(1)
        await release.wait()
        return {"status": "link_sent", "say": "sent"}

    call = _ref()
    first = asyncio.create_task(once_per_call(call_ref=call, action="p", args={}, run=slow))
    await asyncio.sleep(0.1)
    second = asyncio.create_task(once_per_call(call_ref=call, action="p", args={}, run=slow))
    await asyncio.sleep(0.3)
    release.set()
    assert (await first) == (await second) == {"status": "link_sent", "say": "sent"}
    assert ran == [1]


async def test_a_repeat_past_the_wait_is_told_it_is_in_hand(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(in_call_once, "WAIT_S", 0.2)
    release = asyncio.Event()

    async def slow() -> dict[str, Any]:
        await release.wait()
        return {"status": "booked", "say": "ok"}

    call = _ref()
    first = asyncio.create_task(once_per_call(call_ref=call, action="b", args={}, run=slow))
    await asyncio.sleep(0.05)
    second = await once_per_call(call_ref=call, action="b", args={}, run=slow)
    assert second == {"status": "in_hand", "say": IN_HAND_SAY}
    release.set()
    await first


async def test_a_failure_forgets_the_claim_so_a_retry_runs() -> None:
    attempts: list[int] = []

    async def flaky() -> dict[str, Any]:
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("boom")
        return {"status": "booked", "say": "ok"}

    call = _ref()
    with pytest.raises(RuntimeError):
        await once_per_call(call_ref=call, action="b", args={}, run=flaky)
    assert (await once_per_call(call_ref=call, action="b", args={}, run=flaky))[
        "status"
    ] == "booked"


async def test_when_the_first_run_fails_only_one_waiting_repeat_runs() -> None:
    """The failed first run releases its claim; the repeats waiting on it must contend for
    the claim again, not each run on seeing the key gone (two bookings)."""
    release = asyncio.Event()
    ran: list[str] = []

    async def failing() -> dict[str, Any]:
        await release.wait()
        raise RuntimeError("primary model failed")

    async def booking() -> dict[str, Any]:
        ran.append("booked")
        await asyncio.sleep(0.05)
        return {"status": "booked", "say": "ok"}

    call = _ref()
    first = asyncio.create_task(once_per_call(call_ref=call, action="b", args={}, run=failing))
    await asyncio.sleep(0.05)
    repeats = [
        asyncio.create_task(once_per_call(call_ref=call, action="b", args={}, run=booking))
        for _ in range(3)
    ]
    await asyncio.sleep(0.1)
    release.set()
    with pytest.raises(RuntimeError):
        await first
    answers = [await r for r in repeats]
    assert ran == ["booked"]
    assert all(a == {"status": "booked", "say": "ok"} for a in answers)


async def test_a_read_error_while_waiting_does_not_run_the_action_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(in_call_once, "WAIT_S", 0.3)
    release = asyncio.Event()
    ran: list[int] = []

    async def slow() -> dict[str, Any]:
        ran.append(1)
        await release.wait()
        return {"status": "booked", "say": "ok"}

    call = _ref()
    first = asyncio.create_task(once_per_call(call_ref=call, action="b", args={}, run=slow))
    await asyncio.sleep(0.05)
    real = in_call_once.get_redis()

    class _FlakyGet:
        def __getattr__(self, name: str) -> Any:
            return getattr(real, name)

        async def get(self, key: str) -> Any:
            raise ConnectionError("blip")

    monkeypatch.setattr(in_call_once, "get_redis", lambda: _FlakyGet())
    try:
        second = await asyncio.wait_for(
            once_per_call(call_ref=call, action="b", args={}, run=slow), timeout=2
        )
    finally:
        assert ran == [1], "the repeat ran the action a second time"
    assert second == {"status": "in_hand", "say": IN_HAND_SAY}
    release.set()
    await first


async def test_without_redis_the_action_still_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> Any:
        raise ConnectionError("redis down")

    monkeypatch.setattr(in_call_once, "get_redis", broken)

    async def run() -> dict[str, Any]:
        return {"status": "booked", "say": "ok"}

    assert (await once_per_call(call_ref=_ref(), action="b", args={}, run=run))[
        "status"
    ] == "booked"


# --- the client's actions through the one in-call door ---------------------------------------


class _Tool:
    def __init__(self, kind: str) -> None:
        self.id = uuid.uuid4()
        self.kind = kind
        self.config: dict[str, Any] = {}


@pytest.mark.parametrize(
    ("kind", "status"),
    [("calendar", "booked"), ("whatsapp", "delivered"), ("payment_link", "link_sent")],
)
async def test_a_repeated_client_action_is_done_once(
    monkeypatch: pytest.MonkeyPatch, kind: str, status: str
) -> None:
    tool = _Tool(kind)
    done: list[dict[str, Any]] = []

    async def in_call_tool(_session: Any, *, agent_id: uuid.UUID, name: str) -> _Tool:
        return tool

    async def execute_action(_session: Any, **kwargs: Any) -> ExecutionResult:
        done.append(kwargs["received"])
        return ExecutionResult(ok=True, payload={"ref": f"r{len(done)}"}, status=status)

    monkeypatch.setattr(in_call, "in_call_tool", in_call_tool)
    monkeypatch.setattr(in_call, "execute_action", execute_action)
    call = CallFacts(call_ref=_ref(), caller_e164="+919876500001", direction="inbound")
    tenant, agent = uuid.uuid4(), uuid.uuid4()
    args = {"start": "2026-10-12T11:00", "amount": "500"}
    first = await in_call.run_in_call_action(
        tenant_id=tenant, agent_id=agent, name="act", args=args, call=call
    )
    # The backup model re-runs the turn: the same action, the same values, its own spacing.
    again = await in_call.run_in_call_action(
        tenant_id=tenant,
        agent_id=agent,
        name="act",
        args={"start": " 2026-10-12T11:00 ", "amount": "500"},
        call=call,
    )
    assert len(done) == 1
    assert first.body() == again.body() and first.status == status


async def test_the_per_call_message_cap_still_applies_to_new_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool = _Tool("whatsapp")

    async def in_call_tool(_session: Any, *, agent_id: uuid.UUID, name: str) -> _Tool:
        return tool

    async def execute_action(_session: Any, **kwargs: Any) -> ExecutionResult:
        return ExecutionResult(ok=True, payload={}, status="delivered")

    monkeypatch.setattr(in_call, "in_call_tool", in_call_tool)
    monkeypatch.setattr(in_call, "execute_action", execute_action)
    call = CallFacts(call_ref=_ref(), caller_e164="+919876500002", direction="inbound")
    tenant, agent = uuid.uuid4(), uuid.uuid4()
    statuses = [
        (
            await in_call.run_in_call_action(
                tenant_id=tenant, agent_id=agent, name="wa", args={"t": str(i)}, call=call
            )
        ).status
        for i in range(3)
    ]
    assert statuses == ["delivered", "delivered", "limit_reached"]


async def test_a_refusal_that_sent_nothing_does_not_spend_the_per_call_message_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: an attempt our own gate refused (the caller not yet asked, a template value
    missing) counts against `PER_CALL_LIMITS`, so the agent's proper try is answered
    `limit_reached`, whose sentence tells the caller a message was sent when none was."""
    tool = _Tool("whatsapp")
    outcomes = iter(
        [
            ExecutionResult(ok=False, payload={}, status="consent_not_asked"),
            ExecutionResult(ok=False, payload={}, status="missing_template_value"),
            ExecutionResult(ok=True, payload={}, status="delivered"),
            ExecutionResult(ok=False, payload={}, status="http_500"),
            ExecutionResult(ok=True, payload={}, status="delivered"),
        ]
    )

    async def in_call_tool(_session: Any, *, agent_id: uuid.UUID, name: str) -> _Tool:
        return tool

    async def execute_action(_session: Any, **kwargs: Any) -> ExecutionResult:
        return next(outcomes)

    monkeypatch.setattr(in_call, "in_call_tool", in_call_tool)
    monkeypatch.setattr(in_call, "execute_action", execute_action)
    call = CallFacts(call_ref=_ref(), caller_e164="+919876500003", direction="inbound")
    tenant, agent = uuid.uuid4(), uuid.uuid4()
    statuses = [
        (
            await in_call.run_in_call_action(
                tenant_id=tenant, agent_id=agent, name="wa", args={"t": str(i)}, call=call
            )
        ).status
        for i in range(5)
    ]
    # A vendor failure may still have reached the caller, so it keeps its place in the cap.
    assert statuses == [
        "consent_not_asked",
        "missing_template_value",
        "delivered",
        "http_500",
        "limit_reached",
    ]
