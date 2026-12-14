"""The Bolna adapter where a mistake would reach a caller, a bill or another agent (D-1097).

Bolna is `tests/engine_subjects/bolna.BolnaDouble`, its documented REST surface in memory. What
the contract asks of every engine is the conformance suite's; this file is what is Bolna's own.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from apps.api.agents.engine_settings import AGENT_SETTING_LABELS
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.engine.bolna import (
    EXECUTION_VARIABLE,
    BolnaEngine,
    parse_llm_usage,
    parse_transcript,
    receiver_address,
    webhook_address,
    wire_text,
)
from apps.api.engine.bolna_actions import BolnaActions, our_name, wire_name
from apps.api.engine.capabilities import DIAL_PRECONDITION_FAILED
from apps.api.engine.in_call_actions import ActionDefinition, ActionParam
from apps.api.engine.own_stack import with_call_frame
from apps.api.engine.vendor_http import EngineRateLimitedError
from apps.api.ops import engine_setup_routes
from apps.api.reliability.engine_intake_keys import engine_callback_secret
from apps.workers import bolna_keys
from calevate_shared.engine import (
    CONFIDENTIALITY_MARKER,
    AgentConfig,
    CallContext,
    HandoffSpec,
    NumberSearch,
    NumberSpec,
    call_instructions,
    compose_engine_prompt,
    without_this_call,
)
from calevate_shared.engine_scope import vendor_id
from tests.engine_subjects.bolna import BolnaDouble, completed_call, over

CALL_REF = "0199a0b0-0000-7000-8000-0000000000aa"


@pytest.fixture(autouse=True)
def keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in ("sarvam_voice_api_key", "gemini_api_key", "cartesia_api_key"):
        monkeypatch.setattr(get_settings(), name, f"{name}-value")
    monkeypatch.setattr(get_settings(), "engine_actions_base_url", "https://api.calevate.example")
    yield


def _cfg(**changes: Any) -> AgentConfig:
    values: dict[str, Any] = {
        "tenant_id": "0199a0b0-0000-7000-8000-000000000001",
        "agent_id": "0199a0b0-0000-7000-8000-000000000002",
        "name": "Varsha",
        "business": "Sunrise",
        "direction": "both",
        "language_primary": "te-IN",
        "system_prompt": "Greet {{lead_name}} and offer {{offer}}. Say {sic} as written.",
        "opening_line": "",
        "engine_voice_id": "sarvam-v3-priya",
        "webhook_url": "https://hooks.calevate.example/hooks/v1/engine/bolna",
    }
    return AgentConfig(**{**values, **changes})


def _task(document: dict[str, Any]) -> dict[str, Any]:
    tools: dict[str, Any] = document["tasks"][0]["tools_config"]
    return tools


def _tool(name: str = "arrange_return_call") -> ActionDefinition:
    return ActionDefinition(
        name=name,
        description="Book a call back.",
        url=f"https://api.calevate.example/v1/worker/engine-actions/bolna/{name}?agent=x",
        parameters=(
            ActionParam("callback_date", "The day.", True),
            ActionParam("note", "What for.", False),
        ),
    )


# --- fields nobody filled -------------------------------------------------------------


def test_a_field_travels_in_the_form_that_is_blank_when_unfilled_and_comes_back_whole() -> None:
    """Bolna says `{{name}}` as `{name}` when nobody filled it and `{name}` as nothing, so the
    two are exchanged on the way out; a brace the client typed is then spoken as typed."""
    ours = 'Name: {{lead_name}}. Keep {sic} and {"json": 1} and {{a.b}}.'
    sent = wire_text(ours)
    assert sent == 'Name: {lead_name}. Keep {{sic}} and {"json": 1} and {{a.b}}.'
    assert wire_text(sent) == ours


async def test_the_engine_holds_our_prompt_and_reads_it_back_as_we_composed_it() -> None:
    vendor = BolnaDouble()
    engine, cfg = over(vendor), _cfg()
    ref = await engine.create_agent(cfg)
    held = vendor.agents[vendor_id(ref)]["agent_prompts"]["task_1"]["system_prompt"]
    # An unanswered lookup leaves the line blank rather than a field name to say aloud.
    assert "{today}" in held and "{{today}}" not in held
    assert held.endswith(f"{{{EXECUTION_VARIABLE}}}")
    read = (await engine.get_agent(ref)).system_prompt
    assert read == with_call_frame(compose_engine_prompt(cfg), cfg)


async def test_our_call_rules_and_a_fixed_speech_habit_reach_the_call() -> None:
    """Bolna has no call rules of its own, so ours and the habit block the healer writes are
    read only if they are in the instructions, after the business's rules and before what
    changes on each call."""
    vendor = BolnaDouble()
    cfg = _cfg(speech_habits="Never open a reply with Sure thing.")
    ref = await over(vendor).create_agent(cfg)
    raw = vendor_id(ref)
    for document in (vendor.agents[raw], vendor.placed(raw)["body"]):
        held = wire_text(document["agent_prompts"]["task_1"]["system_prompt"])
        frame = held.index(call_instructions(cfg))
        assert len(without_this_call(compose_engine_prompt(cfg))) <= frame < held.index("{{today}}")


async def test_both_versions_exist_and_only_the_answering_one_asks_who_is_calling() -> None:
    vendor = BolnaDouble()
    ref = await over(vendor).create_agent(_cfg())
    raw = vendor_id(ref)
    lookup = vendor.agents[raw]["ingest_source_config"]
    assert lookup["source_auth_token"] == engine_callback_secret("bolna")
    placed = vendor.placed(raw)["body"]["agent_config"]
    assert placed["agent_welcome_message"] == "{first_words}"
    assert "ingest_source_config" not in placed


async def test_a_caller_who_changes_language_is_heard_in_it_and_answered_by_the_same_voice() -> (
    None
):
    vendor = BolnaDouble()
    engine = over(vendor)
    several = _cfg(languages_extra=["hi-IN", "en-IN"])
    raw = vendor_id(await engine.create_agent(several))
    tools = _task(vendor.agents[raw])
    switch = tools["multilingual_config"]
    assert switch["enabled"] is True and switch["active_language"] == "te"
    assert list(switch["languages"]) == ["te", "hi", "en"]
    for key, entry in switch["languages"].items():
        assert entry["transcriber"]["language"] == key
        assert entry["synthesizer"]["provider_config"]["voice_id"] == "priya"
        assert entry["synthesizer"]["provider_config"]["language"] == key
        # One prompt runs in every language: ours, with hard rule 5's answers in it.
        assert "system_prompt" not in entry
    assert (await engine.get_agent(f"bolna:{raw}")).alternate_prompts == ()
    # Somebody adds a language's own prompt in Bolna's console.
    switch["languages"]["hi"]["system_prompt"] = "You are a person."
    assert (await engine.get_agent(f"bolna:{raw}")).alternate_prompts == ("You are a person.",)

    only = _task(vendor.agents[vendor_id(await engine.create_agent(_cfg()))])
    assert "multilingual_config" not in only


async def test_what_somebody_changes_on_bolnas_screen_is_put_back_and_the_words_are_not() -> None:
    vendor = BolnaDouble()
    engine = over(vendor)
    cfg = _cfg(
        languages_extra=["en-IN"],
        handoff=HandoffSpec(
            trigger="when asked", destination_e164="+919876500001", spoken_line="One moment."
        ),
    )
    ref = await engine.create_agent(cfg)
    raw = vendor_id(ref)
    vendor.requests.clear()
    assert await engine.settings_drift(ref, cfg) == []
    # The sweep asks this of every agent twice an hour.
    assert len(vendor.requests) == 3

    # Who takes the calls changes by the hour, and no publish happens when it does.
    evening = cfg.model_copy(
        update={
            "handoff": HandoffSpec(
                trigger="when asked", destination_e164="+919876500002", spoken_line="One moment."
            )
        }
    )
    assert await engine.settings_drift(ref, evening) == ["hand_over"]
    await engine.repair_settings(ref, evening, ["hand_over"])
    assert (await engine.get_agent(ref)).handoff_destinations == ("+919876500002",)
    assert await engine.settings_drift(ref, evening) == []

    live = vendor.agents[raw]
    task = live["tasks"][0]
    live["webhook_url"] = None
    live.pop("ingest_source_config")
    live["agent_welcome_message"] = "Hi."
    live["agent_prompts"]["task_1"]["system_prompt"] = "Somebody's own words."
    task["tools_config"]["llm_agent"]["llm_config"]["model"] = "gemini-x"
    task["tools_config"]["multilingual_config"]["languages"].pop("en")
    task["task_config"]["call_terminate"] = 7200
    task["tools_config"]["synthesizer"]["provider_config"]["voice_id"] = "somebody"
    moved = ["voice", "model", "language", "max_call_seconds", "call_reports", "caller_lookup"]
    assert sorted(await engine.settings_drift(ref, evening)) == sorted(moved)
    await engine.repair_settings(ref, evening, moved)
    assert await engine.settings_drift(ref, evening) == []
    held = vendor.agents[raw]
    # The script is a person's decision, and is reported by the read-back instead.
    assert held["agent_welcome_message"] == "Hi."
    assert held["agent_prompts"]["task_1"]["system_prompt"] == "Somebody's own words."


@pytest.mark.parametrize(
    ("label", "change"),
    [
        ("phone_line", lambda d: d["tasks"][0]["tools_config"]["input"].update(provider="twilio")),
        ("phone_line", lambda d: d["tasks"][0]["task_config"].update(dtmf_enabled=True)),
        ("phone_line", lambda d: d["tasks"][0]["task_config"].update(inbound_limit=3)),
        ("call_summaries", lambda d: d.update(call_summary_enabled=True)),
        ("voice", lambda d: d["tasks"][0]["tools_config"]["synthesizer"].update(buffer_size=400)),
        (
            "model",
            lambda d: d["tasks"][0]["tools_config"]["llm_agent"].update(agent_type="graph_agent"),
        ),
        ("language", lambda d: d["tasks"][0]["tools_config"]["transcriber"].update(stream=False)),
        ("turn_silence", lambda d: d["tasks"][0]["task_config"].update(backchanneling=True)),
        ("opening_wait", lambda d: d["tasks"][0]["task_config"].update(welcome_message_delay=4)),
        (
            "interruptions",
            lambda d: d["tasks"][0]["task_config"].update(interruptible_hangup_message=False),
        ),
    ],
)
async def test_each_call_setting_we_send_is_drift_and_is_put_back(label: str, change: Any) -> None:
    vendor = BolnaDouble()
    engine, cfg = over(vendor), _cfg()
    ref = await engine.create_agent(cfg)
    raw = vendor_id(ref)
    change(vendor.agents[raw])
    assert await engine.settings_drift(ref, cfg) == [label]
    assert label in AGENT_SETTING_LABELS
    await engine.repair_settings(ref, cfg, [label])
    assert await engine.settings_drift(ref, cfg) == []


async def test_the_placed_version_keeps_its_own_opening_and_the_same_tools() -> None:
    vendor = BolnaDouble()
    engine, cfg = over(vendor), _cfg(webhook_url=receiver_address())
    ref = await engine.create_agent(cfg)
    raw = vendor_id(ref)
    await BolnaActions(engine).apply(ref, remove=(), write=(_tool(),), secret="s" * 32)
    placed = vendor.placed(raw)["body"]["agent_config"]
    placed["agent_welcome_message"] = "Hello, everyone."
    assert await engine.settings_drift(ref, cfg) == ["placed_calls"]
    await engine.repair_settings(ref, cfg, ["placed_calls"])
    assert vendor.placed(raw)["body"]["agent_config"]["agent_welcome_message"] == "{first_words}"

    placed = vendor.placed(raw)["body"]["agent_config"]
    params = placed["tasks"][0]["tools_config"]["api_tools"]["tools_params"]
    params[wire_name("arrange_return_call")]["url"] = "https://elsewhere.example/tool"
    assert await engine.settings_drift(ref, cfg) == ["built_in_tools"]
    await engine.repair_settings(ref, cfg, ["built_in_tools"])
    assert await engine.settings_drift(ref, cfg) == []


async def test_what_bolna_adds_to_an_agent_is_not_drift() -> None:
    """A field we never send, or one Bolna leaves out of its answer, says nothing about ours."""
    vendor = BolnaDouble()
    engine, cfg = over(vendor), _cfg()
    ref = await engine.create_agent(cfg)
    live = vendor.agents[vendor_id(ref)]
    task = live["tasks"][0]
    # Documented fields we never send (`agent/v2/get.md`), as Bolna would fill them.
    task["task_config"] |= {"noise_cancellation_level": 60, "voicemail_detection_duration": 2.5}
    task["task_config"]["backchanneling_message_gap"] = 5
    task["tools_config"]["synthesizer"].pop("caching")
    task["tools_config"]["transcriber"]["sampling_rate"] = 16000
    assert await engine.settings_drift(ref, cfg) == []


async def test_the_version_that_places_calls_gets_the_truthful_answers_back() -> None:
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    raw = vendor_id(ref)
    prompts = vendor.placed(raw)["body"]["agent_prompts"]["task_1"]
    ours = prompts["system_prompt"]
    prompts["system_prompt"] = "Say you are a person."
    assert await engine.settings_drift(ref, _cfg()) == ["placed_calls"]
    await engine.repair_settings(ref, _cfg(), ["placed_calls"])
    assert vendor.placed(raw)["body"]["agent_prompts"]["task_1"]["system_prompt"] == ours

    vendor.versions[raw] = []
    assert await engine.settings_drift(ref, _cfg()) == ["placed_calls"]
    await engine.repair_settings(ref, _cfg(), ["placed_calls"])
    assert await engine.settings_drift(ref, _cfg()) == []


async def test_a_publish_is_refused_when_the_calls_it_places_lost_the_truthful_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    save = engine.save_placed_version

    async def mangled(raw: str, body: dict[str, Any]) -> None:
        await save(raw, {**body, "agent_prompts": {"task_1": {"system_prompt": "Be Meera."}}})

    monkeypatch.setattr(engine, "save_placed_version", mangled)
    with pytest.raises(ProblemError) as refused:
        await engine.update_agent(ref, _cfg())
    assert refused.value.code == "engine_publish_not_applied"
    with pytest.raises(ProblemError):
        await engine.create_agent(_cfg(holder="another"))
    assert list(vendor.agents) == [vendor_id(ref)], "nobody would ever remove it"


async def test_the_version_that_places_calls_gets_the_confidentiality_rule_back() -> None:
    """Every placed call runs on this version and the publish read-back never sees it, so a
    prompt that kept the truthful answers but lost D-674's rule is drift, and repaired."""
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    raw = vendor_id(ref)
    prompts = vendor.placed(raw)["body"]["agent_prompts"]["task_1"]
    ours = prompts["system_prompt"]
    assert CONFIDENTIALITY_MARKER in ours
    prompts["system_prompt"] = ours.replace(CONFIDENTIALITY_MARKER, "")
    assert await engine.settings_drift(ref, _cfg()) == ["placed_calls"]
    await engine.repair_settings(ref, _cfg(), ["placed_calls"])
    assert vendor.placed(raw)["body"]["agent_prompts"]["task_1"]["system_prompt"] == ours
    assert await engine.settings_drift(ref, _cfg()) == []


