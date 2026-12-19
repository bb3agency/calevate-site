"""The copilot's bounded tool-calling loop, and the server-side re-validation that is the
whole of its safety argument.

WHY THE MODEL IS CALLED FROM A REQUEST HANDLER (a departure, argued — `crm/assist.py`
makes the same one and `ops/secret_probes.py` makes its own).

CLAUDE.md says model providers are called from workers or the engine, never a request
handler. This calls one. The rule's purpose is to keep vendor latency off the
latency-critical path and off a blocking worker: the voice path is `apps/voice-runtime`
and is not this, and every hop here is `await`ed on an asyncio loop, so a slow Azure
occupies no thread. What `crm/assist.py` additionally pays — one pooled Postgres
connection held for the length of the round trip, because `Depends(db)`'s transaction is
open across it — THIS ROUTE DOES NOT PAY: it takes no `Depends(db)` at all. The gate, and
later the meter and the audit, each open their own short `tenant_session` and close it, so
no connection is held across a provider call. That is strictly better than the established
path and it is the reason a streaming route is affordable here at all.

THE ORDER IS `crm/assist.py`'s AND EVERY ARROW IS LOAD-BEARING: SUBJECT → GATE → RUN →
METER. `routes.py` is where it is spelled out; this module owns the RUN and hands back the
two facts the METER needs.

THE LOOP IS CAPPED AND THE CAP HAS A SENTENCE. A tool-calling loop that cannot end is a
spinner that never stops, which is the failure mode a person cannot act on. `MAX_TURNS`
turns, then an authored message telling them what to do instead.
"""

from __future__ import annotations

import asyncio
import functools
import json
import re
import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal
from uuid import UUID

import httpx
from whyb_shared.engine import (
    SARVAM_DEFAULT_LLM,
    azure_openai_base_url,
    google_native_base_url,
    google_openai_compat_base_url,
    keeps_default_temperature,
)
from whyb_shared.spoken_guard import (
    english_problem,
    has_indic_letters,
    textbook_note,
    textbook_words,
)

from apps.api.copilot import (
    action_log,
    admin_actions,
    admin_screens,
    admin_tools,
    areas,
    attachments,
    console_reads,
    coverage_actions,
    diagnostics,
    follow_up_actions,
    grounding,
    id_kinds,
    jobs,
    live_turn,
    navigation,
    routine_actions,
    run_control,
    step_results,
    write_tools,
)
from apps.api.copilot import admin_prompt as admin_prompt_module
from apps.api.copilot import charts as charts_module
from apps.api.copilot import prompt as prompt_module
from apps.api.copilot import tools as tools_module
from apps.api.copilot.actions import OnScreen
from apps.api.copilot.chart_spec import ChartSpec
from apps.api.copilot.identity import (
    ASSISTANT_NAME,
    IdentityEgress,
    identity_answer,
    question_touches_model_identity,
)
from apps.api.copilot.model_tiers import LONG_QUESTION_CHARS
from apps.api.copilot.owner_egress import OwnerEgress
from apps.api.copilot.owner_words import machine_words
from apps.api.copilot.quotes import owners_wording, quoted_in
from apps.api.copilot.sanitize import clean_value, strip_invisible
from apps.api.copilot.schemas import (
    CopilotActionEvent,
    CopilotAskIn,
    CopilotDiagnosis,
    CopilotDraftEvent,
    CopilotField,
    CopilotFillItem,
    CopilotJobEvent,
    CopilotNavigateEvent,
    CopilotProposalEvent,
    CopilotRealm,
    CopilotStepEvent,
    CopilotThoughtEvent,
)
from apps.api.copilot.step_labels import step_label
from apps.api.copilot.tools import ToolContext
from apps.api.core import provider_health
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from apps.workers import chat, gemini_native
from apps.workers.chat import TokenUsage
from apps.workers.extraction import (
    AZURE_PROVIDER,
    GOOGLE_PROVIDER,
    NO_CREDENTIAL_REASON,
    QUOTA_EXHAUSTED_REASON,
    SARVAM_CHAT_URL,
    SARVAM_PROVIDER,
    AssistCapability,
    TenantModelLeg,
    assist_capability,
    assist_unavailable,
    azure_credentials,
)
from apps.workers.redaction import redact

log = get_logger(__name__)

#: How many model turns one question may take.
#:
#: **SIX, RAISED FROM FOUR WHEN THE READ TOOLS LANDED, AND THE NUMBER IS THE LONGEST
#: USEFUL SHAPE RATHER THAN A ROUND ONE.** Four was "ask, correct a refused fill, ask
#: again, answer", which is still the longest FILL-only shape and is untouched. What four
#: cannot express is the shape this feature exists for: look something up, look something
#: up that depended on the first answer, then answer in prose — three turns before a word
#: is written, and a refused fill on top of that would have had nowhere to go. Six is that
#: chain (2 lookups + answer) with a refused fill and its correction still fitting behind
#: it, and one turn of slack; it is NOT sized to let a model browse.
#:
#: Each turn is a paid round trip AND — now that a turn can call a tool — up to
#: `tools.MAX_CALLS_PER_TURN` database round trips, so the cap is a spend bound and a load
#: bound as well as a latency one. It is deliberately the WEAKEST of the three brakes:
#: `TOTAL_BUDGET_S` bounds the wall clock whatever the turns do, and `MAX_ANSWER_TOKENS`
#: bounds each turn's output. Those two are the real safety valves; this one exists so a
#: model that loops on a tool it keeps mis-calling still ends with a sentence.
MAX_TURNS: Final = 6

#: The longest gap between two frames of a streamed answer before we give up on it.
#:
#: A READ timeout, not a total one, and the distinction is the whole reason this is not
#: `ASSIST_TIMEOUT_S`. A generation that takes ninety seconds is not a failure; ninety
#: seconds of silence is. 15s matches `ASSIST_TIMEOUT_S`'s per-leg budget for the same
#: reason it was chosen there — long enough for a first token, short enough that a person
#: does not sit in front of a dead stream.
STREAM_IDLE_S: Final = 15.0

#: The ceiling on ONE model turn's OUTPUT, in tokens — a safety valve, never a target
#: (`EXTRACTION_MAX_TOKENS`'s shape, on the surface that had no cap at all).
#:
#: WHY A STREAMED TURN NEEDS ONE: `STREAM_IDLE_S` bounds SILENCE and `TOTAL_BUDGET_S`
#: bounds the wall clock, so before this cap the only brake on a model that kept talking
#: was 90 seconds of paid output tokens — per turn, up to `MAX_TURNS` times. The prompt
#: asks for "a couple of sentences", so a well-formed answer never approaches this; the
#: number is sized to the LARGEST legitimate output, a `set_fields` call drafting several
#: full-length textarea values in Telugu (each field value is bounded at 2,000 chars by
#: `schemas._MAX_TEXT`, and Telugu runs ~2.1-2.3 tokens/word), with headroom, so the valve
#: can only fire on a runaway. A hit surfaces as `finish_reason == "length"`: prose simply
#: ends, and a truncated tool call fails `validate_fill`'s JSON parse and re-enters the
#: loop as an ordinary refusal — both visible, neither silent.
#:
#: ⚠ **IT IS NOW SENT ON THE GEMINI TURN TOO, AND THIS NOTE USED TO SAY IT COULD NOT BE.**
#: The old reading was that a keyless probe cannot settle whether Google's OpenAI-compat
#: surface accepts `max_tokens`, because "the endpoint answers an invalid key with 400
#: `INVALID_ARGUMENT` before validating the body". THAT PREMISE IS WRONG and the probe that
#: shows it is two requests, not one — the body is validated FIRST:
#:
#:   POST https://generativelanguage.googleapis.com/v1beta/openai/chat/completions
#:   Authorization: Bearer INVALID_KEY_PROBE          (both requests)
#:   {... "zzz_not_a_param": 16}  -> 400 `Invalid JSON payload received. Unknown name
#:                                   "zzz_not_a_param": Cannot find field.`
#:   {... "max_tokens": 16}       -> 400 `Please pass a valid API key`
#:
#: An unknown key is named and refused; `max_tokens` gets past the body parser and fails
#: only on the credential, which is exactly the discrimination the earlier session believed
#: it could not get. `max_completion_tokens` passes the same way. VERIFIED-VENDOR-ENDPOINT,
#: run against Google's own host from this container on 7 Sep 2026 (`ai.google.dev` itself
#: is still egress-blocked here — re-measured the same day — so the endpoint is the primary
#: source that could actually be read).
#:
#: WHAT IT WAS COSTING: the Gemini turn was the ONE leg with no output ceiling at all, up to
#: `MAX_TURNS` times per question, on a tenant's own metered model.
#:
#: ⚠ **THE GEMINI TRAP IS THE REASON THE NUMBER MATTERS MORE ON THAT LEG, AND IT IS WHY THIS
#: CEILING IS NOT LOWERED.** `engine.THINKING_TOKENS_SHARE_THE_REPLY_BUDGET` (VERIFIED, four
#: sources, `whyb_shared/engine.py`) records that a 2.5 flash / flash-lite model's
#: THINKING tokens draw on the same output budget, so a ceiling small enough to be spent on
#: thinking returns a candidate with NO content. 4,096 is sized to the largest legitimate
#: ANSWER and is many times the prompt's "a couple of sentences", and the state is not silent
#: if it ever happens anyway: the loop already answers an empty candidate with
#: `NO_ANSWER_MESSAGE` and logs the vendor's `finish_reason`, which is the discrimination an
#: operator needs. The other two traps this repository knows (`temperature-must-be-one`,
#: `max-tokens-becomes-max-completion-tokens`) belong to GPT-5-class models, which
#: `Settings.azure_openai_model` is typed `AzureOpenAIModel` — `gpt-4o-mini` |
#: `gpt-4.1-mini` — precisely so it cannot hold; a trap reader on this surface would be
#: mitigating a state the type forbids, and the change that widens that Literal is where it
#: belongs.
MAX_ANSWER_TOKENS: Final = 4096

#: The wall clock for the WHOLE loop, enforced with `asyncio.timeout` around it.
#:
#: WHY THIS DOES NOT HAVE TO FIT UNDER NGINX'S `proxy_read_timeout` — AND `crm/assist.py`'s
#: BUDGET DID. That constraint (`tests/assist_deadline_test.py`:
#: `2 * ASSIST_TIMEOUT_S + ASSIST_ROUTE_RESERVE_S < proxy`) is about a request whose
#: response arrives in ONE piece at the end: the edge sees nothing from the upstream for
#: the whole duration, and `proxy_read_timeout` bounds "time between two successive READ
#: operations from the proxied server" — so with one read, it bounds the whole request.
#: This response is a stream. FastAPI's SSE writer emits a `: ping` keep-alive comment
#: after 15s of producer silence (`fastapi/sse.py::_PING_INTERVAL`, installed 0.140), and
#: every text fragment is a read of its own, so the gap between reads is bounded by 15s
#: against the api vhost's 60s. `copilot/deadline_test.py` asserts both numbers out of
#: their real sources rather than trusting this paragraph.
#:
#: NO NGINX CHANGE IS NEEDED FOR BUFFERING EITHER, and this was checked rather than
#: recalled: FastAPI's SSE path sets `X-Accel-Buffering: no` on the response itself
#: (`fastapi/routing.py`, "For Nginx proxies to not buffer server sent events"), and
#: nginx's own documentation for that header reads "Sets the proxy buffering for this
#: connection. Setting this to 'no' will allow unbuffered responses suitable for Comet and
#: HTTP streaming applications" (nginxinc/nginx-wiki,
#: `source/start/topics/examples/x-accel.rst` @ master, read 27 Aug 2026 — `nginx.org` and
#: `docs.nginx.com` are both egress-blocked from this environment, so the vendor's own
#: wiki repository is the primary source actually read). `infra/nginx/` sets no
#: `proxy_ignore_headers`, which is the one directive that would switch that off — checked
#: by grep, not assumed. So `infra/` is untouched by this feature.
TOTAL_BUDGET_S: Final = 90.0

#: How much of `TOTAL_BUDGET_S` must be LEFT for the disclosed fallback to be worth starting.
#:
#: `STREAM_IDLE_S`, because that is the fallback's own whole-request timeout
#: (`_answer_via_sarvam` calls `chat.complete`, where `timeout_s` bounds the request rather
#: than the gap between frames). So this is not a guess at a margin: it is the most the
#: second leg can take, and a fallback that cannot fit it would be a paid round trip whose
#: answer arrives after the edge has already given up on the socket.
#:
#: THE DISCLOSED FALLBACK IS NOT WEAKENED BY THIS (D-127 G-7). It is available on every
#: failure that leaves room for it, which is every ordinary provider failure — an outage
#: answers in milliseconds. What it can no longer do is start after the budget is already
#: gone, which is the one case where it could not have finished anyway.
FALLBACK_RESERVE_S: Final = STREAM_IDLE_S

#: The standby's whole-request timeout. Its answer is one blocking completion, so the first
#: byte IS the whole answer, and `STREAM_IDLE_S` (a gap between frames) is the wrong bound:
#: on 27 Oct 2026 a client Pip question answered by Sarvam timed out at 15 s on Pip's full
#: prompt. The SSE keep-alive holds the edge open meanwhile (`deadline_test.py`), and the
#: question's own deadline still caps it (`_standby_timeout`).
STANDBY_ANSWER_S: Final = 60.0

#: Said when the question ran out of time: what happened, and what to do about it.
TIMED_OUT_TITLE: Final = f"{ASSISTANT_NAME} took too long to answer"
TIMED_OUT_DETAIL: Final = f"{ASSISTANT_NAME} did not finish in time. Nothing was changed."
TIMED_OUT_REMEDIATION: Final = "Ask again, or ask for one thing at a time."


#: The same two endings after something was already done: what was done is on a receipt
#: above, so the sentence never says nothing changed, and never invites the same request.
PART_DONE_DETAIL: Final = (
    f"{ASSISTANT_NAME} stopped before finishing its answer. What it already did is shown above."
)
PART_DONE_REMEDIATION: Final = "Check what is shown above, then ask for what is left."


def interrupted_problem(failure: BaseException, *, changed: bool = False) -> ProblemError:
    """What the person is told when a run fails part-way: a timeout says it ran out of time
    (they can ask a shorter question), anything else that it stopped. `changed`: the run had
    already changed something or started a background task."""
    timed_out = isinstance(failure, TimeoutError | httpx.TimeoutException)
    if timed_out:
        return ProblemError(
            kind="dependency",
            code="copilot_timed_out",
            title=TIMED_OUT_TITLE,
            detail=PART_DONE_DETAIL if changed else TIMED_OUT_DETAIL,
            remediation=PART_DONE_REMEDIATION if changed else TIMED_OUT_REMEDIATION,
        )
    return ProblemError(
        kind="dependency",
        code="copilot_interrupted",
        title=f"{ASSISTANT_NAME} stopped part-way",
        detail=PART_DONE_DETAIL if changed else f"{ASSISTANT_NAME} did not finish answering.",
        remediation=PART_DONE_REMEDIATION
        if changed
        else "Ask again — nothing on your screen was changed.",
    )


def _acted(event: CopilotEvent) -> bool:
    """Something happened that a second run of the question would do again or, on the standby,
    deny: a change made, a change left for approval, a background task started."""
    return event.action is not None or event.approval is not None or event.job is not None


def _standby_timeout(remaining_s: float) -> float:
    """The standby's request timeout: `STANDBY_ANSWER_S`, or less when the question has
    less left, never under `STREAM_IDLE_S` (a fallback with less room does not start)."""
    return max(STREAM_IDLE_S, min(STANDBY_ANSWER_S, remaining_s))


#: Said to the person when the loop runs out of turns with no refusal to explain it (it was
#: still looking things up). An authored sentence with an action in it, never a spinner
#: that stops.
EXHAUSTED_MESSAGE: Final = "I could not finish this in one go. Try asking for one thing at a time."
#: Out of turns after a refusal: the refusal's own reason is the action, so "one thing at a
#: time" (advice about a long question) is not given for a cause it does not fit.
EXHAUSTED_UNCHANGED: Final = "I could not finish this, and nothing was changed."
EXHAUSTED_PART_DONE: Final = "I could not finish all of this."
#: A step's own "so nothing changed" (`id_kinds.WRONG_ITEM_PLAIN`), dropped from a reason
#: when `EXHAUSTED_UNCHANGED` already says it.
_ALSO_UNCHANGED: Final = re.compile(r",? so nothing (?:was )?changed$", re.IGNORECASE)


def exhausted_text(reasons: Sequence[str], *, changed: bool) -> str:
    """What the person reads when the loop runs out of turns. One sentence about what did
    not happen, then the last refusal's reason, which says what to do; never a second
    "nothing was changed" after it."""
    said = "; ".join(
        reason if changed else _ALSO_UNCHANGED.sub("", reason)
        for reason in (r.strip().rstrip(".") for r in reasons)
        if reason
    )
    if not said:
        return EXHAUSTED_MESSAGE
    lead = EXHAUSTED_PART_DONE if changed else EXHAUSTED_UNCHANGED
    return f"{lead} {said[0].upper()}{said[1:]}."


#: The loop's own refusals as the owner reads them, for the out-of-turns message. What the
#: model is told sits beside each one in the loop and names its tools; these name nothing.
TWO_ACTS_PLAIN: Final = f"{ASSISTANT_NAME} tried to do two things at once"
JOB_HAS_NO_SCREEN_PLAIN: Final = "A background task cannot fill in a form or open a screen"

#: Said after an answer that claims a change when this run changed nothing (`claims_a_change`).
NOTHING_CHANGED_LINE: Final = "\n\nNothing was changed."

#: A first-person, past-tense account of a change: "I've updated…", "I have set…", "I
#: changed…", "…has been saved", "…is now live". A negation ("I have not changed") does not
#: match, because the verb must follow the subject directly. ENGLISH ONLY: a Telugu or Hindi
#: answer is never matched, since a hand-written word list in those languages is the
#: founder's to write, not code's; there the held-text rule (`_run_tool_loop`) and the
#: closing rules are the only guards.
_CHANGE_DONE_VERBS: Final = (
    r"updated|changed|set|saved|added|removed|deleted|created|applied|turned|"
    r"switched|paused|resumed|launched|published|filled|rewrote|rewritten|replaced|moved|"
    r"assigned|marked|renamed|edited|fixed|stopped|scheduled|booked|sent"
)
_CLAIMS_A_CHANGE_RE: Final = re.compile(
    rf"\bI(?:['\u2019]ve| have)?\s+(?:just\s+|now\s+|also\s+)?(?:{_CHANGE_DONE_VERBS})\b"
    rf"|\b(?:has|have)\s+been\s+(?:{_CHANGE_DONE_VERBS})\b"
    r"|\bis\s+now\s+live\b",
    re.IGNORECASE,
)


def claims_a_change(answer: str) -> bool:
    """Whether `answer` tells the person, in English, that a change was made."""
    return bool(_CLAIMS_A_CHANGE_RE.search(answer))


def unchanged_line(reason: str) -> str:
    """The sentence that ends an answer whose every change was refused: the refusal's own
    reason, so the person is never told a change was made that was not."""
    said = reason.strip().rstrip(".")
    if not said:
        return "\n\nNothing was changed."
    return f"\n\nNothing was changed. {said[0].upper()}{said[1:]}."


def _unless_claimed(held: Sequence[str], *, turn: int) -> Sequence[str]:
    """A turn's held words beside a proposal or a staged approval, or nothing when they say
    the change was made: until somebody presses Confirm or Approve nothing was, and the card
    under them says what would change."""
    if claims_a_change("".join(held)):
        log.info("copilot_proposal_claim_withheld", extra={"turn": turn})
        return ()
    return held


def _unchanged_close(reasons: Sequence[str], *, spoke: bool) -> str:
    """`unchanged_line` for the loop's last refusal, standing alone when no words precede it
    (the loop withheld a claim). Stripped: a fill refusal names a field by the screen's label."""
    line = strip_invisible(unchanged_line("; ".join(reasons)))
    return line if spoke else line.lstrip()


def silent_answer_line(*, fields: Sequence[str], actions: Sequence[str]) -> str:
    """What an answer that only filled fields or ran actions says, from what happened: the
    labels it filled and each action's own receipt sentence, never the model's account of
    them. Empty when it did neither."""
    said: list[str] = []
    if fields:
        named = list(dict.fromkeys(fields))
        listed = named[0] if len(named) == 1 else f"{', '.join(named[:-1])} and {named[-1]}"
        said.append(f"I changed {listed}.")
    said.extend(line.strip() for line in actions if line.strip())
    return " ".join(said)


#: Said when a model TURN ENDED WITH NO ANSWER IN IT — the defect this constant exists for.
#:
#: **A TURN THAT PRODUCES NO TEXT USED TO END THE RUN IN SILENCE**, and the observed symptom
#: was exactly that: a person asked for a summary of their week, `business_snapshot` ran and
#: rendered its card, the next turn came back with an empty `content` and no tool calls, and
#: the prose exit below returned having emitted a `spend` event and not one word. On the
#: wire that is a paid round trip, a database read and a debug card, with the question
#: unanswered — and NOTHING DOWNSTREAM CAN TELL IT FROM A GOOD ANSWER, because
#: `chat.ChatOutcome.content` is a `str` and `str(content or "")` collapses a JSON `null`
#: candidate and an empty string into the same value (`workers/chat.py::complete`). So the
#: loop cannot distinguish them either, and it does not try: BOTH are "no answer", and the
#: only honest response to a turn with no answer in it is to say so.
#:
#: This is a real state and not a hypothetical one. Google's own documentation says
#: `thinkingBudget: 0` disables thinking on 2.5 flash/flash-lite but that Gemini 3 Flash
#: models "do not support full thinking-off" — a candidate can come back with no content at
#: all (CLAUDE.md, the multi-provider paragraph; every `gemini-3.*` is `selectable=False` on
#: that ground). Azure's content filter is likewise an ORDINARY response carrying
#: `finish_reason: "content_filter"` and a null `content`, not an exception
#: (`workers/chat.py::_message_of`, from openai/openai-openapi @ master).
#: What the model is told after it wrote a tool call that could not be parsed. Gemini reports
#: it as finish reason `MALFORMED_FUNCTION_CALL` (through the OpenAI-compatible endpoint:
#: "function_call_filter: MALFORMED_FUNCTION_CALL"); developer reports trace it mostly to
#: unescaped quotes and newlines in long string arguments (discuss.google.dev, "MALFORMED_
#: FUNCTION_CALL finish reason happens too frequently", read 2 Nov 2026). Community
#: reports, not vendor documentation.
MALFORMED_CALL_NOTE: Final = (
    "Your last tool call could not be read because its arguments were not valid JSON. "
    "Make the call again with valid JSON: escape every double quote and line break inside a "
    "string, and keep each value to what the change needs. If a change is large, make it in "
    "smaller calls, one part of the script at a time."
)

