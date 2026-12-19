"""The bounded tool-calling loop: when it stops, what it costs, and what it discloses.

The provider is replaced at `chat.stream` / `chat.complete` — the SEAM ONE LAYER BELOW the
loop — so the accumulator, the frame filter and the request shape are still the real ones
and are proved separately in `apps/workers/chat_test.py`. What is faked here is only "what
the model said", which is the one thing no test can obtain honestly.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Sequence
from typing import Any, cast

import httpx
import pytest
from whyb_shared.engine import GOOGLE_DIRECT_MODELS, google_openai_compat_base_url
from whyb_shared.spoken_style import style_for

from apps.api.copilot import actions as actions_module
from apps.api.copilot import grounding, navigation, service, write_tools
from apps.api.copilot import tools as tools_module
from apps.api.copilot.sanitize import has_invisible
from apps.api.copilot.schemas import CopilotAskIn, CopilotFillItem
from apps.api.core import provider_health
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.workers import chat
from apps.workers import extraction as extraction_module

#: A real selectable Gemini model, read from the catalogue rather than spelled here.
#: `tests/sarvam_model_identifier_test.py` keeps Google model ids in `engine.py` and
#: the lifecycle registry alone; a fixture that needs one reads it back. `min` only
#: makes the pick deterministic.
_GOOGLE_MODEL = min(GOOGLE_DIRECT_MODELS)

PAYLOAD = CopilotAskIn.model_validate(
    {
        "screen": {"route": "/c/x/agents/new", "title": "Build", "realm": "client"},
        "question": "set the opening time",
        "fields": [
            {"id": "open", "label": "Opens", "type": "text", "writable": True},
            {"id": "status", "label": "Status", "type": "text", "writable": False},
        ],
    }
)
#: A screen Pip cannot fill.
READ_ONLY_PAYLOAD = PAYLOAD.model_copy(update={"fields": [PAYLOAD.fields[1]]})


@pytest.fixture
def azure_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deployment holding an Azure credential and NO Sarvam key: the top rung of the
    ladder, so anything that falls off it has to say so. All three Azure fields together —
    `azure_credentials()` requires all three and a half-set deployment is a different
    state with its own test."""
    settings = get_settings()
    monkeypatch.setattr(settings, "azure_openai_resource", "whyb-test", raising=False)
    monkeypatch.setattr(settings, "azure_openai_api_key", "k", raising=False)
    monkeypatch.setattr(settings, "azure_openai_deployment", "dep", raising=False)
    monkeypatch.setattr(settings, "sarvam_api_key", None, raising=False)


def _turn(
    *, content: str = "", arguments: str | None = None, usage: chat.TokenUsage | None = None
) -> list[chat.StreamEvent]:
    """One faked model turn as the events `chat.stream` would have yielded."""
    calls = (
        (chat.ToolCall(id="call-1", name="set_fields", arguments=arguments),)
        if arguments is not None
        else ()
    )
    return [
        *([chat.StreamEvent(text=content)] if content else []),
        chat.StreamEvent(
            outcome=chat.ChatOutcome(
                content=content,
                tool_calls=calls,
                finish_reason="tool_calls" if calls else "stop",
                usage=usage,
            )
        ),
    ]


def _scripted(
    monkeypatch: pytest.MonkeyPatch, turns: Sequence[list[chat.StreamEvent]]
) -> list[list[dict[str, Any]]]:
    """Replace `chat.stream` with a script, recording the messages each turn was sent."""
    sent: list[list[dict[str, Any]]] = []
    remaining = list(turns)

    def _stream(
        leg: chat.ChatLeg, messages: Sequence[Any], **kwargs: Any
    ) -> AsyncIterator[chat.StreamEvent]:
        sent.append([dict(message) for message in messages])
        events = remaining.pop(0) if remaining else _turn(content="…")

        async def _iterate() -> AsyncIterator[chat.StreamEvent]:
            for event in events:
                yield event

        return _iterate()

    monkeypatch.setattr(chat, "stream", _stream)
    return sent


def _failing_stream(
    failure: Exception, *, after: str | None = None
) -> Callable[..., AsyncIterator[chat.StreamEvent]]:
    """A `chat.stream` replacement that fails — optionally AFTER emitting one fragment.

    The `after` argument is the whole point of the helper: "did anything reach the person
    before the provider died" is the fact `run_copilot` decides the fallback on, and the
    two tests below differ only in it.
    """

    def _stream(*args: Any, **kwargs: Any) -> AsyncIterator[chat.StreamEvent]:
        async def _iterate() -> AsyncIterator[chat.StreamEvent]:
            if after is not None:
                yield chat.StreamEvent(text=after)
            raise failure

        return _iterate()

    return _stream


async def _drain(payload: CopilotAskIn = PAYLOAD) -> list[service.CopilotEvent]:
    return [event async for event in service.run_copilot(payload)]


# --- when the loop stops ---------------------------------------------------------------