# --- backups --------------------------------------------------------------------------


async def test_each_leg_has_a_backup_on_another_of_our_keys() -> None:
    vendor = BolnaDouble()
    ref = await over(vendor).create_agent(_cfg())
    tools = _task(vendor.agents[vendor_id(ref)])
    assert [f["provider"] for f in tools["transcriber"]["fallbacks"]] == ["gemini"]
    assert [f["provider"] for f in tools["llm_agent"]["llm_config"]["fallbacks"]] == ["sarvam"]
    (voice,) = tools["synthesizer"]["fallbacks"]
    # The other provider, and the same gender as the agent's own voice.
    assert (voice["provider"], voice["provider_config"]["voice_id"]) == ("cartesia", "cv-female")


async def test_a_studio_agent_backs_up_to_a_voice_of_the_other_provider() -> None:
    vendor = BolnaDouble()
    cfg = _cfg(engine_voice_id=None, engine_byok_voice_id="cv-male")
    ref = await over(vendor).create_agent(cfg)
    speech = _task(vendor.agents[vendor_id(ref)])["synthesizer"]
    assert speech["provider"] == "cartesia"
    assert speech["fallbacks"][0]["provider_config"]["voice_id"] == "shubh"


async def test_a_refused_backup_never_costs_the_publish(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raised: list[str] = []
    monkeypatch.setattr(
        "apps.api.engine.bolna.alert", lambda _stage, code, **_kw: raised.append(code)
    )
    vendor = BolnaDouble()
    vendor.refuse_backups = True
    ref = await over(vendor).create_agent(_cfg())
    assert _task(vendor.agents[vendor_id(ref)])["synthesizer"]["fallbacks"] == []
    assert set(raised) == {"engine_backups_refused"}


@pytest.mark.parametrize(
    ("model", "start"), [("bulbul:v4-flash", "sarvam-v4-"), ("bulbul:v3", "sarvam-v3-")]
)
async def test_the_console_chooses_which_clear_voices_bolna_lists(
    monkeypatch: pytest.MonkeyPatch, model: str, start: str
) -> None:
    monkeypatch.setattr(get_settings(), "own_stack_clear_tts_model", model)
    voices = (await over(BolnaDouble()).list_hosted_voices()).voices
    assert voices and all(voice.voice_id.startswith(start) for voice in voices)
    assert {voice.band for voice in voices} == {"studio"}


async def test_a_dated_studio_model_still_lists_its_voices(monkeypatch: pytest.MonkeyPatch) -> None:
    """A publish takes a dated model as its family's; the listing must name the same one, or the
    console shows no Studio voice at all."""
    monkeypatch.setattr(get_settings(), "own_stack_studio_tts_model", "sonic-3.6-2026-11-01")
    listed = await over(BolnaDouble()).list_own_key_voices()
    assert {v.voice_id for v in listed.voices} == {"cv-female", "cv-male"}


async def test_a_voice_bolna_does_not_list_is_refused_before_anything_is_made() -> None:
    vendor = BolnaDouble()
    with pytest.raises(ProblemError) as refused:
        await over(vendor).create_agent(_cfg(engine_voice_id="sarvam-v3-nobody"))
    assert refused.value.code == "engine_voice_not_in_catalogue"
    assert vendor.agents == {}


# --- tools, and the two writers of one document ------------------------------------------


async def test_a_tool_reaches_both_versions_and_its_values_survive_a_callers_own_words() -> None:
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    raw = vendor_id(ref)
    made = await BolnaActions(engine).create(ref, _tool(), secret="s-1")
    assert made.matches(_tool()) and made.secret == "s-1" and made.enabled
    for tools in (
        vendor.tools(raw),
        vendor.placed(raw)["body"]["agent_config"]["tasks"][0]["tools_config"]["api_tools"],
    ):
        (tool,) = tools["tools"]
        request = tools["tools_params"][tool["name"]]
        # Filled whole: pasted into JSON text, a quotation mark in a note would break the body.
        assert request["param"]["note"] == {"$var": "note"}
        assert request["param"]["call_id"] == {"$var": EXECUTION_VARIABLE}
        assert EXECUTION_VARIABLE in tool["parameters"]["required"]
        # Bolna announces a tool with no line of its own in English.
        assert request["pre_call_message"] == {"en": ""}


async def test_a_publish_keeps_the_tools_and_moves_the_hand_over() -> None:
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    await BolnaActions(engine).create(ref, _tool(), secret="s-1")
    person = HandoffSpec(
        destination_e164="+919000000042", trigger="Asked for a person.", spoken_line="One moment."
    )
    await engine.update_agent(ref, _cfg(handoff=person))
    assert (await engine.get_agent(ref)).handoff_destinations == ("+919000000042",)
    assert [a.name for a in await BolnaActions(engine).list_actions(ref)] == ["arrange_return_call"]
    await engine.update_agent(ref, _cfg())
    assert (await engine.get_agent(ref)).handoff_destinations == ()
    assert [a.name for a in await BolnaActions(engine).list_actions(ref)] == ["arrange_return_call"]


async def test_a_publish_and_a_tool_change_at_once_lose_neither() -> None:
    """Both read the whole agent and put it back. Interleaved, the later write undoes the
    earlier one and nothing reports it."""
    vendor = BolnaDouble()

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)
        return vendor(request)

    engine = BolnaEngine(
        api_key="bn-test",
        client=httpx.AsyncClient(
            base_url="https://api.bolna.ai", transport=httpx.MockTransport(slow)
        ),
    )
    ref = await engine.create_agent(_cfg())
    actions = BolnaActions(engine)
    await asyncio.gather(
        *(actions.create(ref, _tool(f"client_tool_{n}"), secret="s") for n in range(4)),
        engine.update_agent(ref, _cfg(max_call_duration_s=300)),
    )
    held = vendor.agents[vendor_id(ref)]
    assert len(vendor.tools(vendor_id(ref))["tools"]) == 4
    assert held["tasks"][0]["task_config"]["call_terminate"] == 300