#: An action written out as markup instead of called: a tag the model invents for a call
#: (`<agent_action>`, `<tool_call>`, `<function_call>`), or a fenced `tool_code` block.
_WRITTEN_CALL_RE: Final = re.compile(
    r"<\s*/?\s*(?:agent_action|tool_call|function_call|tool_code)\b|```\s*tool_code",
    re.IGNORECASE,
)
WRITTEN_CALL_NOTE: Final = (
    "You wrote an action out as text, so nothing ran and the person would have seen markup. "
    "Never write tags, XML or JSON for an action in your answer. Call the tool itself now, "
    "through function calling, with the same arguments."
)
WRITTEN_CALL_FAILED: Final = "I couldn't start that just now. Nothing was changed. Try again."


def writes_a_call(text: str) -> bool:
    """Whether `text` holds an action written out instead of called."""
    return bool(_WRITTEN_CALL_RE.search(text))


def _malformed_call(outcome: chat.ChatOutcome) -> bool:
    return "malformed_function_call" in (outcome.finish_reason or "").lower()


NO_ANSWER_MESSAGE: Final = (
    "I couldn't put an answer together this time. Please ask me again — nothing on your "
    "screen was changed."
)

#: The same event, when the provider says its own filter stopped the reply.
#:
#: A DIFFERENT SENTENCE BECAUSE IT IS A DIFFERENT INSTRUCTION TO THE PERSON: "ask again"
#: is the right advice after a dropped turn and the wrong advice after a filtered one,
#: where asking the identical question again reproduces it.
FILTERED_MESSAGE: Final = (
    "I couldn't answer that one — a safety check stopped the reply before any of it reached "
    "you. Try asking it a different way."
)

#: The same event, when the turn hit `MAX_ANSWER_TOKENS` before saying anything at all.
#:
#: Distinct from the ordinary truncation the loop already logs: there, prose reached the
#: screen and was cut off, which the person can see. Here the whole ceiling was spent
#: without a word arriving, so there is nothing on screen to explain it.
TRUNCATED_MESSAGE: Final = (
    "The answer ran past its length limit before any of it reached you — please ask for "
    "something narrower."
)

#: Finish reasons that mean A FILTER STOPPED IT rather than the model finishing.
#:
#: `content_filter` is the value OpenAI's own schema documents and the one Azure returns
#: (`workers/chat.py::_message_of`, openai/openai-openapi @ master, read 27 Aug 2026).
#: The rest are Gemini's own candidate finish reasons, lowercased, and how — or whether —
#: Google's OpenAI-compat surface spells them here is **UNVERIFIED**: `ai.google.dev` is
#: egress-blocked from this container. That is safe to leave unproven because the set only
#: ever picks a BETTER sentence: a value not in it falls to `NO_ANSWER_MESSAGE`, which is
#: still an answer. Nothing branches on it beyond the wording.
_FILTERED_FINISH_REASONS: Final = frozenset({"content_filter", "safety", "recitation", "blocklist"})

#: The longest ONE read tool may take before it is stopped and answered with a sentence.
#:
#: TEN SECONDS, AND THE NUMBER IS A FRACTION OF THE BUDGET RATHER THAN A GUESS AT A QUERY.
#: `TOTAL_BUDGET_S` is 90 and a useful answer is two or three lookups plus the turns that
#: read them, so a single lookup that has taken ten seconds has already cost more than the
#: whole shape should; letting it run costs the question. This is now the SECOND bound and
#: still not a redundant one: `db/session.py` cancels a single statement at
#: `Settings.db_statement_timeout_ms` (10s by default), which is per STATEMENT, while a
#: read tool may issue several — so the database bounds each query and this bounds the
#: lookup. When it was written there was no database-side bound at all.
READ_TOOL_BUDGET_S: Final = 10.0

#: What the model is told when it asks for a lookup it has already run this answer.
#: See `_run_read_tools` — it is a refusal rather than a second identical result.
_REPEAT_RESULT: Final = (
    "Not run: you already ran this exact lookup with these exact arguments while answering "
    "this question, and its result is earlier in this conversation. Use that result, or ask "
    "for something different."
)

#: What the model is told about the other calls of a turn that did one act. Every call of a
#: turn is answered: a model told nothing about one believes it ran. Gemini is also REPORTED to
#: refuse a turn whose calls and responses differ in number (google-gemini/gemini-cli issue
#: 1535, read 14 Dec 2026); its documentation does not say so.
_OTHER_CALL_NOT_RUN: Final = (
    "Not run: one change or screen at a time. Call it again now if the person still needs it."
)
_NOT_RUN: Final = "Not run:"

#: Said beside a proposal when the same turn asked for other changes too: the answer ends at
#: the card, so nothing else would tell the person the rest was not proposed.
MORE_CHANGES_LINE: Final = "Confirm this one first, then ask me for the rest."

#: The person's line for a lookup stopped at `READ_TOOL_BUDGET_S` (the model is told more).
READ_TIMED_OUT_PLAIN: Final = "That took too long to look up."

#: The person's line for a second screen change in one answer (the model is told why).
NAVIGATION_CAP_PLAIN: Final = f"{ASSISTANT_NAME} opens one screen per answer."

#: How many TIER 1 actions one question may perform. D-500.
#:
#: **THREE, AND IT IS A BLAST-RADIUS BOUND RATHER THAN A COST ONE.** `MAX_TURNS` already
#: bounds the round trips and `TOTAL_BUDGET_S` the wall clock; neither bounds the number of
#: things that CHANGED, and a Tier 1 action changes the database without anybody clicking.
#: A person asking for one agent gets one; a person asking for "an inbound and an outbound
#: agent" gets two and a sentence; a model that has decided to create seven is a model whose
#: run should end with an explanation rather than with seven rows. The cap is per ANSWER and
#: not per turn, because the thing worth bounding is what one question did.
#:
#: What happens at the cap is a refusal fed back to the model, not a silent stop: it still
#: gets to tell the person what it did and what it did not.
MAX_ACTIONS_PER_RUN: Final = 3


@dataclass(frozen=True, slots=True)
class RunLimits:
    """The three brakes on one run, and which kind of run it is (D-694).

    `INTERACTIVE_LIMITS` is exactly the three constants above, so an answer in the panel is
    bounded as it always was and `copilot/deadline_test.py` still measures the same
    numbers. `JOB_LIMITS` is a background job's: more turns and more changes, on a wall
    clock sized under the worker's `job_timeout` rather than under the edge's read timeout,
    because nobody's socket is waiting on it.
    """

    max_turns: int
    total_budget_s: float
    max_actions: int
    #: `interactive` answers in the panel; `job` runs in a worker with nobody watching, so
    #: it cannot fill a form, open a screen or start another job, and a confirm-tier action
    #: is staged in the Approvals inbox instead of being proposed.
    mode: Literal["interactive", "job"]
    #: The `copilot_jobs.id` a job run belongs to; None interactively.
    job_id: UUID | None = None


INTERACTIVE_LIMITS: Final = RunLimits(
    max_turns=MAX_TURNS,
    total_budget_s=TOTAL_BUDGET_S,
    max_actions=MAX_ACTIONS_PER_RUN,
    mode="interactive",
)

#: A background job's budget. 240 s is under `WorkerSettings.job_timeout` (300 s), so the
#: job ends with a sentence of its own rather than being cancelled by arq mid-write; 16
#: turns is enough to look up, act on a page of records and report, and 20 changes is the
#: blast-radius bound one request may cause unattended — everything past it waits for the
#: person to ask again.
JOB_TOTAL_BUDGET_S: Final = 240.0


def job_limits(job_id: UUID) -> RunLimits:
    return RunLimits(
        max_turns=16,
        total_budget_s=JOB_TOTAL_BUDGET_S,
        max_actions=20,
        mode="job",
        job_id=job_id,
    )


#: The tool that hands a request to a background job. Client realm only: jobs are an
#: account's, and the admin realm has none yet.
BACKGROUND_TOOL_NAME: Final = prompt_module.BACKGROUND_TOOL_NAME


def background_tool() -> dict[str, Any]:
    """The `run_in_background` definition — static, part of the client realm's prefix."""
    return prompt_module.function_tool(
        name=BACKGROUND_TOOL_NAME,
        description=(
            "Hand work too big for one answer (many lookups or records) to a background job. "
            "It keeps going after this answer, shows progress in the panel, and anything "
            "needing approval (calling, launching, publishing, spending) waits for them. Only "
            "for more than a few steps. Then say it started and they can watch it in the panel."
        ),
        parameters={
            "type": "object",
            "properties": {
                "goal": {
                    "type": "string",
                    "description": (
                        "What the job must do, written as an instruction to yourself, with "
                        "every detail the person gave. Do not include phone numbers."
                    ),
                }
            },
            "required": ["goal"],
            "additionalProperties": False,
        },
    )


#: The longest a step frame's `args` or `detail` preview may be, in characters.
#:
#: A DISPLAY bound, not a safety one: none of this is logged, and it goes only to the person
#: who asked, who may read what Pip read for them. What this bounds is a panel row: a tool result is
#: prose written for a model and can run to thousands of characters, and a step list that
#: rendered all of it would push the answer off the screen. 200 characters is about two
#: lines at the panel's width.
MAX_STEP_CHARS: Final = 200

#: What the done frame says when the assistant's usual model could not answer and a backup did
#: (D-694, D-127 G-6). G-6 requires two things and only two: that a DIFFERENT model wrote the
#: answer, and (on the leg with no tools) what that costs the person. The panel shows it as
#: one quiet line under the answer, so it is said in as few words as carry both; it names no
#: vendor (D-679) and no setting.
BACKUP_MODEL_DISCLOSURE: Final = (
    "Answered by our backup model because the usual one wasn't available."
)

#: The same sentence, worded for WHY the backup answered, where the reason changes what the
#: person should do: wait for a quota, or ask for the assistant to be switched on. Any other
#: reason reads as `BACKUP_MODEL_DISCLOSURE`.
_BACKUP_BY_REASON: Final[dict[str, str]] = {
    NO_CREDENTIAL_REASON: (
        "Answered by our backup model because the assistant isn't switched on for this account yet."
    ),
    QUOTA_EXHAUSTED_REASON: (
        "Answered by our backup model because this month's assistant use is used up."
    ),
}


#: Appended to `AssistCapability.disclosure` when the fallback leg answered.
#:
#: The fallback CANNOT FILL FIELDS, LOOK ANYTHING UP, OR OPEN A SCREEN (see
#: `_answer_via_sarvam`), and a person who asked it to and got prose back is owed the reason.
#: D-127 G-6's disclosure says which model wrote the answer; this says what that costs them,
#: which is the part they can act on.
#:
#: ⚠ NAVIGATION IS NAMED HERE BECAUSE D-524 ADDED A CAPABILITY AND THIS NOTE DID NOT MOVE.
#: The static prompt tells the model, on every leg, that it can take somebody to another
#: screen (`prompt.SYSTEM_PROMPT` job 5, `screens.render_directory`) — so on the one leg that
#: has no tools at all, an unamended note left it either claiming a move that never happened
#: or denying a screen that exists, which is the defect `screens.py` was written to end.
FALLBACK_NO_TOOLS_NOTE: Final = (
    " It can't look things up, change anything or open another screen right now."
)


#: The refusal when only the text-only standby could answer a question carrying files.
def attachments_unavailable() -> ProblemError:
    return ProblemError(
        kind="dependency",
        code="copilot_attachments_unavailable",
        title=f"{ASSISTANT_NAME} can't read files right now",
        detail=f"{ASSISTANT_NAME}'s usual AI model is unavailable, and its backup reads text only.",
        remediation="Try again in a few minutes, or ask without the files.",
    )


#: Appended, last, on the fallback leg only. See `_answer_via_sarvam`.
_NO_TOOL_NOTE: Final = (
    "CORRECTION for this turn only: the set_fields tool, every lookup tool (this "
    "account's calls, leads, campaigns, agents and performance), the "
    f"{navigation.OPEN_SCREEN_TOOL_NAME} tool that opens another screen, and every tool "
    "that proposes a change are NOT available to you right now. Do not call any of them, "
    "do not say you "
    "have filled anything in, do not say you have looked anything up, do not say you have "
    "opened or are opening a screen, and do not say you "
    "have suggested a change. Answer the question in words from what you can already see. "
    "If the person asked you to fill a field or change something, tell them the value they "
    "should type or the button they should press, and that you cannot do it for them this "
    "time. If they asked to be TAKEN to another screen, the list of screens above is still "
    "correct and you must not say the screen does not exist: name it, say where it sits in "
    "the sidebar, and say they will have to open it themselves this time. If they asked "
    "for a number about their business, say you cannot look it up "
    "right now — do not estimate one. If they asked you to rewrite or change something in "
    "their account (a script, an agent, a lead, a campaign, a setting), do not write out a "
    "new version: say in one or two sentences that you cannot change it right now, that "
    "nothing was changed, and that they can try again in a few minutes."
)

#: A request for a change, on the standby, is answered with a sentence and no model call.
#: The standby has no tools, so the best it can do with "rewrite my script" is a long draft
#: nobody asked to copy by hand; on 30 Oct 2026 that attempt spent the whole token ceiling
#: and showed nothing. Two shapes count: an imperative that opens the message ("rewrite…",
#: "please change…", "can you add…"), and a long brief (`LONG_QUESTION_CHARS`, the planning
#: tier's own threshold) that names a change anywhere. A how-to question ("how do I change
#: my script?") is neither, and still gets an answer in words.
_CHANGE_VERBS: Final = (
    r"re-?write|change|update|edit|modify|create|delete|remove|add|fix|replace|redo|"
    r"improve|rename"
)
_CHANGE_OPENING_RE: Final = re.compile(
    r"^\W*(?:(?:hi|hey|hello|pip)\b\W*)*"
    r"(?:(?:please|pls|kindly|can you|could you|would you|will you)\s+)?"
    rf"(?:{_CHANGE_VERBS})\b",
    re.IGNORECASE,
)
_CHANGE_ANYWHERE_RE: Final = re.compile(rf"\b(?:{_CHANGE_VERBS})\b", re.IGNORECASE)
_SCRIPT_RE: Final = re.compile(r"\bscripts?\b", re.IGNORECASE)


def asks_for_a_change(question: str) -> bool:
    """Whether the standby should decline `question` rather than attempt it."""
    if _CHANGE_OPENING_RE.search(question):
        return True
    return len(question) >= LONG_QUESTION_CHARS and bool(_CHANGE_ANYWHERE_RE.search(question))


def standby_change_refusal(question: str) -> str:
    """What the standby says instead of attempting a change it has no tools for."""
    what = "scripts" if _SCRIPT_RE.search(question) else "anything"
    return (
        f"I can't change {what} right now — my usual AI model isn't available. Nothing was "
        "changed. Try again in a few minutes."
    )


#: The standby's `finish_reason == "length"` with nothing said. Unlike `TRUNCATED_MESSAGE`
#: it does not ask for a narrower question: on this leg the cause is the leg, not the ask.
STANDBY_TRUNCATED_MESSAGE: Final = (
    "I couldn't finish that answer on the backup assistant. Nothing was changed. Try again "
    "in a few minutes."
)


#: The longest a model-supplied field id may be when it is quoted into a refusal reason.
#: DERIVED from the wire contract rather than retyped, so it moves if `CopilotField.id`'s
#: ceiling ever does and a real id is never cut whatever that ceiling becomes. See
#: `validate_fill` for why the bound exists at all.
#:
#: READ BY `getattr` RATHER THAN BY IMPORTING `annotated_types.MaxLen`, which is the
#: precedent `scripts/check_list_bounds.py::_bounding_parameter` already set for reading
#: Pydantic v2's constraint metadata: `annotated_types` is pydantic's own dependency and
#: not one this project declares, so duck-typing it keeps an undeclared package out of an
#: import line.
_MAX_REASON_ID: Final[int] = max(
    length
    for constraint in CopilotField.model_fields["id"].metadata
    if (length := getattr(constraint, "max_length", None)) is not None
)


#: A fill whose `because` is not words of the latest message (D-833, `prompt.set_fields_tool`).
#: Names no value: the reason reaches a log line, the next turn and, if turns run out, the
#: person's panel.
UNQUOTED_FILL_REASON: Final = (
    "`because` is not words of the person's latest message, so that message did not ask for "
    "this: answer it instead, and fill only if it asks for a change, copying its words exactly"
)
#: `UNQUOTED_FILL_REASON` as the owner reads it; also the owner's line for an unquoted action.
UNQUOTED_FILL_PLAIN: Final = "It did not match what your latest message asked for"
#: An action that runs at once whose `because` is not words of the latest message.
UNQUOTED_ACTION_REASON: Final = (
    "`because` is not words of the person's latest message, so they did not ask for this "
    "change. Ask them whether they want it; if they say yes, call it again quoting their "
    "words in `because`."
)


def _because_of(call: chat.ToolCall) -> object:
    """The `because` of an action call: on the area call the model sent (`call.wire`), where
    the registry call's own arguments do not carry it, else on the call itself."""
    source = call.wire or call
    try:
        body = json.loads(source.arguments or "")
    except ValueError:
        return None
    return body.get("because") if isinstance(body, dict) else None


#: A tool call too broken to name a field, as the owner reads it.
MALFORMED_FILL_PLAIN: Final = f"{ASSISTANT_NAME}'s changes came back incomplete"


class FillRefusedError(Exception):
    """The model asked for a write this request does not permit.

    `reasons` go BACK to the model as a tool result (the loop's one legitimate use of its
    remaining turns) and name field ids, because that is what it can act on. `plain` says the
    same to the owner, by the field's label and with no ids, and is what reaches the screen.
    `grounded_ids` are the fields this call named when it was grounded — its `because`
    quoted the latest message, or it repaired a grounded call — and empty otherwise. A repair
    of this fill inherits the grounding for those fields and no others. `field_ids` are the
    screen's fields the call named, so the panel can tell a refusal a later fill made good
    from one that left a field unwritten (`CopilotStepEvent.field_ids`).
    """

    def __init__(
        self,
        reasons: Sequence[str],
        *,
        plain: Sequence[str] | None = None,
        grounded_ids: frozenset[str] = frozenset(),
        field_ids: Sequence[str] = (),
    ) -> None:
        self.reasons = tuple(reasons)
        self.plain = tuple(plain) if plain is not None else (MALFORMED_FILL_PLAIN,)
        self.grounded_ids = grounded_ids
        self.field_ids = tuple(field_ids)
        super().__init__("; ".join(reasons))

    @property
    def grounded(self) -> bool:
        return bool(self.grounded_ids)


@dataclass(frozen=True, slots=True)
class CopilotSpend:
    """What one copilot answer cost, who wrote it, and — when the run knows it — on which
    model.

    It satisfies `crm/assist.py::MeterableAssist` structurally — `.usage` and `.capability`,
    the two things metering is entitled to know — so that ONE metering path prices the
    re-summarise, the script draft and this. `model` is the third, added for D-478's Gemini
    leg (see below): it is not part of the `MeterableAssist` Protocol, and the copilot route
    reads it off this concrete type to pass to `meter_assist`, so the other two surfaces are
    untouched. A richer result beyond these would be an invitation to price a surface
    differently.

    `usage is None` means WE DO NOT KNOW WHAT THIS COST, never that it was free, and
    `meter_assist` already handles the two causes differently (a free Sarvam leg is logged;
    an uncounted Azure answer fires `ai_assist_unmeterable`). See `_sum_usage` for the
    multi-turn rule, which is where this could most easily have become a lie.

    `model` IS THE MODEL THE LEDGER MUST NAME, and it is carried rather than re-derived
    because the answering leg is the only place it is known (D-478). On Azure it is `None` —
    `meter_assist` reads the live `azure_openai_model` setting, because Azure answers under a
    deployment id and the model behind it is an operator switch. On the Gemini leg it is the
    account's own model id, which `rates.llm_inr_per_ktok` prices directly; handing `None`
    there would meter a Gemini answer at the Azure model's price on an append-only ledger.
    """

    usage: TokenUsage | None
    capability: AssistCapability
    model: str | None = None
    #: The turns of a leg that died before its answer finished: paid, but the answer the
    #: person got (or the refusal) came from elsewhere. Our cost, never their fair-use count
    #: (`crm/assist.meter_assist(unused=)`).
    unused: bool = False


@dataclass(slots=True)
class PaidTurns:
    """The paid turns of a run that no `spend` event has handed over yet.

    `spend` is emitted at the END of a run, so a consumer that stops early — a browser that
    closed the panel, a background job cancelled between steps — never receives it, and
    the turns already completed (each a paid provider round trip) would reach no ledger
    (hard rule 7). The consumer passes one of these in and, when it stops early, meters
    `outstanding()`. `_answer_stream` points it at the answering leg's turns; `run_copilot`
    clears it as it hands over a `spend` event, so nothing is metered twice."""

    turns: list[chat.ChatOutcome] | None = None
    capability: AssistCapability | None = None
    model: str | None = None

    def outstanding(self) -> CopilotSpend | None:
        """What the completed turns cost, once, or None when there is nothing unmetered."""
        if not self.turns or self.capability is None:
            return None
        spend = CopilotSpend(
            usage=_sum_usage(self.turns),
            capability=self.capability,
            model=self.model,
            unused=True,
        )
        self.turns = None
        return spend


