"""What Bolna cannot do to a live line itself, done where the documents allow (D-1097, D-1098).

Paths below are under `bolna-findings/snapshots/2026-12-02/pages/docs/` and, for the phone
companies, `own-loop-findings/2026-12-02/`, both read 2 Dec 2026.

**Ending a connected call.** Bolna stops only a call still queued or scheduled
(`api-reference/calls/stop_call.md`, `api-reference/agent/v2/stop.md`). A call it carries on our
own Plivo account is also a call Plivo will end for us: the execution names the phone company and
its own id for the call (`post-call/execution-payload.md`, "Telephony": `provider`,
`hosted_telephony`, `provider_call_id`), and Plivo's "Hang Up a Call" takes that id
(`plivo/voice_api_calls.md`). Exotel documents no request that ends a call on its own API; the one
mention is a `PUT .../Legs/{leg_sid}` with no path or id we hold
(`exotel/voice-v1_api-reference_status-callback.md`, "Behaviour notes"), so an Exotel call is
left to the phone. A number Bolna rents (`hosted_telephony` true) is on Bolna's carrier account,
which no key of ours reaches.

The id is read from the execution at the moment of the hang-up rather than kept: the reference
does not say when Bolna fills it, so a call that does not name it yet is refused in words the
owner can act on rather than guessed at.

**Holding a broken agent's line** (`agents/service.ForwardsLine`). Bolna documents no setting
that sends every call to a number straight to a phone: `inbound/agent.md` maps a number to an
agent, `inbound/ivr.md` routes to agents, and the transfer tool fires when the model calls it
(`tool-calling/transfer-calls.md`, "Tell the LLM when to trigger the transfer"). So the hold is
the agent itself told to hand every caller over at once, with Bolna's transfer tool pointed at the
owner's phone: a model that is what is broken may not do it, which is why the screens call this
best effort. Numbers on our own Plivo account are forwarded by the phone company instead
(`healer/carrier_forwards.py`), which does not depend on the agent at all.

**Answering Calevate's test numbers** (`campaigns/platform_line_answer.py`). The agent is written
from our composed document like every other, without the caller lookup: it asks us nothing,
because its calls are no client's, and it has no webhook for the same reason. It places no call,
so it has no placed version.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final

from calevate_shared.engine import AgentConfig, EngineAgentRef, HandoffSpec
from calevate_shared.engine_scope import named_handle, vendor_id
from calevate_shared.voice_session import CarrierName

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.engine.agent_lock import writing_agent
from apps.api.engine.capabilities import require_call_compliance_floor
from apps.api.engine.carriers import carrier
from apps.api.engine.vendor_http import EngineRejectedError

if TYPE_CHECKING:
    from apps.api.engine.bolna import BolnaEngine

log = get_logger(__name__)

#: Execution statuses Bolna's stop still reaches (`calls/stop_call.md`; the enum is
#: `api-reference/errors.md`, "Execution status enum").
_WAITING: Final = frozenset({"scheduled", "prepared", "queued", "rescheduled"})
#: A phone is ringing or connected.
_ON_THE_LINE: Final = frozenset({"initiated", "ringing", "in-progress"})
#: Phone companies whose own API ends a call on our account.
_ENDS_ON_OUR_ACCOUNT: Final[frozenset[CarrierName]] = frozenset({"plivo"})

#: What a held agent's transfer tool is told: the model reads it as when to call the tool.
FORWARD_TRIGGER: Final = "Straight after your greeting, whatever the caller says."

NOT_ENDABLE: Final = "call_not_endable"
NOT_ENDABLE_YET: Final = "call_not_endable_yet"


def _not_endable() -> ProblemError:
    return ProblemError.business_rule(
        NOT_ENDABLE, "This call can't be ended from here. Hang up on your phone."
    )


def _not_endable_yet() -> ProblemError:
    return ProblemError.business_rule(
        NOT_ENDABLE_YET,
        "This call can't be ended from here yet. Try again in a few seconds, or hang up "
        "on your phone.",
    )


def ends_calls_from(*, own_line: str | None) -> bool:
    """Whether a call rung from or to one of our numbers can be ended from the screen: the number
    is on our own carrier account at a phone company that ends calls for us (`own_line`, the
    carrier recorded for it), and we hold that account's keys. The number's own carrier and not
    the one Bolna is set to dial through, which may have changed since it was rented.
    `hang_up_call` checks the call itself."""
    if own_line not in _ENDS_ON_OUR_ACCOUNT:
        return False
    return carrier(own_line).ready()


def _line_of(payload: Mapping[str, Any]) -> tuple[CarrierName, str]:
    """The phone company carrying this call on our account, and its id for the call."""
    telephony = payload.get("telephony_data")
    telephony = telephony if isinstance(telephony, dict) else {}
    provider = telephony.get("provider")
    # Only an explicit `false` is our own number: a field left out says nothing.
    if telephony.get("hosted_telephony") is not False or provider not in _ENDS_ON_OUR_ACCOUNT:
        raise _not_endable()
    call_id = telephony.get("provider_call_id")
    if not isinstance(call_id, str) or not call_id.strip():
        raise _not_endable_yet()
    return provider, call_id.strip()


async def hang_up_call(engine: BolnaEngine, handle: str) -> None:
    """End a call whatever its state: a waiting one by Bolna's stop, a ringing or connected one
    by the phone company, an ended one not at all."""
    raw = vendor_id(handle)
    route = "/executions/{id}"
    payload = await engine.request("GET", f"/executions/{raw}", route=route)
    if str(payload.get("status") or "").lower() in _WAITING:
        try:
            data = await engine.request("POST", f"/call/{raw}/stop", route="/call/{id}/stop")
            if str(data.get("status") or "").lower() == "stopped":
                return
        except EngineRejectedError as exc:
            if exc.vendor_status != 400:
                raise
        # Not stopped: it began to ring between the read and the stop, or Bolna refused the
        # stop for a reason its 400 ("unexpected error", `calls/stop_call.md`) does not name.
        payload = await engine.request("GET", f"/executions/{raw}", route=route)
        if str(payload.get("status") or "").lower() in _WAITING:
            # Still waiting, so it will still ring: never reported as ended.
            raise _not_endable_yet()
    if str(payload.get("status") or "").lower() not in _ON_THE_LINE:
        return
    provider, call_id = _line_of(payload)
    if not await carrier(provider).hang_up(call_id):
        log.info("engine_call_already_over", extra={"engine": engine.name, "call_id": raw})


async def forward_line(
    engine: BolnaEngine,
    ref: EngineAgentRef,
    *,
    phone_e164: str,
    line: str,
    opening_line: str,
    system_prompt: str,
) -> None:
    """The answering version told to hand every caller to `phone_e164` at once. Only that version:
    the one placed calls run on is left alone, and a held agent's campaigns are paused anyway.

    Its other tools are kept, because the publish that lifts the hold reads them back from this
    document (`BolnaEngine._write`): left out here, the client's actions would not come back. The
    publish drops every transfer tool it did not make from `cfg.handoff`, so the hold's goes with
    it, and the words are rewritten from our record."""
    from apps.api.engine.bolna import (
        HANDOFF_TOOL_NAME,
        _with_tools,
        handoff_tool,
        held_tools,
        wire_text,
    )

    raw = vendor_id(ref)
    definition, request = handoff_tool(
        HandoffSpec(destination_e164=phone_e164, trigger=FORWARD_TRIGGER, spoken_line=line)
    )
    async with writing_agent("bolna", raw):
        live = await engine.read_agent(raw)
        held = held_tools(live) or {"tools": [], "tools_params": {}}
        kept = [t for t in held.get("tools") or [] if t.get("key") != "transfer_call"]
        names = {t.get("name") for t in kept}
        params = {k: v for k, v in (held.get("tools_params") or {}).items() if k in names}
        body = _with_tools(
            live,
            {"tools": [*kept, definition], "tools_params": {**params, HANDOFF_TOOL_NAME: request}},
        )
        body["agent_config"]["agent_welcome_message"] = wire_text(opening_line.strip())
        body["agent_prompts"] = {"task_1": {"system_prompt": wire_text(system_prompt)}}
        await engine._put("PUT", f"/v2/agent/{raw}", route="/v2/agent/{id}", body=body)
    log.info("engine_line_forwarded_by_agent", extra={"engine": engine.name})


async def converge_line_answerer(engine: BolnaEngine, cfg: AgentConfig) -> str:
    """Make or rewrite the agent that answers Calevate's test numbers; its handle."""
    from apps.api.engine.bolna import _bad_response, _text, name_tag

    body = engine._agent_body(cfg, placed=False, voice=await engine._agent_voice(cfg), tools=None)
    require_call_compliance_floor(
        engine=engine, prompt_on_the_wire=body["agent_prompts"]["task_1"]["system_prompt"]
    )
    body["agent_config"].pop("ingest_source_config", None)
    async with writing_agent("bolna", name_tag(cfg)):
        raw = await engine._find_agent(cfg)
        if raw is not None:
            async with writing_agent("bolna", raw):
                await engine._put("PUT", f"/v2/agent/{raw}", route="/v2/agent/{id}", body=body)
            return named_handle("bolna", raw)
        created = await engine._put("POST", "/v2/agent", route="/v2/agent", body=body)
        raw = _text(created.get("agent_id"))
        if raw is None:
            raise _bad_response("The voice platform did not return an agent id.")
        log.info("engine_line_answerer_created", extra={"engine": engine.name})
        return named_handle("bolna", raw)


__all__ = [
    "FORWARD_TRIGGER",
    "NOT_ENDABLE",
    "NOT_ENDABLE_YET",
    "converge_line_answerer",
    "ends_calls_from",
    "forward_line",
    "hang_up_call",
]