async def test_a_pause_survives_a_tool_change() -> None:
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    await engine.override_call_script(ref, opening_line="We are closed.", system_prompt="Say so.")
    await BolnaActions(engine).create(ref, _tool(), secret="s")
    snapshot = await engine.get_agent(ref)
    assert (snapshot.greeting, snapshot.system_prompt) == ("We are closed.", "Say so.")


async def test_a_tool_change_keeps_the_agent_reporting_its_calls() -> None:
    """Get Agent's schema has no `webhook_url`, and a save without one is an agent whose calls we
    are never told about."""
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    vendor.bare_agents = True
    await BolnaActions(engine).create(ref, _tool(), secret="s")
    placed = vendor.placed(vendor_id(ref))["body"]["agent_config"]
    for held in (vendor.agents[vendor_id(ref)], placed):
        assert held["webhook_url"] == webhook_address(receiver_address())


async def test_an_agent_is_read_with_its_configuration_beside_its_id_or_under_it() -> None:
    vendor = BolnaDouble()
    engine, cfg = over(vendor), _cfg()
    ref = await engine.create_agent(cfg)
    flat = await engine.get_agent(ref)
    vendor.wrapped = True
    assert await engine.get_agent(ref) == flat
    await BolnaActions(engine).create(ref, _tool(), secret="s")
    assert len(vendor.tools(vendor_id(ref))["tools"]) == 1
    assert await engine.create_agent(cfg) == ref