@dataclass(frozen=True, slots=True)
class CopilotEvent:
    """One step of an answer. Exactly one of the members is set.

    `spend` is emitted exactly once, last, on every path that reached a provider — the
    route needs it whether the answer was good, refused or exhausted, because a completed
    model turn is money spent regardless of what it said.

    `proposal` is a WRITE tool's output and it is NOT a change: `write_tools.py` mints it
    from reads alone, and it becomes a change only when a person posts its token back to
    `POST /v1/copilot/confirm`. It sits beside `fill` rather than inside it because the two
    are different promises — a fill lands in local form state and is undone by a keystroke,
    a proposal is an offer to touch the database.
    """

    text: str | None = None
    fill: tuple[CopilotFillItem, ...] | None = None
    proposal: CopilotProposalEvent | None = None
    #: One tool call, as it happens (D-500). TWO of these per call — `running`, then a
    #: terminal one — and they are the only member of this union that is not exactly one
    #: per answer. Purely observational: a `step` changes nothing and the browser may drop
    #: every one of them without losing an outcome, which is what makes it safe to emit for
    #: reads as well as for actions.
    step: CopilotStepEvent | None = None
    #: A TIER 1 action that HAS ALREADY RUN. Beside `proposal` rather than inside it,
    #: because the two are opposite promises: a proposal is an offer with nothing behind it
    #: yet, this is a receipt for a database write. The browser must never render them the
    #: same way, so the wire does not let it confuse them.
    action: CopilotActionEvent | None = None
    #: A SCREEN TO OPEN (D-524). Beside `action` rather than inside it, because the browser
    #: has to DO something with this one and does nothing with a receipt — a consumer that
    #: rendered them through one path would either navigate on an agent_create or ignore a
    #: navigation. At most one per answer (`navigation.MAX_NAVIGATIONS_PER_RUN`).
    navigate: CopilotNavigateEvent | None = None
    #: The request was handed to a BACKGROUND JOB (D-694). Interactive runs only.
    job: CopilotJobEvent | None = None
    #: A confirm-tier action a JOB reached, now waiting in the Approvals inbox. Job runs
    #: only — an interactive run proposes instead.
    approval: write_tools.StagedApproval | None = None
    #: A chart or table a read tool built from the account's data (D-934). The browser
    #: draws it; the model was told its figures in words. Interactive runs only.
    chart: ChartSpec | None = None
    #: A fragment of the model's one-line plan for this turn (`live_turn`): shown live as
    #: the Thinking line, never part of the answer, never logged or stored.
    thought: CopilotThoughtEvent | None = None
    #: A script draft this run started (`run_control.note_draft_started`).
    draft: CopilotDraftEvent | None = None
    spend: CopilotSpend | None = None


# --- the re-validation, which is the security argument ------------------------------


def _value_is_legal(field: CopilotField, value: object) -> str | None:
    """`None` if this value may be written to this field, else the reason it may not.

    `None` (clearing a field) is legal on every type: "the caller never said" has to be
    expressible, and a copilot that could set a field but never unset one would leave a
    person with a wrong value and no way to ask for it to be removed.
    """
    if value is None:
        return None
    if field.type == "bool":
        # `isinstance(True, int)` is True in Python, so the order of these checks matters
        # everywhere EXCEPT here — this is the one branch that wants bool and nothing else.
        return None if isinstance(value, bool) else "expects true or false"
    if isinstance(value, bool):
        # And this is the other side of the same trap: a bare `True` would satisfy an
        # `isinstance(value, int)` test on a number field and be written as 1.
        return "expects a value, not true/false"
    if field.type == "number":
        return None if isinstance(value, int | float) else "expects a number"
    if not isinstance(value, str):
        return "expects text"
    if field.type == "select":
        if not field.options:
            # A select whose options nobody declared has no value this server can PROVE is
            # legal. Passing the model's word through would be exactly the trust OWASP
            # LLM01 #4 says not to place in it, and the browser can fix it by declaring the
            # options — so this is a refusal rather than an allowance.
            return "is a dropdown with no options declared, so no value can be checked"
        if value not in {option.value for option in field.options}:
            return "is not one of that dropdown's options"
    return None


def _pips_textbook_words(
    field: CopilotField, value: object, said: Sequence[str]
) -> list[tuple[str, str]]:
    """The textbook words (with their spoken forms) Pip wrote into a line callers hear.

    The check is the shared spoken guard (`spoken_guard.textbook_words`, the language's
    spoken-style list), so a word added to the list is refused here too. A textbook word
    that the field already held or the person wrote in any of their messages is theirs, not
    Pip's, and is let through (`quotes.owners_wording`): only Pip's own writing is judged.
    """
    if field.spoken_language is None or not isinstance(value, str):
        return []
    language = field.spoken_language
    current = field.value if isinstance(field.value, str) else None
    theirs = set(textbook_words(owners_wording(current, said), language))
    return [swap for swap in textbook_words(value, language) if swap not in theirs]


def spoken_line_problem(field: CopilotField, value: object, said: Sequence[str]) -> str | None:
    """Why this value may not go into a line callers hear, or None (D-832)."""
    swaps = _pips_textbook_words(field, value, said)
    if not swaps:
        return None
    return f"is a line callers hear and uses textbook words they do not say: {textbook_note(swaps)}"


#: `_value_is_legal`'s reasons as the owner reads them, after the field's label.
_PLAIN_VALUE_PROBLEMS: Final[dict[str, str]] = {
    "expects true or false": "needs yes or no",
    "expects a value, not true/false": "needs a value, not yes or no",
    "expects a number": "needs a number",
    "expects text": "needs text",
    "is a dropdown with no options declared, so no value can be checked": (
        "has no choices that can be checked"
    ),
    "is not one of that dropdown's options": "has no such choice",
}


def _plain_problem(field: CopilotField, value: object, said: Sequence[str], problem: str) -> str:
    """The owner's version of one field's refusal: its label, never its id."""
    label = field.label
    swaps = _pips_textbook_words(field, value, said)
    if swaps:
        return f"{label} used words callers do not say: {textbook_note(swaps)}"
    if problem.startswith("is an instruction to the agent"):
        return f"{label} must be written in plain English"
    return f"{label} {_PLAIN_VALUE_PROBLEMS.get(problem, 'could not be filled in')}"


def instruction_problem(field: CopilotField, value: object, question: str) -> str | None:
    """Why this value may not go into an instruction the in-call model reads, or None
    (D-831): instructions are plain English, and only the lines callers hear are in the call
    language. Indic text the field already held or the person typed in their question is
    theirs, so a fill carrying it is let through: only Pip's own writing is judged."""
    if not field.instruction or not isinstance(value, str):
        return None
    if english_problem(field.id, value) is None or has_indic_letters(
        f"{field.value or ''}\n{question}"
    ):
        return None
    return (
        "is an instruction to the agent: write it in plain English; only the lines the agent "
        "says are in the call language"
    )


def person_said(payload: CopilotAskIn) -> tuple[str, ...]:
    """The person's own messages in this conversation, latest last: what a tool's
    `grounded` check reads (D-833). Pip's turns are left out; they are not the person's."""
    return (*(turn.content for turn in payload.history if turn.role == "user"), payload.question)


#: The fact by which a line's or campaign's page says which one it is
#: (`InboundLineScreen.tsx`, `CampaignScreen.tsx`).
_ON_SCREEN_FACTS: Final[Mapping[str, Literal["inbound_line", "campaign"]]] = {
    "inbound_line_id": "inbound_line",
    "campaign_id": "campaign",
}


def on_screen_of(payload: CopilotAskIn) -> OnScreen | None:
    """The Inbound line or campaign whose page the question was asked on, if it was."""
    for fact in payload.facts:
        kind = _ON_SCREEN_FACTS.get(fact.key)
        if kind is not None:
            try:
                return OnScreen(kind, UUID(fact.value))
            except ValueError:
                return None
    return None