async def test_a_prose_answer_ends_the_loop_in_one_turn(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _scripted(monkeypatch, [_turn(content="Nine in the morning.")])
    events = await _drain()
    assert len(sent) == 1
    assert [e.text for e in events if e.text] == ["Nine in the morning."]
    assert events[-1].spend is not None


async def test_a_valid_set_fields_stops_the_loop_immediately(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ "Stop as soon as `set_fields` is called." A second turn after a successful fill
    would be a second chance to change what a person has already been shown."""
    sent = _scripted(
        monkeypatch,
        [
            _turn(
                arguments=json.dumps(
                    {
                        "because": "set the opening time",
                        "items": [{"field_id": "open", "value": "09:00"}],
                    }
                )
            ),
            _turn(content="should never run"),
        ],
    )
    events = await _drain()
    assert len(sent) == 1
    assert [e.fill for e in events if e.fill] == [
        (CopilotFillItem(field_id="open", value="09:00"),)
    ]


async def test_only_the_first_set_fields_call_of_a_turn_is_honoured(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OpenAI documents rare incorrectness in PARALLEL tool calls. Honouring two would
    apply as two changes what the person asked for as one, and give them an Undo that
    reverses half of it."""
    turn = _turn(
        arguments=json.dumps(
            {"because": "set the opening time", "items": [{"field_id": "open", "value": "09:00"}]}
        )
    )
    outcome = turn[-1].outcome
    assert outcome is not None
    turn[-1] = chat.StreamEvent(
        outcome=chat.ChatOutcome(
            content=outcome.content,
            tool_calls=(
                *outcome.tool_calls,
                chat.ToolCall(
                    id="call-2",
                    name="set_fields",
                    arguments=json.dumps(
                        {
                            "because": "set the opening time",
                            "items": [{"field_id": "open", "value": "10:00"}],
                        }
                    ),
                ),
            ),
            finish_reason="tool_calls",
        )
    )
    _scripted(monkeypatch, [turn])
    fills = [e.fill for e in await _drain() if e.fill]
    assert fills == [(CopilotFillItem(field_id="open", value="09:00"),)]


# --- the refusal feedback, and the cap --------------------------------------------------


async def test_a_refused_fill_goes_back_to_the_model_and_the_correction_is_applied(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """That is what the turn budget is FOR. Surfacing the first refusal would make the
    copilot fail at the thing it exists to do whenever it guesses one field id wrong."""
    sent = _scripted(
        monkeypatch,
        [
            _turn(
                arguments=json.dumps(
                    {
                        "because": "set the opening time",
                        "items": [{"field_id": "status", "value": "live"}],
                    }
                )
            ),
            _turn(
                arguments=json.dumps(
                    {
                        "because": "set the opening time",
                        "items": [{"field_id": "open", "value": "09:00"}],
                    }
                )
            ),
        ],
    )
    events = await _drain()
    assert len(sent) == 2
    # The second turn carries the assistant's tool call AND our tool result naming the
    # reason — without the assistant message the provider rejects an orphan tool result.
    roles = [message["role"] for message in sent[1]]
    assert roles[-2:] == ["assistant", "tool"]
    assert "`status` is not writable" in str(sent[1][-1]["content"])
    assert "NOTHING was written" in str(sent[1][-1]["content"])
    assert [e.fill for e in events if e.fill] == [
        (CopilotFillItem(field_id="open", value="09:00"),)
    ]


def _script_rewrite() -> tuple[CopilotAskIn, str, str]:
    """The Varsha shape (5 Nov 2026): a whole-script rewrite on the Script tab, a spoken line
    first written with a textbook word from the list, then repaired. The word is read from
    the language's own list, never spelled here."""
    formal, _spoken = style_for("te-IN").word_swaps[0]  # type: ignore[union-attr]
    payload = CopilotAskIn.model_validate(
        {
            "screen": {"route": "/c/x/agents/{id}", "title": "Agent: script", "realm": "client"},
            "question": "Rewrite Varsha's whole script in simple spoken Telugu",
            "fields": [
                {
                    "id": "script-opening_line",
                    "label": "Opening line",
                    "type": "textarea",
                    "writable": True,
                    "spoken_language": "te-IN",
                }
            ],
        }
    )
    return payload, f"Hello {formal}?", "Hello?"


def _fill(because: str, value: str) -> str:
    return json.dumps(
        {"because": because, "items": [{"field_id": "script-opening_line", "value": value}]}
    )


async def test_the_repair_of_a_grounded_fill_is_not_refused_for_its_because(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: the repaired call, which answers our refusal rather than the person, is
    refused for not quoting them although the first call of the run did."""
    payload, textbook, clean = _script_rewrite()
    sent = _scripted(
        monkeypatch,
        [
            _turn(
                content="I have updated Varsha's script.",
                arguments=_fill("Rewrite Varsha's whole script", textbook),
            ),
            _turn(content="Done.", arguments=_fill("fixed the textbook words", clean)),
        ],
    )
    events = await _drain(payload)
    assert len(sent) == 2
    assert "`because` stays the words of the person's latest message" in str(sent[1][-1]["content"])
    assert [e.fill for e in events if e.fill] == [
        (CopilotFillItem(field_id="script-opening_line", value=clean),)
    ]
    # The refused turn's claim never reached the screen; the accepted turn's words did.
    said = "".join(e.text for e in events if e.text)
    assert "I have updated" not in said and "Done." in said


async def test_a_fill_never_grounded_in_the_run_stays_refused(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload, _textbook, clean = _script_rewrite()
    _scripted(monkeypatch, [_turn(arguments=_fill("make it warmer", clean)) for _ in range(6)])
    events = await _drain(payload)
    assert not [e.fill for e in events if e.fill]


async def test_a_refused_fill_is_shown_to_the_owner_by_label_without_ids(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload, textbook, _clean = _script_rewrite()
    _scripted(monkeypatch, [_turn(arguments=_fill("Rewrite Varsha's whole script", textbook))])
    events = await _drain(payload)
    (step,) = [e.step for e in events if e.step is not None]
    assert step.status == "refused" and step.detail is not None
    assert step.detail.startswith("Opening line used words callers do not say")
    assert "script-opening_line" not in step.detail and "`" not in step.detail


async def test_the_loop_is_capped_and_says_so_rather_than_spinning(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tool-calling loop that cannot end is a spinner that never stops, which is the
    failure a person cannot act on.

    FAILS IF: `MAX_TURNS` stops bounding the loop. The script here refuses forever, so an
    unbounded loop hangs the test rather than failing it — which is why the assertion is on
    the CALL COUNT as well as on the message.
    """
    refusal = _turn(
        arguments=json.dumps(
            {"because": "set the opening time", "items": [{"field_id": "status", "value": "live"}]}
        )
    )
    sent = _scripted(monkeypatch, [refusal for _ in range(service.MAX_TURNS + 2)])
    events = await _drain()

    assert len(sent) == service.MAX_TURNS
    # JOINED, NOT `said[-1]`. The out-of-turns message is composed as one string and can
    # now reach the caller as more than one `text` event: `service.run_copilot`'s identity
    # egress guard (`copilot/identity.py`) holds the sentence in flight, so a message whose
    # authored detail follows a full stop is released in two pieces. What is promised to a
    # person is the ANSWER, which is what the route concatenates and what this reads.
    said = "".join(e.text for e in events if e.text)
    assert said.startswith(service.EXHAUSTED_UNCHANGED)
    # The reason travels with it: "narrow the request" is unhelpful advice to somebody
    # whose real problem is that the field is read-only. In the owner's words: the field's
    # label, never its id.
    assert "Status cannot be changed here" in said
    assert "`" not in said
    assert not [e.fill for e in events if e.fill]
    assert events[-1].spend is not None


async def test_the_azure_turn_requests_the_output_ceiling(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every streamed turn carries `MAX_ANSWER_TOKENS` — the spend valve.

    FAILS IF: the cap stops reaching `chat.stream`. Without it the only brake on a model
    that keeps talking is `TOTAL_BUDGET_S` — 90 seconds of PAID output tokens, per turn.
    """
    kwargs_seen: list[dict[str, Any]] = []

    def _stream(
        leg: chat.ChatLeg, messages: Sequence[Any], **kwargs: Any
    ) -> AsyncIterator[chat.StreamEvent]:
        kwargs_seen.append(kwargs)

        async def _iterate() -> AsyncIterator[chat.StreamEvent]:
            for event in _turn(content="Nine."):
                yield event

        return _iterate()

    monkeypatch.setattr(chat, "stream", _stream)
    await _drain()
    assert kwargs_seen and kwargs_seen[0]["max_tokens"] == service.MAX_ANSWER_TOKENS


async def test_a_turn_cut_off_at_the_ceiling_is_logged_and_the_answer_still_lands(
    azure_only: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """`finish_reason == "length"` is the valve FIRING — a runaway generation, cut off.

    The person still gets what was said (truncated prose has already reached the screen)
    and the run is still metered; what must not happen is silence, because a turn that HIT
    the ceiling spent the ceiling. FAILS IF: the warning stops being emitted, or a
    truncated turn starts being treated as an error that loses the answer.
    """
    truncated = [
        chat.StreamEvent(text="Nine in the mor"),
        chat.StreamEvent(
            outcome=chat.ChatOutcome(
                content="Nine in the mor",
                finish_reason="length",
                usage=chat.TokenUsage(prompt_tokens=100, output_tokens=service.MAX_ANSWER_TOKENS),
            )
        ),
    ]
    _scripted(monkeypatch, [truncated])
    with caplog.at_level("WARNING"):
        events = await _drain()
    assert [e.text for e in events if e.text] == ["Nine in the mor"]
    assert events[-1].spend is not None
    assert any(record.message == "copilot_answer_truncated" for record in caplog.records)


# --- the money -----------------------------------------------------------------------


async def test_a_multi_turn_answer_is_metered_as_one_summed_quantity(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ONE `usage_events` row pair per user action, not per model turn: `requests_used` is
    a `COUNT(DISTINCT ref)`, so N rows for one question would make the request count and
    the rupee ceiling disagree about the same month."""
    _scripted(
        monkeypatch,
        [
            _turn(
                arguments=json.dumps(
                    {
                        "because": "set the opening time",
                        "items": [{"field_id": "status", "value": "x"}],
                    }
                ),
                usage=chat.TokenUsage(prompt_tokens=100, output_tokens=10),
            ),
            _turn(
                arguments=json.dumps(
                    {
                        "because": "set the opening time",
                        "items": [{"field_id": "open", "value": "09:00"}],
                    }
                ),
                usage=chat.TokenUsage(prompt_tokens=150, output_tokens=20),
            ),
        ],
    )
    spend = (await _drain())[-1].spend
    assert spend is not None
    assert spend.usage == chat.TokenUsage(prompt_tokens=250, output_tokens=30)


async def test_a_consumer_that_stops_early_can_still_meter_the_completed_turns(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: a browser that closes the panel (or a job cancelled) after a paid turn but
    before the run's closing `spend` leaves that turn on no ledger (hard rule 7), or a run
    that finished hands its turns over twice."""
    refused = json.dumps(
        {"because": "set the opening time", "items": [{"field_id": "status", "value": "x"}]}
    )
    _scripted(
        monkeypatch,
        [
            _turn(arguments=refused, usage=chat.TokenUsage(prompt_tokens=100, output_tokens=10)),
            _turn(content="Nine.", usage=chat.TokenUsage(prompt_tokens=150, output_tokens=20)),
        ],
    )
    paid = service.PaidTurns()
    # The consumer goes away at the first turn's refused step, before the second turn ends.
    run = cast(AsyncGenerator[Any, None], service.run_copilot(READ_ONLY_PAYLOAD, paid=paid))
    async for event in run:
        if event.step is not None:
            break
    await run.aclose()
    spend = paid.outstanding()
    assert spend is not None and spend.unused
    assert spend.usage == chat.TokenUsage(prompt_tokens=100, output_tokens=10)
    assert paid.outstanding() is None

    _scripted(
        monkeypatch,
        [_turn(content="Nine.", usage=chat.TokenUsage(prompt_tokens=5, output_tokens=1))],
    )
    finished = service.PaidTurns()
    events = [event async for event in service.run_copilot(PAYLOAD, paid=finished)]
    assert events[-1].spend is not None
    assert finished.outstanding() is None


async def test_one_unreported_turn_records_the_reported_part_marked_incomplete(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-819 (founder, 18 Oct 2026): the run is recorded as what the turns that reported
    cost, marked incomplete so the meter raises `ai_usage_incomplete`; it is neither
    passed off as the whole cost nor dropped to unknown."""
    _scripted(
        monkeypatch,
        [
            _turn(
                arguments=json.dumps(
                    {
                        "because": "set the opening time",
                        "items": [{"field_id": "status", "value": "x"}],
                    }
                ),
                usage=chat.TokenUsage(prompt_tokens=100, output_tokens=10),
            ),
            _turn(
                arguments=json.dumps(
                    {
                        "because": "set the opening time",
                        "items": [{"field_id": "open", "value": "09:00"}],
                    }
                ),
                usage=None,
            ),
        ],
    )
    spend = (await _drain())[-1].spend
    assert spend is not None and spend.usage is not None
    assert (spend.usage.prompt_tokens, spend.usage.incomplete) == (100, True)


# --- the one selector, and the disclosed fallback ---------------------------------------


async def test_nothing_configured_is_a_refusal_with_a_remediation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "azure_openai_resource", None, raising=False)
    monkeypatch.setattr(settings, "azure_openai_api_key", None, raising=False)
    monkeypatch.setattr(settings, "azure_openai_deployment", None, raising=False)
    monkeypatch.setattr(settings, "sarvam_api_key", None, raising=False)

    with pytest.raises(ProblemError) as raised:
        await _drain()
    assert raised.value.code == f"assist_{extraction_module.NO_CREDENTIAL_REASON}"
    assert raised.value.remediation


async def test_azure_failing_before_a_single_fragment_falls_back_and_discloses(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The disclosed fallback (D-127 G-6), plus what the substitution costs on THIS
    surface: the fallback answers in prose and cannot fill fields, and the person is told
    that rather than left to discover it."""
    monkeypatch.setattr(get_settings(), "sarvam_api_key", "sk-test", raising=False)

    _stream = _failing_stream(httpx.ConnectError("azure is down"))

    sent_messages: list[list[dict[str, Any]]] = []
    sent_kwargs: list[dict[str, Any]] = []

    async def _complete(
        leg: chat.ChatLeg, messages: Sequence[Any], **kwargs: Any
    ) -> chat.ChatOutcome:
        sent_messages.append([dict(message) for message in messages])
        sent_kwargs.append(kwargs)
        return chat.ChatOutcome(content="Nine in the morning.", finish_reason="stop")

    monkeypatch.setattr(chat, "stream", _stream)
    monkeypatch.setattr(chat, "complete", _complete)

    events = await _drain()
    assert [e.text for e in events if e.text] == ["Nine in the morning."]
    # NO TOOLS ON THIS LEG, and the model is TOLD so as the last thing it reads. A model
    # told to use a capability it has not been given answers "I've filled that in for you"
    # and fills nothing, which is worse than saying no.
    assert sent_messages and sent_messages[-1][-1]["role"] == "system"
    assert "NOT available to you" in str(sent_messages[-1][-1]["content"])
    assert sent_kwargs and "tools" not in sent_kwargs[-1]
    # The spend valve travels on this leg too — `max_tokens` IS on Sarvam's own client's
    # request body (VERIFIED-VENDOR-SDK, `workers/chat.py`), unlike `tools`.
    assert sent_kwargs[-1]["max_tokens"] == service.MAX_ANSWER_TOKENS
    spend = events[-1].spend
    assert spend is not None
    assert spend.capability.provider == extraction_module.SARVAM_PROVIDER
    # D-36 prices this leg at zero, so nothing is metered.
    assert spend.usage is None
    disclosure = service.disclosure_for(spend.capability)
    assert disclosure is not None
    assert disclosure.endswith(service.FALLBACK_NO_TOOLS_NOTE)


async def test_the_fallback_leg_is_told_it_cannot_open_a_screen(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-524 GAVE THE PROMPT A CAPABILITY THE FALLBACK LEG DOES NOT HAVE.

    `prompt.SYSTEM_PROMPT` job 5 and `screens.render_directory` tell the model — on EVERY
    leg, because they are the cached prefix — that it can take somebody to another screen.
    The fallback leg carries no tools at all, so without `open_screen` in the correction it
    is the failure `_NO_TOOL_NOTE` exists to stop, one tool along: a model that says it has
    opened a screen and opened nothing, or that refuses a screen the directory above it says
    exists. The person-facing disclosure owes them the same fact.
    """
    monkeypatch.setattr(get_settings(), "sarvam_api_key", "sk-test", raising=False)

    sent_messages: list[list[dict[str, Any]]] = []

    async def _complete(
        leg: chat.ChatLeg, messages: Sequence[Any], **kwargs: Any
    ) -> chat.ChatOutcome:
        sent_messages.append([dict(message) for message in messages])
        return chat.ChatOutcome(content="Credits & billing is under Account.")

    monkeypatch.setattr(chat, "stream", _failing_stream(httpx.ConnectError("azure is down")))
    monkeypatch.setattr(chat, "complete", _complete)

    events = await _drain()

    correction = str(sent_messages[-1][-1]["content"])
    assert navigation.OPEN_SCREEN_TOOL_NAME in correction
    # Not merely "you have no tool" — the directory it read a moment ago is still true, and
    # the one answer it must not give is that the screen does not exist.
    assert "must not say the screen does not exist" in correction

    spend = events[-1].spend
    assert spend is not None
    disclosure = service.disclosure_for(spend.capability)
    assert disclosure is not None
    assert "open another screen" in disclosure


async def test_azure_failing_after_a_fragment_does_not_restart_on_the_fallback(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """THE ONE PLACE THIS DEPARTS FROM `run_assist`. Its answer is one object returned at
    the end, so it can retry on the second leg; ours has already been partly rendered into
    somebody's screen, and restarting would print a second, different answer under the
    first."""
    monkeypatch.setattr(get_settings(), "sarvam_api_key", "sk-test", raising=False)
    fallback_called = False

    _stream = _failing_stream(httpx.ReadError("cut"), after="Nine in the ")

    async def _complete(*args: Any, **kwargs: Any) -> chat.ChatOutcome:
        nonlocal fallback_called
        fallback_called = True
        return chat.ChatOutcome(content="unused")

    monkeypatch.setattr(chat, "stream", _stream)
    monkeypatch.setattr(chat, "complete", _complete)

    with pytest.raises(httpx.ReadError):
        await _drain()
    assert fallback_called is False


async def test_a_provider_failure_names_the_model_in_the_log_and_the_alarm(
    azure_only: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """D-786: a 404 on Pip's main leg was alarmed three times naming only the provider, so
    nobody could tell which model id the vendor refused. The id travels now; no key and no
    content do (hard rule 6)."""
    monkeypatch.setattr(get_settings(), "sarvam_api_key", "sk-test", raising=False)
    request = httpx.Request("POST", "https://provider.invalid/v1/chat/completions")
    not_found = httpx.HTTPStatusError(
        "404", request=request, response=httpx.Response(404, request=request)
    )
    monkeypatch.setattr(chat, "stream", _failing_stream(not_found))

    async def _complete(*args: Any, **kwargs: Any) -> chat.ChatOutcome:
        return chat.ChatOutcome(content="Nine in the morning.", finish_reason="stop")

    monkeypatch.setattr(chat, "complete", _complete)
    noted: list[str | None] = []

    async def _note_failure(
        leg: str, provider: str, exc: BaseException, *, model: str | None = None
    ) -> None:
        noted.append(model)

    monkeypatch.setattr(provider_health, "note_failure", _note_failure)

    with caplog.at_level("WARNING"):
        await _drain()

    (record,) = [r for r in caplog.records if r.message == "copilot_provider_failed"]
    model = getattr(record, "model", None)
    assert isinstance(model, str) and model
    assert getattr(record, "status", None) == 404
    assert noted == [model]
    assert "sk-test" not in str(record.__dict__)


# --- the Gemini leg: the account's own model, NON-STREAMED, with tools (D-478) ----------

GOOGLE_TENANT = extraction_module.TenantModelLeg(
    model=_GOOGLE_MODEL, provider="google", serves_dashboard=True, blocked_reason=None
)


@pytest.fixture
def google_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deployment holding ONLY a Gemini key: no Azure leg, no Sarvam. So the account's own
    Gemini leg is the only thing that can answer, and it does so on rung 1."""
    settings = get_settings()
    monkeypatch.setattr(settings, "azure_openai_resource", None, raising=False)
    monkeypatch.setattr(settings, "azure_openai_api_key", None, raising=False)
    monkeypatch.setattr(settings, "azure_openai_deployment", None, raising=False)
    monkeypatch.setattr(settings, "sarvam_api_key", None, raising=False)
    monkeypatch.setattr(settings, "gemini_api_key", "gk-test", raising=False)


def _scripted_complete(
    monkeypatch: pytest.MonkeyPatch, outcomes: Sequence[chat.ChatOutcome]
) -> list[dict[str, Any]]:
    """Replace `chat.stream` with a script, AND make `chat.complete` explode — so a test on
    the Gemini leg proves it STREAMS (D-694, superseding D-478's non-streamed leg). Each
    scripted outcome is streamed the way `chat.stream` yields it: its text as one fragment,
    then the terminal outcome."""
    calls: list[dict[str, Any]] = []
    remaining = list(outcomes)

    async def _stream(
        leg: chat.ChatLeg, messages: Sequence[Any], **kwargs: Any
    ) -> AsyncIterator[chat.StreamEvent]:
        calls.append({"leg": leg, "messages": [dict(m) for m in messages], "kwargs": kwargs})
        outcome = remaining.pop(0) if remaining else chat.ChatOutcome(content="…")
        if outcome.content:
            yield chat.StreamEvent(text=outcome.content)
        yield chat.StreamEvent(outcome=outcome)

    async def _forbidden_complete(*args: Any, **kwargs: Any) -> chat.ChatOutcome:
        raise AssertionError("the Gemini copilot leg streams since D-694")

    monkeypatch.setattr(chat, "stream", _stream)
    monkeypatch.setattr(chat, "complete", _forbidden_complete)
    return calls


async def _drain_google() -> list[service.CopilotEvent]:
    return [event async for event in service.run_copilot(PAYLOAD, tenant_leg=GOOGLE_TENANT)]


async def test_the_gemini_leg_fills_a_field_non_streamed_on_the_accounts_own_model(
    google_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RUNG 1, END TO END. The account's own Gemini model answers with a `tool_calls` array
    from a single blocking completion, the field reaches the browser exactly as on the Azure
    leg, and the leg is addressed at the Gemini OpenAI-compat host with the account's model as
    the wire model. Nothing is disclosed — this is the account's own provider."""
    calls = _scripted_complete(
        monkeypatch,
        [
            chat.ChatOutcome(
                content="",
                tool_calls=(
                    chat.ToolCall(
                        id="c1",
                        name="set_fields",
                        arguments=json.dumps(
                            {
                                "because": "set the opening time",
                                "items": [{"field_id": "open", "value": "09:00"}],
                            }
                        ),
                    ),
                ),
                finish_reason="tool_calls",
                usage=chat.TokenUsage(prompt_tokens=120, output_tokens=15),
            )
        ],
    )
    events = await _drain_google()

    assert len(calls) == 1
    leg = calls[0]["leg"]
    assert leg.dialect == "google"
    assert leg.wire_model == _GOOGLE_MODEL
    # Built from the one permitted emitter of the Developer API host — assert against the
    # builder, never a host literal (the residency guard grants that literal to engine.py
    # alone; spelling it here would be a second constructor it refuses).
    assert leg.url == f"{google_openai_compat_base_url()}/chat/completions"
    # Tools were sent (field-filling works), on the streamed turn (D-694).
    assert "tools" in calls[0]["kwargs"]
    # THE SPEND VALVE TRAVELS ON THIS LEG TOO, and this assertion used to say the opposite
    # ("no `max_tokens` on this leg, deliberately"). It was written on the premise that a
    # keyless probe cannot tell an accepted key from a rejected one, which is FALSE: Google's
    # compat surface validates the body BEFORE the credential, so an unknown key comes back
    # as `Unknown name "...": Cannot find field` and `max_tokens` comes back as `Please pass
    # a valid API key`. See `service.MAX_ANSWER_TOKENS` for both requests. Until this landed
    # the Gemini turn was the one leg with NO output ceiling at all, `MAX_TURNS` times a
    # question, on a tenant's own metered model.
    assert calls[0]["kwargs"]["max_tokens"] == service.MAX_ANSWER_TOKENS
    assert [e.fill for e in events if e.fill] == [
        (CopilotFillItem(field_id="open", value="09:00"),)
    ]
    spend = events[-1].spend
    assert spend is not None
    assert spend.capability.provider == extraction_module.GOOGLE_PROVIDER
    # Metered under the ACCOUNT'S OWN model, not the Azure setting (hard rule 7).
    assert spend.model == _GOOGLE_MODEL
    assert spend.usage == chat.TokenUsage(prompt_tokens=120, output_tokens=15)
    # Nothing was substituted, so nothing is disclosed.
    assert service.disclosure_for(spend.capability) is None


async def test_the_gemini_leg_answers_in_prose_when_the_model_calls_no_tool(
    google_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ordinary end of a question on the non-streamed leg: the whole answer arrives as one
    text event (like the Sarvam fallback), then the spend. Proves the non-streamed turn is
    reshaped into the loop's events correctly."""
    _scripted_complete(
        monkeypatch,
        [chat.ChatOutcome(content="Nine in the morning.", finish_reason="stop", usage=None)],
    )
    events = await _drain_google()

    assert [e.text for e in events if e.text] == ["Nine in the morning."]
    spend = events[-1].spend
    assert spend is not None
    assert spend.capability.provider == extraction_module.GOOGLE_PROVIDER
    # No usage block: unknown cost, never zero — `meter_assist` records it unmetered, loudly.
    assert spend.usage is None


async def test_every_gemini_turn_carries_the_output_ceiling(
    google_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EVERY turn, not just the first: the ceiling is per REQUEST, and a loop that dropped it
    after turn one would leave `MAX_TURNS - 1` unbounded completions behind."""
    calls = _scripted_complete(
        monkeypatch,
        [
            chat.ChatOutcome(
                content="",
                tool_calls=(
                    chat.ToolCall(
                        id="c1",
                        name="set_fields",
                        # `status` is not writable, so the loop refuses it and goes round.
                        arguments=json.dumps(
                            {
                                "because": "set the opening time",
                                "items": [{"field_id": "status", "value": "x"}],
                            }
                        ),
                    ),
                ),
                finish_reason="tool_calls",
            ),
            chat.ChatOutcome(content="Nine in the morning.", finish_reason="stop"),
        ],
    )
    await _drain_google()
    assert len(calls) == 2
    assert [call["kwargs"]["max_tokens"] for call in calls] == [service.MAX_ANSWER_TOKENS] * 2


# --- the budget is a TOTAL ---------------------------------------------------------------


async def test_the_total_budget_does_not_buy_a_second_leg_after_it_is_spent(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**`TOTAL_BUDGET_S` IS THE WHOLE QUESTION'S WALL CLOCK, NOT THE FIRST LEG'S.**

    `asyncio.timeout` raises `TimeoutError`, the fallback arm catches it, and with nothing
    streamed yet it used to fall through and start a WHOLE SECOND model call — so a run that
    had already burned all 90 seconds bought another `STREAM_IDLE_S` of Sarvam on top. ~105s
    in total, past the `proxy_read_timeout` `copilot/deadline_test.py` exists to keep this
    response inside, with both legs paid for and the person looking at a dead socket.

    FAILS IF: the budget is re-entered per leg. The fallback here is fully working and fully
    credentialed — the ONLY reason it must not run is that there is no time left for it.
    """
    monkeypatch.setattr(get_settings(), "sarvam_api_key", "sk-test", raising=False)
    monkeypatch.setattr(service, "TOTAL_BUDGET_S", 0.25)
    fallback_called = False

    def _hanging_stream(*args: Any, **kwargs: Any) -> AsyncIterator[chat.StreamEvent]:
        async def _iterate() -> AsyncIterator[chat.StreamEvent]:
            await asyncio.sleep(30)
            yield chat.StreamEvent(text="never")

        return _iterate()

    async def _complete(*args: Any, **kwargs: Any) -> chat.ChatOutcome:
        nonlocal fallback_called
        fallback_called = True
        return chat.ChatOutcome(content="a second paid answer nobody can receive")

    monkeypatch.setattr(chat, "stream", _hanging_stream)
    monkeypatch.setattr(chat, "complete", _complete)

    started = asyncio.get_running_loop().time()
    with pytest.raises(TimeoutError):
        await _drain()
    elapsed = asyncio.get_running_loop().time() - started

    assert fallback_called is False
    # THE NUMBER, not just the absence of the call: the budget has to be the bound on the
    # whole generator, so a run that ends AFTER it is the same defect wearing a different
    # exception.
    assert elapsed < service.TOTAL_BUDGET_S + 1.0


async def test_the_fallback_still_runs_when_the_budget_has_room_for_it(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-127 G-7 IS NOT WEAKENED BY THE BUDGET FIX. The reserve refuses a fallback that
    cannot FIT, and an ordinary provider failure fails in milliseconds — so the disclosed
    leg is available exactly when it was before. The pair with the test above is the point:
    same failure, same credentials, different amount of budget left."""
    monkeypatch.setattr(get_settings(), "sarvam_api_key", "sk-test", raising=False)
    monkeypatch.setattr(chat, "stream", _failing_stream(httpx.ConnectError("azure is down")))

    async def _complete(*args: Any, **kwargs: Any) -> chat.ChatOutcome:
        return chat.ChatOutcome(content="Nine in the morning.", finish_reason="stop")

    monkeypatch.setattr(chat, "complete", _complete)
    events = await _drain()
    assert [e.text for e in events if e.text] == ["Nine in the morning."]
    assert events[-1].spend is not None
    assert events[-1].spend.capability.provider == extraction_module.SARVAM_PROVIDER


async def test_a_leg_that_dies_after_a_paid_turn_is_still_metered(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**MONEY PAID TO A PROVIDER OWES A `usage_event` WHATEVER HAPPENED NEXT (hard rule 7).**

    `_run_tool_loop` only emits its spend at a `return`, so a leg that RAISED after N paid
    turns emitted none — and the route metered the Sarvam fallback alone, while `routes._record`
    documented that both legs are recorded. The tokens of the failed leg were invisible to the
    account's ceiling and to the platform brake.

    FAILS IF: the failed leg's turns stop reaching the caller. Two spends must arrive, in
    order, the first naming the leg that died and what it had already cost.
    """
    monkeypatch.setattr(get_settings(), "sarvam_api_key", "sk-test", raising=False)
    paid = chat.TokenUsage(prompt_tokens=800, output_tokens=40)
    first_turn = _turn(
        # A refused fill, so the loop legitimately goes round to a second turn.
        arguments=json.dumps(
            {"because": "set the opening time", "items": [{"field_id": "status", "value": "live"}]}
        ),
        usage=paid,
    )
    turns_served = 0

    def _stream(*args: Any, **kwargs: Any) -> AsyncIterator[chat.StreamEvent]:
        async def _iterate() -> AsyncIterator[chat.StreamEvent]:
            nonlocal turns_served
            turns_served += 1
            if turns_served > 1:
                raise httpx.ReadError("azure went away mid-run")
            for event in first_turn:
                yield event

        return _iterate()

    async def _complete(*args: Any, **kwargs: Any) -> chat.ChatOutcome:
        return chat.ChatOutcome(content="Nine in the morning.", finish_reason="stop")

    monkeypatch.setattr(chat, "stream", _stream)
    monkeypatch.setattr(chat, "complete", _complete)

    spends = [e.spend for e in await _drain() if e.spend is not None]
    assert len(spends) == 2
    assert spends[0].capability.provider == extraction_module.AZURE_PROVIDER
    assert spends[0].usage == paid
    assert spends[1].capability.provider == extraction_module.SARVAM_PROVIDER
    # The dead leg's turns bought no answer the person got: our cost (D-819).
    assert spends[0].unused is True and spends[1].unused is False


async def test_a_leg_that_dies_after_text_was_shown_still_meters_its_paid_turns(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: a leg that already showed the person some words and then died re-raises
    before handing over the turns it completed, so a paid turn reaches no ledger row."""
    paid = chat.TokenUsage(prompt_tokens=800, output_tokens=40)
    # A lookup turn: its words are shown when it ends (a turn that changes nothing has nothing
    # to hold them for), and the lookup sends the run round again into the dying leg.
    first_turn = [
        chat.StreamEvent(text="Let me check. "),
        chat.StreamEvent(
            outcome=chat.ChatOutcome(
                content="Let me check. ",
                tool_calls=(chat.ToolCall(id="r1", name="no_such_lookup", arguments="{}"),),
                finish_reason="tool_calls",
                usage=paid,
            )
        ),
    ]
    turns_served = 0

    def _stream(*args: Any, **kwargs: Any) -> AsyncIterator[chat.StreamEvent]:
        async def _iterate() -> AsyncIterator[chat.StreamEvent]:
            nonlocal turns_served
            turns_served += 1
            if turns_served > 1:
                raise httpx.ReadError("azure went away mid-run")
            for event in first_turn:
                yield event

        return _iterate()

    monkeypatch.setattr(chat, "stream", _stream)
    events: list[service.CopilotEvent] = []
    with pytest.raises(httpx.ReadError):
        async for event in service.run_copilot(READ_ONLY_PAYLOAD):
            events.append(event)
    spends = [e.spend for e in events if e.spend is not None]
    assert len(spends) == 1
    assert spends[0].usage == paid
    assert spends[0].capability.provider == extraction_module.AZURE_PROVIDER
    assert spends[0].unused is True


async def test_a_leg_that_dies_before_completing_a_turn_invents_no_spend(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other half of the rule above. A first request that never landed was never paid
    for, and a `CopilotSpend(usage=None)` for it would fire `ai_assist_unmeterable` — an
    operator sent to look at a metering outage that is really a provider outage."""
    monkeypatch.setattr(get_settings(), "sarvam_api_key", "sk-test", raising=False)
    monkeypatch.setattr(chat, "stream", _failing_stream(httpx.ConnectError("azure is down")))

    async def _complete(*args: Any, **kwargs: Any) -> chat.ChatOutcome:
        return chat.ChatOutcome(content="Nine in the morning.", finish_reason="stop")

    monkeypatch.setattr(chat, "complete", _complete)
    spends = [e.spend for e in await _drain() if e.spend is not None]
    assert len(spends) == 1
    assert spends[0].capability.provider == extraction_module.SARVAM_PROVIDER


async def test_a_standby_answer_cut_at_the_ceiling_is_logged_for_an_operator(
    azure_only: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """FAILS IF: the standby's answer hit `max_tokens` and nothing says so, while the same
    event on the tool-capable legs logs `copilot_answer_truncated`."""
    monkeypatch.setattr(get_settings(), "sarvam_api_key", "sk-test", raising=False)
    monkeypatch.setattr(chat, "stream", _failing_stream(httpx.ConnectError("azure is down")))

    async def _complete(*args: Any, **kwargs: Any) -> chat.ChatOutcome:
        return chat.ChatOutcome(content="Nine in the", finish_reason="length")

    monkeypatch.setattr(chat, "complete", _complete)
    with caplog.at_level("WARNING"):
        await _drain()
    assert any(r.getMessage() == "copilot_answer_truncated" for r in caplog.records)


@pytest.fixture
def sarvam_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """No usual model at all, only the standby: the production state of 27 Oct 2026, where
    a client's Pip question went straight to Sarvam."""
    settings = get_settings()
    monkeypatch.setattr(settings, "azure_openai_resource", None, raising=False)
    monkeypatch.setattr(settings, "azure_openai_api_key", None, raising=False)
    monkeypatch.setattr(settings, "azure_openai_deployment", None, raising=False)
    monkeypatch.setattr(settings, "sarvam_api_key", "sk-test", raising=False)


async def test_a_standby_answering_first_gets_more_than_a_stream_gap_and_is_logged(
    sarvam_only: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """FAILS IF: the standby's blocking request is bounded by `STREAM_IDLE_S` again (the
    15 s that timed out in production), or its answering first leaves no reason in the
    log for an operator."""
    sent: list[dict[str, Any]] = []

    async def _complete(*args: Any, **kwargs: Any) -> chat.ChatOutcome:
        sent.append(kwargs)
        return chat.ChatOutcome(content="Nine.", finish_reason="stop")

    monkeypatch.setattr(chat, "complete", _complete)
    with caplog.at_level("WARNING"):
        await _drain()
    assert sent[-1]["timeout_s"] == service.STANDBY_ANSWER_S > service.STREAM_IDLE_S
    first = [r for r in caplog.records if r.getMessage() == "copilot_standby_first"]
    assert first and first[0].reason == extraction_module.NO_CREDENTIAL_REASON  # type: ignore[attr-defined]


def test_the_standby_timeout_never_outlasts_what_the_question_has_left() -> None:
    assert service._standby_timeout(500.0) == service.STANDBY_ANSWER_S
    assert service._standby_timeout(30.0) == 30.0
    assert service._standby_timeout(1.0) == service.STREAM_IDLE_S


@pytest.mark.parametrize(
    "failure", [TimeoutError(), httpx.ReadTimeout("slow"), httpx.ConnectTimeout("slow")]
)
def test_a_timeout_tells_the_person_it_took_too_long(failure: BaseException) -> None:
    problem = service.interrupted_problem(failure)
    assert problem.code == "copilot_timed_out"
    assert problem.title == service.TIMED_OUT_TITLE
    assert problem.remediation == service.TIMED_OUT_REMEDIATION


def test_any_other_failure_still_says_it_stopped_part_way() -> None:
    assert service.interrupted_problem(httpx.ReadError("cut")).code == "copilot_interrupted"


# --- the read tools: results feed back, and the loop CONTINUES (phase 1) -----------------
#
# The seam here is `tools.run_read_tool`, one layer below the loop — the same choice this
# file makes for the provider. What the tools actually return, whose rows they can see and
# who may run them is `copilot/tools_test.py`'s subject, against a real database; what is
# faked here is only "the lookup answered", which is the one thing this file is about.

TOOL_CONTEXT = tools_module.ToolContext(
    tenant_id=uuid.UUID("00000000-0000-7000-8000-000000000001"), role="owner"
)


def _tool_turn(*calls: tuple[str, str], content: str = "") -> list[chat.StreamEvent]:
    """One faked model turn that calls N tools, by (name, arguments)."""
    tool_calls = tuple(
        chat.ToolCall(id=f"call-{index}", name=name, arguments=arguments)
        for index, (name, arguments) in enumerate(calls)
    )
    return [
        *([chat.StreamEvent(text=content)] if content else []),
        chat.StreamEvent(
            outcome=chat.ChatOutcome(
                content=content, tool_calls=tool_calls, finish_reason="tool_calls"
            )
        ),
    ]


def _fake_tools(monkeypatch: pytest.MonkeyPatch, answers: dict[str, str]) -> list[dict[str, Any]]:
    """Replace the tool runner with a lookup table, recording every invocation."""
    seen: list[dict[str, Any]] = []

    async def _run(name: str, arguments: str, *, context: Any, registry: Any = None) -> str:
        # `registry` is the REALM's read-tool set (D-499). Recorded rather than ignored so a
        # test that cares which realm the loop ran under can assert on it; the substitution
        # itself does not need one, because this fake IS the lookup table.
        seen.append(
            {"name": name, "arguments": arguments, "context": context, "registry": registry}
        )
        return answers.get(name, f"no answer scripted for {name}")

    monkeypatch.setattr(tools_module, "run_read_tool", _run)
    return seen


async def _drain_with_tools(payload: CopilotAskIn = PAYLOAD) -> list[service.CopilotEvent]:
    return [event async for event in service.run_copilot(payload, tool_context=TOOL_CONTEXT)]


async def test_every_request_offers_the_write_tool_and_every_read_tool(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The array is composed once and does not vary — not by screen, not by tenant, not by
    role (`service.tool_array`, and `tools_test` pins the byte-identity). Here we only prove
    the loop actually SENDS it: a registry nothing offers is a registry the model cannot
    use."""
    kwargs_seen: list[dict[str, Any]] = []

    def _stream(
        leg: chat.ChatLeg, messages: Sequence[Any], **kwargs: Any
    ) -> AsyncIterator[chat.StreamEvent]:
        kwargs_seen.append(kwargs)

        async def _iterate() -> AsyncIterator[chat.StreamEvent]:
            for event in _turn(content="Nine."):
                yield event

        return _iterate()

    monkeypatch.setattr(chat, "stream", _stream)
    await _drain_with_tools()
    names = [tool["function"]["name"] for tool in kwargs_seen[0]["tools"]]
    assert names[0] == "set_fields"
    # Every family the registry composes actually reaches the wire: a read tool the loop
    # never sends is a question the model cannot answer, and a write tool it never sends
    # is a change it cannot offer.
    # Since D-893 they reach it as the actions of the area tools.
    assert names == [tool["function"]["name"] for tool in service.tool_array("client")]
    reachable = set(service.offered_names("client"))
    assert reachable >= tools_module.READ_TOOL_NAMES
    assert {tool.name for tool in write_tools.WRITE_TOOLS} <= reachable


async def test_a_read_tool_result_is_fed_back_and_the_model_then_answers_in_prose(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """THE BEHAVIOURAL CHANGE OF PHASE 1. Before this, a turn that produced no `set_fields`
    call ENDED the loop — so a lookup would have been a tool call nobody answered and an
    answer nobody wrote. Now the result goes back as a `role: "tool"` message and the model
    gets another turn to use it.

    FAILS IF: the loop goes back to ending on "no set_fields call", which turns every
    business question into silence."""
    _fake_tools(monkeypatch, {"business_snapshot": "Last 30 days: 12 calls, 8 connected."})
    sent = _scripted(
        monkeypatch,
        [
            _tool_turn(("business_snapshot", '{"days": 30}')),
            _turn(content="You've had 12 calls and 8 connected."),
        ],
    )
    events = await _drain_with_tools()

    assert len(sent) == 2
    # The second turn carries the assistant's own tool call AND our result — an orphan
    # tool message (or an orphan tool CALL) is rejected by the provider.
    roles = [message["role"] for message in sent[1]]
    assert roles[-2:] == ["assistant", "tool"]
    assert sent[1][-2]["tool_calls"][0]["function"]["name"] == "business_snapshot"
    assert "12 calls, 8 connected" in str(sent[1][-1]["content"])
    assert [e.text for e in events if e.text] == ["You've had 12 calls and 8 connected."]
    assert events[-1].spend is not None


async def test_two_read_tools_chain_inside_one_answer(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEARCH → READ → ANSWER, which is the shape `MAX_TURNS` was raised for. The second
    lookup is chosen AFTER the first result is in the message list, which a single round of
    parallel calls cannot express."""
    seen = _fake_tools(
        monkeypatch,
        {"leads_search": "1 leads with status hot:\n- Ramesh", "calls_recent": "1 calls:\n- 90s"},
    )
    sent = _scripted(
        monkeypatch,
        [
            _tool_turn(("leads_search", '{"status": "hot", "limit": null}')),
            _tool_turn(("calls_recent", '{"limit": 5}')),
            _turn(content="Ramesh is your only hot lead; his last call ran 90s."),
        ],
    )
    events = await _drain_with_tools()

    assert len(sent) == 3
    assert [call["name"] for call in seen] == ["leads_search", "calls_recent"]
    # Every result fetched for the question being answered stays in full until it is
    # answered: clearing the first lookup here made the model fetch it again, lose it again
    # and run out of turns in production (D-816).
    assert any("Ramesh" in str(message.get("content")) for message in sent[1])
    contents = [str(message.get("content")) for message in sent[2]]
    assert any("Ramesh" in content for content in contents)
    assert any("90s" in content for content in contents)
    assert service.cleared_result("leads_search") not in contents
    assert [e.text for e in events if e.text] == [
        "Ramesh is your only hot lead; his last call ran 90s."
    ]


def _call(name: str, arguments: str) -> chat.ChatMessage:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": name, "type": "function", "function": {"name": name, "arguments": arguments}}
        ],
    }


def test_only_an_earlier_questions_results_are_cleared_and_may_be_asked_again() -> None:
    messages: list[chat.ChatMessage] = [
        {"role": "user", "content": "Who are my hot leads?"},
        _call("leads_search", '{"status": "hot"}'),
        {"role": "tool", "tool_call_id": "leads_search", "content": "- Ramesh"},
        {"role": "assistant", "content": "Ramesh."},
        {"role": "user", "content": "And my recent calls?"},
        _call("calls_recent", '{"limit": 5}'),
        {"role": "tool", "tool_call_id": "calls_recent", "content": "- 90s"},
    ]
    read_names = frozenset({"leads_search", "calls_recent"})

    sent = service.clear_old_read_results(messages, read_names)

    assert sent[2]["content"] == service.cleared_result("leads_search")
    assert sent[6]["content"] == "- 90s"
    # The earlier question's lookup is not visible any more, so asking again runs it.
    assert service.visible_lookups(sent) == {("calls_recent", '{"limit": 5}')}


async def test_independent_calls_in_one_turn_are_all_run_and_all_answered(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two lookups with no ordering between them are one turn, not two. Each gets its own
    `role: "tool"` message keyed by the id the model issued — a provider rejects the next
    request if an issued call has no result."""
    _fake_tools(monkeypatch, {"leads_search": "leads here", "calls_recent": "calls here"})
    sent = _scripted(
        monkeypatch,
        [
            _tool_turn(("leads_search", "{}"), ("calls_recent", "{}")),
            _turn(content="Both look fine."),
        ],
    )
    await _drain_with_tools()

    tool_messages = [message for message in sent[1] if message["role"] == "tool"]
    assert [message["tool_call_id"] for message in tool_messages] == ["call-0", "call-1"]
    assert [message["content"] for message in tool_messages] == ["leads here", "calls here"]


async def test_more_lookups_than_the_per_turn_cap_are_refused_with_a_sentence(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A turn asking for a dozen lookups has stopped answering a question, and each one is a
    database round trip against a shared pool. The extras are REFUSED rather than dropped:
    a dropped call is an issued `tool_call_id` with no result, which the provider rejects."""
    seen = _fake_tools(monkeypatch, {"calls_recent": "calls here"})
    over = tools_module.MAX_CALLS_PER_TURN + 2
    # DISTINCT ARGUMENTS, so the CAP is what this test measures. Six identical calls are
    # deduplicated before the cap is reached (`_run_read_tools`), which is a different
    # rule with its own test below.
    sent = _scripted(
        monkeypatch,
        [
            _tool_turn(*(("calls_recent", json.dumps({"limit": n})) for n in range(over))),
            _turn(content="Done."),
        ],
    )
    await _drain_with_tools()

    assert len(seen) == tools_module.MAX_CALLS_PER_TURN
    tool_messages = [message for message in sent[1] if message["role"] == "tool"]
    assert len(tool_messages) == over, "every issued call is answered, including the refused"
    assert "Not run" in str(tool_messages[-1]["content"])


async def test_the_tool_context_the_route_built_is_what_the_tool_is_run_under(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WHO IS ASKING reaches the tool, because that is what scopes the RLS session and what
    the permission check judges. A loop that dropped it would run every lookup unscoped —
    which `tools.run_read_tool` refuses, so the symptom would be a copilot that can never
    look anything up rather than a leak; both are defects and this is the one that catches
    them."""
    seen = _fake_tools(monkeypatch, {"leads_search": "leads here"})
    _scripted(monkeypatch, [_tool_turn(("leads_search", "{}")), _turn(content="Done.")])
    await _drain_with_tools()

    assert seen[0]["context"] == TOOL_CONTEXT


async def test_a_turn_that_asks_for_a_write_and_a_lookup_is_still_the_write(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`set_fields` KEEPS ITS SEMANTICS EXACTLY: one call honoured, one fill, one Undo, loop
    over. It is checked first, so a mixed turn resolves the way it did before the read tools
    existed — the read results would have nowhere to go once the fill has been emitted, and
    a second round after the person has been shown a change is the very thing
    `test_a_valid_set_fields_stops_the_loop_immediately` forbids."""
    seen = _fake_tools(monkeypatch, {"leads_search": "leads here"})
    sent = _scripted(
        monkeypatch,
        [
            _tool_turn(
                ("leads_search", "{}"),
                (
                    "set_fields",
                    json.dumps(
                        {
                            "because": "set the opening time",
                            "items": [{"field_id": "open", "value": "09:00"}],
                        }
                    ),
                ),
            ),
            _turn(content="should never run"),
        ],
    )
    events = await _drain_with_tools()

    assert len(sent) == 1
    assert seen == [], "no lookup runs once the fill has been decided"
    assert [e.fill for e in events if e.fill] == [
        (CopilotFillItem(field_id="open", value="09:00"),)
    ]


async def test_a_model_that_only_ever_looks_things_up_still_ends_with_a_sentence(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cap is what stops a lookup loop being a spinner that never stops. FAILS IF:
    `MAX_TURNS` stops bounding the read path — the script here looks things up forever, so
    an unbounded loop hangs rather than fails, which is why the CALL COUNT is asserted."""
    _fake_tools(monkeypatch, {"calls_recent": "calls here"})
    sent = _scripted(
        monkeypatch,
        [_tool_turn(("calls_recent", "{}")) for _ in range(service.MAX_TURNS + 2)],
    )
    events = await _drain_with_tools()

    assert len(sent) == service.MAX_TURNS
    # JOINED, NOT `said[-1]`. The out-of-turns message is composed as one string and can
    # now reach the caller as more than one `text` event: `service.run_copilot`'s identity
    # egress guard (`copilot/identity.py`) holds the sentence in flight, so a message whose
    # authored detail follows a full stop is released in two pieces. What is promised to a
    # person is the ANSWER, which is what the route concatenates and what this reads.
    assert "".join(e.text for e in events if e.text).startswith(service.EXHAUSTED_MESSAGE)
    assert events[-1].spend is not None


async def test_the_exhaustion_message_is_stripped_and_the_model_cannot_pad_it(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one text event this module ASSEMBLES rather than forwards.

    Every other fragment is stripped as it leaves `turn`; this one is built after the loop
    and quotes `field_id`s the MODEL wrote, so it needs both halves of the egress rule.

    FAILS IF: the strip is dropped (a tag-block character reaches the panel, where the
    preview a person approves and the string behind it can differ), or if the model's own
    id stops being bounded (it is quoted into the next turn's prompt AND onto the screen,
    so an unbounded one is a model that can paste a wall of text into somebody's panel).
    """
    padded = "z" * 5_000
    refusal = _turn(
        arguments=json.dumps(
            {"items": [{"field_id": f"status\U000e0041{padded}", "value": "live"}]}
        )
    )
    _scripted(monkeypatch, [refusal for _ in range(service.MAX_TURNS + 2)])
    events = await _drain()

    # JOINED, NOT `said[-1]`. The out-of-turns message is composed as one string and can
    # now reach the caller as more than one `text` event: `service.run_copilot`'s identity
    # egress guard (`copilot/identity.py`) holds the sentence in flight, so a message whose
    # authored detail follows a full stop is released in two pieces. What is promised to a
    # person is the ANSWER, which is what the route concatenates and what this reads.
    said = "".join(e.text for e in events if e.text)
    assert said.startswith(service.EXHAUSTED_UNCHANGED)
    assert not has_invisible(said)
    # Bounded, and bounded well under what the model sent — a real field id is 200 long
    # (`schemas._MAX_ID`), so nothing legitimate is being cut here.
    assert len(said) < len(padded)


# --- a turn that produced no answer (the contentless candidate) --------------------------


def _contentless(finish_reason: str | None = "stop") -> list[chat.StreamEvent]:
    """A turn that says NOTHING and asks for nothing — the shape Gemini's own docs warn
    about (a candidate with no content) and the one Azure returns on a content filter."""
    return [
        chat.StreamEvent(
            outcome=chat.ChatOutcome(
                content="",
                tool_calls=(),
                finish_reason=finish_reason,
                usage=chat.TokenUsage(prompt_tokens=900, output_tokens=0),
            )
        )
    ]


async def test_a_lookup_followed_by_a_contentless_turn_still_answers(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """THE OBSERVED DEFECT. `business_snapshot` ran, its card rendered, and the turn ended
    with no assistant text at all — the person asked a question and got a debug card."""
    _fake_tools(monkeypatch, {"business_snapshot": "Last 7 days: 0 calls, 0 connected."})
    sent = _scripted(
        monkeypatch,
        [_tool_turn(("business_snapshot", '{"days": 7}')), _contentless()],
    )
    events = await _drain_with_tools()

    assert len(sent) == 2
    said = [e.text for e in events if e.text]
    assert said, "a turn that spent a tool call must never end without a sentence"
    assert events[-1].spend is not None


async def test_a_turn_stopped_by_a_content_filter_says_so(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _scripted(monkeypatch, [_contentless(finish_reason="content_filter")])
    events = await _drain()
    said = [e.text for e in events if e.text]
    # Said in the person's words, never the provider's ("content filter").
    assert said and "safety check" in said[-1] and "filter" not in said[-1].lower()
    assert events[-1].spend is not None


async def test_a_turn_that_never_reported_an_outcome_ends_with_a_sentence(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stream that ended without its terminal frame. It used to `break` into the
    out-of-turns message, which blames a turn limit the run never reached."""
    _scripted(monkeypatch, [[]])
    events = await _drain()
    said = [e.text for e in events if e.text]
    assert said and not said[-1].startswith(service.EXHAUSTED_MESSAGE)
    assert events[-1].spend is not None


async def test_the_fallback_leg_answering_nothing_still_says_something(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "sarvam_api_key", "sk-test", raising=False)
    monkeypatch.setattr(chat, "stream", _failing_stream(httpx.ConnectError("azure is down")))

    async def _complete(*args: Any, **kwargs: Any) -> chat.ChatOutcome:
        return chat.ChatOutcome(content="", finish_reason="stop")

    monkeypatch.setattr(chat, "complete", _complete)
    events = await _drain()
    assert [e.text for e in events if e.text], "the fallback must not be silent either"
    assert events[-1].spend is not None


# --- lookups that would burn the run --------------------------------------------------


async def test_an_identical_repeated_lookup_is_refused_rather_than_run_again(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A model that asks for the same lookup with the same arguments turn after turn spends
    a paid round trip and a database read to learn nothing. It is told it already has the
    answer, which is what makes the loop converge on a sentence instead of on `MAX_TURNS`.

    FAILS IF: the (tool, arguments) memory stops crossing turns — the symptom is a run that
    reads the same rows six times and ends in the exhaustion message."""
    seen = _fake_tools(monkeypatch, {"business_snapshot": "Last 7 days: 0 calls."})
    sent = _scripted(
        monkeypatch,
        [
            _tool_turn(("business_snapshot", '{"days": 7}')),
            _tool_turn(("business_snapshot", '{"days": 7}')),
            _turn(content="You had no calls last week."),
        ],
    )
    events = await _drain_with_tools()

    assert len(seen) == 1, "the second identical lookup never reaches the database"
    tool_messages = [message for message in sent[2] if message["role"] == "tool"]
    assert "already ran this exact lookup" in str(tool_messages[-1]["content"])
    # Still ONE result per issued call id — a provider rejects the next request if an
    # issued call has no answer at all.
    assert [message["tool_call_id"] for message in tool_messages] == ["call-0", "call-0"]
    assert [e.text for e in events if e.text] == ["You had no calls last week."]
    # The person sees the same lookup, done: nothing failed, so the step list must not
    # count it as a step that did not finish, and the model's note is not theirs to read.
    repeat = [e.step for e in events if e.step][-1]
    assert repeat.status == "done" and repeat.detail == ""
    # WITH NO TIME ON IT. Nothing ran, so there is nothing to time.
    assert repeat.elapsed_ms is None


async def test_a_lookup_that_hangs_is_stopped_and_answered_with_a_sentence(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing else bounds a read TOOL: `db/session.py`'s `statement_timeout` bounds one
    statement and a lookup may issue several, so a lookup against a lock could still eat
    the whole of `TOTAL_BUDGET_S` and turn a question into "the assistant stopped
    part-way". A stopped lookup is a sentence the model can act on.

    FAILS IF: `READ_TOOL_BUDGET_S` stops being applied — the test then hangs rather than
    failing, which is why the budget is monkeypatched down rather than waited out.
    """
    monkeypatch.setattr(service, "READ_TOOL_BUDGET_S", 0.01)

    async def _hang(name: str, arguments: str, *, context: Any, registry: Any = None) -> str:
        await asyncio.sleep(10)
        raise AssertionError("the read tool must have been cut off")

    monkeypatch.setattr(tools_module, "run_read_tool", _hang)
    sent = _scripted(
        monkeypatch,
        [_tool_turn(("business_snapshot", "{}")), _turn(content="I couldn't read that.")],
    )
    events = await _drain_with_tools()

    assert len(sent) == 2
    tool_messages = [message for message in sent[1] if message["role"] == "tool"]
    assert "took too long" in str(tool_messages[-1]["content"])
    assert [step.status for step in (e.step for e in events if e.step)][-1] == "failed"
    assert [e.text for e in events if e.text] == ["I couldn't read that."]


async def test_each_lookup_of_a_batch_is_timed_on_its_own_clock(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The panel's elapsed number is what a person is trying to find out. Frames built after
    the batch finished reported every call as taking as long as the slowest."""
    slow = asyncio.Event()

    async def _run(name: str, arguments: str, *, context: Any, registry: Any = None) -> str:
        if name == "calls_recent":
            await slow.wait()
            return "calls here"
        slow.set()
        await asyncio.sleep(0.05)
        return "leads here"

    monkeypatch.setattr(tools_module, "run_read_tool", _run)
    _scripted(
        monkeypatch,
        [_tool_turn(("calls_recent", "{}"), ("leads_search", "{}")), _turn(content="Done.")],
    )
    events = await _drain_with_tools()

    done = [e.step for e in events if e.step and e.step.status == "done"]
    by_tool = {step.tool: step.elapsed_ms for step in done}
    assert by_tool["calls_recent"] is not None and by_tool["leads_search"] is not None
    assert by_tool["calls_recent"] < by_tool["leads_search"]


async def test_a_lookup_that_answers_nothing_is_still_answered(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty `role: "tool"` message is silence one layer down — some providers reject
    one outright, and every model reads it as "nothing happened"."""
    _fake_tools(monkeypatch, {"business_snapshot": "   "})
    sent = _scripted(
        monkeypatch,
        [_tool_turn(("business_snapshot", "{}")), _turn(content="I couldn't read that.")],
    )
    await _drain_with_tools()

    tool_messages = [message for message in sent[1] if message["role"] == "tool"]
    assert "came back with nothing" in str(tool_messages[-1]["content"])


async def test_the_gemini_leg_returning_a_contentless_candidate_still_answers(
    google_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """THE TRAP GOOGLE'S OWN DOCS DESCRIBE: `thinkingBudget: 0` turns thinking off on 2.5
    flash and flash-lite, but Gemini 3 Flash models "do not support full thinking-off", so a
    candidate can come back with no content at all (CLAUDE.md — which is why every
    `gemini-3.*` is `selectable=False`). On a phone call that is dead air; here it was a
    turn that ended in silence."""
    _scripted_complete(
        monkeypatch,
        [chat.ChatOutcome(content="", finish_reason=None, usage=None)],
    )
    events = await _drain_google()

    assert [e.text for e in events if e.text] == [service.NO_ANSWER_MESSAGE]
    assert events[-1].spend is not None


async def test_a_turn_that_spent_the_whole_ceiling_saying_nothing_says_that(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`finish_reason == "length"` with NO content is not the truncation the loop already
    logs: there, prose reached the screen and was cut off, which the person can see. Here
    the whole of `MAX_ANSWER_TOKENS` was paid for and not a word arrived."""
    _scripted(monkeypatch, [_contentless(finish_reason="length")])
    events = await _drain()
    assert [e.text for e in events if e.text] == [service.TRUNCATED_MESSAGE]
    assert events[-1].spend is not None


# --- opening a screen (D-524) -------------------------------------------------------------
#
# The loop's half of navigation: it is a THIRD tool family beside the fill and the actions,
# it goes round again like a Tier 1 action (the destination is settled; what is left is the
# sentence), it is capped at one per answer, and it may not share a turn with a fill — which
# is not tidiness but the hazard itself, since moving away throws an unsaved form out.


async def test_asking_to_be_taken_to_billing_opens_calling_credit(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """THE TRANSCRIPT THIS FEATURE EXISTS FOR — "take me to billing page", answered with a
    screen change instead of "I cannot take you to the billing page".

    FAILS IF: the navigate frame stops being emitted, or the loop ends at the tool call and
    the person is moved with nothing said."""
    sent = _scripted(
        monkeypatch,
        [
            _tool_turn(("open_screen", '{"screen": "billing"}')),
            _turn(content="Opening Credits & billing for you."),
        ],
    )
    events = await _drain_with_tools()

    moved = [event.navigate for event in events if event.navigate is not None]
    assert len(moved) == 1
    assert moved[0].screen == "Credits & billing"
    assert moved[0].route == "/c/{slug}/billing"
    # THE LOOP WENT ROUND, and the server's own sentence is what it went round WITH.
    assert len(sent) == 2
    tool_messages = [message for message in sent[1] if message["role"] == "tool"]
    assert "OPENING Credits & billing" in str(tool_messages[-1]["content"])
    assert "not that they have arrived" in str(tool_messages[-1]["content"])
    assert [event.text for event in events if event.text] == ["Opening Credits & billing for you."]


async def test_a_screen_the_person_cannot_open_is_refused_and_the_model_is_told_why(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Navigating somebody into a refusal is worse than not navigating. The refusal goes
    BACK to the model, which is what lets the answer be "AI help is the account owner's"
    rather than an interrupted stream.

    AI help and not Invoice, which this used to use: Invoice is a TAB of Credits & billing
    now (D-525), a screen staff can open, so asking for it by that word correctly opens
    the hub. AI help is the last client screen that refuses at the door, which is exactly
    what this test needs one of.
    """
    staff = tools_module.ToolContext(tenant_id=TOOL_CONTEXT.tenant_id, role="staff")
    sent = _scripted(
        monkeypatch,
        [
            _tool_turn(("open_screen", '{"screen": "AI help"}')),
            _turn(content="AI help is your owner's screen."),
        ],
    )
    events = [event async for event in service.run_copilot(PAYLOAD, tool_context=staff)]

    assert [event.navigate for event in events if event.navigate is not None] == []
    tool_messages = [message for message in sent[1] if message["role"] == "tool"]
    assert "NOBODY was moved" in str(tool_messages[-1]["content"])
    assert "account owner" in str(tool_messages[-1]["content"])
    refused = [event.step for event in events if event.step and event.step.status == "refused"]
    assert refused and refused[0].tool == "open_screen"
    # The person reads their sentence; "do not open it. Tell them..." is the model's.
    assert refused[0].detail == "Only the account owner can open AI help."


async def test_one_answer_opens_at_most_one_screen(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second destination in one answer is a flicker through a screen nobody read and a
    back button that no longer returns where the person expects."""
    _scripted(
        monkeypatch,
        [
            _tool_turn(("open_screen", '{"screen": "Leads"}')),
            _tool_turn(("open_screen", '{"screen": "Campaigns"}')),
            _turn(content="I've opened Leads."),
        ],
    )
    events = await _drain_with_tools()

    moved = [event.navigate for event in events if event.navigate is not None]
    assert [frame.screen for frame in moved] == ["Leads"]
    refused = [event.step for event in events if event.step and event.step.status == "refused"]
    assert [step.detail for step in refused] == [service.NAVIGATION_CAP_PLAIN]


async def test_a_lookup_the_role_may_not_read_shows_no_permission_code_on_the_step(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refusal names a permission and tells the model what to say; the step list is the
    person's, so it carries no line, and the model still reads the whole refusal."""
    sent = _scripted(
        monkeypatch,
        [_tool_turn(("billing_settings", "{}")), _turn(content="That is the owner's to see.")],
    )
    staff = tools_module.ToolContext(tenant_id=TOOL_CONTEXT.tenant_id, role="staff")
    events = [event async for event in service.run_copilot(PAYLOAD, tool_context=staff)]

    done = [event.step for event in events if event.step and event.step.status == "done"]
    assert done and done[0].detail == ""
    tool_messages = [message for message in sent[1] if message["role"] == "tool"]
    assert "Refused" in str(tool_messages[-1]["content"])


def test_a_platform_refusal_hands_the_model_each_setting_it_names() -> None:
    """A screen highlights `fields`; Pip's panel has nothing to highlight, so the sentences
    travel in the tool result or the model can only relay "check the highlighted settings"."""
    problem = ProblemError(
        kind="validation",
        code="x_invalid",
        title="That is not set up correctly",
        detail="Some of the settings need another look.",
        fields=[
            {
                "field": "template",
                "label": "Template",
                "rule": "missing",
                "message": "Add the template name.",
            }
        ],
        remediation="Check the highlighted settings and save again.",
    )
    assert "Add the template name." in service._problem_result(problem)


async def test_a_turn_that_fills_a_field_and_opens_a_screen_does_neither(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """THE HAZARD, AS A TEST. A fill writes into the form on the screen the person is
    standing on and nothing saves it; navigating away in the same breath would discard those
    values as its first act. Both are refused together and the model spends one turn
    separating them."""
    sent = _scripted(
        monkeypatch,
        [
            _tool_turn(
                (
                    "set_fields",
                    json.dumps(
                        {
                            "because": "set the opening time",
                            "items": [{"field_id": "open", "value": "09:00"}],
                        }
                    ),
                ),
                ("open_screen", '{"screen": "Leads"}'),
            ),
            _turn(content="I've set the opening time."),
        ],
    )
    events = await _drain_with_tools()

    assert [event.fill for event in events if event.fill is not None] == []
    assert [event.navigate for event in events if event.navigate is not None] == []
    tool_messages = [message for message in sent[1] if message["role"] == "tool"]
    assert "would be lost by the move" in str(tool_messages[-1]["content"])


async def test_the_admin_realm_opens_only_its_own_screens(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-694: the admin realm has its own `open_screen`, over the ADMIN sidebar. A client
    screen name is refused back to the model rather than navigated to."""
    admin = [tool["function"]["name"] for tool in service.tool_array("admin")]
    assert admin.count("open_screen") == 1

    _fake_tools(monkeypatch, {})
    sent = _scripted(
        monkeypatch,
        [_tool_turn(("open_screen", '{"screen": "Leads"}')), _turn(content="I cannot do that.")],
    )
    events = [
        event
        async for event in service.run_copilot(PAYLOAD, realm="admin", tool_context=TOOL_CONTEXT)
    ]

    assert [event.navigate for event in events if event.navigate is not None] == []
    assert any(message["role"] == "tool" for message in sent[1])


# --- a proposal is checked against what the person wrote (D-833) -------------------------


_ASK_FIRST = "ask the person which failed tests they mean first"


async def test_a_proposal_is_planned_against_the_persons_own_messages(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The loop hands the planner the person's messages (not Pip's), latest last, and a
    grounding refusal goes back to the model rather than to a card."""
    payload = CopilotAskIn.model_validate(
        {
            "screen": {"route": "/c/x/agents/a", "title": "Agent", "realm": "client"},
            "question": "Fix the tests it failed",
            "history": [
                {"role": "user", "content": "hello"},
                {"role": "assistant", "content": "Hi, how can I help?"},
            ],
        }
    )
    said: list[Any] = []

    async def _plan(name: str, arguments: str, **kwargs: Any) -> Any:
        said.append(kwargs["said"])
        raise write_tools.WriteRefusedError(_ASK_FIRST)

    monkeypatch.setattr(write_tools, "plan_write", _plan)
    sent = _scripted(
        monkeypatch,
        [
            _tool_turn(("agent_tests_fix", "{}")),
            _turn(content="Which tests do you mean?"),
        ],
    )
    events = [event async for event in service.run_copilot(payload, tool_context=TOOL_CONTEXT)]
    assert said == [("hello", "Fix the tests it failed")]
    assert _ASK_FIRST in json.dumps(sent[1][-1])
    assert not [event for event in events if event.proposal is not None]


async def test_the_planner_is_told_which_line_or_campaign_is_on_screen(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: the page's own line or campaign never reaches the planner, so an id the model
    picked decides what is changed (19 Dec 2026)."""
    line_id = uuid.uuid4()
    seen: list[Any] = []

    async def _plan(name: str, arguments: str, **kwargs: Any) -> Any:
        seen.append(kwargs["on_screen"])
        raise write_tools.WriteRefusedError("no")

    monkeypatch.setattr(write_tools, "plan_write", _plan)
    for key, value in (
        ("inbound_line_id", str(line_id)),
        ("campaign_id", str(line_id)),
        ("campaign_id", "not an id"),
        ("agent_id", str(line_id)),
    ):
        payload = CopilotAskIn.model_validate(
            {
                "screen": {"route": "/c/x/inbound/a", "title": "Front desk", "realm": "client"},
                "question": "Write the script",
                "facts": [{"key": key, "label": "Id", "value": value}],
            }
        )
        _scripted(monkeypatch, [_tool_turn(("script_draft", "{}")), _turn(content="Why?")])
        _ = [e async for e in service.run_copilot(payload, tool_context=TOOL_CONTEXT)]
    assert seen == [
        actions_module.OnScreen("inbound_line", line_id),
        actions_module.OnScreen("campaign", line_id),
        None,
        None,
    ]


# --- area tools (D-893) -----------------------------------------------------------------


async def test_an_area_lookup_runs_the_read_tool_it_names_and_replays_the_area_call(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _fake_tools(monkeypatch, {"business_snapshot": "Last 7 days: 3 calls."})
    wire = json.dumps({"action": "business_snapshot", "args": {"days": 7}})
    sent = _scripted(
        monkeypatch,
        [
            _tool_turn(("reports_find", wire)),
            _tool_turn(("reports_find", wire)),
            _turn(content="Three calls."),
        ],
    )
    events = await _drain_with_tools()

    assert [(call["name"], json.loads(call["arguments"])) for call in seen] == [
        ("business_snapshot", {"days": 7, "by": None})
    ], "the repeat of the same area call is not run twice"
    replayed = sent[1][-2]["tool_calls"][0]["function"]
    assert replayed == {"name": "reports_find", "arguments": wire}
    running = [e.step.tool for e in events if e.step and e.step.status == "running"]
    assert running[0] == "business_snapshot"


async def test_an_area_action_reaches_the_registry_tool_and_its_tier(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    planned: list[tuple[str, dict[str, Any]]] = []

    async def _plan(name: str, arguments: str, **kwargs: Any) -> Any:
        planned.append((name, json.loads(arguments)))
        raise write_tools.WriteRefusedError("not now")

    monkeypatch.setattr(write_tools, "plan_write", _plan)
    body = {"action": "dnc_add", "args": {"lead_id": "L1", "reason": "manual"}}
    _scripted(
        monkeypatch,
        [_tool_turn(("leads_do", json.dumps(body))), _turn(content="I could not.")],
    )
    await _drain_with_tools()
    assert planned == [("dnc_add", {"lead_id": "L1", "reason": "manual"})]


async def test_a_wrong_area_argument_goes_back_to_the_model_with_the_schema(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _fake_tools(monkeypatch, {})
    body = {"action": "leads_search", "args": {"x": 1}}
    sent = _scripted(
        monkeypatch,
        [_tool_turn(("leads_find", json.dumps(body))), _turn(content="Sorry.")],
    )
    events = await _drain_with_tools()
    assert seen == []
    result = str(sent[1][-1]["content"])
    assert result.startswith("NOTHING was done.")
    assert "`x` is not an argument" in result and '"status"' in result
    assert [e.step.status for e in events if e.step] == ["running", "refused"]


async def test_a_malformed_tool_call_is_asked_for_once_more(
    google_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gemini's `MALFORMED_FUNCTION_CALL` is the model's own slip writing a call, not a
    filter: the loop tells it what broke and takes its second answer."""
    sent = _scripted_complete(
        monkeypatch,
        [
            chat.ChatOutcome(
                content="",
                finish_reason="function_call_filter: MALFORMED_FUNCTION_CALL",
                usage=None,
            ),
            chat.ChatOutcome(content="Done.", finish_reason="stop", usage=None),
        ],
    )
    events = await _drain_google()

    assert [e.text for e in events if e.text] == ["Done."]
    assert sent[1]["messages"][-1]["content"] == service.MALFORMED_CALL_NOTE


async def test_a_second_malformed_tool_call_is_answered_not_retried(
    google_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    malformed = chat.ChatOutcome(
        content="", finish_reason="function_call_filter: MALFORMED_FUNCTION_CALL", usage=None
    )
    _scripted_complete(monkeypatch, [malformed, malformed])
    events = await _drain_google()

    assert [e.text for e in events if e.text] == [service.NO_ANSWER_MESSAGE]


# --- e2e audit 5 Nov 2026: what Pip says matches what it did ----------------------------


def _agents_do(action: str, args: dict[str, Any], *, because: str | None) -> str:
    body: dict[str, Any] = {"action": action, "args": args}
    if because is not None:
        body["because"] = because
    return json.dumps(body)


async def test_an_actions_claim_is_not_shown_when_the_action_is_refused(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: the words a model writes beside an action ("I've created the agent") reach
    the person before the action ran and stay when it is refused (PIP-01), or the refused
    step shows the model's reason, with its tool names, to the owner (PIP-03)."""
    create = _agents_do(
        "agent_create",
        {"name": "Nightline", "direction": "outbound", "language_primary": "te-IN"},
        because="set the opening time",
    )
    _scripted(
        monkeypatch,
        [
            _tool_turn(("agents_do", create), content="I've created the agent. "),
            _turn(content="I could not create it from here."),
        ],
    )
    events = await _drain()

    said = "".join(e.text for e in events if e.text)
    assert "I've created the agent" not in said
    assert said == "I could not create it from here." + service.unchanged_line(
        actions_module.REFUSED_PLAIN
    )
    refused = [e.step for e in events if e.step is not None and e.step.status == "refused"]
    assert [step.detail for step in refused] == [actions_module.REFUSED_PLAIN]


async def test_a_final_claim_after_every_change_was_refused_is_withheld(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: after its only change was refused, the model's closing "the script has been
    updated" reaches the person (founder, Varsha, 23 Nov 2026); a closing answer that claims
    nothing still does."""
    create = _agents_do(
        "agent_create",
        {"name": "Nightline", "direction": "outbound", "language_primary": "te-IN"},
        because="set the opening time",
    )
    _scripted(
        monkeypatch,
        [_tool_turn(("agents_do", create)), _turn(content="Varsha's script has been updated.")],
    )
    events = await _drain()
    closing = service.unchanged_line(actions_module.REFUSED_PLAIN)
    assert "".join(e.text for e in events if e.text) == closing.lstrip()

    _scripted(
        monkeypatch,
        [_tool_turn(("agents_do", create)), _turn(content="I could not create it.")],
    )
    events = await _drain()
    assert "".join(e.text for e in events if e.text) == "I could not create it." + closing


async def test_a_claim_after_a_refusal_that_showed_no_step_still_ends_in_the_truth(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: a fill and an action asked for in one turn (refused with no step on screen)
    followed by "I've updated the opening line" leaves the answer empty: the claim is
    withheld and nothing said why. The loop closes it itself, so the admin console and a
    background job's summary, which have no closing line of their own, carry it too."""
    fill = json.dumps(
        {"because": "set the opening time", "items": [{"field_id": "open", "value": "09:00"}]}
    )
    create = _agents_do(
        "agent_create",
        {"name": "Nightline", "direction": "outbound", "language_primary": "te-IN"},
        because="set the opening time",
    )
    _scripted(
        monkeypatch,
        [
            _tool_turn(("set_fields", fill), ("agents_do", create)),
            _turn(content="I've updated the opening line."),
        ],
    )
    events = await _drain()
    said = "".join(e.text for e in events if e.text)
    assert said == service.unchanged_line(service.TWO_ACTS_PLAIN).lstrip()
    assert not [e for e in events if e.fill is not None or e.action is not None]


async def test_a_claim_beside_a_proposal_is_withheld_until_confirmed(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: "I've paused the campaign" written beside a confirm-tier proposal reaches
    the person, when nothing happens until they press Confirm; words that claim nothing
    still stand above the card."""
    card = cast(Any, type("Card", (), {"summary": "Pause the campaign.", "title": "Pause"})())

    async def _plan(name: str, arguments: str, **kwargs: Any) -> Any:
        return card

    monkeypatch.setattr(write_tools, "plan_write", _plan)
    for words, shown in (
        ("I've paused the campaign. ", ""),
        ("I can pause it once you confirm. ", "I can pause it once you confirm. "),
    ):
        _scripted(monkeypatch, [_tool_turn(("agent_tests_fix", "{}"), content=words)])
        events = [e async for e in service.run_copilot(PAYLOAD, tool_context=TOOL_CONTEXT)]
        assert [e.proposal for e in events if e.proposal is not None] == [card]
        assert "".join(e.text for e in events if e.text) == shown


async def test_a_proposed_step_is_labelled_as_suggested(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: the step under a Confirm card reads as done ("Paused the campaign") while
    nothing has happened until the person presses Confirm."""
    card = cast(Any, type("Card", (), {"summary": "Pause the campaign.", "title": "Pause"})())

    async def _plan(name: str, arguments: str, **kwargs: Any) -> Any:
        return card

    monkeypatch.setattr(write_tools, "plan_write", _plan)
    _scripted(monkeypatch, [_tool_turn(("campaign_pause", "{}"))])
    events = [e async for e in service.run_copilot(PAYLOAD, tool_context=TOOL_CONTEXT)]
    done = [e.step for e in events if e.step is not None and e.step.status == "done"]
    assert [step.label for step in done] == ["Suggested pausing the campaign"]


async def test_a_lookups_words_are_shown_when_the_turn_ends(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other half of the held-text rule: a turn that changes nothing has nothing to wait
    for, so its words are shown, before the next turn's."""
    _fake_tools(monkeypatch, {"calls_recent": "two calls"})
    _scripted(
        monkeypatch,
        [_tool_turn(("calls_recent", "{}"), content="Let me look. "), _turn(content="Two.")],
    )
    events = await _drain_with_tools()

    assert "".join(e.text for e in events if e.text) == "Let me look. Two."
    first_text = next(i for i, e in enumerate(events) if e.text)
    first_step = next(i for i, e in enumerate(events) if e.step is not None)
    assert first_text < first_step


async def test_a_misnamed_area_call_puts_no_schema_in_the_answer(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: running out of turns on a misnamed area call appends the area's schema
    (backticks, argument names) to the owner's answer (PIP-04), or the run is charged to
    the client's allowance though it answered nothing (PIP-16)."""
    wrong = _agents_do("agent_fly", {}, because=None)
    _scripted(monkeypatch, [_tool_turn(("agents_do", wrong)) for _ in range(service.MAX_TURNS + 2)])
    events = await _drain()

    said = "".join(e.text for e in events if e.text)
    assert said == service.EXHAUSTED_MESSAGE
    spend = events[-1].spend
    assert spend is not None and spend.unused is True


async def test_a_run_whose_writes_our_guards_refused_is_not_charged(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: a run whose only fill our own guard refused, ending in an explanation, is
    counted against the client's AI allowance like a good answer (PIP-16)."""
    refused = json.dumps(
        {"because": "set the opening time", "items": [{"field_id": "status", "value": "x"}]}
    )
    _scripted(
        monkeypatch, [_turn(arguments=refused), _turn(content="Status cannot be changed here.")]
    )
    events = await _drain()
    spend = events[-1].spend
    assert spend is not None and spend.unused is True


async def test_a_repaired_fill_is_charged_and_its_refusal_reads_as_tried_again(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: an accepted fill emits no step, so the panel shows the refused attempt
    before it as a failure the repair never undid (founder, F-1); or a run that did land a
    change is treated as wasted."""
    refused = json.dumps(
        {"because": "set the opening time", "items": [{"field_id": "status", "value": "x"}]}
    )
    repaired = json.dumps(
        {"because": "set the opening time", "items": [{"field_id": "open", "value": "09:00"}]}
    )
    _scripted(
        monkeypatch,
        [_turn(arguments=refused), _turn(content="Filled it.", arguments=repaired)],
    )
    events = await _drain()

    steps = [(e.step.tool, e.step.status) for e in events if e.step is not None]
    assert steps == [("set_fields", "refused"), ("set_fields", "done")]
    done = [e.step for e in events if e.step is not None and e.step.status == "done"]
    assert done[0].args == "" and done[0].detail == ""
    spend = events[-1].spend
    assert spend is not None and spend.unused is False


@pytest.mark.parametrize(
    ("answer", "claims"),
    [
        ("I've updated the opening line.", True),
        ("I have changed the goal for you.", True),
        ("I just set it to 9am.", True),
        ("Your script has been saved.", True),
        ("The agent is now live.", True),
        ("I have not changed anything.", False),
        ("I can update the opening line if you want.", False),
        ("Your opening line says hello.", False),
    ],
)
def test_claims_a_change_reads_a_past_tense_change(answer: str, claims: bool) -> None:
    assert service.claims_a_change(answer) is claims


async def test_a_claimed_change_with_no_tool_call_is_corrected(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: an answer that says it changed something, from a run that changed nothing
    and tried nothing, reaches the person unchallenged (PIP-05)."""
    _scripted(monkeypatch, [_turn(content="I've updated the opening line.")])
    events = await _drain()
    said = "".join(e.text for e in events if e.text)
    assert said == "I've updated the opening line." + service.NOTHING_CHANGED_LINE

    _scripted(monkeypatch, [_turn(content="Your opening line says hello.")])
    events = await _drain()
    assert "".join(e.text for e in events if e.text) == "Your opening line says hello."


# --- the number check (D-1075, `grounding.py`) ----------------------------------------


async def test_an_untraced_figure_is_sent_back_once_and_only_the_correction_is_shown(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: an answer giving a figure no lookup returned reaches the person, or the
    model is not told which figure it could not trace."""
    _fake_tools(monkeypatch, {"business_snapshot": "Last 30 days: 12 calls, 8 connected."})
    sent = _scripted(
        monkeypatch,
        [
            _tool_turn(("business_snapshot", '{"days": 30}')),
            _turn(content="You've had 14 calls this month."),
            _turn(content="You've had 12 calls in the last 30 days."),
        ],
    )
    events = await _drain_with_tools()

    assert len(sent) == 3
    assert sent[2][-1]["role"] == "user"
    assert "Your answer gives 14" in str(sent[2][-1]["content"])
    assert [e.text for e in events if e.text] == ["You've had 12 calls in the last 30 days."]


async def test_a_second_untraced_figure_is_shown_with_a_line_saying_it_was_not_checked(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One repair only: a figure the check cannot trace twice may be a reformatting it does
    not know, so the answer is shown and the person is told plainly."""
    _fake_tools(monkeypatch, {"business_snapshot": "Last 30 days: 12 calls, 8 connected."})
    sent = _scripted(
        monkeypatch,
        [
            _tool_turn(("business_snapshot", '{"days": 30}')),
            _turn(content="You've had 14 calls."),
            _turn(content="You've had 14 calls."),
        ],
    )
    events = await _drain_with_tools()

    assert len(sent) == 3
    said = "".join(e.text for e in events if e.text)
    assert said == "You've had 14 calls." + grounding.UNCHECKED_NUMBERS_LINE


# --- every call of a turn is answered ---------------------------------------------------


async def test_the_other_calls_of_a_turn_that_did_one_act_are_answered_not_dropped(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: a turn with two calls replays only the one that ran. The model is then never
    told the other did not happen, and Gemini's native endpoint refuses the next request for a
    `functionCall` with no `functionResponse`."""
    create = _agents_do(
        "agent_create",
        {"name": "Nightline", "direction": "outbound", "language_primary": "te-IN"},
        because="set the opening time",
    )
    sent = _scripted(
        monkeypatch,
        [
            _tool_turn(("agents_do", create), ("leads_search", "{}")),
            _turn(content="I could not create it."),
        ],
    )
    await _drain()

    replayed = [m for m in sent[1] if m.get("tool_calls")][-1]["tool_calls"]
    answers = [m for m in sent[1] if m["role"] == "tool"]
    assert [call["id"] for call in replayed] == ["call-0", "call-1"]
    assert [answer["tool_call_id"] for answer in answers] == ["call-0", "call-1"]
    assert str(answers[1]["content"]).startswith("Not run:")
    # What did not run has no result to point back at, so it may be asked for again.
    assert ("leads_search", "{}") not in service.visible_lookups(sent[1])


def test_a_lookup_left_out_by_the_cap_may_be_made_on_the_next_turn() -> None:
    """FAILS IF: "ask for the ones you still need" is followed by "you already ran this"."""
    asked: list[chat.ChatMessage] = [
        {"role": "user", "content": "how many?"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "a", "type": "function", "function": {"name": "calls", "arguments": "{}"}},
                {"id": "b", "type": "function", "function": {"name": "leads", "arguments": "{}"}},
            ],
        },
        {"role": "tool", "tool_call_id": "a", "content": "4 calls"},
        {"role": "tool", "tool_call_id": "b", "content": "Not run: you asked for more."},
    ]
    assert service.visible_lookups(asked) == {("calls", "{}")}