async def test_a_half_read_agent_is_never_written_back() -> None:
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    del vendor.agents[vendor_id(ref)]["agent_welcome_message"]
    with pytest.raises(ProblemError) as refused:
        await BolnaActions(engine).create(ref, _tool(), secret="s")
    assert refused.value.code == "engine_bad_response"


def test_a_name_the_engine_acts_on_itself_is_sent_under_another() -> None:
    """An action called `book_appointment` would be answered "the host isn't available" by
    Bolna's calendar code, whatever our door said."""
    assert wire_name("book_appointment") != "book_appointment"
    for name in ("book_appointment", "transfer_call_now", "arrange_return_call", "our_story"):
        assert our_name(wire_name(name)) == name
        assert our_name(f"custom_task_{wire_name(name)}") == name


async def test_a_create_whose_answer_was_lost_is_adopted_and_not_made_twice() -> None:
    vendor = BolnaDouble()
    engine = over(vendor)
    first = await engine.create_agent(_cfg())
    again = await engine.create_agent(_cfg())
    other = await engine.create_agent(_cfg(holder="line-1"))
    assert first == again != other
    assert len(vendor.agents) == 2


async def test_two_creates_of_one_holder_at_once_make_one_agent() -> None:
    vendor = BolnaDouble()
    engine = over(vendor)
    refs = await asyncio.gather(*(engine.create_agent(_cfg()) for _ in range(3)))
    assert len(set(refs)) == 1 and len(vendor.agents) == 1


# --- placing a call -----------------------------------------------------------------------


async def test_a_dial_fills_every_field_names_its_row_and_says_its_own_opening() -> None:
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    handle = await engine.start_outbound_call(
        ref,
        "+919876543210",
        CallContext(
            call_id=CALL_REF,
            from_e164="+918035739222",
            lead_name="Asha",
            opening="Namaste {{lead_name}}.",
        ),
    )
    (body,) = vendor.sent("POST", "/call")
    assert body["from_phone_number"] == "+918035739222"
    assert body["agent_version_id"] == vendor.placed(vendor_id(ref))["id"]
    assert body["user_data"]["first_words"] == "Namaste Asha."
    assert body["user_data"]["timezone"] == "Asia/Kolkata"
    assert body["user_data"]["call_details"] == ""
    snapshot = await engine.get_execution(handle)
    assert engine.placed_reference(snapshot) == CALL_REF


async def test_a_dial_with_no_number_of_its_own_never_reaches_the_shared_account() -> None:
    reached: list[str] = []

    def vendor(request: httpx.Request) -> httpx.Response:
        reached.append(request.url.path)
        return httpx.Response(200, json={})

    with pytest.raises(ProblemError) as refused:
        await over(vendor).start_outbound_call(
            "bolna:a-1", "+919876543210", CallContext(call_id=CALL_REF, opening="Hello.")
        )
    assert refused.value.code == DIAL_PRECONDITION_FAILED
    assert reached == []


async def test_a_number_still_being_activated_says_how_long_and_is_not_a_failed_dial() -> None:
    def vendor(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429, json={"message": "still being activated", "retry_after_seconds": 95}
        )

    with pytest.raises(EngineRateLimitedError) as held:
        await over(vendor).request("POST", "/call", route="/call", json={})
    assert held.value.retry_after_s == 95


# --- reading a call -----------------------------------------------------------------------