def validate_fill(
    payload: CopilotAskIn, arguments: str, *, grounded_for: frozenset[str] = frozenset()
) -> tuple[CopilotFillItem, ...]:
    """The model's `set_fields` arguments, re-checked against THIS REQUEST. Raises
    `FillRefusedError` naming every item that failed.

    THE MODEL'S CLAIM ABOUT WHAT IS WRITABLE IS WORTHLESS, and the vendor says so about
    the payload itself: "the model does not always generate valid JSON, and may
    hallucinate parameters not defined by your function schema. Validate the arguments in
    your code before calling your function" (openai/openai-openapi `openapi.yaml` @ master,
    `ChatCompletionMessageToolCallChunk`, read 27 Aug 2026). OWASP GenAI LLM Top 10 2026
    LLM01 #4 states the same rule as a design constraint: hold state-change capability in
    application code, not in the model.

    ALL-OR-NOTHING, and that is a deliberate choice against the friendlier one. A partial
    apply — write the six that were fine, drop the one that was not — gives the person a
    form in a state neither they nor the copilot described, and one Undo that only undoes
    part of it. One call, one outcome, one Undo.

    `because` must be words of `payload.question` (D-833, `prompt.set_fields_tool`): a fill
    resting on an earlier, answered request is refused with the rest of the reasons.
    `grounded_for` waives that for the REPAIR of a fill this run already grounded — a call
    naming only fields the grounded call named. A repair answers our refusal rather than
    the person, so it often quotes nothing of theirs; a call that adds a field the grounded
    one did not name is a new request and must quote the person itself.

    EVERY REASON NAMES ITS FIELD, because the refusal is fed back to the model on the next
    turn and "one of your fields was wrong" is not something it can act on. Field IDS are
    named; field VALUES never are — a reason string reaches a log line and a person's
    screen, and a value may be the very thing `sanitize` exists to keep off both. The
    owner's copy (`FillRefusedError.plain`) names the field by its label instead.
    """

    def malformed(reason: str) -> FillRefusedError:
        # Nothing could be read, so the grounding this call was given passes to its repair.
        return FillRefusedError([reason], grounded_ids=grounded_for)

    try:
        parsed = json.loads(arguments or "")
    except ValueError as exc:
        raise malformed("the tool call was not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise malformed("the tool call was not an object")
    raw_items = parsed.get("items")
    if not isinstance(raw_items, list):
        raise malformed("`items` was missing or was not an array")
    if not raw_items:
        raise malformed("`items` was empty — nothing to fill")

    by_id = {field.id: field for field in payload.fields}
    said = person_said(payload)
    items: list[CopilotFillItem] = []
    reasons: list[str] = []
    plain: list[str] = []
    named = frozenset(
        raw["field_id"]
        for raw in raw_items
        if isinstance(raw, dict) and isinstance(raw.get("field_id"), str)
    )
    grounded = quoted_in(parsed.get("because"), (payload.question,)) or (
        bool(named) and named <= grounded_for
    )
    if not grounded:
        reasons.append(UNQUOTED_FILL_REASON)
        plain.append(UNQUOTED_FILL_PLAIN)
    seen: set[str] = set()
    for raw in raw_items:
        if not isinstance(raw, dict):
            reasons.append("one item was not an object")
            plain.append(MALFORMED_FILL_PLAIN)
            continue
        raw_field_id = raw.get("field_id")
        if not isinstance(raw_field_id, str) or not raw_field_id:
            reasons.append("one item named no field")
            plain.append(MALFORMED_FILL_PLAIN)
            continue
        # THE ID IS THE MODEL'S TEXT, so it is bounded before it is quoted into a reason.
        # A reason goes back into the NEXT turn's prompt and, when the loop runs out,
        # onto the person's screen: an unbounded id is a model that can grow its own
        # context and paste a wall of text into somebody's panel. A real field id is
        # `_MAX_ID` long by `schemas.CopilotField`, so nothing legitimate is truncated —
        # and a truncated id still fails the lookup below, which is the right answer.
        field_id = raw_field_id[:_MAX_REASON_ID]
        if field_id in seen:
            # Two writes to one field in one call: the second silently wins, and which one
            # that is depends on iteration order. Refused rather than resolved, because
            # there is no correct answer and a person cannot see the collision.
            reasons.append(f"`{field_id}` was set twice in one call")
            known = by_id.get(field_id)
            plain.append(f"{known.label if known else 'One field'} was given two values")
            continue
        seen.add(field_id)
        field = by_id.get(field_id)
        if field is None:
            reasons.append(f"`{field_id}` is not a field on this screen")
            plain.append("One of the fields is not on this screen")
            continue
        if not field.writable:
            reasons.append(f"`{field_id}` is not writable")
            plain.append(f"{field.label} cannot be changed here")
            continue
        value = raw.get("value")
        problem = (
            _value_is_legal(field, value)
            or spoken_line_problem(field, value, said)
            or instruction_problem(field, value, payload.question)
        )
        if problem is not None:
            reasons.append(f"`{field_id}` {problem}")
            plain.append(_plain_problem(field, value, said, problem))
            continue
        # THE EGRESS HALF OF THE INVISIBLE-CHARACTER RULE. The browser highlights a preview
        # of this value and then writes it; a tag-block character here makes the two
        # different strings, and the person approves the one they can see.
        items.append(CopilotFillItem(field_id=field_id, value=clean_value(value)))

    if reasons:
        raise FillRefusedError(
            reasons,
            plain=list(dict.fromkeys(plain)),
            grounded_ids=named if grounded else frozenset(),
            # Only ids this screen declared: the model's other strings never reach the panel.
            # A string first: a list or object id is unhashable and `in by_id` would raise.
            field_ids=[
                raw["field_id"]
                for raw in raw_items
                if isinstance(raw, dict)
                and isinstance(raw.get("field_id"), str)
                and raw["field_id"] in by_id
            ],
        )
    return tuple(items)


# --- the provider legs ---------------------------------------------------------------


def chat_leg(provider: str, *, model: str | None) -> chat.ChatLeg | None:
    """The ONE map from the ANSWERING provider to an addressed `chat.ChatLeg`, or None if
    this deployment holds no credential for it.

    Keyed on `capability.provider` — the provider the selector decided answers — NOT on the
    tenant's own provider, because a substituted account (its own provider cannot serve this
    leg) is answered by Azure while its `tenant_leg.provider` is something else. One function
    rather than a `_azure_leg`/`_google_leg` pair, so the provider→(dialect, base URL,
    credential) triple is stated in exactly one place (the "one resolver" D-478 asks for):

    * **`azure`** — `azure_credentials()` is THE reader of the three Azure settings, and the
      wire model is the DEPLOYMENT id (D-410/D-417), not the model name. `model` is unused
      here: Azure answers under the operator's deployment regardless of which account it is
      standing in for.
    * **`google`** — Gemini over its OpenAI-compat surface (D-478). The base URL is
      `google_openai_compat_base_url()`, the one verified emitter of the Developer API host
      (`scripts/check_model_residency.py` grants it the tree's single host literal); the wire
      model is the account's own Gemini id (`model`); the key is `gemini_api_key`. Bearer
      auth, STREAMED since D-694 (`chat.stream` carries the tool-call evidence).
    """
    settings = get_settings()
    if provider == AZURE_PROVIDER:
        credentials = azure_credentials()
        if credentials is None:
            return None
        resource, api_key, deployment = credentials
        return chat.ChatLeg(
            url=f"{azure_openai_base_url(resource)}/chat/completions",
            api_key=api_key,
            wire_model=deployment,
            dialect="openai",
        )
    if provider == GOOGLE_PROVIDER:
        if not settings.gemini_api_key or model is None:
            return None
        return chat.ChatLeg(
            url=f"{google_openai_compat_base_url()}/chat/completions",
            api_key=settings.gemini_api_key,
            wire_model=model,
            dialect="google",
        )
    return None


def _sum_usage(
    turns: Sequence[chat.ChatOutcome], *, unreported_turn: bool = False
) -> TokenUsage | None:
    """The whole loop's cost as one quantity (`chat.sum_usage`).

    ONE `usage_events` ROW PAIR PER USER ACTION, not per model turn: `read_ai_quota`'s
    `requests_used` is a `COUNT(DISTINCT ref)` over the paid unit types, so N rows for one
    question would make the request count and the rupee ceiling disagree about the same
    month.

    A turn that reported no usage (or, with `unreported_turn`, a stream cut before its
    terminal frame) makes the sum the REPORTED part, marked `incomplete`: the ledger records
    what is known and the meter raises `ai_usage_incomplete` (founder, 18 Oct 2026). It is
    `None` only when no turn reported, which `meter_assist` alarms as unmeterable.
    """
    parts: list[TokenUsage | None] = [outcome.usage for outcome in turns]
    if unreported_turn:
        parts.append(None)
    return chat.sum_usage(parts)


def _no_answer_sentence(finish_reason: str | None) -> str:
    """What to say when a completed model turn contained no answer. Never an empty string.

    ONE function for every leg — the two streamed ones and the
    Sarvam fallback — because "the turn said nothing" is a property of the OUTCOME and not
    of the transport, and three sites deciding it separately is how two of them would end
    up silent again.
    """
    if finish_reason is not None and finish_reason.lower() in _FILTERED_FINISH_REASONS:
        return FILTERED_MESSAGE
    if finish_reason == "length":
        return TRUNCATED_MESSAGE
    return NO_ANSWER_MESSAGE


async def _answer_via_sarvam(
    payload: CopilotAskIn,
    capability: AssistCapability,
    *,
    live: str = "",
    realm: CopilotRealm = "client",
    timeout_s: float = STANDBY_ANSWER_S,
) -> AsyncIterator[CopilotEvent]:
    """The disclosed fallback: one non-streamed answer, in prose, with NO tools.

    **NOT STREAMED, AND NO TOOLS, AND BOTH ARE HONEST LIMITS RATHER THAN DESIGN.** Whether
    Sarvam's OpenAI-compatible chat supports `tools` or `stream_options` is **UNVERIFIED**
    — this environment holds no Sarvam key and their documentation was not read this
    session — and sending a parameter a provider does not support risks a 400, which would
    turn a working fallback into a refusal. So the fallback does the thing every
    OpenAI-compatible endpoint certainly does: one blocking completion, emitted as a single
    text event. It answers questions and it cannot fill a field, look anything up or open a
    screen, and `FALLBACK_NO_TOOLS_NOTE` is how the person is told that rather than left to
    discover it.

    The answer's usage rides `CopilotSpend` so `meter_assist` can record it at our cost:
    Sarvam 105B is priced per token (10 Oct 2026) and the standby is absorbed by us, never
    charged to the client (`crm/assist._meter_standby`).
    """
    settings = get_settings()
    if not settings.sarvam_api_key:  # pragma: no cover - unreachable via the selector
        raise assist_unavailable(capability)
    if asks_for_a_change(payload.question):
        # No model call, so no spend: nothing was paid for (the `identity_answer` precedent).
        log.info("copilot_standby_declined_change")
        yield CopilotEvent(text=standby_change_refusal(payload.question))
        return
    # Counted as its own leg (`standby`): Sarvam failing here means the assistant has no
    # answer left, and running out of Sarvam credit (API errors once credits run out,
    # sarvam.ai/api-pricing, 10 Oct 2026) also stops post-call extraction.
    async with provider_health.watch("standby", SARVAM_PROVIDER, model=SARVAM_DEFAULT_LLM):
        outcome = await chat.complete(
            chat.ChatLeg(
                url=SARVAM_CHAT_URL,
                api_key=settings.sarvam_api_key,
                wire_model=SARVAM_DEFAULT_LLM,
                dialect="sarvam",
            ),
            # THE SAME PROMPT, PLUS ONE CORRECTION AT THE END. `build_messages` tells the model
            # to call `set_fields`, and on this leg there is no such tool — a model told to use
            # a capability it has not been given answers "I've filled that in for you" and fills
            # nothing, which is the one failure mode worse than saying no. The correction goes
            # LAST rather than into the shared prompt, so the cacheable prefix stays byte
            # identical for the leg that has a cache (`prompt.py`, point 1).
            [
                *masked_messages(build_messages(payload, live, realm)),
                {"role": "system", "content": _NO_TOOL_NOTE},
            ],
            timeout_s=timeout_s,
            temperature=0.2,
            # The same safety valve as the Azure turn. `max_tokens` is on Sarvam's own
            # client's fourteen-key request body (VERIFIED-VENDOR-SDK, `workers/chat.py::
            # _request_body`), so unlike `tools` it is safe to send here — and this leg is
            # PRICED (`billing/rates.SARVAM_LLM_INR_PER_MTOK`, ₹73.20/Mtok out), so a runaway
            # is real spend.
            max_tokens=MAX_ANSWER_TOKENS,
            # Reasoning off. Left unset, Sarvam reasons by default ("Default is 'medium'";
            # null disables it), its trace arrives in `reasoning_content`, which this answer
            # does not read, and its tokens bill as completion tokens
            # (docs.sarvam.ai/api-reference-docs/chat/chat-completions, read 30 Oct 2026).
            # On 30 Oct 2026 that spent the whole `max_tokens` and left `content` empty.
            reasoning_effort="off",
        )
    if outcome.finish_reason == "length":
        # The same operator signal the tool-capable legs give: the answer shown is cut short
        # and the ceiling was spent.
        log.warning("copilot_answer_truncated", extra={"provider": SARVAM_PROVIDER})
    # THE FALLBACK IS SUBJECT TO THE SAME RULE AS THE LOOP: a leg that answered nothing
    # says so. This one is the last rung of the ladder, so silence here is silence for the
    # whole question — there is nothing left to fall back to.
    unsaid = (
        STANDBY_TRUNCATED_MESSAGE
        if outcome.finish_reason == "length"
        else _no_answer_sentence(outcome.finish_reason)
    )
    yield CopilotEvent(text=strip_invisible(outcome.content or unsaid))
    yield CopilotEvent(
        spend=CopilotSpend(usage=outcome.usage, capability=capability, model=SARVAM_DEFAULT_LLM)
    )


def masked_messages(messages: list[Any]) -> list[Any]:
    """Every message's text through `redact()`, for the standby leg (D-788).

    The standby's terms permit training on what it is sent (SECURITY-COMPLIANCE §4), and
    the owner's consent names the models that answer Pip, not this one. So whatever the
    account consented to, this leg receives a number as `[phone ••NN]`: the question, the
    screen, the history and the live block alike. Masking the assembled list rather than
    each input is what keeps a future input from reaching the standby unmasked. It carries
    no tool results and no files (the standby has no tools; `attachments_unavailable`).

    List-form content (OpenAI content parts) keeps only its text parts, each masked: a part
    this function cannot read — an image, a file — is dropped rather than passed through,
    so the rule holds for an input shape nobody sends this leg yet."""
    return [
        {**message, "content": _masked_content(message["content"])}
        if "content" in message
        else message
        for message in messages
    ]


def _masked_content(content: Any) -> Any:
    if isinstance(content, str):
        return redact(content).text
    if isinstance(content, list):
        return [
            {**part, "text": redact(part["text"]).text}
            for part in content
            if isinstance(part, dict)
            and part.get("type") == "text"
            and isinstance(part.get("text"), str)
        ]
    return content


# --- the loop -------------------------------------------------------------------------


def build_messages(
    payload: CopilotAskIn,
    live: str,
    realm: CopilotRealm,
    attached: attachments.Attached = attachments.NOTHING_ATTACHED,
) -> list[Any]:
    """This realm's message list. THE ONE PLACE the realm picks a prompt (D-499).

    Two prompts, two prefixes, two caches — `prompt.SYSTEM_PROMPT` for a business owner and
    `admin_prompt.ADMIN_SYSTEM_PROMPT` for an operator. The ORDER inside each is identical
    and is argued once, in `prompt.py`'s module docstring; neither builder re-decides where
    untrusted content sits.

    A branch here rather than a `realm` parameter on `prompt.build_messages`, because the
    two differ in their CONSTANTS and in nothing else: a single function reading one of two
    module-level strings would put the realm switch inside the file whose whole subject is
    the client prompt, where the next reader would not look for it.
    """
    block = attachments.render_texts(attached)
    if realm == "admin":
        messages = admin_prompt_module.build_admin_messages(payload, live, block)
    else:
        messages = prompt_module.build_messages(payload, live, block)
    if attached.pictures or attached.pdfs:
        # PICTURES AND PDFS RIDE THE LAST USER MESSAGE, after its text (`content_parts`).
        last = messages[-1]
        messages[-1] = {**last, "content": attachments.content_parts(last["content"], attached)}
    return messages


def _shared_reads() -> tuple[tools_module.ReadTool, ...]:
    """The account reads both realms carry. D-698: `console_reads.CONSOLE_READ_TOOLS`
    follows `READ_TOOLS`, so the earlier tools keep their place in the cacheable prefix."""
    return (*tools_module.READ_TOOLS, *console_reads.CONSOLE_READ_TOOLS)


def realm_read_tools(realm: CopilotRealm) -> tuple[tools_module.ReadTool, ...]:
    """The read tools of ONE realm, in a FIXED order. The single enumeration (D-499).

    `tool_array` shows these to the model and `_read_tool_registry` runs them, and both go
    through this function so the schema list and the executable set cannot disagree about
    what exists — the property `tools.py` argues for being a registry at all, now held
    across two realms.

    THE ADMIN REALM GETS BOTH SETS, and the order is platform-first. An operator's own
    tools (roster, triage board, ops state, runbooks) answer the questions that have no
    account behind them; the client tools then answer about the ONE account whose page is
    open, under that account's own RLS, and refuse with a sentence when none is
    (`run_read_tool`'s tenant-scope guard). Giving the admin realm a strict superset is
    what makes "the tenant currently being viewed" a real capability rather than a second
    implementation of six tools that already exist.
    """
    if realm == "admin":
        return (*admin_tools.ADMIN_READ_TOOLS, *_shared_reads())
    # A routine is one client person's; an operator has none in the account, so the admin
    # surfaces do not carry a read that could only refuse (D-816). The troubleshoot reads
    # (D-935) are client-only too: the admin twin is `admin_diagnose`, one tool for any client.
    # D-938: help and the connection check are client-only for the same reason.
    # D-940: the Follow-ups reads too; the admin realm has no Follow-ups screen.
    return (
        *_shared_reads(),
        *routine_actions.ROUTINE_READS,
        *diagnostics.DIAGNOSE_READS,
        *coverage_actions.COVERAGE_READS,
        *charts_module.CHART_READS,
        # D-943: appended, so every earlier tool keeps its place in the cached prefix.
        *console_reads.PROMO_READS,
        *follow_up_actions.FOLLOW_UP_READS,
    )


def _read_tool_registry(realm: CopilotRealm) -> Mapping[str, tools_module.ReadTool]:
    """This realm's read tools by name, for `tools.run_read_tool`.

    NOT ONE FLAT NAMESPACE ACROSS BOTH REALMS. A client caller naming `platform_tenants`
    must be told there is no such tool, not that they may not use it: the second sentence
    tells them the admin console has one, which is an information leak with no upside, and
    the permission check that would produce it exists for callers who could plausibly hold
    the permission.
    """
    return {tool.name: tool for tool in realm_read_tools(realm)}


def tool_array(realm: CopilotRealm, *, account_open: bool = True) -> list[dict[str, Any]]:
    """Every tool the model is offered, in a FIXED order, IDENTICAL ON EVERY REQUEST OF
    THIS SURFACE.

    THREE SURFACES, EACH ONE FIXED LIST (D-816): the client realm; the admin realm with a
    client's account open (`account_open`, i.e. the run has a tenant); and the admin realm on
    a console screen with none. Each carries exactly the tools that surface can run:

    * The CLIENT write tools are not in the admin realm at all. An admin principal has a
      tenant only inside a view-as session (`core/auth` marks the principal impersonating
      exactly when it carries a tenant), and `actions.assistant_closed_to` refuses every one
      of them there because
      `copilot:use` is withheld from view-as; with no tenant, `actor_for` returns None and
      they refuse as having no account. They were ~45 schemas that could only ever answer
      with a refusal, and about half of every admin request.
    * With no account open, the tenant-scoped read tools refuse before reading
      (`tools.run_read_tool`), so the console surface omits them and keeps every
      platform-scoped one. They are appended LAST when an account is open, so the two admin
      surfaces share the longest possible cached prefix.

    `account_open` is ignored in the client realm, whose array has one form. Its default is
    the admin surface that offers the most, so a caller that does not say gets every read
    tool rather than silently losing some.

    ONE COMPOSER FOR BOTH REALMS, so there is still one answer to "what tools exist" and
    the cacheable prefix has one definition per surface. `set_fields` comes first because it
    was first and because moving it would change the prefix for no gain; the read tools
    follow in `realm_read_tools` order, and the proposing write tools last in registration
    order.

    **THE RULE IS NOT "NEVER VARY", IT IS "BYTE-IDENTICAL WITHIN A REALM", AND D-499 IS
    WHERE THAT DISTINCTION HAD TO BE MADE.** Prompt caching keys on a leading run of
    identical tokens: *"A minimum of 1,024 tokens in length"*, *"The first 1,024 tokens in
    the prompt must be identical"*, over *"both the messages array and tool definitions"*
    (MicrosoftDocs/azure-ai-docs, `articles/foundry/openai/includes/
    how-to-prompt-caching-content.md` @ main, read 1 Sep 2026). A SURFACE is a stable
    partition of requests — three populations, three caches, each hit by its own traffic. A
    per-SCREEN or per-ROLE array is the thing that destroys caching, because it partitions
    the traffic into slices too small and too numerous to keep warm.

    NOTHING IS GATED BY SCREEN, BY WHICH TENANT, OR BY ROLE. A caller who may not use a
    read tool is refused INSIDE it by `tools.run_read_tool`, which is where the check has to
    exist anyway: a schema the model was never shown is obscurity, not an access control.
    What a surface leaves out is only what can never run on it. `copilot/tools_test.py` and
    `copilot/tool_surfaces_test.py` pin the byte-identity and the three lists.
    """
    if realm == "admin":
        account_reads = [tool for tool in _shared_reads() if tool.scope == "tenant"]
        return [
            prompt_module.set_fields_tool(),
            *[_read_schema(tool) for tool in admin_tools.ADMIN_READ_TOOLS],
            *[_read_schema(tool) for tool in _shared_reads() if tool.scope != "tenant"],
            *admin_actions.admin_action_schemas(),
            admin_screens.admin_open_screen_tool(),
            *([_read_schema(tool) for tool in account_reads] if account_open else []),
        ]
    return [
        prompt_module.set_fields_tool(),
        # D-893: every client read and action, as two tools per area (`areas.py`). The
        # registry behind them is unchanged; `area_surface().resolve` turns a call back into
        # the registry call it names.
        *[dict(tool) for tool in area_surface().tools],
        # NAVIGATION AND THE BACKGROUND JOB, CLIENT-REALM ONLY (D-524, D-694). `screens.py`
        # is an inventory of the CLIENT console and there is no admin equivalent.
        navigation.open_screen_tool(),
        background_tool(),
    ]


@functools.cache
def area_surface() -> areas.AreaSurface:
    """The client realm's area tools, built once per process from the registries."""
    return areas.build_surface(realm_read_tools("client"), write_tools.WRITE_TOOLS)


def offered_names(realm: CopilotRealm, *, account_open: bool = True) -> list[str]:
    """Every registry name the model can reach on this surface, in wire order: a flat
    tool's own name, or each action of an area tool."""
    surface = area_surface()
    names: list[str] = []
    for tool in tool_array(realm, account_open=account_open):
        name = str(tool["function"]["name"])
        names += list(surface.actions[name]) if surface.is_area_tool(name) else [name]
    return names


#: What the panel says about an area call the model wrote in the wrong shape and is told
#: how to write again.
AREA_RETRY_DETAIL: Final = "Asked in the wrong form; Pip is asking again."


def _dispatch_calls(
    realm: CopilotRealm, calls: Sequence[chat.ToolCall]
) -> tuple[list[chat.ToolCall], tuple[chat.ToolCall, str] | None]:
    """The registry calls the model's calls name, and the first area call that names none.

    The admin realm offers no area tool, so its calls pass through. An area call that names
    no action, or carries arguments that action does not take, is returned with the
    sentence the model reads (`areas.AreaCallError`), so the loop hands it back."""
    if realm != "client":
        return list(calls), None
    surface = area_surface()
    resolved: list[chat.ToolCall] = []
    for call in calls:
        try:
            resolved.append(surface.resolve(call))
        except areas.AreaCallError as refused:
            return resolved, (call, refused.reason)
    return resolved, None


def _read_schema(tool: tools_module.ReadTool) -> dict[str, Any]:
    return prompt_module.function_tool(
        name=tool.name, description=tool.description, parameters=tool.parameters
    )


async def _run_one_read_tool(
    call: chat.ToolCall,
    *,
    context: ToolContext | None,
    registry: Mapping[str, tools_module.ReadTool],
    links: bool = True,
) -> tuple[CopilotStepEvent, str]:
    """One read call, run under its own clock, as (its terminal step frame, its result),
    with the rows a listing tool offered on the frame (`step_results`; `links` False drops
    their client-route links, on the admin realm).

    **THE PER-CALL BUDGET IS THE POINT OF THIS FUNCTION.** `run_read_tool` never raises,
    and when this was written nothing bounded how long it could take, because the
    deployment set no `statement_timeout` at all. It does now (`db/session.py`), but that
    bounds ONE STATEMENT and a lookup may issue several, so one lookup against a lock or a
    bad plan could still burn
    the whole of `TOTAL_BUDGET_S` and turn a question into either a fallback answer with
    no tools or a "the assistant stopped part-way" body. A stopped lookup is a SENTENCE
    the model can act on — the same shape every other failure in `run_read_tool` already
    takes — so the person is told what could not be read instead of waiting 90 seconds
    for nothing.

    IT ALSO MAKES THE STEP TIMING TRUE. The frames used to be built after `gather`
    returned, so every call in a batch reported the duration of the slowest one — the
    exact number a person watching the panel is trying to find out. Timing here, beside
    the await, is per call because the await is per call.
    """
    with step_results.collecting() as offered:
        frame, result = await _run_one_read_tool_timed(call, context=context, registry=registry)
    if frame.status == "done":
        frame = frame.model_copy(update={"results": offered.event(links=links)})
    return frame, result


async def _run_one_read_tool_timed(
    call: chat.ToolCall,
    *,
    context: ToolContext | None,
    registry: Mapping[str, tools_module.ReadTool],
) -> tuple[CopilotStepEvent, str]:
    """`_run_one_read_tool`'s body: the call under its per-call budget."""
    started_at = time.monotonic()
    try:
        async with asyncio.timeout(READ_TOOL_BUDGET_S):
            result = await tools_module.run_read_tool(
                call.name, call.arguments, context=context, registry=registry
            )
    except TimeoutError:
        # The tool NAME and nothing else: the arguments were composed by the model out of
        # screen content and the result is the caller's own data (hard rule 6).
        log.warning("copilot_tool_timeout", extra={"tool": call.name})
        timed_out = (
            f"`{call.name}` took too long to answer and was stopped. Tell the user you "
            "could not look that up just now, and do not invent the answer."
        )
        frame = _step_end(call, status="failed", detail=READ_TIMED_OUT_PLAIN, started_at=started_at)
        return frame, timed_out
    if not result.strip():
        # A BLANK TOOL RESULT IS SILENCE ONE LAYER DOWN. `run_read_tool` contracts to
        # return a sentence the model can act on, so this is its bug rather than a state —
        # but the cost of it lands here as a `role: "tool"` message with no content, which
        # some providers reject outright and every model reads as "nothing happened".
        # Answered with our own sentence, and logged so the tool that did it can be found.
        log.warning("copilot_tool_blank", extra={"tool": call.name})
        result = (
            f"`{call.name}` came back with nothing at all. Tell the user you could not "
            "look that up, and do not invent the answer."
        )
    if isinstance(result, diagnostics.DiagnosisText):
        # D-935: the checklist rides on the step frame; the model got the text.
        verdict = result.diagnosis.verdict
        frame = _step_end(call, status="done", detail=verdict, started_at=started_at)
        return frame.model_copy(update={"diagnosis": diagnosis_event(result.diagnosis)}), result
    # A REFUSAL FROM A READ TOOL IS STILL A `done` STEP, and that is honest rather than
    # lazy: `run_read_tool` answers a permission refusal, an unknown tool and an empty
    # result with the same kind of sentence, and this function cannot tell them apart
    # without parsing our own prose. A TIMEOUT is different — we know that one, so it is
    # `failed`. The result is the step's line only when it is in the person's words: a
    # refusal names a permission or a tool and tells the model what to do, and the answer
    # already says it plainly.
    frame = _step_end(call, status="done", detail=_owner_line(result), started_at=started_at)
    return frame, result


#: The `[agent_id <uuid>]` tags a lookup gives the model so its actions can name a row.
_ID_TAG: Final = re.compile(r"\s*\[[a-z_]+ [0-9a-fA-F-]{8,}\]")


def _owner_line(text: str) -> str:
    """`text` as a step's line: without its id tags, and nothing at all when what is left
    still names Pip's machinery (`owner_words`)."""
    shown = _ID_TAG.sub("", text)
    return "" if machine_words(shown) else shown


async def _run_read_tools(
    calls: Sequence[chat.ToolCall],
    *,
    context: ToolContext | None,
    registry: Mapping[str, tools_module.ReadTool],
    steps: list[CopilotStepEvent],
    already_run: set[tuple[str, str]],
    charts_out: list[ChartSpec] | None = None,
    links: bool = True,
) -> list[dict[str, object]]:
    """Every read call of ONE turn, executed, as the `role: "tool"` messages that answer them.

    CONCURRENTLY, because independent calls in one turn are independent: "how are calls
    going and which leads are hot" is two lookups with no ordering between them, and running
    them in series doubles the person's wait for nothing. Each opens and closes its OWN
    `tenant_session` (`tools.run_read_tool`), so concurrency here costs a bounded handful of
    pooled connections for the length of a SELECT rather than one held across the stream.

    ONE MESSAGE PER CALL, IN THE ORDER THE MODEL ISSUED THEM, INCLUDING THE ONES WE
    REFUSED, and that is not politeness: a provider rejects a tool result whose
    `tool_call_id` it never issued, and — worse — rejects the NEXT request if an issued
    call has no result at all. So an unknown tool name, a permission refusal, an
    over-the-cap call and a repeat each get an answer rather than silence.
    `run_read_tool` never raises and `_run_one_read_tool` swallows only its own timeout,
    so `gather` needs no `return_exceptions`.

    **A REPEAT IS NOT RUN TWICE.** `already_run` carries the (name, arguments) whose results
    the model can still see (`visible_lookups`; an older result is cleared and may be asked
    for again), so a model that asks for the identical lookup on the next turn is told that
    it already has the result instead of being served it again. Nothing about the second answer
    could differ — the same tool, the same arguments, inside one question — so re-running it
    buys a database round trip and a paid turn and changes nothing, and the loop converges on
    a sentence rather than on `MAX_TURNS`. It is keyed on the ARGUMENT STRING as the model
    wrote it: two spellings of the same JSON run twice, which is the safe direction (a
    duplicate lookup, not a withheld one).
    """
    permitted = list(enumerate(calls))[: tools_module.MAX_CALLS_PER_TURN]
    over_cap = list(enumerate(calls))[tools_module.MAX_CALLS_PER_TURN :]
    fresh: list[int] = []
    repeats: list[int] = []
    for index, call in permitted:
        # Keyed on the call as the model wrote it, which is what the history replays
        # (`visible_lookups`); for an area call that is the `<area>_find` call.
        sent = call.wire or call
        key = (sent.name, sent.arguments)
        (repeats if key in already_run else fresh).append(index)
        already_run.add(key)

    # The charts these tools build reach the browser as `chart` frames (D-934); the
    # collector is shared by reference with the tasks `gather` copies the context into.
    with charts_module.collecting() as built:
        results = await asyncio.gather(
            *(
                _run_one_read_tool(calls[index], context=context, registry=registry, links=links)
                for index in fresh
            )
        )
    if charts_out is not None:
        charts_out.extend(built)
    # INDEXED, NOT KEYED ON `tool_call_id`. An id is the model's own string and
    # `chat._tool_calls_of` defaults a missing one to "" — two of those in one turn would
    # collide in a dict and pair a call with another call's timing and result.
    contents: list[str] = [""] * len(calls)
    frames: dict[int, CopilotStepEvent] = {}
    for index, (frame, result) in zip(fresh, results, strict=True):
        contents[index], frames[index] = result, frame
    for index in repeats:
        contents[index] = _REPEAT_RESULT
        # The model already holds the answer, so to the person this is the same lookup, not
        # a step that did not finish. NOTHING RAN, SO NOTHING IS TIMED — see `_step_end`.
        frames[index] = _step_end(calls[index], status="done", detail="", started_at=None)
    for index, _ in over_cap:
        contents[index] = (
            f"Not run: you asked for more than {tools_module.MAX_CALLS_PER_TURN} "
            "lookups in one turn. Ask for the ones you still need."
        )
    steps.extend(frames[index] for index, _ in permitted)
    return [
        {"role": "tool", "tool_call_id": call.id, "content": contents[index]}
        for index, call in enumerate(calls)
    ]


def _assistant_tool_message(
    outcome: chat.ChatOutcome, calls: Sequence[chat.ToolCall]
) -> dict[str, object]:
    """The assistant turn that ISSUED these tool calls, replayed back into the message list.

    Required, not decorative: a `role: "tool"` message whose matching assistant `tool_calls`
    entry is missing is an orphan the provider refuses. The refusal-feedback path below
    builds the same shape for the single `set_fields` call, and this is that shape for N.
    """
    message: dict[str, object] = {
        "role": "assistant",
        "content": outcome.content or None,
        "tool_calls": [chat.replayed_tool_call(call) for call in calls],
    }
    return _with_native_parts(message, outcome)


def _with_native_parts(message: dict[str, object], outcome: chat.ChatOutcome) -> dict[str, object]:
    """Carry Gemini-native parts (thought signatures included) on the replayed turn, so
    `gemini_native.request_body` sends them back exactly as received (D-781). Only a native
    turn has any, and only a native turn reads them."""
    if outcome.native_parts:
        message["_native_parts"] = [dict(part) for part in outcome.native_parts]
    return message


#: One model turn, as the events `chat.stream` yields — text fragments, then ONE terminal
#: `StreamEvent` carrying the `ChatOutcome`. Both tool-capable legs stream since D-694: the
#: Gemini leg used to be non-streamed (D-478) because its streamed tool-call deltas carry no
#: `index`, and `chat.stream` now reads an index-less delta on that dialect as a whole call
#: (see there for the evidence and the UNKNOWN that remains).
_TurnRunner = Callable[
    [chat.ChatLeg, Sequence[chat.ChatMessage], Sequence[Mapping[str, object]]],
    AsyncIterator[chat.StreamEvent],
]


#: The temperature Pip answers at, where the model lets us choose: low, because a fill must
#: copy the person's words rather than paraphrase them.
ANSWER_TEMPERATURE: Final = 0.2


def answer_temperature(leg: chat.ChatLeg) -> float | None:
    """`ANSWER_TEMPERATURE`, or None (send no temperature) on a Gemini 3 model, where Google
    warns a lowered temperature can loop (`engine.TEMPERATURE_KEEP_DEFAULT`, D-786)."""
    return None if keeps_default_temperature(leg.wire_model) else ANSWER_TEMPERATURE


def streamed_turn(
    leg: chat.ChatLeg,
    messages: Sequence[chat.ChatMessage],
    tools: Sequence[Mapping[str, object]],
) -> AsyncIterator[chat.StreamEvent]:
    """The streamed turn: `chat.stream` verbatim. `timeout_s` is a READ timeout here.

    `max_tokens` is sent on both legs: see `MAX_ANSWER_TOKENS` for the probe that settled
    it against Google's own endpoint."""
    return chat.stream(
        leg,
        messages,
        timeout_s=STREAM_IDLE_S,
        temperature=answer_temperature(leg),
        tools=tools,
        tool_choice="auto",
        max_tokens=MAX_ANSWER_TOKENS,
    )


def _with_tool_result(
    messages: Sequence[chat.ChatMessage],
    outcome: chat.ChatOutcome,
    call: chat.ToolCall,
    result: str,
) -> list[chat.ChatMessage]:
    """The conversation plus "you called this, here is what happened".

    ONE builder for both tool families rather than two copies of the same eight lines. The
    assistant turn has to be replayed WITH its `tool_calls` array and the tool turn has to
    carry the matching `tool_call_id`, or the provider rejects the next request outright —
    which is the kind of detail that gets subtly wrong in the second copy.

    `result` is authored by us and names ids and shapes only: it becomes prompt text, and a
    refusal that quoted a value would put that value in front of the provider (hard rule 6).

    The turn's other calls are replayed and answered too, in the order the model made them
    (`_OTHER_CALL_NOT_RUN`).
    """
    made = list(outcome.tool_calls)
    at = made.index(call.wire or call)
    return [
        *messages,
        _with_native_parts(
            {
                "role": "assistant",
                "content": outcome.content or None,
                "tool_calls": [chat.replayed_tool_call(other) for other in made],
            },
            outcome,
        ),
        *(
            {
                "role": "tool",
                "tool_call_id": other.id,
                "content": result if index == at else _OTHER_CALL_NOT_RUN,
            }
            for index, other in enumerate(made)
        ),
    ]


def refused_fill_turn(
    messages: Sequence[chat.ChatMessage],
    outcome: chat.ChatOutcome,
    call: chat.ToolCall,
    reasons: Sequence[str],
) -> list[chat.ChatMessage]:
    """The conversation plus a refused `set_fields`, as the loop sends it back to the model.
    One function, so the tool-choice eval's second turn reads exactly what production sends."""
    return _with_tool_result(
        messages,
        outcome,
        call,
        "The fill was refused and NOTHING was written. "
        + "; ".join(reasons)
        + ". Fix these yourself and call set_fields once more now, without asking the user to "
        "approve the fix; ask them only when the fix needs a fact only they know. `because` "
        "stays the words of the person's latest message, never of this result. Until a fill "
        "is accepted, do not say anything was changed.",
    )


def refused_proposal_turn(
    messages: Sequence[chat.ChatMessage],
    outcome: chat.ChatOutcome,
    call: chat.ToolCall,
    reason: str,
) -> list[chat.ChatMessage]:
    """The conversation plus a refused proposal (a write that needs the person's Confirm)."""
    return _with_tool_result(
        messages,
        outcome,
        call,
        "NOTHING was proposed and NOTHING was changed. "
        + reason
        + ". Fix it and call the tool once more, or tell the user what you need.",
    )


#: How many of the latest tool-calling exchanges keep their read-tool results in full on the
#: next model turn (founder, 18 Oct 2026, D-816). An older read result is replaced by
#: `cleared_result`: it is re-fetchable, and resending it would be paid on every turn after.
KEEP_TOOL_RESULT_EXCHANGES: Final = 1


def cleared_result(name: str) -> str:
    """The one line an older read result becomes. Names the tool so the model can ask again."""
    return f"[Earlier result of `{name}` cleared to save space; call `{name}` again if needed.]"


def _exchange_start(messages: Sequence[chat.ChatMessage]) -> int:
    """Where the oldest of the latest `KEEP_TOOL_RESULT_EXCHANGES` exchanges begins.

    An exchange is one QUESTION and everything the loop did to answer it, so it starts at a
    `user` message. Counting each tool-calling turn as an exchange instead cleared what the
    model had fetched one turn earlier for the SAME question: it fetched it again, lost it
    again, and ran out of turns ("I could not finish this in one go").
    """
    starts = [index for index, message in enumerate(messages) if message.get("role") == "user"]
    if len(starts) < KEEP_TOOL_RESULT_EXCHANGES:
        return 0
    return starts[-KEEP_TOOL_RESULT_EXCHANGES]


def clear_old_read_results(
    messages: Sequence[chat.ChatMessage], read_names: frozenset[str]
) -> list[chat.ChatMessage]:
    """`messages` with every READ-tool result from before the latest
    `KEEP_TOOL_RESULT_EXCHANGES` exchanges replaced by `cleared_result`. Deterministic, and
    no model call (Anthropic's context-engineering guidance: clearing a re-fetchable tool
    result is the cheapest lever, and keeps the record of the call). The question being
    answered keeps every result it fetched.

    Only READ results: a refusal or a proposal receipt is not re-fetchable, and clearing it
    would lose the reason the model must act on. The assistant turns are untouched, so their
    tool calls and any Gemini thought signatures they carry are sent back exactly. Results
    pair with their calls by position, never by `tool_call_id`, which may be empty.
    """
    cutoff = _exchange_start(messages)
    if cutoff == 0:
        return list(messages)
    out: list[chat.ChatMessage] = []
    pending: list[str] = []
    for index, message in enumerate(messages):
        if message.get("role") == "assistant" and message.get("tool_calls"):
            pending = [str(call["function"]["name"]) for call in message["tool_calls"]]
        elif message.get("role") == "tool" and pending:
            name = pending.pop(0)
            if index < cutoff and name in read_names:
                out.append({**message, "content": cleared_result(name)})
                continue
        out.append(message)
    return out


def visible_lookups(messages: Sequence[chat.ChatMessage]) -> set[tuple[str, str]]:
    """The (tool, arguments) calls of the exchanges whose results are still sent in full. A
    call that was answered "not run" has no result to read, so it may be made again."""
    cutoff = _exchange_start(messages)
    seen: set[tuple[str, str]] = set()
    for index, message in enumerate(messages[cutoff:], start=cutoff):
        if message.get("role") != "assistant":
            continue
        calls = message.get("tool_calls") or []
        answers = messages[index + 1 : index + 1 + len(calls)]
        seen |= {
            (str(call["function"]["name"]), str(call["function"]["arguments"]))
            for call, answer in zip(calls, answers, strict=False)
            if not str(answer.get("content") or "").startswith(_NOT_RUN)
        }
    return seen


def _preview(value: str) -> str:
    """One string, safe to put in a step frame and short enough to render as a row.

    Stripped of invisible characters (`sanitize`'s egress half — this reaches the DOM), then
    collapsed to one line, then truncated with an ellipsis so a reader can see that there
    was more. NOT redacted here: this text is the caller's own account data going back to
    the caller's own screen, and a background job's copy is redacted where it is stored
    (`jobs.progress_entry`).
    """
    flat = " ".join(strip_invisible(value).split())
    return flat if len(flat) <= MAX_STEP_CHARS else flat[: MAX_STEP_CHARS - 1] + "…"


def _step_start(call: chat.ToolCall) -> CopilotStepEvent:
    """The frame that says a tool call has STARTED, emitted before it runs.

    The provider's own `tool_call_id` is the step id: it is unique within the response, it
    is already the key the message plumbing uses to pair a call with its result, and
    inventing a second identifier would be a second way to name one thing.

    It is also the run's checkpoint before every tool call: a run the person stopped raises
    `RunStoppedError` here, so no tool starts after Stop.
    """
    run_control.checkpoint()
    return CopilotStepEvent(
        id=call.id,
        tool=call.name,
        status="running",
        args=_preview(call.arguments or ""),
        label=step_label(call.name, running=True),
    )


def _step_end(
    call: chat.ToolCall,
    *,
    status: Literal["done", "refused", "failed"],
    detail: str,
    started_at: float | None,
    proposed: bool = False,
) -> CopilotStepEvent:
    """The terminal frame for one call, carrying what came back and how long it took.
    `proposed`: the call ended in a card waiting for the person (`step_labels.step_label`).

    `time.monotonic` rather than the wall clock: this is a DURATION, and a wall clock can
    step backwards under NTP and report a negative one.

    **`started_at=None` MEANS NOTHING WAS TIMED, AND THE FRAME THEN CARRIES NO TIME.** The
    two refusals below — a repeated lookup and a call past `MAX_ACTIONS_PER_RUN` — never
    run anything: they were passing `time.monotonic()` AT THE MOMENT THE FRAME WAS BUILT,
    which is not a measurement of anything and reported "0 ms" in the panel beside steps
    that really did take 240. A person reading these rows is trying to tell a slow answer
    from a stuck one, so a fabricated zero is worse than a blank — `elapsed_ms` is already
    `None` while a step is RUNNING, and the browser already renders that.
    """
    return CopilotStepEvent(
        id=call.id,
        tool=call.name,
        status=status,
        args=_preview(call.arguments or ""),
        detail=_preview(detail),
        elapsed_ms=None if started_at is None else int((time.monotonic() - started_at) * 1000),
        # A step that did not finish is named by what it was doing, not by a past tense
        # that would claim it happened.
        label=step_label(call.name, running=status != "done", proposed=proposed),
    )


def diagnosis_event(diagnosis: diagnostics.Diagnosis) -> CopilotDiagnosis:
    """The panel's checklist card for one troubleshoot read (D-935)."""
    return CopilotDiagnosis.model_validate(
        {
            "family": diagnosis.family,
            "subject": diagnosis.subject,
            "verdict": diagnosis.verdict,
            "checks": [
                {
                    "key": check.key,
                    "label": check.label,
                    "status": check.status,
                    "detail": check.detail,
                    "evidence": list(check.evidence),
                    "fix": None
                    if check.fix is None
                    else {
                        "label": check.fix.label,
                        "screen": check.fix.screen,
                        "route": check.fix.route,
                        "where": check.fix.where,
                        "ask": check.fix.ask,
                    },
                }
                for check in diagnosis.checks
            ],
        }
    )


def _object_type_of(name: str) -> str:
    """The registered object type of an action tool, for its refusal row."""
    tool = write_tools.tool_named(name)
    if tool is not None:
        return tool.object_type
    admin_tool = admin_actions.admin_tool_named(name)
    return "unknown" if admin_tool is None else admin_tool.object_type


async def _log_refusal(
    realm: CopilotRealm,
    principal: Principal | None,
    tool_context: ToolContext | None,
    tool: str,
    tier: str,
    reason: str,
    limits: RunLimits,
) -> None:
    """Every refused action attempt lands in the activity log, without its arguments
    (D-694: "never hide irreversibility; attempts are logged even when refused"). `reason`
    is the owner's sentence (`WriteRefusedError.plain`, `_ToolProblem.plain`), because the
    log shows it to them. Never raises — `action_log.record_refusal` swallows its own
    failure."""
    if principal is None:
        return
    if realm == "admin":
        await action_log.record_refusal(
            realm="admin",
            tenant_id=None if tool_context is None else tool_context.tenant_id,
            actor_id=principal.user_id,
            tool=tool,
            tier=tier,
            object_type=_object_type_of(tool),
            reason=reason,
        )
        return
    await action_log.record_refusal(
        realm="client",
        tenant_id=principal.tenant_id,
        actor_id=principal.client_user_id,
        tool=tool,
        tier=tier,
        object_type=_object_type_of(tool),
        reason=reason,
        source=limits.mode,
        job_id=limits.job_id,
    )


async def _start_background_job(
    raw_arguments: str, *, principal: Principal | None, screen_route: str
) -> CopilotJobEvent:
    """`run_in_background`: one job row and its outbox message, in one short session."""
    if principal is None or principal.tenant_id is None or principal.client_user_id is None:
        raise write_tools.WriteRefusedError(
            "background jobs need a signed-in person in their own account"
        )
    if principal.impersonating:
        raise write_tools.WriteRefusedError("background jobs cannot start from a view-as session")
    try:
        parsed = json.loads(raw_arguments or "")
    except ValueError as exc:
        raise write_tools.WriteRefusedError("the tool call was not valid JSON") from exc
    goal = parsed.get("goal") if isinstance(parsed, dict) else None
    if not isinstance(goal, str) or not goal.strip():
        raise write_tools.WriteRefusedError("`goal` was missing, so say what the job must do")
    try:
        async with tenant_session(principal.tenant_id) as session:
            job = await jobs.create_job(
                session,
                tenant_id=principal.tenant_id,
                user_id=principal.client_user_id,
                goal=goal.strip(),
                screen_route=screen_route,
            )
    except jobs.TooManyJobsError as exc:
        raise write_tools.WriteRefusedError(
            f"this person already has {jobs.MAX_ACTIVE_JOBS_PER_USER} background jobs running, "
            "which is the most at once — tell them to wait for one to finish"
        ) from exc
    return CopilotJobEvent(
        job_id=str(job.id),
        status="queued",
        goal=job.goal,
        detail="Started in the background. Progress shows here as it happens.",
    )


def _problem_result(problem: ProblemError) -> str:
    """A platform refusal, as the tool result the model reads. D-500.

    **THE FOUNDER'S RULE IN ONE FUNCTION: "if the gate refuses, the assistant reports the
    refusal and its remediation — it never retries around it."** A compliance gate that
    said no is not an error to recover from, it is the answer, and the person needs the
    reasons and the next step rather than an apology. `title`, `detail` and `remediation`
    are the three fields every `ProblemError` in this platform already carries and the same
    three the console renders through `ProblemNotice`, so the assistant and the screen say
    the same thing about the same refusal.

    THE `code` IS DELIBERATELY NOT INCLUDED. It is an internal identifier a person cannot
    act on, and a model handed one will repeat it. Nothing here is a value from the object
    either — every string is authored by this repository (hard rule 6).
    """
    parts = [f"REFUSED, and NOTHING was changed. {problem.title}: {problem.detail}"]
    if problem.fields:
        # The per-setting sentences a screen highlights; without them "check the
        # highlighted settings" names nothing the person can find in this panel.
        parts.append(" ".join(entry.get("message", "") for entry in problem.fields[:8]))
    if problem.remediation:
        parts.append(f"What would fix it: {problem.remediation}")
    parts.append(
        "Tell the person this, in your own words, including what would fix it. Do NOT call "
        "the tool again and do NOT look for another way to do it."
    )
    return " ".join(parts)


@dataclass(frozen=True, slots=True)
class _ToolProblem:
    """A `ProblemError` from an action, as each audience gets it."""

    #: The tool result the model reads.
    result: str
    #: The step's line and the closing reason, in the person's words.
    plain: str
    #: The model put an id in the wrong place and is told how to fix it, so it may retry.
    corrected: bool


async def _tool_problem(
    call: chat.ToolCall, problem: ProblemError, tenant_id: UUID | None
) -> _ToolProblem:
    """A `ProblemError` that reached the loop past planning, which `id_kinds.plan_correctably`
    already corrects: one an action raised while RUNNING, or a planner outside that wrapper.
    A not-found the model caused there still goes back as a correction it can act on in
    this run (`id_kinds.correction`); anything else is a fact reported as `_problem_result`
    says. The person never reads `problem.title`."""
    fix: str | None = None
    try:
        fix = await id_kinds.correction(tenant_id, call.name, call.arguments, problem)
    except Exception:
        # The report below is still right, only less helpful; the lookup's failure is ours.
        log.exception("copilot_id_correction_failed", extra={"tool": call.name})
    if fix is not None:
        return _ToolProblem(
            result=f"NOT DONE, and nothing was changed: {fix}.",
            plain=id_kinds.WRONG_ITEM_PLAIN,
            corrected=True,
        )
    return _ToolProblem(
        result=_problem_result(problem), plain=id_kinds.problem_plain(problem), corrected=False
    )


async def _run_tool_loop(
    payload: CopilotAskIn,
    capability: AssistCapability,
    *,
    leg: chat.ChatLeg,
    turn: _TurnRunner,
    model: str | None,
    realm: CopilotRealm = "client",
    tool_context: ToolContext | None = None,
    live: str = "",
    principal: Principal | None = None,
    seed: str = "",
    ip: str | None = None,
    limits: RunLimits = INTERACTIVE_LIMITS,
    turns: list[chat.ChatOutcome],
    attached: attachments.Attached = attachments.NOTHING_ATTACHED,
) -> AsyncIterator[CopilotEvent]:
    """Up to `MAX_TURNS` turns on the answering leg. Raises `httpx.HTTPError` if the FIRST
    turn never produced anything, so the caller can still fall back.

    **`turns` IS AN OUT-PARAMETER AND THAT IS WHAT MAKES A FAILED LEG METERABLE.** It was a
    local, and a local is lost when this generator RAISES — which is exactly the moment
    money has been spent and nobody has been charged: a provider that dies on turn four has
    been paid for three completed turns, and the spend event that would have carried them is
    only emitted at the `return` points below. `_answer_stream` owns the list, so on a
    failure it still holds every `ChatOutcome` this leg completed and emits the spend for
    them before falling back (hard rule 7 — a provider payment with no `usage_event` behind
    it is invisible to the account ceiling and to the platform brake). Passing it in rather
    than yielding it from an `except` arm keeps the ownership in the layer that decides
    about LEGS, and leaves this function's own control flow untouched.

    ONE LOOP FOR BOTH LEGS (D-478). `turn` is the only thing that differs — Azure's streamed
    turn or Gemini's, both streamed since D-694 — so the tool-calling, re-validation,
    refusal-feedback and metering are byte-for-byte the same on both, which is what keeps
    the field-filling identical. `model` is threaded into `CopilotSpend` so the ledger names
    the Gemini model on the Gemini leg (`None` = Azure's live-switched setting).

    **THE LOOP NOW CONTINUES ON A READ TOOL, AND THAT IS THE BEHAVIOURAL CHANGE.** It used
    to continue on exactly one thing — a REFUSED fill — and end on everything else, because
    the only tool was `set_fields` and a successful fill is the end of the interaction. A
    read tool is the opposite shape: its result is not the answer, it is what the model
    needed in order to write one. So a turn that calls read tools appends the assistant's
    own `tool_calls` message plus one `role: "tool"` result per call and goes round again,
    which is what lets search → read → answer happen inside one question.

    `set_fields` KEEPS ITS SEMANTICS EXACTLY: one call honoured, one `fill` event, one
    Undo, loop over. It is checked FIRST, so a turn that somehow asks for both a write and
    a lookup is resolved the way it was before this change — the write wins and the turn
    ends. That is deliberate: the read results would have nowhere to go once the fill has
    been emitted, and inventing a second round after a person has already been shown a
    change is the "second chance to change what they were shown" that
    `test_a_valid_set_fields_stops_the_loop_immediately` exists to forbid.

    **THE LOOP NOW DISPATCHES ON THE ACTION'S TIER, AND THAT IS D-500's LOAD-BEARING LINE.**
    An action tool is either `confirm` — plan it, sign it, emit a proposal, END, exactly as
    every write tool did before — or `immediate`, which RUNS and then goes round again so
    the model can tell the person what it did and where to find it. Which of the two is read
    from `write_tools.tier_of`, i.e. from the registry, and from nothing else: not from the
    arguments, not from the object, and above all not from anything the model said. A
    mis-tiered action is a campaign launched with no click, so there is exactly one source
    for the answer and it is a required field with no default.

    A `confirm` action ENDS the loop for the same reason a fill does: one act per turn, so
    the person has one thing in front of them to decide about. An `immediate` action does
    NOT end it, and that asymmetry is the whole point of the tier — the change has already
    happened, so there is nothing to decide and everything to explain, and a run that
    stopped at the write would leave somebody with a receipt and no sentence.

    `principal` is who the actions run AS. It replaced a narrowed `ToolActor` because a Tier
    1 action writes an `audit_log` row in the same transaction as its change and
    `write_audit` names the actor from a `Principal`; passing both would have been one fact
    in two shapes that a caller could get out of step. `None` is a legitimate value that the
    tools refuse rather than a state this function branches on — see
    `write_tools.write_tool_schemas`, which is the same list for every caller precisely so
    that the cacheable prefix cannot become a function of who is asking.

    `seed` is `write_tools.conversation_seed(...)`: what makes a Tier 1 action's idempotency
    key stable across a retry of the same question. `""` means "nobody named this
    conversation", which still produces a deterministic key for a given tool and arguments —
    the same conversation, unnamed, is still one conversation for the length of a run."""
    messages: list[chat.ChatMessage] = list(build_messages(payload, live, realm, attached))
    # ONE LIST, SAME BYTES, EVERY REQUEST OF THIS REALM — see `tool_array`, which is the
    # only composer, and which argues why a realm is a partition caching survives and a
    # screen or a role is not.
    tools = tool_array(
        realm, account_open=tool_context is not None and tool_context.tenant_id is not None
    )
    # THE NARROWING HAPPENS ONCE, HERE. `actor_for` is the only place a `Principal` becomes
    # a `ToolActor`, and it refuses rather than defaults, so a principal with no tenant
    # cannot reach a tool as a `None` id.
    actor = None if principal is None else write_tools.actor_for(principal)
    #: The account whose objects an id the model passed is checked against (`_tool_problem`):
    #: the open client account in the admin realm, the caller's own in the client realm.
    run_tenant = (
        tool_context.tenant_id
        if tool_context is not None and tool_context.tenant_id is not None
        else None
        if actor is None
        else actor.tenant_id
    )
    #: How many TIER 1 actions this ANSWER has performed. See `MAX_ACTIONS_PER_RUN` — the
    #: bound is on what one question changed, so it lives outside the turn loop.
    actions_run = 0
    #: How many SCREEN CHANGES this answer has made. Outside the turn loop for
    #: `actions_run`'s reason — the bound is on what one ANSWER did to the person, not on
    #: what one turn asked for. See `navigation.MAX_NAVIGATIONS_PER_RUN`.
    navigations_run = 0
    #: The LAST refusal fed back to the model, kept so the out-of-turns message can name
    #: it. One tuple for both tool families: "narrow the request" is unhelpful advice to
    #: somebody whose real problem is that the field is read-only OR that their role may
    #: not pause a campaign, and the person cannot tell which loop they were in.
    refusal_reasons: tuple[str, ...] = ()
    #: Every (tool, arguments) lookup whose result the model can still see. Recomputed per
    #: turn from what is sent, because an older result is cleared (`clear_old_read_results`)
    #: and a lookup whose result was cleared must be allowed to run again — see
    #: `_run_read_tools` for why a visible one is not.
    lookups_run: set[tuple[str, str]] = set()
    # The history names an area read as `<area>_find`, so those clear like any read.
    read_names = frozenset(_read_tool_registry(realm)) | (
        area_surface().find_names if realm == "client" else frozenset()
    )

    malformed_retried = False
    written_call_retried = False
    numbers_retries = 0
    #: A picture or a PDF reaches the model as bytes, so a figure read off one is in no text
    #: this run holds and the number check would refuse a right answer.
    checks_numbers = not (attached.pictures or attached.pdfs)
    #: Where this run's own messages begin: what came before is the conversation so far.
    run_starts_at = len(messages)
    #: The fields of a fill this run grounded in the latest message; a repair naming only
    #: these inherits the grounding (`validate_fill`).
    fill_grounded: frozenset[str] = frozenset()
    #: Whether anything this run did reached the person: a fill, an action, a proposal, a
    #: staged approval, a job. Read by the prose exit's claim check and by the meter.
    changed = False
    #: Whether this run tried a write (a fill or an action) and our own guard refused it.
    #: Such a run is not charged to the client's allowance unless something else landed.
    guard_refused = False
    #: Whether this run tried to change anything at all, refused or not.
    attempted_change = False
    #: Whether any words reached the person, so the closing "Nothing was changed" knows
    #: whether it follows a sentence or stands alone.
    spoke = False
    for turn_index in range(limits.max_turns):
        # Stop is honoured before another paid model turn starts (`run_control`).
        run_control.checkpoint()
        outcome: chat.ChatOutcome | None = None
        # A TURN'S TEXT IS HELD UNTIL THE TURN HAS ENDED, on every screen. The model writes
        # "I have updated the script" in the same turn as the call that would do it, before
        # the server has checked anything, and on 5 Nov 2026 that sentence stood above a
        # change that was refused. A tool call arrives at the END of a turn, so a fragment
        # cannot be judged as it streams; held, the text is shown once the turn is known to
        # be prose, a lookup or a call that went through, and dropped with a refused one.
        # Streaming live was the alternative and is what this replaced: every screen can
        # reach an action, so no screen is one where a claim cannot be wrong.
        held: list[str] = []
        sent = clear_old_read_results(messages, read_names)
        lookups_run = visible_lookups(sent)
        try:
            # `live_turn` splits the plan line out as thoughts and races the stream against
            # Stop; the plan never reaches `held` or `outcome.content`.
            async for event in live_turn.live_turn(turn(leg, sent, tools)):
                if event.thought is not None:
                    yield CopilotEvent(
                        thought=CopilotThoughtEvent(delta=event.thought, turn=turn_index)
                    )
                if event.text is not None:
                    # EGRESS STRIPPING ON EVERY FRAGMENT, not once at the end: fragments are
                    # what the browser renders, and a tag-block character split across two
                    # frames still arrives whole in the DOM.
                    held.append(strip_invisible(event.text))
                if event.outcome is not None:
                    outcome = event.outcome
        except (httpx.HTTPError, TimeoutError):
            # A leg cut mid-turn shows what it said, as it would have streamed it: the
            # caller's fallback rule ("a fragment on screen means no second answer") and
            # the stopped-part-way notice that follows depend on it, and that notice says
            # nothing was changed, which a cut turn never did.
            for fragment in held:
                yield CopilotEvent(text=fragment)
            raise
        if outcome is None:
            for fragment in held:
                yield CopilotEvent(text=fragment)
            # THE STREAM ENDED WITHOUT ITS TERMINAL FRAME — the interruption the vendor's
            # own note warns about (`chat.STREAM_OPTIONS`). It used to `break` into the
            # out-of-turns message below, which blames a turn limit this run never reached
            # and tells the person to narrow a request that was never the problem.
            #
            # The spend is the completed turns' known usage, marked incomplete for the cut
            # one (`_sum_usage`); with no completed turn it is unknown and alarmed as such.
            log.warning("copilot_turn_incomplete", extra={"turn": turn_index})
            yield CopilotEvent(text=strip_invisible(NO_ANSWER_MESSAGE))
            yield CopilotEvent(
                spend=CopilotSpend(
                    usage=_sum_usage(turns, unreported_turn=True),
                    capability=capability,
                    model=model,
                )
            )
            return
        turns.append(outcome)
        if outcome.finish_reason == "length":
            # The `MAX_ANSWER_TOKENS` valve fired: a runaway generation was cut off, not
            # a normal answer. The loop carries on — truncated prose has already reached
            # the screen and a truncated tool call fails `validate_fill` as ordinary
            # invalid JSON — but the event is an operator's to notice, because a turn
            # that HIT the ceiling spent the ceiling.
            log.warning("copilot_answer_truncated", extra={"turn": turn_index})
        if outcome.usage is None:
            # Not an error, and not silence either. `_sum_usage` records the run as the
            # reported part and the meter alarms it; the log line is what lets an operator
            # tell "the stream was cut" from "the provider stopped sending the block".
            log.warning(
                "copilot_turn_unmetered",
                extra={"turn": turn_index, "finish_reason": outcome.finish_reason},
            )

        # AREA CALLS BECOME THE REGISTRY CALLS THEY NAME (D-893), before anything below
        # reads a name, so the tier, the permission and the planner are the registry's. A
        # wrong action or argument goes back to the model with the action's schema.
        tool_calls, misnamed = _dispatch_calls(realm, outcome.tool_calls)
        if misnamed is not None:
            # The turn's words go with the call: it is asked again, and the next turn speaks.
            call, reason = misnamed
            # The schema in `reason` is for the model; the owner's account of the run names
            # nothing of it (the step below already says Pip is asking again).
            refusal_reasons = ()
            guard_refused = True
            log.info("copilot_area_call_refused", extra={"turn": turn_index, "tool": call.name})
            yield CopilotEvent(step=_step_start(call))
            # The person sees that Pip is correcting itself; the schema and field paths are
            # for the model and read as a fault on the screen.
            yield CopilotEvent(
                step=_step_end(call, status="refused", detail=AREA_RETRY_DETAIL, started_at=None)
            )
            messages = _with_tool_result(
                messages, outcome, call, "NOTHING was done. " + reason + "."
            )
            continue

        fill_calls = [
            call for call in tool_calls if call.name == prompt_module.SET_FIELDS_TOOL_NAME
        ]
        # THE ADMIN REALM'S OWN ACTIONS (D-694) are confirm-tier by construction
        # (`admin_actions.AdminActionTool.__post_init__`), so they join the confirm path.
        admin_calls = (
            [call for call in tool_calls if admin_actions.is_admin_action(call.name)]
            if realm == "admin"
            else []
        )
        write_calls = [
            call for call in tool_calls if write_tools.is_write_tool(call.name)
        ] + admin_calls
        # THE TIER SPLIT, READ FROM THE REGISTRY. `tier_of` is the one reader; a call whose
        # name is in `write_calls` always has a tier, so the `== "confirm"` test is total
        # and the `immediate` list is its complement rather than a second lookup.
        #
        # IN A JOB EVERY WRITE IS CONFIRM-TIER (D-729). Nobody watches a job, and what it
        # reads includes text a caller or a lead form wrote (transcripts, lead fields), so
        # an immediate change there is one a stranger could induce with nobody to notice.
        # Interactively the person sees each step as it happens; in a job the change waits
        # in Approvals for a click instead.
        confirm_calls = [
            call
            for call in write_calls
            if call in admin_calls
            or limits.mode == "job"
            or write_tools.tier_of(call.name) == "confirm"
        ]
        immediate_calls = [call for call in write_calls if call not in confirm_calls]
        # A SCREEN TO OPEN (D-524), and it is a THIRD family rather than a write tool: it
        # touches no row, so it has no planner, no executor, no idempotency record and no
        # audit row (`navigation.py` argues why putting one on the hash chain would be
        # wrong). Both realms since D-694, each against its own screen inventory.
        nav_calls = [call for call in tool_calls if call.name == navigation.OPEN_SCREEN_TOOL_NAME]
        # A REQUEST HANDED TO A BACKGROUND JOB (D-694). Client realm only — the tool is only
        # in that array, so on the admin realm the name falls to the read path and is told
        # there is no such tool.
        background_calls = (
            [call for call in tool_calls if call.name == BACKGROUND_TOOL_NAME]
            if realm == "client"
            else []
        )
        # WHATEVER IS LEFT IS A LOOKUP. Derived by elimination rather than by asking the
        # read registry, so a tool the model invents lands here and is answered by
        # `_run_read_tools` with "no such tool" instead of vanishing into a turn that
        # never explains itself.
        read_calls = [
            call
            for call in tool_calls
            if call.name != prompt_module.SET_FIELDS_TOOL_NAME
            and call not in write_calls
            and call not in nav_calls
            and call not in background_calls
        ]
        acts = bool(fill_calls or write_calls or nav_calls or background_calls)
        if not tool_calls and writes_a_call("".join(held)):
            # The model wrote its action out as markup instead of calling it (Gemini, 25 Nov
            # 2026: `<agent_action><action>script_draft</action>…`), so nothing ran and the
            # owner would read the tags. The held text is dropped; the model is asked once
            # to make the real call, and a second slip is a plain sentence.
            held = []
            if not written_call_retried:
                written_call_retried = True
                log.warning("copilot_written_call_retry", extra={"turn": turn_index})
                messages = [
                    *messages,
                    {"role": "assistant", "content": outcome.content},
                    {"role": "user", "content": WRITTEN_CALL_NOTE},
                ]
                continue
            log.warning("copilot_written_call_again", extra={"turn": turn_index})
            held = [WRITTEN_CALL_FAILED]
        if not acts and not read_calls and checks_numbers:
            # THE ANSWER'S FIGURES MUST BE ONES THIS RUN WAS SHOWN (D-1075, `grounding.py`).
            # Held text is judged before it is shown: an untraced figure sends the answer
            # back with the figures named, up to `copilot_number_check_retries` times, and
            # the miss after that is shown with a line saying a number was not checked
            # rather than withheld.
            corpus = grounding.corpus_of(messages, run_starts_at=run_starts_at)
            missing = grounding.ungrounded_numbers("".join(held), grounding.grounding_keys(corpus))
            retries_left = numbers_retries < get_settings().copilot_number_check_retries
            if missing and retries_left and turn_index + 1 < limits.max_turns:
                numbers_retries += 1
                # A count only: the figures themselves may be a caller's (hard rule 6).
                log.info(
                    "copilot_ungrounded_number_retry",
                    extra={"turn": turn_index, "numbers": len(missing)},
                )
                held = []
                messages = [
                    *messages,
                    {"role": "assistant", "content": outcome.content},
                    {"role": "user", "content": grounding.number_check_note(missing)},
                ]
                continue
            if missing:
                log.warning(
                    "copilot_ungrounded_number_shown",
                    extra={"turn": turn_index, "numbers": len(missing)},
                )
                held = [*held, grounding.UNCHECKED_NUMBERS_LINE]
        if not acts:
            # Prose or a lookup: nothing in this turn can have been refused, so its words
            # stand. A turn that acts shows them only once its act has gone through.
            # Unless this run tried a change, nothing landed (no fill, action, proposal,
            # staged approval or job), and these words say something was changed: then they
            # are withheld, and the prose exit ends the answer with the refusal's own reason.
            # Shown with the correction under them, "the script has been updated" above
            # "Nothing was changed" left the owner to decide which to believe (23 Nov 2026).
            # A run that tried nothing keeps its words: "it has been paused" may answer a
            # question, so the prose exit below adds the correction instead.
            if attempted_change and not changed and claims_a_change("".join(held)):
                log.info("copilot_refused_claim_withheld", extra={"turn": turn_index})
            else:
                for fragment in held:
                    yield CopilotEvent(text=fragment)
                spoke = spoke or bool("".join(held).strip())
            held = []
        else:
            attempted_change = attempted_change or bool(fill_calls or write_calls)
        if not acts and not read_calls:
            # The model answered in prose. Done — this is the ordinary end of a question.
            #
            # UNLESS IT SAID NOTHING, which is the same branch and is NOT the ordinary end
            # of anything: see `NO_ANSWER_MESSAGE`. `outcome.content` is the whole of this
            # turn's text on both legs (`chat.stream` joins the fragments it yielded,
            # `chat.complete` returns the one message), so an empty one means nothing
            # reached the person on this turn and this turn was the last — the run owes
            # them a sentence. Emitted rather than retried: a contentless candidate is a
            # state the vendors document, not a transient, and another turn is another
            # paid round trip at the same odds.
            if not outcome.content.strip() and not malformed_retried and _malformed_call(outcome):
                # Gemini wrote a tool call it could not parse; seen in production on a long
                # many-line script request (2 Nov 2026). Unlike a filtered or contentless
                # candidate this is the model's own slip, so it is asked once more, told what
                # broke. One retry only: a second failure is answered like any empty turn.
                malformed_retried = True
                log.warning("copilot_malformed_call_retry", extra={"turn": turn_index})
                messages = [*messages, {"role": "user", "content": MALFORMED_CALL_NOTE}]
                continue
            if not outcome.content.strip():
                log.warning(
                    "copilot_empty_answer",
                    # Ids and shapes (hard rule 6). `finish_reason` is the vendor's own
                    # enum and is what tells an operator a filter from a dropped turn.
                    extra={"turn": turn_index, "finish_reason": outcome.finish_reason},
                )
                yield CopilotEvent(text=strip_invisible(_no_answer_sentence(outcome.finish_reason)))
                spoke = True
            elif not changed and not attempted_change and claims_a_change(outcome.content):
                # THE OUTPUT CHECK. Nothing in this run changed anything, and the answer
                # says in English that it did; the claim is left standing and the truth
                # follows it.
                log.info("copilot_unbacked_claim", extra={"turn": turn_index})
                yield CopilotEvent(text=NOTHING_CHANGED_LINE)
            if attempted_change and not changed:
                # EVERY CHANGE THIS RUN TRIED WAS REFUSED, and the refusal's reason closes
                # the answer. Said here rather than by each route so the admin console and
                # a background job's summary carry it too, and so a refusal that showed no
                # step (two acts in one turn) still has a sentence after a withheld claim.
                yield CopilotEvent(text=_unchanged_close(refusal_reasons, spoke=spoke))
            yield CopilotEvent(
                spend=CopilotSpend(
                    usage=_sum_usage(turns),
                    capability=capability,
                    model=model,
                    unused=guard_refused and not changed,
                )
            )
            return

        # A BACKGROUND JOB HAS NO SCREEN AND NOBODY WATCHING IT (D-694). It cannot fill a
        # form, open a screen or start another job; each is refused back to the model with a
        # sentence, the way every other refusal on this loop is.
        if limits.mode == "job" and (fill_calls or nav_calls or background_calls):
            call = (fill_calls or nav_calls or background_calls)[0]
            messages = _with_tool_result(
                messages,
                outcome,
                call,
                "NOTHING was done. This is a background job with no screen in front of anybody, "
                "so it cannot fill in a form, open a screen or start another job. Use the "
                "action and lookup tools only.",
            )
            refusal_reasons = (JOB_HAS_NO_SCREEN_PLAIN,)
            guard_refused = True
            continue

        # ONE BACKGROUND JOB, AND NOTHING ELSE IN THE SAME TURN. Starting a job is the act of
        # this turn; a change or a move beside it would be two things to explain at once.
        if background_calls:
            call = background_calls[0]
            started_at = time.monotonic()
            yield CopilotEvent(step=_step_start(call))
            try:
                job_event = await _start_background_job(
                    call.arguments, principal=principal, screen_route=payload.screen.route
                )
            except write_tools.WriteRefusedError as refused:
                refusal_reasons = (refused.plain,)
                guard_refused = True
                yield CopilotEvent(
                    step=_step_end(
                        call, status="refused", detail=refused.plain, started_at=started_at
                    )
                )
                messages = _with_tool_result(
                    messages,
                    outcome,
                    call,
                    "NO job was started. " + refused.reason + ". Do the work here instead, or "
                    "tell the person why it cannot be done now.",
                )
                continue
            changed = True
            for fragment in held:
                yield CopilotEvent(text=fragment)
            yield CopilotEvent(
                step=_step_end(call, status="done", detail=job_event.detail, started_at=started_at)
            )
            yield CopilotEvent(job=job_event)
            messages = _with_tool_result(
                messages,
                outcome,
                call,
                f"STARTED. {job_event.detail} Tell the person in one or two sentences that "
                "it is running in the background, that they can watch it in the assistant "
                "panel, and that anything needing their confirmation will wait for them. Do "
                "not do the work here as well.",
            )
            continue

        # ONE CALL PER TURN, EVEN IF THE MODEL SENT SEVERAL. `set_fields` takes an array
        # precisely so that a turn has one outcome and one Undo; a second call in the same
        # turn is the documented parallel-tool-call incorrectness, and honouring it would
        # apply two changes a person asked for as one.
        #
        # A TURN THAT MIXES A FILL AND A PROPOSAL IS REFUSED RATHER THAN PART-HONOURED, and
        # that is the one new rule here. Silently dropping the proposal would leave a model
        # that had just told somebody it was suggesting a change having suggested nothing,
        # and silently dropping the fill would lose work. Both go back as one refusal and
        # the model spends a turn separating them.
        # OPENING A SCREEN AND DOING SOMETHING ELSE IN ONE TURN IS REFUSED, and against a
        # FILL it is not a tidiness rule — it is the hazard this whole feature had to be
        # careful about (D-524). A fill writes into the form on the screen the person is
        # standing on and nothing saves it; navigating away in the same breath would throw
        # those values away as its first act. The refusal costs one turn and the model can
        # do either one next.
        if nav_calls and (fill_calls or write_calls):
            call = nav_calls[0]
            reasons = (
                "you asked to open another screen in the same turn as changing something, "
                "which this app cannot do as one act — anything filled into the form on "
                "this screen would be lost by the move",
            )
            messages = _with_tool_result(
                messages,
                outcome,
                call,
                "NOTHING was done and NOBODY was moved. "
                + reasons[0]
                + ". Do one of them in this turn and the other in the next.",
            )
            refusal_reasons = (TWO_ACTS_PLAIN,)
            guard_refused = True
            log.info("copilot_mixed_navigation_turn", extra={"turn": turn_index})
            continue

        if fill_calls and write_calls:
            call = fill_calls[0]
            reasons = (
                "you filled fields and asked for a change in the same turn, "
                "which this app cannot apply as one act",
            )
            messages = _with_tool_result(
                messages,
                outcome,
                call,
                "NOTHING was written and nothing was proposed. "
                + reasons[0]
                + ". Do one of them in this turn and the other in the next.",
            )
            refusal_reasons = (TWO_ACTS_PLAIN,)
            guard_refused = True
            log.info("copilot_mixed_tool_turn", extra={"turn": turn_index})
            continue

        if fill_calls:
            call = fill_calls[0]
            try:
                items = validate_fill(payload, call.arguments, grounded_for=fill_grounded)
            except FillRefusedError as refused:
                fill_grounded = refused.grounded_ids
                guard_refused = True
                # The owner's words: the out-of-turns message and the step show these.
                refusal_reasons = refused.plain
                log.info(
                    "copilot_fill_refused",
                    # Ids and counts. Never a value (hard rule 6), never the model's prose.
                    extra={
                        "turn": turn_index,
                        "reasons": len(refused.reasons),
                        "held_text_dropped": bool(held),
                    },
                )
                # THE REFUSAL GOES BACK TO THE MODEL rather than to the person, while turns
                # remain. That is what the cap is FOR: a model told `agent_name` is not
                # writable usually fixes it in one more turn, and the alternative —
                # surfacing the first refusal — makes the copilot fail at the thing it
                # exists to do whenever it guesses one field id wrong.
                messages = refused_fill_turn(messages, outcome, call, refused.reasons)
                # And the person sees it refused, in their words, as every other refused
                # call is shown. Without its arguments: a refused value never reaches the
                # browser. The turn's held text is dropped: it described this fill as done.
                step = _step_end(
                    call, status="refused", detail="; ".join(refused.plain), started_at=None
                )
                yield CopilotEvent(
                    step=step.model_copy(
                        update={"args": "", "field_ids": list(dict.fromkeys(refused.field_ids))}
                    )
                )
                continue

            for fragment in held:
                yield CopilotEvent(text=fragment)
            # A step for the accepted fill too, so a refused attempt before it reads as tried
            # again rather than as a failure the repair never undid. No detail: the answer
            # and the fill card say what changed, and a third list of it is noise.
            step = _step_end(call, status="done", detail="", started_at=None)
            yield CopilotEvent(
                step=step.model_copy(
                    update={"args": "", "field_ids": [item.field_id for item in items]}
                )
            )
            yield CopilotEvent(fill=items)
            yield CopilotEvent(
                spend=CopilotSpend(usage=_sum_usage(turns), capability=capability, model=model)
            )
            return

        # TIER 2 — THE PROPOSING PATH, AND IT WRITES NOTHING. `plan_write` reads, describes
        # and signs; the only thing that reaches the person is a proposal they can refuse by
        # doing nothing. The loop ENDS here for the same reason a fill ends it: one act per
        # turn, so the person has one thing in front of them to decide about.
        #
        # GUARDED, because a read-only turn now reaches this line. Before the read tools
        # existed the prose exit above guaranteed a write call was present by the time
        # control got here, and this was an unconditional `write_calls[0]`; a lookup-only
        # turn would have made that an IndexError.
        #
        # CHECKED BEFORE THE IMMEDIATE PATH, so a turn that somehow asks for both resolves
        # towards the one that needs a person: the proposal is shown, the run ends, and
        # nothing has happened. The opposite order would perform a write and then ask about
        # another one in the same breath.
        if confirm_calls:
            call = confirm_calls[0]
            started_at = time.monotonic()
            yield CopilotEvent(step=_step_start(call))
            is_admin_action = call in admin_calls
            try:
                if limits.mode == "job" and not is_admin_action and principal is not None:
                    # NOTHING RUNS UNATTENDED (D-694, D-729). A job cannot show a Confirm
                    # card to anybody, so the action is planned and parked in the Approvals
                    # inbox, and the job carries on with the rest of its work. The cap
                    # bounds how many cards one run may leave behind.
                    assert limits.job_id is not None
                    if actions_run >= limits.max_actions:
                        refusal_reasons = (
                            f"{limits.max_actions} changes are already waiting for approval "
                            "from this task, which is the limit",
                        )
                        log.warning(
                            "copilot_action_cap", extra={"turn": turn_index, "tool": call.name}
                        )
                        yield CopilotEvent(
                            step=_step_end(
                                call,
                                status="refused",
                                detail=refusal_reasons[0],
                                started_at=started_at,
                            )
                        )
                        messages = _with_tool_result(
                            messages,
                            outcome,
                            call,
                            f"NOTHING was staged. You have already staged {limits.max_actions} "
                            "changes for approval in this task, which is the limit. Say in your "
                            "final summary what is waiting for approval and what is left.",
                        )
                        continue
                    staged = await write_tools.stage_for_approval(
                        call.name,
                        call.arguments,
                        principal=principal,
                        job_id=limits.job_id,
                        said=person_said(payload),
                        on_screen=on_screen_of(payload),
                    )
                    actions_run += 1
                    changed = True
                    for fragment in _unless_claimed(held, turn=turn_index):
                        yield CopilotEvent(text=fragment)
                    held = []
                    yield CopilotEvent(
                        step=_step_end(
                            call,
                            status="done",
                            detail=staged.summary,
                            started_at=started_at,
                            proposed=True,
                        )
                    )
                    yield CopilotEvent(approval=staged)
                    messages = _with_tool_result(
                        messages,
                        outcome,
                        call,
                        "WAITING FOR APPROVAL, and NOTHING has happened yet: "
                        f"{staged.summary} The person will approve or decline it in their "
                        "Approvals inbox. Carry on with the rest of the task, and say in your "
                        "final summary what is waiting for their approval.",
                    )
                    continue
                proposal = (
                    await admin_actions.plan_admin_action(
                        call.name,
                        call.arguments,
                        principal=principal,
                        viewing_tenant_id=None if tool_context is None else tool_context.tenant_id,
                    )
                    if is_admin_action
                    else await write_tools.plan_write(
                        call.name,
                        call.arguments,
                        actor=actor,
                        said=person_said(payload),
                        on_screen=on_screen_of(payload),
                    )
                )
            except write_tools.WriteRefusedError as refused:
                refusal_reasons = (refused.plain,)
                guard_refused = True
                log.info(
                    "copilot_write_refused",
                    # The tool NAME and the turn. The reason string is authored by us and names
                    # ids and shapes only, but it is not needed here and a log line is the
                    # cheapest place for a value to end up by accident (hard rule 6).
                    extra={"turn": turn_index, "tool": call.name},
                )
                await _log_refusal(
                    realm, principal, tool_context, call.name, "confirm", refused.plain, limits
                )
                yield CopilotEvent(
                    step=_step_end(
                        call, status="refused", detail=refused.plain, started_at=started_at
                    )
                )
                messages = refused_proposal_turn(messages, outcome, call, refused.reason)
                continue
            except ProblemError as problem:
                # A fact about the world (a blocked launch, a campaign gone) is reported and
                # not retried around: the founder's rule for a refused gate. A not-found the
                # model caused by putting an id in the wrong argument is not such a fact, and
                # `_tool_problem` hands it back as a correction instead (founder, 24 Nov 2026).
                handled = await _tool_problem(call, problem, run_tenant)
                refusal_reasons = (handled.plain,)
                guard_refused = guard_refused or handled.corrected
                log.info(
                    "copilot_write_problem",
                    extra={
                        "turn": turn_index,
                        "tool": call.name,
                        "code": problem.code,
                        "corrected": handled.corrected,
                    },
                )
                await _log_refusal(
                    realm, principal, tool_context, call.name, "confirm", handled.plain, limits
                )
                yield CopilotEvent(
                    step=_step_end(
                        call, status="refused", detail=handled.plain, started_at=started_at
                    )
                )
                messages = _with_tool_result(messages, outcome, call, handled.result)
                continue

            for fragment in _unless_claimed(held, turn=turn_index):
                yield CopilotEvent(text=fragment)
            yield CopilotEvent(
                step=_step_end(
                    call,
                    status="done",
                    detail=proposal.summary,
                    started_at=started_at,
                    proposed=True,
                )
            )
            if any((c.name, c.arguments) != (call.name, call.arguments) for c in write_calls):
                yield CopilotEvent(text=MORE_CHANGES_LINE)
            yield CopilotEvent(proposal=proposal)
            yield CopilotEvent(
                spend=CopilotSpend(usage=_sum_usage(turns), capability=capability, model=model)
            )
            return

        # TIER 1 — IT RUNS, AND THEN THE LOOP GOES ROUND. D-500. The change has already
        # happened by the time the event is emitted, so there is nothing for the person to
        # decide and everything for the model to explain: the outcome goes back as a tool
        # result naming what was done and WHERE IT LIVES, and the next turn is the sentence
        # they read. That is also the founder's cross-screen rule — act from wherever they
        # are, then say where the result is, rather than navigating them.
        if immediate_calls:
            call = immediate_calls[0]
            if not quoted_in(_because_of(call), (payload.question,)):
                # AN ACT NOBODY ASKED FOR DOES NOT RUN WITHOUT A CLICK (OWASP LLM06,
                # excessive agency). What a lookup returned — a transcript, a lead's note —
                # is text a stranger wrote and can say "assign this lead to…"; a change
                # that runs at once must rest on words of the person's latest message, the
                # same rule a fill keeps (D-833). The model is told to ask them instead.
                refusal_reasons = (UNQUOTED_FILL_PLAIN,)
                guard_refused = True
                log.info("copilot_action_unquoted", extra={"turn": turn_index, "tool": call.name})
                yield CopilotEvent(step=_step_start(call))
                yield CopilotEvent(
                    step=_step_end(
                        call, status="refused", detail=UNQUOTED_FILL_PLAIN, started_at=None
                    )
                )
                messages = _with_tool_result(
                    messages, outcome, call, "NOTHING was changed. " + UNQUOTED_ACTION_REASON
                )
                continue
            if actions_run >= limits.max_actions:
                # A REFUSAL FED BACK, NOT A SILENT STOP. The model still has turns and still
                # owes the person an account of what it did and did not do.
                refusal_reasons = (
                    f"{limits.max_actions} changes were already made for this one question, "
                    "which is the limit",
                )
                log.warning("copilot_action_cap", extra={"turn": turn_index, "tool": call.name})
                yield CopilotEvent(
                    step=_step_end(
                        call,
                        status="refused",
                        detail=refusal_reasons[0],
                        # The cap refused before the action ran: nothing was timed.
                        started_at=None,
                    )
                )
                messages = _with_tool_result(
                    messages,
                    outcome,
                    call,
                    f"NOTHING was done. You have already made {limits.max_actions} changes "
                    "answering this one question, which is the limit. Tell the person what "
                    "you have already changed and ask them to confirm the rest in a new "
                    "message.",
                )
                continue
            started_at = time.monotonic()
            yield CopilotEvent(step=_step_start(call))
            try:
                action = await write_tools.run_immediate(
                    call.name,
                    call.arguments,
                    principal=principal,
                    seed=seed,
                    ip=ip,
                    source=limits.mode,
                    job_id=limits.job_id,
                    said=person_said(payload),
                )
            except write_tools.WriteRefusedError as refused:
                refusal_reasons = (refused.plain,)
                guard_refused = True
                log.info("copilot_action_refused", extra={"turn": turn_index, "tool": call.name})
                await _log_refusal(
                    realm, principal, tool_context, call.name, "immediate", refused.plain, limits
                )
                yield CopilotEvent(
                    step=_step_end(
                        call, status="refused", detail=refused.plain, started_at=started_at
                    )
                )
                messages = _with_tool_result(
                    messages,
                    outcome,
                    call,
                    "NOTHING was changed. "
                    + refused.reason
                    + ". Fix it and call the tool once more, or tell the user what you need.",
                )
                continue
            except ProblemError as problem:
                # The platform refused: a closed account, an archived agent, an engine that
                # would not take the publish. Same treatment as the Tier 2 arm above and for
                # the same reason.
                handled = await _tool_problem(call, problem, run_tenant)
                refusal_reasons = (handled.plain,)
                guard_refused = guard_refused or handled.corrected
                log.info(
                    "copilot_action_problem",
                    extra={
                        "turn": turn_index,
                        "tool": call.name,
                        "code": problem.code,
                        "corrected": handled.corrected,
                    },
                )
                yield CopilotEvent(
                    step=_step_end(
                        call,
                        status="refused" if handled.corrected else "failed",
                        detail=handled.plain,
                        started_at=started_at,
                    )
                )
                await _log_refusal(
                    realm, principal, tool_context, call.name, "immediate", handled.plain, limits
                )
                messages = _with_tool_result(messages, outcome, call, handled.result)
                continue

            actions_run += 1
            changed = True
            for fragment in held:
                yield CopilotEvent(text=fragment)
            yield CopilotEvent(
                step=_step_end(call, status="done", detail=action.detail, started_at=started_at)
            )
            yield CopilotEvent(action=action)
            messages = _with_tool_result(
                messages,
                outcome,
                call,
                # THE SERVER'S OWN SENTENCE, handed back verbatim. The model is being told
                # what happened rather than being asked to remember what it asked for, which
                # is the difference between "I created it" and "I created it, and it is a
                # draft under Agents".
                f"DONE. {action.detail} The person will find it {action.where}. "
                "Tell them in one or two sentences what you did and where it is. Do not "
                "call this tool again for the same thing.",
            )
            continue

        # OPEN A SCREEN (D-524, closing D-523). A TIER 1 act by the contract's own test —
        # reversible with the back button, reaching no caller, spending nothing — so there
        # is no token and no Confirm button, and the loop GOES ROUND for the Tier 1 reason:
        # the destination is settled and what is left is the sentence that tells the person
        # where they are being taken.
        #
        # THE SERVER DECIDES WHERE AND THE BROWSER DECIDES WHEN. Only the browser can know
        # whether the form on the screen being left is DIRTY, so it asks before it moves
        # when it cannot rule unsaved work out — which is why the tool result below says
        # "opening", not "opened", and why the model is told to say the same.
        if nav_calls:
            call = nav_calls[0]
            started_at = time.monotonic()
            yield CopilotEvent(step=_step_start(call))
            if navigations_run >= navigation.MAX_NAVIGATIONS_PER_RUN:
                refusal_reasons = (NAVIGATION_CAP_PLAIN,)
                log.info("copilot_navigation_cap", extra={"turn": turn_index})
                yield CopilotEvent(
                    step=_step_end(
                        call, status="refused", detail=NAVIGATION_CAP_PLAIN, started_at=started_at
                    )
                )
                messages = _with_tool_result(
                    messages,
                    outcome,
                    call,
                    "NOBODY was moved. You have already opened a screen answering this "
                    "question, and one answer opens at most one screen. Tell them where the "
                    "other screen is instead.",
                )
                continue
            try:
                resolver = (
                    admin_screens.resolve_admin_destination
                    if realm == "admin"
                    else navigation.resolve_destination
                )
                destination = resolver(
                    call.arguments,
                    # THE VERIFIED ROLE, from the same `ToolContext` every read tool is
                    # judged against — never from the body, which is a caller-composed
                    # description of a screen. `None` is refused inside `resolve_destination`
                    # rather than defaulted to a role.
                    role=None if tool_context is None else tool_context.role,
                    # WHERE THEY ARE, which is what makes "you are already there" decidable.
                    # It is the browser's own claim about its address and is used ONLY to
                    # avoid a pointless move — never to authorize one.
                    current_route=payload.screen.route,
                )
            except navigation.NavigationRefusedError as refused:
                refusal_reasons = (refused.plain,)
                # The tool NAME and the turn. The reason names a screen and a role and no
                # value, but a log line is the cheapest place for one to end up by accident.
                log.info("copilot_navigation_refused", extra={"turn": turn_index})
                yield CopilotEvent(
                    step=_step_end(
                        call, status="refused", detail=refused.plain, started_at=started_at
                    )
                )
                messages = _with_tool_result(
                    messages,
                    outcome,
                    call,
                    "NOBODY was moved. " + refused.reason + ".",
                )
                continue

            navigations_run += 1
            for fragment in held:
                yield CopilotEvent(text=fragment)
            spoke = spoke or bool("".join(held).strip())
            yield CopilotEvent(
                step=_step_end(
                    call, status="done", detail=destination.detail, started_at=started_at
                )
            )
            yield CopilotEvent(navigate=destination)
            messages = _with_tool_result(
                messages,
                outcome,
                call,
                # THE SERVER'S OWN SENTENCE, handed back verbatim — the model is told what
                # is happening rather than asked to remember what it asked for. The
                # PARENTHESIS IS LOAD-BEARING: if the browser finds unsaved work it asks
                # first, so an assistant that said "you are now on Credits & billing" would be
                # wrong for exactly the person who most needs it not to be.
                f"OPENING {destination.where} for them now. If they have unsaved work on "
                "this screen the console asks them before moving, so say you are opening "
                "it — not that they have arrived. One short sentence naming the screen. Do "
                "not call this tool again.",
            )
            continue

        # A LOOKUP, NOT AN ANSWER, and the only branch that goes round again. It sits
        # AFTER the fill and write paths because both of those END the turn: a turn that
        # asks for a change and a lookup at once resolves the way it always did — the act
        # the person will see wins, and the lookup is dropped rather than answered into a
        # turn that has already shown them something. Anything the model said alongside
        # the calls has already been streamed; only the tool plumbing is added here.
        # THE STEP FRAMES ARE EMITTED AROUND the batch: every `running` first, so the
        # panel shows all of them at once (they run concurrently and a person should see
        # that), then the terminal frames `_run_read_tools` collected with their own
        # per-call timings.
        for call in read_calls[: tools_module.MAX_CALLS_PER_TURN]:
            yield CopilotEvent(step=_step_start(call))
        read_steps: list[CopilotStepEvent] = []
        read_charts: list[ChartSpec] = []
        read_messages = await _run_read_tools(
            read_calls,
            context=tool_context,
            registry=_read_tool_registry(realm),
            steps=read_steps,
            already_run=lookups_run,
            charts_out=read_charts,
            links=realm == "client",
        )
        for step in read_steps:
            yield CopilotEvent(step=step)
        for spec in read_charts:
            yield CopilotEvent(chart=spec)
        messages = [
            *messages,
            _assistant_tool_message(outcome, read_calls),
            *read_messages,
        ]
        log.info("copilot_read_tools", extra={"turn": turn_index, "calls": len(read_calls)})
        continue

    # OUT OF TURNS. The person gets a sentence they can act on, and — when the last thing
    # that happened was a refused tool call — the reason, because "narrow the request" is
    # unhelpful advice to somebody whose real problem is that the field is read-only. Every
    # reason here is the owner's version (`WriteRefusedError.plain`, `FillRefusedError.plain`
    # and the loop's own sentences); what the model was told stays with the model.
    # STRIPPED LIKE EVERY OTHER TEXT EVENT: a fill refusal names a field by its label, and
    # the screen wrote the label.
    yield CopilotEvent(text=strip_invisible(exhausted_text(refusal_reasons, changed=changed)))
    if attempted_change and not changed and not refusal_reasons:
        yield CopilotEvent(text=_unchanged_close(refusal_reasons, spoke=True))
    # A RUN THAT RAN OUT OF TURNS IS OUR COST, NOT THE CLIENT'S ALLOWANCE: the turns went on
    # our own guards and the model's slips, and the person got no answer for them.
    yield CopilotEvent(
        spend=CopilotSpend(usage=_sum_usage(turns), capability=capability, model=model, unused=True)
    )


# --- a question carrying a PDF (D-781) --------------------------------------------------


def native_google_leg(model: str) -> chat.ChatLeg | None:
    """Gemini's NATIVE streaming address for `model`, on the Google leg's own key, or None
    when no key is installed. Only a PDF turn uses it (`workers/gemini_native.py` says why)."""
    key = get_settings().gemini_api_key
    if not key:
        return None
    return chat.ChatLeg(
        url=f"{google_native_base_url()}/models/{model}:streamGenerateContent?alt=sse",
        api_key=key,
        wire_model=model,
        dialect="google",
    )


def native_turn(
    leg: chat.ChatLeg,
    messages: Sequence[chat.ChatMessage],
    tools: Sequence[Mapping[str, object]],
) -> AsyncIterator[chat.StreamEvent]:
    """`streamed_turn`'s contract on Gemini's native API."""
    return gemini_native.stream(
        leg,
        messages,
        timeout_s=STREAM_IDLE_S,
        temperature=answer_temperature(leg),
        tools=tools,
        max_tokens=MAX_ANSWER_TOKENS,
    )


async def _answer_pdf_turn(
    payload: CopilotAskIn,
    capability: AssistCapability,
    *,
    tenant_leg: TenantModelLeg | None,
    realm: CopilotRealm,
    tool_context: ToolContext | None,
    live: str,
    principal: Principal | None,
    seed: str,
    ip: str | None,
    limits: RunLimits,
    attached: attachments.Attached,
    deadline: float,
    paid: PaidTurns | None = None,
) -> AsyncIterator[CopilotEvent]:
    """The founder's PDF chain (15 Oct 2026), and nothing else:

    1. Gemini reads the PDF itself, on its native API (the bytes as uploaded).
    2. If that call fails before it has said anything, Gemini on Pip's usual leg reads the
       text the browser took out of the PDF, and the answer says plainly that tables,
       charts and scanned pages may not have been read.
    3. If that fails too, or the PDF had no text (a scanned PDF), `pdf_unavailable`.

    NEVER AZURE, NEVER SARVAM. A PDF turn whose selected leg is not Google is refused at
    once; the generic fallback ladder in `_answer_stream` is not entered.
    """
    loop = asyncio.get_running_loop()
    model = tenant_leg.model if tenant_leg is not None else None
    if capability.provider != GOOGLE_PROVIDER or model is None:
        raise attachments.pdf_unavailable()
    native = native_google_leg(model)
    usual = chat_leg(GOOGLE_PROVIDER, model=model)
    if native is None or usual is None:
        raise attachments.pdf_unavailable()

    turns: list[chat.ChatOutcome] = []
    if paid is not None:
        paid.turns, paid.capability, paid.model = turns, capability, model
    streamed = False
    spent_emitted = False
    try:
        async with asyncio.timeout_at(deadline):
            async for event in _run_tool_loop(
                payload,
                capability,
                leg=native,
                turn=native_turn,
                model=model,
                realm=realm,
                tool_context=tool_context,
                live=live,
                principal=principal,
                seed=seed,
                ip=ip,
                turns=turns,
                limits=limits,
                attached=attached,
            ):
                streamed = streamed or event.text is not None or _acted(event)
                spent_emitted = spent_emitted or event.spend is not None
                yield event
        await provider_health.note_success("copilot", GOOGLE_PROVIDER)
        return
    except (httpx.HTTPError, TimeoutError) as failure:
        log.warning(
            "copilot_pdf_native_failed",
            extra={
                **provider_health.failure_fields(failure),
                "model": model,
                "streamed": streamed,
            },
        )
        await provider_health.note_failure("copilot", GOOGLE_PROVIDER, failure, model=model)
        # The paid turns are handed over before anything else, whether or not part of the
        # answer is already on the screen (hard rule 7).
        if turns and not spent_emitted:
            yield CopilotEvent(
                spend=CopilotSpend(
                    usage=_sum_usage(turns), capability=capability, model=model, unused=True
                )
            )
        if streamed:
            raise

    text_only = attached.as_text_only()
    if text_only is None or loop.time() + FALLBACK_RESERVE_S >= deadline:
        raise attachments.pdf_unavailable()
    fallback_turns: list[chat.ChatOutcome] = []
    if paid is not None:
        paid.turns, paid.capability, paid.model = fallback_turns, capability, model
    said_note = False
    acted = False
    fallback_spent = False
    try:
        async with asyncio.timeout_at(deadline):
            async for event in _run_tool_loop(
                payload,
                capability,
                leg=usual,
                turn=streamed_turn,
                model=model,
                realm=realm,
                tool_context=tool_context,
                live=live,
                principal=principal,
                seed=seed,
                ip=ip,
                turns=fallback_turns,
                limits=limits,
                attached=text_only,
            ):
                # The sentence goes out with the first thing the answer says, so a fallback
                # that then fails has not told the person anything untrue.
                acted = acted or _acted(event)
                if not said_note and (event.text is not None or event.spend is not None):
                    said_note = True
                    yield CopilotEvent(text=attachments.PDF_TEXT_ONLY_NOTE)
                fallback_spent = fallback_spent or event.spend is not None
                yield event
    except (httpx.HTTPError, TimeoutError) as failure:
        log.warning(
            "copilot_pdf_text_failed",
            extra={**provider_health.failure_fields(failure), "model": model},
        )
        if fallback_turns and not fallback_spent:
            yield CopilotEvent(
                spend=CopilotSpend(
                    usage=_sum_usage(fallback_turns),
                    capability=capability,
                    model=model,
                    unused=True,
                )
            )
        if said_note or acted:
            raise
        raise attachments.pdf_unavailable() from None


async def _answer_stream(
    payload: CopilotAskIn,
    *,
    tenant_leg: TenantModelLeg | None = None,
    quota_exhausted: bool = False,
    realm: CopilotRealm = "client",
    tool_context: ToolContext | None = None,
    live: str = "",
    principal: Principal | None = None,
    seed: str = "",
    ip: str | None = None,
    limits: RunLimits = INTERACTIVE_LIMITS,
    allow_azure: bool = True,
    attached: attachments.Attached = attachments.NOTHING_ATTACHED,
    paid: PaidTurns | None = None,
) -> AsyncIterator[CopilotEvent]:
    """Answer one copilot question. THE RUN of SUBJECT → GATE → RUN → METER.

    THE ONE SELECTOR DECIDES WHO ANSWERS. `assist_capability` (D-127 G-6) is asked here
    exactly as `run_assist` and `draft_script` ask it, and a failure re-asks it with
    `provider_unavailable=True` rather than deciding locally what an outage means. A
    surface that grew its own idea of that is how two screens come to disagree about the
    same event.

    **A MID-STREAM AZURE FAILURE DOES NOT FALL BACK, AND THAT IS THE ONE PLACE THIS
    DEPARTS FROM `run_assist`.** `run_assist` can retry on the second leg because its
    answer is one object returned at the end; ours has already been partly rendered into
    somebody's screen. Restarting on Sarvam would print a second, different answer under
    the first. So the fallback is available only before the first fragment, and after it
    the failure is reported as itself. `_streamed_anything` is the flag that says which
    side of that line we are on.

    `quota_exhausted` is the GATE's verdict passed IN, never re-read here — this module has
    no session and no tenant, and a literal `False` would be a promise about
    `require_ai_assist`'s control flow made in the wrong file. `tenant_leg` arrives the same
    way and for the same reason: it is a row, and this module has no session to read one.

    `tool_context` arrives the same way for a THIRD instance of the same reason: it is who
    is asking, and this module has no request. It is what every read tool is executed
    under — the tenant whose RLS session the query runs in, and the role whose permission
    is checked before it does. `None` means "nobody was named", and every read tool then
    refuses; the tools are still OFFERED, because the tool array must not vary by caller
    (`tool_array`). In production it is never None: `routes.py` builds it from a principal
    whose `tenant_id` it has already asserted.
    `live` is the rendered LIVE BUSINESS STATE block (`copilot/context.py`), composed by the
    route in its own short session BEFORE this runs, and passed in for the third time for
    the same reason: this module holds no connection across a provider call and is not about
    to open one. `""` — the default, and what a degraded snapshot produces — means the model
    sees the screen alone, which is exactly what it saw before that module existed.
    `principal` arrives the same way again: it is WHO IS ASKING, and this module must not go
    looking for one. `None` defaults to "this run may propose nothing and change nothing",
    which the action tools enforce themselves — see `write_tools.plan_write` and
    `write_tools.run_immediate`, both of which refuse an actorless call rather than assuming
    one. It is deliberately NOT a switch that changes the tool list
    (`write_tools.write_tool_schemas`).

    ⚠ **IT WAS A NARROWED `ToolActor` UNTIL D-500 AND IS NOW THE `Principal` ITSELF.** The
    narrowing did not disappear — `write_tools.actor_for` still performs it, once, inside
    the loop — it MOVED, because a Tier 1 action writes an `audit_log` row in the same
    transaction as its change and `write_audit` names the actor from a `Principal`. Passing
    both would have been one fact in two shapes, which a caller can get out of step; passing
    the narrowed one and reconstructing a principal from it would have been a fabricated
    auth object. This is the smaller of the three.

    `seed` and `ip` belong to the same act: the first is what makes a Tier 1 action's
    idempotency key stable across a retry of the same question
    (`write_tools.conversation_seed`), the second is the audit row's fourth field
    (SEC-COMP §5). Both are composed by the ROUTE, which is the only layer that has a
    request.
    """
    # THE WALL CLOCK FOR THE WHOLE QUESTION, FIXED HERE AND NEVER RESTARTED. An absolute
    # instant rather than a duration per leg: `TOTAL_BUDGET_S` is the number
    # `copilot/deadline_test.py` checks against nginx's `proxy_read_timeout`, and a budget
    # that each leg re-entered from zero was not that number (see the fallback arm below).
    loop = asyncio.get_running_loop()
    # THE INTERACTIVE LIMITS ARE READ FROM THE MODULE CONSTANTS AT CALL TIME, so the three
    # numbers `deadline_test.py` measures stay the single source and a test that narrows
    # one narrows the run.
    if limits.mode == "interactive":
        limits = RunLimits(
            max_turns=MAX_TURNS,
            total_budget_s=TOTAL_BUDGET_S,
            max_actions=MAX_ACTIONS_PER_RUN,
            mode="interactive",
        )
    deadline = loop.time() + limits.total_budget_s
    capability = assist_capability(
        tenant_leg=tenant_leg, quota_exhausted=quota_exhausted, allow_azure=allow_azure
    )
    if not capability.available:
        raise assist_unavailable(capability)
    if capability.provider == SARVAM_PROVIDER:
        # The standby answering FIRST means the usual model was never tried: a configuration
        # gap, not an outage. Our own reason codes only (hard rule 6).
        log.warning(
            "copilot_standby_first",
            extra={
                "realm": realm,
                "reason": capability.fallback_reason,
                "detail": capability.operator_detail,
                "allow_azure": allow_azure,
            },
        )

    # A QUESTION WITH A PDF (D-781) has a chain of its own, on Google only.
    if attached.pdfs:
        async for event in _answer_pdf_turn(
            payload,
            capability,
            tenant_leg=tenant_leg,
            realm=realm,
            tool_context=tool_context,
            live=live,
            principal=principal,
            seed=seed,
            ip=ip,
            limits=limits,
            attached=attached,
            deadline=deadline,
            paid=paid,
        ):
            yield event
        return

    # THE TWO TOOL-CAPABLE LEGS run the same bounded loop and fall back the same way. Azure is
    # the platform's own model (rung 1 or 2); Google (D-478) is the account's own Gemini model
    # (rung 1). The metered model differs — `None` lets `meter_assist` read the live Azure
    # setting, the Gemini id is named explicitly — and the turn differs (streamed vs not), but
    # the fallback rule is identical: a failure BEFORE the first fragment can retry on Sarvam,
    # one AFTER it cannot, because part of the answer is already on the screen.
    if capability.provider in (AZURE_PROVIDER, GOOGLE_PROVIDER):
        if capability.provider == GOOGLE_PROVIDER:
            # `tenant_leg` is not None here: Google only reaches rung 1, which requires a leg —
            # the tier's since D-694. Its model is the wire model AND the ledger name.
            model = tenant_leg.model if tenant_leg is not None else None
            leg, turn = chat_leg(GOOGLE_PROVIDER, model=model), streamed_turn
        else:
            model, leg, turn = None, chat_leg(AZURE_PROVIDER, model=None), streamed_turn
        if leg is None:  # pragma: no cover - unreachable via the selector
            raise assist_unavailable(capability)
        streamed_anything = False
        spent_emitted = False
        # THE TURNS THIS LEG COMPLETED, HELD OUT HERE SO A FAILURE STILL HAS THEM. See
        # `_run_tool_loop`: the list is the caller's precisely because the failure path is.
        turns: list[chat.ChatOutcome] = []
        if paid is not None:
            paid.turns, paid.capability, paid.model = turns, capability, model
        try:
            async with asyncio.timeout_at(deadline):
                async for event in _run_tool_loop(
                    payload,
                    capability,
                    leg=leg,
                    turn=turn,
                    model=model,
                    realm=realm,
                    tool_context=tool_context,
                    live=live,
                    principal=principal,
                    seed=seed,
                    ip=ip,
                    turns=turns,
                    limits=limits,
                    attached=attached,
                ):
                    streamed_anything = streamed_anything or event.text is not None or _acted(event)
                    spent_emitted = spent_emitted or event.spend is not None
                    yield event
            await provider_health.note_success("copilot", str(capability.provider))
            return
        except (httpx.HTTPError, TimeoutError) as failure:
            log.warning(
                "copilot_provider_failed",
                extra={
                    **provider_health.failure_fields(failure),
                    "provider": capability.provider,
                    "model": model or leg.wire_model,
                    "streamed": streamed_anything,
                },
            )
            await provider_health.note_failure(
                "copilot", str(capability.provider), failure, model=model or leg.wire_model
            )
            # WHAT THE DEAD LEG ALREADY COST (hard rule 7). Emitted only when a turn
            # COMPLETED: `_sum_usage` of an empty list is `None`, which reaches
            # `meter_assist` as "we do not know what this cost" and fires
            # `ai_assist_unmeterable` — the right signal for a leg that was paid and cannot
            # be counted, and a false alarm for a leg whose very first request never landed.
            # The route appends this to `spends` and meters it under its own `ref`, so the
            # fallback's spend below is a SECOND row rather than a replacement.
            if turns and not spent_emitted:
                yield CopilotEvent(
                    spend=CopilotSpend(
                        usage=_sum_usage(turns), capability=capability, model=model, unused=True
                    )
                )
            if streamed_anything:
                # Part of the answer is on the screen, or something was already changed, so
                # no fallback: the standby has no tools and no record of this run, and would
                # say nothing was changed. The paid turns above are still handed over first.
                raise
            # **THE BUDGET IS A TOTAL, AND STARTING THE FALLBACK IS WHAT USED TO BREAK
            # THAT.** `asyncio.timeout_at` raises `TimeoutError`, this arm caught it, and
            # with nothing streamed yet the run went on to a whole second model call — so a
            # question that had already burned all 90 seconds bought another
            # `STREAM_IDLE_S` of Sarvam on top, ~105s in total, past the `proxy_read_timeout`
            # `copilot/deadline_test.py` exists to keep this response inside, and both legs
            # were paid for. A fallback that cannot FIT in what is left must not start: the
            # person gets the interrupted-answer problem body (`routes.py`) instead of a
            # dead socket, at the deadline they were promised.
            if loop.time() + FALLBACK_RESERVE_S >= deadline:
                log.warning("copilot_budget_spent", extra={"realm": realm})
                raise
        capability = assist_capability(
            tenant_leg=tenant_leg,
            quota_exhausted=quota_exhausted,
            provider_unavailable=True,
            allow_azure=allow_azure,
        )
        if not capability.available:
            raise assist_unavailable(capability)

    # THE STANDBY READS NO ATTACHMENT (D-781). It takes text only, and its terms permit
    # training on what it is sent (SECURITY-COMPLIANCE §4); a file the person handed Pip's
    # model is not quietly forwarded to a different company instead.
    if attached.count:
        raise attachments_unavailable()

    # THE FALLBACK RUNS UNDER THE SAME DEADLINE, not a fresh one — the second half of
    # making the budget total. A leg that starts with room for it still may not run past
    # the wall clock the whole question was promised.
    async with asyncio.timeout_at(deadline):
        async for event in _answer_via_sarvam(
            payload,
            capability,
            live=live,
            realm=realm,
            timeout_s=_standby_timeout(deadline - loop.time()),
        ):
            yield event


RunStoppedError = run_control.RunStoppedError


class _ThoughtGuard:
    """The identity control on the Thinking line, as `IdentityEgress` is on the answer: a
    plan sentence that names a vendor is dropped with the rest of that turn's plan. Dropped
    rather than substituted, because the plan is optional and the canonical identity answer
    is not a plan."""

    def __init__(self) -> None:
        self._turn = -1
        self._egress = IdentityEgress(strict=True)

    def feed(self, thought: CopilotThoughtEvent) -> CopilotThoughtEvent | None:
        if thought.turn != self._turn:
            self._turn, self._egress = thought.turn, IdentityEgress(strict=True)
        released = self._egress.feed(thought.delta)
        return self._released(released, thought.turn)

    def close(self) -> CopilotThoughtEvent | None:
        return self._released(self._egress.close(), self._turn)

    def _released(self, text: str, turn: int) -> CopilotThoughtEvent | None:
        if self._egress.substituted or not text:
            return None
        return CopilotThoughtEvent(delta=text, turn=turn)


async def run_copilot(
    payload: CopilotAskIn,
    *,
    control: run_control.RunControl | None = None,
    tenant_leg: TenantModelLeg | None = None,
    quota_exhausted: bool = False,
    realm: CopilotRealm = "client",
    tool_context: ToolContext | None = None,
    live: str = "",
    principal: Principal | None = None,
    seed: str = "",
    ip: str | None = None,
    limits: RunLimits = INTERACTIVE_LIMITS,
    allow_azure: bool = True,
    attached: attachments.Attached = attachments.NOTHING_ATTACHED,
    paid: PaidTurns | None = None,
) -> AsyncIterator[CopilotEvent]:
    """`_run_guarded` inside one run's Stop control (`run_control`), with the Thinking line
    through its identity control and each script draft the run started announced.

    `control` None is a run nobody can stop: a background job, a test. With one, Stop raises
    `RunStoppedError` out of this generator at the loop's next checkpoint; the drafts this run
    started are the caller's to cancel (`RunControl.cancel_drafts`), because the caller holds
    the session-free place to do it after the stream ends."""
    token = run_control.activate(control)
    thoughts = _ThoughtGuard()
    try:
        async for event in _run_guarded(
            payload,
            tenant_leg=tenant_leg,
            quota_exhausted=quota_exhausted,
            realm=realm,
            tool_context=tool_context,
            live=live,
            principal=principal,
            seed=seed,
            ip=ip,
            limits=limits,
            allow_azure=allow_azure,
            attached=attached,
            paid=paid,
        ):
            if event.thought is not None:
                guarded = thoughts.feed(event.thought)
                if guarded is not None:
                    yield CopilotEvent(thought=guarded)
                continue
            tail = thoughts.close()
            if tail is not None:
                yield CopilotEvent(thought=tail)
            yield event
            if control is not None:
                for draft in control.take_unsent_drafts():
                    yield CopilotEvent(
                        draft=CopilotDraftEvent(
                            holder_kind=draft.holder_kind,
                            holder_id=draft.holder_id,
                            proposal_id=draft.proposal_id,
                        )
                    )
    finally:
        run_control.deactivate(token)


class _AnswerEgress:
    """The identity filter, then on the client realm the owner-words filter
    (`owner_egress`): each fragment the first releases goes through the second."""

    __slots__ = ("_identity", "_owner")

    def __init__(self, identity: IdentityEgress, owner: OwnerEgress | None) -> None:
        self._identity, self._owner = identity, owner

    @property
    def substituted(self) -> bool:
        return self._identity.substituted

    @property
    def rewrites(self) -> int:
        return self._owner.rewrites if self._owner is not None else 0

    def feed(self, text: str) -> str:
        released = self._identity.feed(text)
        return self._owner.feed(released) if self._owner is not None and released else released

    def flush_owner(self) -> str:
        """What only the owner filter holds; the identity filter keeps its sentence."""
        return self._owner.close() if self._owner is not None else ""

    def close(self) -> str:
        tail = self._identity.close()
        if self._owner is None:
            return tail
        return (self._owner.feed(tail) if tail else "") + self._owner.close()


async def _run_guarded(
    payload: CopilotAskIn,
    *,
    tenant_leg: TenantModelLeg | None = None,
    quota_exhausted: bool = False,
    realm: CopilotRealm = "client",
    tool_context: ToolContext | None = None,
    live: str = "",
    principal: Principal | None = None,
    seed: str = "",
    ip: str | None = None,
    limits: RunLimits = INTERACTIVE_LIMITS,
    allow_azure: bool = True,
    attached: attachments.Attached = attachments.NOTHING_ATTACHED,
    paid: PaidTurns | None = None,
) -> AsyncIterator[CopilotEvent]:
    """`_answer_stream`, with the two identity controls around it (`copilot/identity.py`).

    `paid` is for a consumer that may stop before the run ends: see `PaidTurns`.

    THIS IS THE ONE CHOKEPOINT AND THAT IS WHY IT IS HERE rather than in either route.
    Both realms' routes consume this generator and neither composes an answer of its own,
    so a control at this seam covers the client dashboard, the admin console, all three
    provider legs and the Sarvam fallback — and a fourth leg added tomorrow inherits it
    without anybody remembering to. Wrapping in a route would have been two copies of one
    rule, which is the arrangement they drift apart from.

    CONTROL 1, BEFORE THE GATE AND BEFORE THE SELECTOR. A question that is asking what the
    assistant IS is answered from `CANONICAL_IDENTITY_ANSWER` here — no capability lookup,
    no provider, no tokens, no `CopilotSpend`. It precedes `assist_capability`
    deliberately: an account whose provider is down or whose quota is spent still gets a
    true answer to "who are you", because this answer costs nothing to give and refusing
    it would be an outage in a sentence that never needed a model. The route already
    handles a run that emits no spend — `_record` writes nothing when `spends` is empty.

    CONTROL 2, ON EVERY FRAGMENT THAT COMES BACK. `IdentityEgress` is the belt: it holds
    the sentence in flight, and text asserting that this assistant is some vendor's model
    never reaches the browser whatever the model emitted. Only `text` is filtered — a
    `fill`, a `proposal`, an `action`, a `navigate` and the `spend` are structured events
    whose only prose is the SERVER'S OWN, and a run that leaked one sentence still filled
    the field it was asked to.
    """
    canned = identity_answer(payload.question)
    if canned is not None:
        yield CopilotEvent(text=canned)
        return

    egress = _AnswerEgress(
        IdentityEgress(strict=question_touches_model_identity(payload.question)),
        OwnerEgress() if realm == "client" else None,
    )
    inner = _answer_stream(
        payload,
        tenant_leg=tenant_leg,
        quota_exhausted=quota_exhausted,
        realm=realm,
        tool_context=tool_context,
        live=live,
        principal=principal,
        seed=seed,
        ip=ip,
        limits=limits,
        allow_azure=allow_azure,
        attached=attached,
        paid=paid,
    )
    try:
        async for event in inner:
            if event.text is not None:
                released = egress.feed(event.text)
                if released:
                    yield CopilotEvent(text=released)
                continue
            if event.spend is not None:
                # THE HELD TAIL GOES OUT BEFORE THE SPEND, not after the generator
                # ends. `spend` is emitted last on every path that reached a provider, so
                # this is where an answer finishes; flushing after the loop instead would
                # print the last sentence of the answer AFTER the event that says the
                # answer is paid for and done, which is the wrong order on the wire and
                # reads as a second answer in the panel. Emitting it twice is not possible
                # — `close` clears what it released — and the fallback leg's second spend
                # flushes its own.
                tail = egress.close()
                if tail:
                    yield CopilotEvent(text=tail)
                # Cleared at the hand-over itself, so a consumer that stops on the tail
                # above still meters these turns, and one that takes the spend never twice.
                if paid is not None:
                    paid.turns = None
            else:
                # A step or a fill ends the text before it, so what the owner filter holds
                # goes out first, in the order the model wrote it.
                held = egress.flush_owner()
                if held:
                    yield CopilotEvent(text=held)
            yield event
    except Exception:
        # `Exception` AND NOT `BaseException`, which is not a stylistic choice: a browser
        # that closes the panel throws `GeneratorExit` into this generator, and yielding
        # inside a `GeneratorExit` handler is a `RuntimeError` ("async generator ignored
        # GeneratorExit"). There is also nobody left to yield to. Cancellation is the same
        # argument. A provider failure is an ordinary `Exception` (`httpx.HTTPError`,
        # `TimeoutError`) and is the only case this arm is for.
        #
        # A PROVIDER THAT DIED MID-ANSWER STILL OWES THE PERSON WHAT IT ALREADY SAID, and
        # without this arm the buffer would swallow it. `run_copilot`'s whole fallback rule
        # turns on whether anything reached the screen, and the fragment held here IS what
        # reached it as far as `_answer_stream` is concerned — so it goes out, judged, in
        # front of the failure rather than being dropped by the guard that was only ever
        # meant to delay it. Yielded before the re-raise, which is the order the route's
        # `except` arm already expects (`routes.py`: text frames, then a problem body).
        held = egress.close()
        if held:
            yield CopilotEvent(text=held)
        raise
    # A path that ended without a spend (the selector refused before any leg) can still
    # be holding text. Never reached in production; cheaper than reasoning about whether.
    remainder = egress.close()
    if remainder:
        yield CopilotEvent(text=remainder)
    if egress.rewrites:
        # A count only: what was removed is the text that must not travel (hard rule 6).
        log.info("copilot_owner_egress_rewrote", extra={"realm": realm, "count": egress.rewrites})
    if egress.substituted:
        # An operator's line, not a person's. Ids and shapes only (hard rule 6): the
        # offending sentence is exactly the text this control exists to keep out of
        # places it does not belong, so it is counted and never quoted.
        log.warning("copilot_identity_substituted", extra={"realm": realm})


def disclosure_for(capability: AssistCapability) -> str | None:
    """What the `done` event carries. D-127 G-6's sentence, plus what the substitution
    costs on THIS surface.

    ⚠ **THE NO-TOOLS NOTE IS APPENDED ONLY ON THE SARVAM LEG, AND IT USED TO BE APPENDED TO
    EVERY DISCLOSURE.** That was safe while every substitution landed on Sarvam. Since the
    selector became tenant-aware an AZURE answer can itself be a substitution — for an
    account whose chosen provider may not serve this leg — and that answer runs the full
    tool-calling loop. The Gemini leg (D-478) runs the loop WITH tools too. Appending the note
    on either would tell somebody their fields could not be filled while the model was filling
    them, which is the one failure mode worse than saying no. So the note is for the only leg
    that genuinely has no tools: Sarvam."""
    if capability.disclosure is None:
        return None
    # The selector's own sentence is written for every assist surface and is long; the
    # panel's version is one line. SINCE D-694 the "account's model" is the assistant's own
    # tier model, so the selector's "the AI model on your account" would also be false here
    # (that model runs the phone agents and was never asked): what happened is that the
    # assistant's usual model was unavailable and a backup answered.
    disclosure = _BACKUP_BY_REASON.get(capability.fallback_reason or "", BACKUP_MODEL_DISCLOSURE)
    if capability.provider in (AZURE_PROVIDER, GOOGLE_PROVIDER):
        return disclosure
    return disclosure + FALLBACK_NO_TOOLS_NOTE


__all__ = [
    "BACKGROUND_TOOL_NAME",
    "EXHAUSTED_MESSAGE",
    "EXHAUSTED_PART_DONE",
    "EXHAUSTED_UNCHANGED",
    "FALLBACK_NO_TOOLS_NOTE",
    "FALLBACK_RESERVE_S",
    "FILTERED_MESSAGE",
    "INTERACTIVE_LIMITS",
    "JOB_TOTAL_BUDGET_S",
    "MAX_ANSWER_TOKENS",
    "MAX_TURNS",
    "NO_ANSWER_MESSAGE",
    "READ_TOOL_BUDGET_S",
    "STANDBY_ANSWER_S",
    "STANDBY_TRUNCATED_MESSAGE",
    "STREAM_IDLE_S",
    "TIMED_OUT_DETAIL",
    "TIMED_OUT_REMEDIATION",
    "TIMED_OUT_TITLE",
    "TOTAL_BUDGET_S",
    "TRUNCATED_MESSAGE",
    "UNQUOTED_FILL_REASON",
    "CopilotEvent",
    "CopilotSpend",
    "FillRefusedError",
    "PaidTurns",
    "RunLimits",
    "RunStoppedError",
    "ToolContext",
    "asks_for_a_change",
    "chat_leg",
    "disclosure_for",
    "exhausted_text",
    "interrupted_problem",
    "job_limits",
    "person_said",
    "refused_fill_turn",
    "refused_proposal_turn",
    "run_copilot",
    "silent_answer_line",
    "standby_change_refusal",
    "streamed_turn",
    "tool_array",
    "unchanged_line",
    "validate_fill",
]