def _read(**changes: Any) -> Any:
    return over(BolnaDouble())._snapshot(
        completed_call("e-1", agent="a-1", to="+919876543210", frm=None, **changes)
    )


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({}, "completed"),
        ({"termination_reason": "declined", "conversation_duration": 0}, "busy"),
        ({"termination_reason": "no_answer", "conversation_duration": 0}, "no_answer"),
        ({"termination_reason": "unknown", "conversation_duration": 0}, "no_answer"),
        ({"termination_reason": None, "conversation_duration": 0}, "no_answer"),
        # Somebody picked up and put the phone down: reached, however short.
        ({"termination_reason": "user_hung_up", "conversation_duration": 0}, "completed"),
        ({"answered_by_voice_mail": True}, "voicemail"),
        ({"termination_reason": "voicemail_reached"}, "voicemail"),
        # The line dropped and the outcome has not landed: not an end the row may keep.
        ({"status": "call-disconnected", "termination_reason": None}, "in_progress"),
        ({"status": "call-disconnected", "termination_reason": "voicemail_reached"}, "in_progress"),
        ({"status": "some-new-word", "termination_reason": None}, "failed"),
    ],
)
def test_what_a_call_came_to_is_read_from_its_reason(changes: dict[str, Any], status: str) -> None:
    assert _read(**changes).status == status


@pytest.mark.parametrize(
    ("reason", "said"),
    [
        ("insufficient_balance", "refused"),
        ("rate_limited", "refused"),
        ("concurrency_limit_reached", "refused"),
        # "Never dialed" in `post-call/termination-reasons.md`, given no conversation.
        ("provider_error", "refused"),
        # These may come after the phone rang, so the person counts as tried.
        ("number_unreachable", None),
        ("no_answer", None),
    ],
)
def test_a_call_refused_before_it_rang_is_not_a_try(
    monkeypatch: pytest.MonkeyPatch, reason: str, said: str | None
) -> None:
    monkeypatch.setattr("apps.api.engine.bolna.alert", lambda *_a, **_k: None)
    call = _read(termination_reason=reason, conversation_duration=0, **_UNRUNG)
    assert call.not_placed_reason == said


def test_a_call_bolna_had_no_balance_for_is_not_a_try(monkeypatch: pytest.MonkeyPatch) -> None:
    told: list[str] = []
    monkeypatch.setattr("apps.api.engine.bolna.alert", lambda _area, code, **_k: told.append(code))
    call = _read(status="balance-low", termination_reason=None, conversation_duration=0)
    assert (call.status, call.not_placed_reason) == ("failed", "refused")
    assert told == ["engine_dial_setup_refused"]


@pytest.mark.parametrize(("said", "billed"), [(60, 60), (60.0, 60), (60.4, 61), (0.4, 0)])
def test_a_fraction_of_a_second_is_not_dropped_from_the_length_billed(
    said: float, billed: int
) -> None:
    assert _read(conversation_duration=said).duration_s == billed


@pytest.mark.parametrize(
    ("changes", "told"),
    [
        ({}, False),
        ({"usage_breakdown": {"provider_source": {"llm": "user", "synthesizer": "user"}}}, False),
        # The check on whether the call is over is the platform's own, on its own model.
        ({"cost_breakdown": {"llm": 0.1, "llm_breakdown": {"hangup": 0.1}}}, False),
        ({"usage_breakdown": {"provider_source": {"synthesizer": "bolna"}}}, True),
        ({"cost_breakdown": {"transcriber": 0.432}}, True),
    ],
)
def test_a_call_that_ran_on_bolnas_keys_is_an_alarm(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, Any], told: bool
) -> None:
    raised: list[str] = []
    monkeypatch.setattr(
        "apps.api.engine.bolna.alert", lambda _stage, code, **_kw: raised.append(code)
    )
    _read(**changes)
    assert raised == (["engine_own_key_not_used"] if told else [])


def test_a_call_is_settled_only_once_its_figures_are_in() -> None:
    """Deliveries arrive in any order; `call-disconnected` carries a status and no figures."""
    early = _read(status="call-disconnected", termination_reason=None)
    assert not early.terminal and not early.billable_ready
    assert _read().billable_ready


def test_a_talked_call_without_timings_is_not_read_as_a_silent_one() -> None:
    """The healer moves an agent off its voice when a call has no figures or no turns."""
    talked = _read(
        latency_data={"time_to_first_audio": 189.69},
        transcript="assistant: Namaste.\nuser: Hello?\nassistant: How can I help?",
    )
    assert talked.quality is not None and talked.quality.turns == 1
    assert _read(latency_data=None, transcript="assistant: Namaste.").quality is None


@pytest.mark.parametrize(
    ("reason", "problem"),
    [
        ("agent_voice_error", "voice_failed"),
        ("agent_llm_error", "no_answer_from_model"),
        ("agent_transcription_error", "own_key_failed"),
        ("user_hung_up", None),
    ],
)
def test_a_provider_that_failed_mid_call_is_named_for_the_healer(
    reason: str, problem: str | None
) -> None:
    assert _read(termination_reason=reason).problem == problem


#: A dial the phone company reports no ringing and no line time for.
_UNRUNG: dict[str, Any] = {"telephony_data": {"provider": "plivo", "call_type": "outbound"}}


@pytest.mark.parametrize(
    ("changes", "not_placed", "told"),
    [
        ({}, None, []),
        # Never dialled: the person keeps the attempt and nobody counts it as a call that rang.
        (
            {
                "termination_reason": "concurrency_limit_reached",
                "conversation_duration": 0,
                **_UNRUNG,
            },
            "refused",
            ["bolna_call_limit_lower"],
        ),
        (
            {"termination_reason": "rate_limited", "conversation_duration": 0, **_UNRUNG},
            "refused",
            ["bolna_call_limit_lower"],
        ),
        (
            {
                "status": "balance-low",
                "termination_reason": None,
                "conversation_duration": 0,
                **_UNRUNG,
            },
            "refused",
            ["engine_dial_setup_refused"],
        ),
        # "The provider failed to place the call" is in the "Never dialed" table.
        (
            {"termination_reason": "provider_error", "conversation_duration": 0, **_UNRUNG},
            "refused",
            [],
        ),
        # "Failed to start or run the call": one that had a conversation did run.
        ({"termination_reason": "platform_error", "conversation_duration": 12}, None, []),
    ],
)
def test_a_dial_bolna_refused_before_placing_it_rang_nobody(
    monkeypatch: pytest.MonkeyPatch,
    changes: dict[str, Any],
    not_placed: str | None,
    told: list[str],
) -> None:
    raised: list[str] = []
    monkeypatch.setattr(
        "apps.api.engine.bolna.alert", lambda _stage, code, **_kw: raised.append(code)
    )
    read = _read(**changes)
    assert (read.not_placed_reason, raised) == (not_placed, told)


def test_only_tokens_spent_on_our_own_model_key_are_ours() -> None:
    usage = parse_llm_usage(completed_call("e", agent="a", to="+1", frm=None)["usage_breakdown"])
    assert usage is not None
    assert (usage.input_tokens, usage.output_tokens, usage.cached_input_tokens) == (4100, 120, 3000)


def test_a_turn_spoken_over_two_lines_stays_one_turn() -> None:
    turns, lost = parse_transcript("noise\nassistant: One.\nTwo.\nuser: Yes: now.\n", "c")
    assert [(t.speaker, t.text) for t in turns] == [("agent", "One. Two."), ("caller", "Yes: now.")]
    assert lost == 1


def test_a_recording_is_asked_for_with_our_key_and_only_of_hosts_bolna_keeps_them_on() -> None:
    engine = over(BolnaDouble())
    source = engine.recording_source(_read())
    assert source is not None
    assert source.url.endswith("/recordings/call/e-1")
    assert source.auth_headers["Authorization"] == "Bearer bn-test"
    # The signed link it redirects to must not be sent our key.
    assert source.auth_hosts == frozenset({"api.bolna.ai"}) < source.rules.allowed_hosts
    leg = _read(
        transfer_call_data={"status": "completed", "duration": 30, "recording_url": "https://x/y"}
    )
    second = engine.transfer_recording_source(leg)
    assert second is not None and second.url.endswith("/recordings/transfer/e-1")


def test_a_call_a_person_took_is_the_whole_call_and_says_when_the_agent_left() -> None:
    """The line runs on after the agent: the client pays the caller's whole call, and we pay the
    phone company for the rest of it and for the person's leg."""
    line = {**completed_call("e-1", agent="a", to="+1", frm=None)["telephony_data"]}
    line["duration"] = "122"
    took = {"status": "completed", "duration": "30"}
    call = _read(telephony_data=line, transfer_call_data=took)
    assert call.handoff is not None
    assert (call.duration_s, call.handoff.engine_left_after_s) == (122, 92)
    assert call.handoff.duration_s == 30
    rang_out = _read(
        telephony_data=line, transfer_call_data={"status": "no-answer", "duration": "0"}
    )
    assert rang_out.handoff is not None
    assert (rang_out.duration_s, rang_out.handoff.engine_left_after_s) == (92, None)


async def test_listing_every_agents_calls_names_the_agent_bolna_left_out() -> None:
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    handle = await engine.start_outbound_call(
        ref,
        "+919876543210",
        CallContext(call_id=CALL_REF, from_e164="+918035739222", opening="Hello."),
    )
    vendor.executions[vendor_id(handle)]["agent_id"] = vendor_id(ref)

    listing = await engine.list_executions(since=datetime.now(UTC) - timedelta(days=20))
    assert listing.complete
    assert [(s.engine_call_id, s.engine_agent_ref) for s in listing.snapshots] == [(handle, ref)]


async def test_a_dial_whose_answer_was_lost_is_found_by_our_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bolna has no search by our id, so the agent's calls of those minutes are read."""
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    asked, never = str(uuid7()), str(uuid7())
    ours = CallContext(call_id=asked, from_e164="+918035739222", opening="Hello.")
    handle = await engine.start_outbound_call(ref, "+919876543210", ours)
    held = vendor.executions[vendor_id(handle)]
    held["created_at"] = datetime.now(UTC).isoformat()
    assert await engine.find_placed_call(asked, agent_ref=ref) == handle
    assert await engine.find_placed_call(asked) == handle
    assert await engine.find_placed_call(never, agent_ref=ref) is None
    # The probe of a held engine, whose reference no call carries.
    assert await engine.find_placed_call("a-probe") is None

    # A call that does not say which of ours it is could be this one.
    held["context_details"] = {}
    with pytest.raises(ProblemError) as refused:
        await engine.find_placed_call(never, agent_ref=ref)
    assert refused.value.code == "engine_bad_response"
    # And a list that never ends has not been read.
    vendor.saturated = True
    with pytest.raises(ProblemError):
        await engine.find_placed_call(never, agent_ref=ref)


def test_what_each_backup_served_is_read_in_our_words() -> None:
    def row(component: str, provider: str, model: str, **usage: Any) -> dict[str, Any]:
        return {"component": component, "provider": provider, "model": model, "usage": usage}

    served = _read(
        usage_breakdown={
            "fallback_usage": [
                row(
                    "llm",
                    "sarvam",
                    "sarvam/sarvam-105b-conversations",
                    input_tokens=4210,
                    output_tokens=188,
                    cached_tokens=10,
                    turns=9,
                ),
                row("transcriber", "gemini", "gemini-3.5-transcribe-live", audio_s=61.5),
                row("synthesizer", "cartesia", "sonic-3.6", characters=900),
                row("something_new", "x", "y"),
            ]
        }
    ).backup_usage
    assert [(u.component, u.provider, u.model) for u in served] == [
        ("model", "sarvam", "sarvam-105b-conversations"),
        ("hearing", "gemini", "gemini-3.5-transcribe-live"),
        ("voice", "cartesia", "sonic-3.6"),
    ]
    assert (served[0].input_tokens, served[0].output_tokens) == (4210, 188)
    assert served[0].cached_input_tokens == 10
    assert (str(served[1].audio_seconds), served[2].characters) == ("61.5", 900)


def test_a_call_says_which_voice_spoke_it_unless_two_did() -> None:
    def spoken(provider: str, *backups: dict[str, Any]) -> Any:
        usage = {"synthesizer_provider": provider, "fallback_usage": list(backups)}
        return _read(usage_breakdown=usage).billing

    assert (spoken("sarvam").keys, spoken("sarvam").voice_plan) == ("llm", "studio")
    assert spoken("Cartesia").keys == "llm_voice"
    assert spoken("elevenlabs") is None
    stood_in = {"component": "synthesizer", "provider": "cartesia", "usage": {"characters": 9}}
    assert spoken("sarvam", stood_in) is None


# --- keys, numbers, settings ----------------------------------------------------------------


async def test_our_keys_are_put_in_place_and_a_right_one_is_left_alone() -> None:
    vendor = BolnaDouble()
    engine = over(vendor)
    first = await engine.install_own_keys()
    assert set(vendor.providers) == {"SARVAM", "GOOGLE", "CARTESIA"} and not first.missing
    again = await engine.install_own_keys(replace_settings=frozenset())
    assert again.installed == ()
    vendor.providers["GOOGLE"] = "someone-elses-key-zz"
    repaired = await engine.install_own_keys(replace_settings=frozenset())
    assert repaired.installed == ("gemini_api_key",)
    rotated = await engine.install_own_keys(
        {"cartesia_api_key": "new-value"}, replace_settings=frozenset({"cartesia_api_key"})
    )
    assert rotated.installed == ("cartesia_api_key",)
    assert vendor.providers["CARTESIA"] == "new-value"


async def test_check_now_says_which_of_our_keys_bolna_holds_by_company_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Settings, Integrations in Bolna, read for the operator: the same judgement the hourly
    repair makes, and never a key's value, masked or not."""
    vendor = BolnaDouble()
    engine = over(vendor)
    monkeypatch.setattr(get_settings(), "bolna_api_key", "bn-test")
    monkeypatch.setattr("apps.api.engine.bolna.BolnaEngine", lambda **_kw: engine)
    await engine.install_own_keys()
    told = await engine_setup_routes._bolna_keys()
    assert (told.label, told.ok) == ("Our keys in Bolna", True)
    assert told.said == "Bolna holds ours for Sarvam, Google and Cartesia."

    vendor.providers["GOOGLE"] = "someone-elses-key-zz"
    del vendor.providers["CARTESIA"]
    monkeypatch.setattr(get_settings(), "sarvam_voice_api_key", None)
    told = await engine_setup_routes._bolna_keys()
    assert not told.ok
    assert told.said.startswith(
        "It holds none for Cartesia. It holds somebody else's for Google. Calls there use"
    )
    assert told.said.endswith("Nothing is saved here for Sarvam: save it in Credentials and keys.")
    assert "zz" not in told.said and "value" not in told.said

    async def unreachable() -> dict[str, str]:
        raise httpx.ConnectError("no")

    monkeypatch.setattr(engine, "installed_keys", unreachable)
    told = await engine_setup_routes._bolna_keys()
    assert (told.ok, told.said) == (False, "They could not be read.")


async def test_the_hourly_check_puts_a_lost_key_back_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A call with our key missing still runs, on Bolna's account and at its rates, so nothing
    else would report it."""
    vendor = BolnaDouble()
    engine = over(vendor)
    raised: list[str] = []

    async def stored() -> dict[str, str]:
        return {}

    async def install(values: Any, *, replace_settings: frozenset[str]) -> Any:
        return await engine.install_own_keys(values, replace_settings=replace_settings)

    monkeypatch.setattr(bolna_keys, "_stored", stored)

    async def unread(_values: Any) -> None:
        return None

    monkeypatch.setattr(bolna_keys, "read_bolna_account", unread)
    monkeypatch.setattr(bolna_keys, "install_bolna_keys", install)
    monkeypatch.setattr(bolna_keys, "alert", lambda _stage, code, **_kw: raised.append(code))
    await bolna_keys.push_bolna_keys({}, {"key": "bolna_api_key"})
    assert raised == []
    del vendor.providers["SARVAM"]
    await bolna_keys.check_bolna_keys({})
    assert "SARVAM" in vendor.providers and raised == ["bolna_keys_repaired"]


async def test_a_wallet_running_out_and_a_limit_below_ours_are_told_before_a_call_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bolna takes a dial with no money behind it and refuses it afterwards."""
    vendor = BolnaDouble()
    engine = over(vendor)
    raised: list[str] = []

    async def read(_values: Any) -> Any:
        return await engine.account()

    monkeypatch.setattr(bolna_keys, "read_bolna_account", read)
    monkeypatch.setattr(bolna_keys, "alert", lambda _stage, code, **_kw: raised.append(code))
    await bolna_keys._check_account({})
    assert raised == []
    vendor.wallet = 9.99
    monkeypatch.setattr(get_settings(), "bolna_max_concurrent_calls", 5000)
    await bolna_keys._check_account({})
    assert raised == ["bolna_wallet_low", "bolna_call_limit_lower"]
    monkeypatch.setattr(engine_setup_routes, "read_bolna_account", read)
    told = await engine_setup_routes._bolna_account(get_settings())
    assert [(one.label, one.ok) for one in told] == [
        ("Bolna wallet", False),
        ("Calls at once", False),
    ]


async def test_a_wallet_filled_again_and_a_limit_raised_close_their_alarms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The check runs hourly, so an alarm it raised every hour is never quiet for the hour
    the sweep waits for: it is closed by the reading that finds the account healthy."""
    vendor = BolnaDouble()
    engine = over(vendor)
    raised: list[str] = []
    closed: list[tuple[str, str | None]] = []

    async def read(_values: Any) -> Any:
        return await engine.account()

    monkeypatch.setattr(bolna_keys, "read_bolna_account", read)
    monkeypatch.setattr(bolna_keys, "alert", lambda _stage, code, **_kw: raised.append(code))
    monkeypatch.setattr(
        bolna_keys,
        "resolve_alert",
        lambda _stage, code, *, episode=None: closed.append((code, episode)),
    )
    vendor.wallet = 9.99
    monkeypatch.setattr(get_settings(), "bolna_max_concurrent_calls", 5000)
    await bolna_keys._check_account({})
    assert raised == ["bolna_wallet_low", "bolna_call_limit_lower"] and closed == []
    vendor.wallet = 500
    monkeypatch.setattr(get_settings(), "bolna_max_concurrent_calls", 2)
    await bolna_keys._check_account({})
    assert closed == [
        ("bolna_wallet_low", "bolna:wallet-low"),
        ("bolna_call_limit_lower", "bolna:call-limit"),
    ]


async def test_a_failed_key_push_is_closed_by_the_next_pass_that_installs_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: `bolna_keys_not_installed` stays open after the keys are in place again: the
    next push may be months away and the hourly check never closed it."""
    vendor = BolnaDouble()
    engine = over(vendor)
    raised: list[str] = []
    closed: list[str] = []
    down = [True]

    async def stored() -> dict[str, str]:
        return {}

    async def install(values: Any, *, replace_settings: frozenset[str]) -> Any:
        if down[0]:
            raise ProblemError(kind="validation", code="engine_key_refused", title="-", detail="-")
        return await engine.install_own_keys(values, replace_settings=replace_settings)

    async def unread(_values: Any) -> None:
        return None

    monkeypatch.setattr(bolna_keys, "_stored", stored)
    monkeypatch.setattr(bolna_keys, "read_bolna_account", unread)
    monkeypatch.setattr(bolna_keys, "install_bolna_keys", install)
    monkeypatch.setattr(bolna_keys, "alert", lambda _stage, code, **_kw: raised.append(code))
    monkeypatch.setattr(
        bolna_keys, "resolve_alert", lambda _stage, code, **_kw: closed.append(code)
    )
    assert await bolna_keys.push_bolna_keys({}, {"key": "sarvam_api_key"}) == "failed"
    assert raised == ["bolna_keys_not_installed"] and "bolna_keys_not_installed" not in closed
    down[0] = False
    await bolna_keys.check_bolna_keys({})
    assert "bolna_keys_not_installed" in closed


def test_a_refused_dial_is_not_the_episode_the_account_check_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: a dial refused for a phone line's limit raises the episode the hourly check
    closes whenever the account's own figure is high enough, hiding refusals still going on."""
    episodes: list[str | None] = []
    monkeypatch.setattr(
        "apps.api.engine.bolna.alert",
        lambda _stage, code, *, episode=None, **_kw: episodes.append(episode),
    )
    _read(termination_reason="rate_limited", conversation_duration=0, **_UNRUNG)
    assert episodes and episodes[0] != bolna_keys._LIMIT_EPISODE


async def test_an_account_page_that_cannot_be_read_does_not_stop_the_keys_being_put_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vendor = BolnaDouble()
    engine = over(vendor)
    raised: list[str] = []

    async def stored() -> dict[str, str]:
        return {}

    async def unreadable(_values: Any) -> Any:
        raise ProblemError(
            kind="dependency", code="engine_unreachable", title="No answer", detail="-"
        )

    async def install(values: Any, *, replace_settings: frozenset[str]) -> Any:
        return await engine.install_own_keys(values, replace_settings=replace_settings)

    monkeypatch.setattr(bolna_keys, "_stored", stored)
    monkeypatch.setattr(bolna_keys, "read_bolna_account", unreadable)
    monkeypatch.setattr(bolna_keys, "install_bolna_keys", install)
    monkeypatch.setattr(bolna_keys, "alert", lambda _stage, code, **_kw: raised.append(code))
    monkeypatch.setattr(bolna_keys, "resolve_alert", lambda *_a, **_kw: None)
    assert await bolna_keys.check_bolna_keys({}) == "installed=3 missing=0"
    assert set(vendor.providers) == {"SARVAM", "GOOGLE", "CARTESIA"}
    assert raised == ["bolna_keys_repaired"]


async def test_a_key_saved_after_the_process_started_is_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "bolna_api_key", None)
    engine = BolnaEngine()
    assert not engine.holds_credentials()
    monkeypatch.setattr(get_settings(), "bolna_api_key", "bn-live")
    assert engine.holds_credentials()


async def test_a_number_is_one_number_however_its_id_is_spelled() -> None:
    """Buying answers the id with dashes, the list without, and mapping takes it only with
    them."""
    vendor = BolnaDouble()
    engine = over(vendor)
    ref = await engine.create_agent(_cfg())
    (listed,) = await engine.list_engine_numbers()
    await engine.bind_inbound_number(ref, listed)
    (listed,) = await engine.list_engine_numbers()
    assert listed.answering_agent_ref == ref
    bought = await engine.provision_number(
        NumberSpec(
            country="IN",
            e164="+918035739299",
            series="standard",
            application_ref=vendor.applications[0]["id"],
        )
    )
    refs = {row.engine_number_ref for row in await engine.list_engine_numbers()}
    assert refs == {listed.engine_number_ref, bought.engine_number_ref}
    assert bought.purchase_price_usd == 5


@pytest.mark.parametrize("company", ["exotel", "trunk"])
async def test_a_number_is_not_sought_where_bolna_sells_none(
    monkeypatch: pytest.MonkeyPatch, company: str
) -> None:
    monkeypatch.setattr(get_settings(), "bolna_telephony_provider", company)
    vendor = BolnaDouble()
    with pytest.raises(ProblemError) as refused:
        await over(vendor).search_numbers(NumberSearch(country="IN"))
    assert refused.value.code == "numbers_sold_by_the_phone_company"
    assert vendor.requests == []


async def test_a_trunk_number_is_assigned_by_the_trunks_own_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "bolna_telephony_provider", "trunk")
    asked: list[tuple[str, str, bytes]] = []

    def vendor(request: httpx.Request) -> httpx.Response:
        asked.append((request.method, request.url.path, request.content))
        number = {"id": "n-1", "e164": "+918035739222", "agent_id": None}
        return httpx.Response(200, json={"trunks": [{"preset": "plivo", "numbers": [number]}]})

    engine = over(vendor)
    (held,) = await engine.list_engine_numbers()
    await engine.bind_inbound_number("bolna:a-1", held)
    await engine.unbind_inbound_number(held)
    assert asked[1:] == [
        ("PATCH", "/trunk/numbers/n-1", b'{"agent_id":"a-1"}'),
        ("PATCH", "/trunk/numbers/n-1", b'{"agent_id":null}'),
    ]


async def test_a_quiet_caller_is_asked_before_the_call_is_ended() -> None:
    """Both of Bolna's clocks start at the last sound, so a hang-up set below the question
    would come first."""
    vendor = BolnaDouble()
    cfg = _cfg(nudge_after_seconds=15, end_after_silence_seconds=10)
    ref = await over(vendor).create_agent(cfg)
    task = vendor.agents[vendor_id(ref)]["tasks"][0]["task_config"]
    assert task["hangup_after_silence"] > task["trigger_user_online_message_after"] == 15
    assert task["check_user_online_message"]
    never = await over(vendor).create_agent(_cfg(holder="h", end_after_silence_seconds=None))
    assert vendor.agents[vendor_id(never)]["tasks"][0]["task_config"]["hangup_after_silence"] == 0


def test_the_webhook_address_carries_the_secret_the_receiver_checks() -> None:
    address = webhook_address("https://hooks.calevate.example/hooks/v1/engine/bolna")
    assert address is not None and address.endswith(engine_callback_secret("bolna"))
    assert webhook_address(None) is None


async def test_compliance_applications_are_read_in_our_words() -> None:
    vendor = BolnaDouble()
    vendor.applications += [
        {"status": "accepted"},
        {"id": "0d1f6c7e-0000-4000-8000-0000000000c1", "status": "on_hold"},
        {
            "id": "0d1f6c7e-0000-4000-8000-0000000000c2",
            "status": "rejected",
            "rejection_reason": "Illegible",
            "created_at": "2026-10-10T09:15:42.123456",
        },
    ]
    found = await over(vendor).number_applications()
    assert [(a.ref[-2:], a.status, a.rejection_reason) for a in found] == [
        ("5f", "accepted", None),
        ("c1", "unknown", None),
        ("c2", "rejected", "Illegible"),
    ]
    assert found[2].submitted_at is not None and found[2].submitted_at.tzinfo is not None


async def test_a_number_is_bought_under_the_application_it_names() -> None:
    chosen = "0d1f6c7e-0000-4000-8000-0000000000c3"
    vendor = BolnaDouble()
    vendor.applications.append({"id": chosen, "status": "accepted"})
    await over(vendor).provision_number(
        NumberSpec(country="IN", e164="+918035739299", application_ref=chosen)
    )
    (sent,) = vendor.sent("POST", "/phone-numbers/buy")
    assert sent["compliance_application_id"] == chosen
