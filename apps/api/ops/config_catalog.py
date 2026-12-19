"""How the platform configuration screen is organised: sections, labels and descriptions.

`GET /v1/ops/config` serves this beside the values, so the console renders the grouping and
the wording it is given rather than guessing from key prefixes. It is the ONE place a
setting's section, plain name and one-line description live.

It is a per-key table on purpose, like `core/platform_config.FIELD_APPLIES`: where a setting
belongs and what it is called are facts about its meaning, which no annotation carries.
`tests/ops_config_catalog_test.py` keeps it exhaustive: every managed key has an entry, no
entry names a key that is not managed, and every entry points at a declared section. A key
added without an entry still renders, under "Other", with a humanised label — never hidden.

`used_when` marks a setting that only one kind of engine reads. The route evaluates it
against the engine this deployment runs, so the console can set those rows aside as "not used
by the current engine" instead of each screen re-deriving which vendor reads what.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from whyb_shared.config import OWN_KEY_ENGINES
from whyb_shared.engine import EngineCapabilities

#: The section a key with no catalogue entry lands in. Only served when something is in it.
OTHER_SECTION: Final = "other"

#: Panels the console mounts inside a section, by id. The console maps each id to its
#: component and says so plainly when it meets an id it does not know.
PANEL_RATE_CARD: Final = "rate_card"
PANEL_FX_RATE: Final = "fx_rate"
PANEL_NUMBER_PRICE: Final = "number_price"
PANEL_TTS_PLAN_FEE: Final = "tts_plan_fee"
PANEL_ENGINE_MINUTE_PRICE: Final = "engine_minute_price"
PANEL_MODEL_PRICING: Final = "model_pricing"
PANEL_DASHBOARD_DATA_USE: Final = "dashboard_data_use"
PANEL_IN_CALL_DATA_USE: Final = "in_call_data_use"
PANEL_SERVER_ONLY_KEYS: Final = "server_only_keys"


@dataclass(frozen=True, slots=True)
class Subsection:
    id: str
    label: str


@dataclass(frozen=True, slots=True)
class Section:
    id: str
    label: str
    #: One line under the section heading.
    hint: str
    subsections: tuple[Subsection, ...] = ()
    #: Panels rendered above the section's settings, then below them.
    panels_before: tuple[str, ...] = ()
    panels_after: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EngineScope:
    """A setting only some engines read, and the sentence that says which."""

    sentence: str
    applies: Callable[[str, EngineCapabilities], bool]


@dataclass(frozen=True, slots=True)
class FieldMeta:
    section: str
    subsection: str
    label: str
    #: One plain line, at most `DESCRIPTION_MAX` characters: what the setting does.
    description: str
    used_when: EngineScope | None = None
    #: What an engineer needs and the operator does not decide on (a vendor's field name,
    #: the source and date of a vendor figure, a side effect). Shown under "Details".
    details: str | None = None


#: The longest a setting's description may be: one line in the console's description column.
DESCRIPTION_MAX: Final = 100


SECTIONS: Final[tuple[Section, ...]] = (
    Section(
        "voice-engine",
        "Voice engine",
        "Which platform runs calls, and how it reaches us.",
        (
            Subsection("engine", "Active engine"),
            Subsection("bolna", "Bolna"),
            Subsection("where-it-runs", "Where our call loop runs"),
            Subsection("carrier", "Phone carrier"),
            Subsection("own-loop", "Our own call loop"),
            Subsection("stopped-mistakes", "Mistakes stopped on the call"),
            Subsection("hand-over", "Putting a caller through"),
            Subsection("hearing", "Knowing when the caller has finished"),
            Subsection("mailbox", "Mailboxes"),
            # The speech models of the two engines above, which run on our own keys.
            Subsection("own-keys", "Speech on our own keys"),
            # How an agent behaves on a call, whichever engine runs it.
            Subsection("call-settings", "How agents talk"),
            # Platform-wide targets and limits on how agents answer, whichever engine runs.
            Subsection("quality", "Call quality"),
        ),
        panels_after=(PANEL_ENGINE_MINUTE_PRICE,),
    ),
    Section(
        "telephony",
        "Telephony",
        "Who sells us numbers when the engine rents none.",
        (Subsection("numbers", "Phone numbers"),),
    ),
    Section(
        "calling-limits",
        "Calling limits and pacing",
        "Call pace, and lines in use at once.",
        (Subsection("limits", "Limits"), Subsection("trial", "Free trials")),
    ),
    Section(
        "language-models",
        "Language models and tiers",
        "Models per client tier, the default, and Azure.",
        (
            Subsection("tiers", "Client tiers"),
            Subsection("assistant", "In-app assistant"),
            Subsection("default", "Platform default"),
            Subsection("azure", "Azure OpenAI"),
        ),
        panels_after=(PANEL_MODEL_PRICING, PANEL_IN_CALL_DATA_USE, PANEL_DASHBOARD_DATA_USE),
    ),
    Section(
        "speech",
        "Speech",
        "Hearing callers, Studio voices, languages, first agent.",
        (
            Subsection("stt", "Speech-to-text (STT)"),
            Subsection("tts", "Text-to-speech (TTS)"),
            Subsection("languages", "Agent languages"),
            Subsection("default-agent", "New account's first agent"),
        ),
    ),
    Section(
        "knowledge",
        "Knowledge search",
        "Where knowledge searches outside a call are answered.",
        (
            Subsection("store", "Store"),
            Subsection("shadow", "Shadow comparison"),
        ),
    ),
    Section(
        "billing",
        "Billing and pricing",
        "Minute prices, exchange rate, payments and invoices.",
        (
            Subsection("prices", "Prices"),
            Subsection("payments", "Payments"),
            Subsection("invoices", "Invoices (GST)"),
        ),
        panels_before=(PANEL_RATE_CARD,),
        panels_after=(PANEL_FX_RATE, PANEL_NUMBER_PRICE, PANEL_TTS_PLAN_FEE),
    ),
    Section(
        "compliance",
        "Compliance",
        "How long checks stay valid, and identity checks.",
        (Subsection("checks", "Checks"),),
    ),
    Section(
        "integrations",
        "Integrations",
        "Lead sources and outside services clients connect to.",
        (
            Subsection("leads", "Lead sources"),
            Subsection("crm", "CRM connections"),
            Subsection("google", "Google: calendars, sign-in and file picker"),
            Subsection("client_whatsapp", "Clients' WhatsApp (Meta Embedded Signup)"),
        ),
    ),
    Section(
        "notifications",
        "Notifications",
        "Senders and recipients of mail, alerts and alarms.",
        (
            Subsection("email", "Email"),
            Subsection("alerts", "Operator alerts and notices"),
            Subsection("whatsapp", "WhatsApp"),
            Subsection("support", "Client support"),
        ),
    ),
    Section(
        "healer",
        "Auto-healer",
        "Automatic repairs, their off switches and alarm pages.",
        (
            Subsection("switches", "Kill switches"),
            Subsection("paging", "Paging"),
            Subsection("script-fixes", "Fixing mistakes in scripts"),
            Subsection("speech-habits", "Fixing speech habits in agents"),
            Subsection("voice-fallback", "Moving an agent off a failing voice"),
            Subsection("call-checks", "Silent and dropped calls"),
            Subsection("slo", "Call success objective"),
            Subsection("publish-watch", "Watching calls after a change"),
        ),
    ),
    Section(
        "security",
        "Security and access",
        "The sign-in switch, and self sign-up.",
        (Subsection("access", "Access"),),
    ),
    Section(
        "infrastructure",
        "Infrastructure",
        "Database, storage and server-only settings.",
        (
            Subsection("database", "Database"),
            Subsection("storage", "Object storage"),
        ),
        panels_after=(PANEL_SERVER_ONLY_KEYS,),
    ),
    Section(
        "observability",
        "Observability",
        "Tracing, release names on errors, certificate checks.",
        (
            Subsection("tracing", "Tracing"),
            Subsection("monitoring", "Monitoring"),
        ),
    ),
    Section(
        OTHER_SECTION,
        "Other",
        "Settings not yet filed under a section.",
        (Subsection("other", "Other"),),
    ),
)

_TEST_ENGINE = EngineScope(
    "Used only on the test engine: the others hold their own numbers and call ceiling.",
    lambda name, _caps: name == "fake",
)
_OUR_STT = EngineScope(
    "Used only when the voice engine transcribes with our speech-to-text settings.",
    lambda _name, caps: caps.is_ours("stt"),
)
_BOLNA = EngineScope(
    "Used only when the voice engine is Bolna.",
    lambda name, _caps: name == "bolna",
)
_OWN_LOOP = EngineScope(
    "Used only when the voice engine is our own call loop.",
    lambda name, _caps: name == "pipecat",
)
_NOT_BOLNA = EngineScope(
    "Not used when the voice engine is Bolna, which has no such setting.",
    lambda name, _caps: name != "bolna",
)
_OWN_KEYS = EngineScope(
    "Used only on Bolna and on our own call loop, whose calls run on our own keys.",
    lambda name, _caps: name in OWN_KEY_ENGINES,
)


def _m(
    section: str,
    subsection: str,
    label: str,
    description: str,
    used_when: EngineScope | None = None,
    *,
    details: str | None = None,
) -> FieldMeta:
    return FieldMeta(section, subsection, label, description, used_when, details)


FIELD_META: Final[dict[str, FieldMeta]] = {
    # ---- voice engine ----------------------------------------------------------------
    "engine": _m(
        "voice-engine",
        "engine",
        "Active voice engine",
        "The platform every new call and agent publish goes through.",
    ),
    "closed_engines": _m(
        "voice-engine",
        "engine",
        "Engines that are gone",
        "Our checks no longer ask these, even where a key is still saved.",
        details="Filled in by This engine is gone, on an engine's page. Names separated by "
        "commas: bolna, pipecat. Trying or switching to an engine takes it off the list.",
    ),
    "webhook_base_url": _m(
        "voice-engine",
        "engine",
        "Webhook base URL",
        "Public address of the voice runtime that the engine sends call events to.",
    ),
    "bolna_telephony_provider": _m(
        "voice-engine",
        "bolna",
        "Phone carrier Bolna uses",
        "The carrier Bolna runs each agent's phone calls on.",
        _BOLNA,
        details="Connect our own account with that carrier in Bolna's console first; without it "
        "Bolna bills the line itself. SIP trunk is for a line of our own.",
    ),
    "bolna_max_concurrent_calls": _m(
        "voice-engine",
        "bolna",
        "Simultaneous calls on the Bolna account",
        "Calls at once across every client.",
        _BOLNA,
        details="Set what Bolna's console shows as total concurrency. 10 on a paid account to "
        "start with, rising with use (Bolna's concurrency page, 2 Dec 2026). Bolna queues what is "
        "above its own limit.",
    ),
    "bolna_low_wallet_usd": _m(
        "voice-engine",
        "bolna",
        "Tell us when the Bolna wallet is low",
        "Dollars left in the Bolna wallet that raise an alarm.",
        _BOLNA,
        details="Checked every hour. 0 turns it off. With nothing left, Bolna places no call and "
        "answers none. Set it to a few days of calls, so there is time to add money.",
    ),
    "bolna_trial_line_answers": _m(
        "voice-engine",
        "bolna",
        "Answer callers who ring our test numbers back",
        "Callers who ring a test number back hear a short note.",
        _BOLNA,
        details="On Bolna they hear that the number only places test calls, then the call ends. "
        "Covers the shared trial number and the forwarding test's second number. Every call "
        "answered costs Bolna's per-minute fee and the phone line, plus our speech and model "
        "keys, and no client pays for it. Off, nothing answers those numbers on Bolna.",
    ),
    "bolna_webhook_source_ips": _m(
        "voice-engine",
        "bolna",
        "Where Bolna's call events come from",
        "Comma-separated addresses Bolna sends call events and in-call requests from.",
        _BOLNA,
        details="Bolna signs nothing, so an event is taken only from these addresses and with the "
        "secret in the address we gave it. Change this when Bolna announces new ones, or "
        "call results stop arriving by event and are read back later.",
    ),
    "bolna_backup_stt_model": _m(
        "voice-engine",
        "bolna",
        "Backup model that hears callers",
        "Google's speech-to-text model takes over when Sarvam's fails during a call.",
        _BOLNA,
        details="Used in the languages it knows, and only when our Gemini key is saved.",
    ),
    "bolna_backup_llm_model": _m(
        "voice-engine",
        "bolna",
        "Backup model that answers",
        "Sarvam's language model takes over when Gemini fails during a call.",
        _BOLNA,
        details="Bolna takes no backup from the same company as the model it stands in for.",
    ),
    "voice_worker_stream_url": _m(
        "voice-engine",
        "where-it-runs",
        "Address of our call loop",
        "The wss:// address the phone carrier streams each call's sound to.",
        _OWN_LOOP,
        details="On Pipecat Cloud it is the region's gateway. On our own server it is that "
        "server's name. The next call uses a change; a call in progress is not moved.",
    ),
    "voice_worker_service_host": _m(
        "voice-engine",
        "where-it-runs",
        "Pipecat Cloud name of our call loop",
        "The agent, a dot, the organisation: agent.organisation. Empty on our own server.",
        _OWN_LOOP,
    ),
    "voice_worker_measure_keys": _m(
        "voice-engine",
        "where-it-runs",
        "Let the delay measure use our provider keys",
        "Lets the delay measure fetch our speech and model keys.",
        _OWN_LOOP,
        details="On, the call loop's delay measure can fetch our Sarvam, Google and Cartesia "
        "keys. Turn it on just before running the measure (runbook: voice-worker, Measure the "
        "delay) and off again after. Off, the loop gets a key only with a real call.",
    ),
    "voice_worker_runs_on": _m(
        "voice-engine",
        "where-it-runs",
        "Where the call loop runs",
        "Our own server, or Pipecat Cloud.",
        _OWN_LOOP,
        details="On our own server nothing is sent to Pipecat Cloud. On Pipecat Cloud the "
        "address above is its region's gateway, the name above is required, and its private "
        "key must be saved in Credentials and keys. Change the address and name with it.",
    ),
    "voice_worker_standby_url": _m(
        "voice-engine",
        "where-it-runs",
        "Address of the call loop's other place",
        "Where calls would go if the loop moved, or if Pipecat Cloud stood in.",
        _OWN_LOOP,
        details="While the loop runs on Pipecat Cloud this is our own server's address, and the "
        "other way round. Moving the calls swaps the two.",
    ),
    "voice_worker_stand_in": _m(
        "voice-engine",
        "where-it-runs",
        "Pipecat Cloud stands in for our own server",
        "While our own server is down or full, new calls go to Pipecat Cloud.",
        _OWN_LOOP,
        details="Works once Pipecat Cloud's address and name are saved and the loop runs on our "
        "own server. Calls come back by themselves. One instance is started there at once and kept "
        "ready meanwhile, so only who rings in the first moments hears silence.",
    ),
    "voice_server_disk_percent": _m(
        "voice-engine",
        "where-it-runs",
        "Call server: disk used",
        "Warn when the call loop's own server has used this much of its disk.",
        _OWN_LOOP,
    ),
    "voice_server_steal_percent": _m(
        "voice-engine",
        "where-it-runs",
        "Call server: processor time taken",
        "Warn when the host gave this much of its processor time to others.",
        _OWN_LOOP,
        details="On a shared processor a little is ordinary. A lot makes agents speak late.",
    ),
    "voice_server_certificate_days": _m(
        "voice-engine",
        "where-it-runs",
        "Call server: days before its certificate ends",
        "Warn this long before the certificate on that server runs out.",
        _OWN_LOOP,
    ),
    "pipecat_cloud_env_set": _m(
        "voice-engine",
        "where-it-runs",
        "Pipecat Cloud secret set of the call loop",
        "Where the loop on Pipecat Cloud reads our API's address and its secret.",
        _OWN_LOOP,
        details="The name in apps/voice-worker/pcc-deploy.toml. A new loop secret saved in "
        "Secrets is written here and the loop redeployed.",
    ),
    "carrier": _m(
        "voice-engine",
        "carrier",
        "Phone carrier for new numbers",
        "The carrier our call loop searches and rents new numbers on.",
        _OWN_LOOP,
        details="Its account keys must be saved first. A number already rented stays on its own "
        "carrier, and its calls, transfers and release still go there, so keep that carrier's "
        "keys saved while it holds a number.",
    ),
    "pipecat_max_concurrent_calls": _m(
        "voice-engine",
        "own-loop",
        "Simultaneous calls on our call loop",
        "Calls at once across every client.",
        _OWN_LOOP,
        details="Keep it within the carrier's and the loop's limit.",
    ),
    "own_loop_places_per_business_pct": _m(
        "voice-engine",
        "own-loop",
        "Most of those calls one client may have",
        "The rest stay free for other clients. Their plan's limit can make it less.",
        _OWN_LOOP,
        details="A caller over it is rung through to the client's own phone if they gave one, and "
        "otherwise hears a busy line. Campaigns stop earlier, so the client's callers come first. "
        "Set 100 while there is only one client.",
    ),
    "hand_over_max_minutes": _m(
        "voice-engine",
        "hand-over",
        "Longest conversation after a caller is put through",
        "The carrier ends a transferred call after this long.",
        _OWN_LOOP,
        details="It stops a line left open by mistake. The agent's own time limit ends only the "
        "agent's part of the call.",
    ),
    "hand_over_tries": _m(
        "voice-engine",
        "hand-over",
        "Times a caller may be put through in one call",
        "Tries to put a caller through in one call.",
        _OWN_LOOP,
        details="When nobody picks up, the caller comes back to the agent, which may try again up "
        "to this many times. Each try rings for as long as the person being put through to is "
        "rung, and the caller waits. On Exotel it is always one.",
    ),
    "own_loop_reconnects": _m(
        "voice-engine",
        "own-loop",
        "Times a broken line is connected again in one call",
        "A caller whose line to the agent broke is put back this many times.",
        _OWN_LOOP,
        details="Each time the caller hears about two seconds of silence, then the agent says "
        "sorry and carries on from where the call was. After this many the business's own phone "
        "is rung, or the caller hears that the call cannot go on. 0 puts nobody back.",
    ),
    "own_loop_ring_seconds": _m(
        "voice-engine",
        "own-loop",
        "How long a phone rings",
        "A call nobody picks up by then is marked as not answered.",
        _OWN_LOOP,
    ),
    "own_loop_wake_wait_seconds": _m(
        "voice-engine",
        "own-loop",
        "Wait for a resting call service",
        "How long a call out waits while the service starts, before it is put off a minute.",
        _OWN_LOOP,
        details="Only on Pipecat Cloud, and only when no copy of the service is ready. The person "
        "is not rung until one is. 0 rings them at once, and they hear silence until it starts.",
    ),
    "plivo_lookup_on": _m(
        "voice-engine",
        "carrier",
        "Check which campaign numbers are landlines",
        "Asks Plivo once about each uploaded campaign number. Plivo charges per number.",
        _OWN_LOOP,
        details="Try one Indian number in Plivo's console first: whether Plivo answers for "
        "Indian numbers on our account is not known. If Plivo refuses, checking stops by "
        "itself and an alarm says so; switch this off and on again to start once more.",
    ),
    "plivo_lookup_keep_days": _m(
        "voice-engine",
        "carrier",
        "Days a checked number is remembered",
        "A number on several lists within this time is checked, and charged, once.",
        _OWN_LOOP,
    ),
    "plivo_price_list_currency": _m(
        "voice-engine",
        "carrier",
        "Currency of Plivo's price list for our account",
        "Until set, Plivo's prices are shown, not compared.",
        _OWN_LOOP,
        details="This is what Plivo's API counts in, which can differ from its console. Compare "
        "the figures on our price screen with the rupee prices in Plivo's console: the same "
        "means rupees, about eighty times smaller means dollars.",
    ),
    "plivo_rent_currency": _m(
        "voice-engine",
        "carrier",
        "What Plivo's number rents are counted in",
        "Until set, a number's rent is shown to us with no currency.",
        _OWN_LOOP,
        details="Compare a rented number's price on its client's page here with Plivo's console: "
        "the same means rupees, about eighty times smaller means dollars, and Plivo's rupees for "
        "one dollar then turn it into the console's figure. Clients always see our own price.",
    ),
    "plivo_balance_currency": _m(
        "voice-engine",
        "carrier",
        "What Plivo's balance is counted in",
        "Until set, the balance is shown as stated and raises no alarm.",
        _OWN_LOOP,
        details="Plivo's API names no currency, and its console can show the same balance in "
        "another. Compare the two: the same figure means rupees, a much smaller one in our "
        "console means dollars. Give what you compared, and the day, as the reason.",
    ),
    "plivo_charge_currency": _m(
        "voice-engine",
        "carrier",
        "What Plivo's call charges are counted in",
        "Until set, Plivo's charges are kept but not compared.",
        _OWN_LOOP,
        details="Plivo's documents do not say. Compare one real call's charge with the same "
        "call in Plivo's console or on its invoice. Give that call, and the day, as the reason.",
    ),
    "plivo_inr_per_usd": _m(
        "voice-engine",
        "carrier",
        "Plivo's rupees for one dollar",
        "Turns Plivo's dollar figures into the rupees its console shows.",
        _OWN_LOOP,
        details="Divide a rupee figure in Plivo's console by the same figure from its API: "
        "₹1,000 against 12.5 is 80. It is Plivo's own rate and not the market's, and our costs "
        "and prices never use it.",
    ),
    "plivo_price_drift_pct": _m(
        "voice-engine",
        "carrier",
        "How far Plivo's price may move before an alarm",
        "Change in Plivo's price that raises an alarm.",
        _OWN_LOOP,
        details="Compared each day with the call rate and number rent you recorded, in percent of "
        "your figure.",
    ),
    "hand_over_ring_seconds": _m(
        "voice-engine",
        "hand-over",
        "How long your team's phone rings",
        "Ring time before the caller returns to the agent.",
        _OWN_LOOP,
        details="When a caller is put through and nobody picks up by then, they come back to the "
        "agent.",
    ),
    "warm_hand_over_tenant_ids": _m(
        "voice-engine",
        "hand-over",
        "Accounts whose callers are put through warm",
        "Their team member hears who is calling and why before taking the call.",
        _OWN_LOOP,
        details="Plivo lines only. Everyone else gets the plain transfer. Turn it on for one "
        "account and prove it on a real call before adding more. A person who does not press the "
        "key in time is treated as not answering.",
    ),
    "warm_hand_over_accept_key": _m(
        "voice-engine",
        "hand-over",
        "Key that takes a warm hand-over",
        "The team member presses this after hearing who is calling.",
        _OWN_LOOP,
    ),
    "warm_hand_over_accept_seconds": _m(
        "voice-engine",
        "hand-over",
        "Time to take a warm hand-over",
        "Time to listen and press the key after ringing.",
        _OWN_LOOP,
        details="Then the caller goes back to the agent.",
    ),
    "warm_hand_over_hold_music_url": _m(
        "voice-engine",
        "hand-over",
        "Music while a caller waits to be put through",
        "An mp3 or wav address the caller hears on a warm hand-over. Empty is silence.",
        _OWN_LOOP,
    ),
    "own_loop_opening_wait_ms": _m(
        "voice-engine",
        "own-loop",
        "Wait for a hello before the opening",
        "On a call we place, the agent speaks first after this much silence.",
        _OWN_LOOP,
        details="Used where the agent waits for the person's hello and the client set no wait.",
    ),
    "own_loop_goodbye_wait_ms": _m(
        "voice-engine",
        "own-loop",
        "Quiet after a goodbye",
        "The line closes after this much silence, so the person can still add something.",
        _OWN_LOOP,
    ),
    "own_loop_nudge_answer_ms": _m(
        "voice-engine",
        "own-loop",
        'Time to answer "are you still there?"',
        "A silent call is never closed sooner than this after the agent asks.",
        _OWN_LOOP,
    ),
    "own_loop_wrap_up_seconds": _m(
        "voice-engine",
        "own-loop",
        "Finish up before the time limit",
        "How early the agent is told to wrap up.",
        _OWN_LOOP,
        details="This long before a call's longest time, the agent is told to finish and say "
        "goodbye. A call too short to hold it twice is not told.",
    ),
    "stopped_agent_call_seconds": _m(
        "voice-engine",
        "own-loop",
        "Longest call with a stopped agent",
        "An agent stopped for credit says one sentence. The call closes by then.",
        _OWN_LOOP,
    ),
    "stopped_agent_silence_seconds": _m(
        "voice-engine",
        "own-loop",
        "Silence that closes a stopped agent's call",
        "After its one sentence, the call closes when nobody speaks for this long.",
        _OWN_LOOP,
    ),
    "number_papers_auto_send": _m(
        "voice-engine",
        "carrier",
        "Send clients' certificates by itself",
        "On: sent once a client has paid and is verified. Off: you send each one.",
        _OWN_LOOP,
        details="Each client's documents go to the phone company once, for its own number. Ones it "
        "turned down are never sent again by themselves; a new certificate from the client is. "
        "Sending by hand works either way (runbook: carriers).",
    ),
    "plivo_orphan_hang_up": _m(
        "voice-engine",
        "carrier",
        "Hang up calls the phone company kept open",
        "On: hang them up. Off: only report them.",
        _OWN_LOOP,
        details="Covers a call still live at the phone company that our records closed or cannot "
        "explain. Each such call holds one of the account's calls at once and is charged by the "
        "minute. A call our records say is still going is never hung up (runbook: carriers).",
    ),
    "plivo_orphan_grace_minutes": _m(
        "voice-engine",
        "carrier",
        "Wait before hanging up a call the phone company kept open",
        "Minutes such a call is left before hanging up.",
        _OWN_LOOP,
        details="Counted from when our records closed it or it was first seen. A call on one of "
        "our numbers with no record of ours gets four hours on top, the longest a call can last, "
        "because it may be one our call service never saw.",
    ),
    "plivo_queued_max_minutes": _m(
        "voice-engine",
        "carrier",
        "Longest a dial may wait at the phone company",
        "A dial still waiting in the phone company's queue after this long is cancelled.",
        _OWN_LOOP,
        details="Dials over the account's calls a second wait in that queue and ring late. At most "
        "14 minutes: our records give a dial up at 15.",
    ),
    "own_loop_turn_detection": _m(
        "voice-engine",
        "hearing",
        "How agents know the caller has finished",
        "Silence ends on a pause. Ear also waits for unfinished sentences.",
        _OWN_LOOP,
        details="Ear waits for the rest of a phone number as well. One agent can be put on another "
        "way on its own page.",
    ),
    "own_loop_unfinished_wait_ms": _m(
        "voice-engine",
        "hearing",
        "Wait for an unfinished sentence",
        "Extra listening when the caller stops mid-sentence.",
        _OWN_LOOP,
        details="The words a sentence cannot end on are under Ops, How agents speak.",
    ),
    "own_loop_number_wait_ms": _m(
        "voice-engine",
        "hearing",
        "Wait for the rest of a phone number",
        "Extra listening after part of a phone number.",
        _OWN_LOOP,
    ),
    "own_loop_noise_wait_ms": _m(
        "voice-engine",
        "hearing",
        "Noise that does not stop",
        "No new word for this long ends the turn, despite noise.",
        _OWN_LOOP,
    ),
    "own_loop_ask_after_quiet_ms": _m(
        "voice-engine",
        "hearing",
        "Begin the answer after this much quiet",
        "Sooner than the pause that ends a turn. Off at 0. Needs early answers.",
        _OWN_LOOP,
        details="Replies can start about 0.1 to 0.2 seconds sooner. A caller who only paused costs "
        "a thrown-away answer: up to about ₹0.40 more of the model a minute (an estimate, not yet "
        "measured on calls).",
    ),
    "own_loop_opening_ahead": _m(
        "voice-engine",
        "speaking",
        "Make each agent's opening beforehand",
        "On: a call opens on sound already made, so the first word comes sooner. Off: spoken live.",
        _OWN_LOOP,
        details="The words are exactly the opening's. Each is made once, when the agent is saved, "
        "and charged to our key once. An opening with the caller's name in it is spoken live.",
    ),
    "own_loop_speech_threshold_percent": _m(
        "voice-engine",
        "hearing",
        "How sure it must be that a sound is speech",
        "Higher keeps fans and traffic out. Too high misses a quiet caller.",
        _OWN_LOOP,
    ),
    "own_loop_min_speech_ms": _m(
        "voice-engine",
        "hearing",
        "Shortest sound taken as speech",
        "Higher keeps coughs and clicks out. Too high misses a short yes.",
        _OWN_LOOP,
    ),
    "own_loop_voicemail_hold_opening": _m(
        "voice-engine",
        "mailbox",
        "Hold the opening until a person answers",
        "The opening waits until a person is heard.",
        _OWN_LOOP,
        details="Applies to calls we place with an agent that checks for a mailbox. Off, the "
        "opening plays at once and the agent's model alone hangs up on a mailbox, after the "
        "opening and its notices have been recorded on it.",
    ),
    "own_loop_voicemail_quiet_ms": _m(
        "voice-engine",
        "mailbox",
        "Quiet before deciding person or mailbox",
        "After the other side stops talking, this long before deciding who answered.",
        _OWN_LOOP,
        details="Longer catches greetings with pauses; shorter answers people sooner.",
    ),
    "own_loop_voicemail_message": _m(
        "voice-engine",
        "mailbox",
        "Leave a message on a mailbox",
        "On: leave the opening and a reason. Off: hang up.",
        _OWN_LOOP,
    ),
    "own_loop_voicemail_message_wait_ms": _m(
        "voice-engine",
        "mailbox",
        "Wait for the tone before the message",
        "The mailbox greeting must be quiet this long before the message starts.",
        _OWN_LOOP,
    ),
    "own_loop_keypad_wait_ms": _m(
        "voice-engine",
        "hearing",
        "Wait for more keys",
        "Pause after the last key press that ends the answer.",
        _OWN_LOOP,
        details="A # also ends it.",
    ),
    "own_loop_speculation_timeout_ms": _m(
        "voice-engine",
        "hearing",
        "Longest an early answer is held",
        "An early answer is dropped if the turn runs past this.",
        _OWN_LOOP,
    ),
    "own_loop_second_request_ms": _m(
        "voice-engine",
        "own-loop",
        "Ask the model again beside a slow answer",
        "With no word after this long the question is asked again. The first to speak is said.",
        _OWN_LOOP,
        details="Google bills nothing for a request dropped before its first word. 0 is off: a "
        "slow answer is then given up and asked again after three seconds.",
    ),
    "own_loop_second_request_share_pct": _m(
        "voice-engine",
        "own-loop",
        "Most of those second requests",
        "For each 100 answers, at most this many are asked twice.",
        _OWN_LOOP,
        details="Keeps us from doubling our requests when Google is slow for everybody. None are "
        "made for half a minute after Google says we ask too much.",
    ),
    "own_loop_second_model": _m(
        "voice-engine",
        "own-loop",
        "Another model where ours is slow or fails",
        "A second Gemini model on the same key. Unset, the same model is asked again.",
        _OWN_LOOP,
        details="Needs an attested price. What it answers is metered at its own price.",
    ),
    "own_loop_lookup_filler_ms": _m(
        "voice-engine",
        "own-loop",
        "Cover a look-up after",
        "A waiting line is said when an answer being looked up takes longer than this.",
        _OWN_LOOP,
        details="Counted from the caller's last sound. Uses the agent's own waiting lines. An "
        "ordinary reply never has one this early.",
    ),
    "own_loop_idle_seconds": _m(
        "voice-engine",
        "own-loop",
        "End a call where nothing is said",
        "A call with no speech from either side for this long is ended. 0 never.",
        _OWN_LOOP,
        details="A backstop: the agent's own silence rules normally end such a call first.",
    ),
    "own_loop_stall_seconds": _m(
        "voice-engine",
        "own-loop",
        "Report a stalled call",
        "Audio stopped this long marks the call as stalled.",
        _OWN_LOOP,
        details="It is logged. 0 turns it off.",
    ),
    "own_loop_voice_failover": _m(
        "voice-engine",
        "own-loop",
        "Stand in for a failed Studio or Gnani voice",
        "Swap a failed Studio or Gnani voice for a Sarvam one.",
        _OWN_LOOP,
        details="On, a Studio or Gnani voice that stops working is replaced by a Sarvam voice for "
        "the rest of the call. Off, the call ends with a short apology when that voice fails.",
    ),
    "own_loop_first_sound_ms": _m(
        "voice-engine",
        "own-loop",
        "Wait for a Gnani voice to start",
        "With no sound by then, the Sarvam stand-in says the sentence.",
        _OWN_LOOP,
        details="Shorter hides a slow moment sooner and changes the voice more often. Once a call "
        "has changed voice it stays with the stand-in.",
    ),
    "gnani_voices_enabled": _m(
        "voice-engine",
        "own-loop",
        "Gnani voices for Clear",
        "Offer Gnani's voices on the Clear level and speak calls with them.",
        _OWN_LOOP,
        details="Needs the Gnani key, its price, at least one voice switched on, and the privacy "
        "pages updated. The Gnani card on the Voices page lists what is missing. Off, agents on a "
        "Gnani voice speak in a Sarvam voice of the same gender.",
    ),
    "gnani_disclosed": _m(
        "voice-engine",
        "own-loop",
        "Clients have been told about Gnani",
        "Set it once the privacy pages name the change and clients have had their notice.",
        _OWN_LOOP,
        details="Gnani is sent the words a Clear agent on its voices says, names and all. Our data "
        "agreement promises notice before a new company is used.",
    ),
    "gnani_test_tenant_ids": _m(
        "voice-engine",
        "own-loop",
        "Test Gnani on chosen accounts",
        "Only accounts you own or that agreed: their agents' words go to Gnani.",
        _OWN_LOOP,
        details="These accounts can choose and hear Gnani's voices and speak calls with them "
        "before they are on for every client. Needs the key, its price, both minutes and one "
        "voice. Taken off, an account's agents speak in the Sarvam stand-in from their next call.",
    ),
    "gnani_connection_limit": _m(
        "voice-engine",
        "own-loop",
        "Gnani connections at once",
        "Your Gnani plan's limit on open connections. Each call holds one.",
        _OWN_LOOP,
        details="20 on Gnani's Free and Pay as you go plans. Calls past it speak in the Sarvam "
        "stand-in from the first word.",
    ),
    "gnani_connections_spare": _m(
        "voice-engine",
        "own-loop",
        "Gnani connections kept free",
        "Kept out of use for callers who cut in and for the delay measure.",
        _OWN_LOOP,
        details="A caller who talks over the agent needs a second connection for a moment.",
    ),
    "own_loop_stop_repeats": _m(
        "voice-engine",
        "stopped-mistakes",
        "Stop repeats",
        "Drop a line, greeting or goodbye the caller has already heard.",
        _OWN_LOOP,
        details="Also the same opening reaction a third time and a second “anything else?”. A "
        "price, a number, a time and a repeat the caller asked for are always said.",
    ),
    "own_loop_stop_steps": _m(
        "voice-engine",
        "stopped-mistakes",
        "Give one step at a time",
        "Hold back the next step until the caller has done this one.",
        _OWN_LOOP,
        details="The agent is also told which step of its script the caller is on. A step held "
        "back is given on a later turn.",
    ),
    "own_loop_stop_wording": _m(
        "voice-engine",
        "stopped-mistakes",
        "Keep to spoken words",
        "Take out brackets, and remind the agent to be short and in the caller's language.",
        _OWN_LOOP,
        details="The everyday words on How agents speak are always used, on or off.",
    ),
    "own_loop_stop_guesses": _m(
        "voice-engine",
        "stopped-mistakes",
        "Stop guesses",
        "Drop an answer given for the caller, and a goodbye while they are asking.",
        _OWN_LOOP,
    ),
    "own_loop_ask_again": _m(
        "voice-engine",
        "stopped-mistakes",
        "Ask for another answer",
        "When nothing in a reply can be said, ask the model once more.",
        _OWN_LOOP,
        details="Costs one more model request on that turn, never two. Off, the original line is "
        "said.",
    ),
    "own_loop_ask_again_limit_ms": _m(
        "voice-engine",
        "stopped-mistakes",
        "Longest wait for another answer",
        "After this the original line is said.",
        _OWN_LOOP,
    ),
    "own_loop_ask_again_filler_ms": _m(
        "voice-engine",
        "stopped-mistakes",
        "Cover that wait after",
        "A thinking line is said if the other answer takes longer than this.",
        _OWN_LOOP,
        details="Uses the agent's own thinking lines, once a turn and never the line said last.",
    ),
    "plivo_auth_id": _m(
        "voice-engine",
        "carrier",
        "Plivo Auth ID",
        "The Auth ID on Plivo's console home page.",
        _OWN_LOOP,
    ),
    "plivo_calls_per_second": _m(
        "voice-engine",
        "carrier",
        "Plivo calls started per second",
        "Set to your Plivo plan's CPS. Our calls out on Plivo are spaced to it.",
        _OWN_LOOP,
        details="Above it Plivo queues a call and rings it late. 2 on an India Professional "
        "account; Enterprise accounts have the figure in their contract. Calls in are not "
        "affected.",
    ),
    "plivo_balance_warning": _m(
        "voice-engine",
        "carrier",
        "Tell us when the Plivo balance is low",
        "The rupees left that raise an alarm, read every five minutes. 0 turns it off.",
        _OWN_LOOP,
        details="Plivo cannot top up an Indian account by itself, so every call stops when the "
        "balance runs out. No alarm is raised until What Plivo's balance is counted in is set. "
        "Plivo's own balance emails are a second line: set them in its console too.",
    ),
    "plivo_balance_critical": _m(
        "voice-engine",
        "carrier",
        "Page us when the Plivo balance is nearly gone",
        "Below these rupees the alarm is mailed, not only shown. 0 turns it off.",
        _OWN_LOOP,
        details="Set it to a few hours of calls, so there is time to add money in Plivo's console.",
    ),
    "carrier_charge_tolerance_pct": _m(
        "voice-engine",
        "carrier",
        "How far Plivo's charges may differ from our line price",
        "Gap between Plivo's charges and our price that alarms.",
        _OWN_LOOP,
        details="Yesterday's Plivo charges are compared with our attested line price. Checked "
        "each morning: Plivo's own charges for yesterday's calls are added up and compared with "
        "what the attested line minute makes of the same calls.",
    ),
    "provider_count_tolerance_pct": _m(
        "voice-engine",
        "carrier",
        "How far our call counts may differ from the providers'",
        "Gap in usage counts that raises an alarm.",
        _OWN_LOOP,
        details="Each call's tokens, characters and audio are compared with the provider's count. "
        "Checked as each call is reported. A call's cost is worked out from our count, so a gap "
        "means one of the two missed some of it.",
    ),
    "plivo_known_applications": _m(
        "voice-engine",
        "carrier",
        "Plivo applications we accept",
        "Plivo applications on our account that we did not make and know about.",
        _OWN_LOOP,
        details="The daily check of our Plivo account warns about any other application it "
        "did not make. Add an application's id here once you know what it is for.",
    ),
    "exotel_account_sid": _m(
        "voice-engine",
        "carrier",
        "Exotel account SID",
        "The account SID in Exotel's API settings.",
        _OWN_LOOP,
    ),
    "exotel_api_host": _m(
        "voice-engine",
        "carrier",
        "Exotel API address",
        "The Exotel server for our account's region. Mumbai is api.in.exotel.com.",
        _OWN_LOOP,
    ),
    "exotel_flow_id": _m(
        "voice-engine",
        "carrier",
        "Exotel flow that answers calls",
        "The Exotel flow that hands calls to us.",
        _OWN_LOOP,
        details="Made once in Exotel's console. The flow has one Voicebot step whose address is "
        "our webhook base followed by /hooks/v1/carrier/exotel/answer (runbook: carriers).",
    ),
    "exotel_flow_transfers": _m(
        "voice-engine",
        "carrier",
        "The Exotel flow can put a caller through",
        "Turn it on once the flow has the Connect step and the second Voicebot step.",
        _OWN_LOOP,
        details="On without those steps, a caller who asks for a person is cut off (runbook: "
        "carriers). Publish the agents that hand over again after changing it.",
    ),
    "own_stack_stt_model": _m(
        "voice-engine",
        "own-keys",
        "Sarvam model that hears callers",
        "The Sarvam speech-to-text model every agent on our own keys listens with.",
        _OWN_KEYS,
    ),
    "caller_memory_calls_recalled": _m(
        "voice-engine",
        "own-keys",
        "Earlier calls an agent remembers",
        "Earlier calls with a caller the agent is told about.",
        _OWN_KEYS,
        details="Only for agents that remember callers. Each is the call's short summary, read on "
        "every turn.",
    ),
    "in_call_knowledge_passages": _m(
        "voice-engine",
        "own-keys",
        "Passages an agent reads for one question",
        "Most passages one knowledge search returns in a call.",
        _OWN_KEYS,
    ),
    "in_call_knowledge_chars": _m(
        "voice-engine",
        "own-keys",
        "Length of what an agent reads for one question",
        "The most letters of those passages. More gives a fuller answer, later.",
        _OWN_KEYS,
    ),
    "own_stack_clear_tts_model": _m(
        "voice-engine",
        "own-keys",
        "Sarvam model for Clear voices",
        "The Sarvam voice model new Clear voices are listed from.",
        _OWN_KEYS,
        details="A voice belongs to one model, so an agent keeps the model of the voice it has. "
        "The Clear cost floor is struck at this model's price.",
    ),
    "own_stack_studio_tts_model": _m(
        "voice-engine",
        "own-keys",
        "Cartesia model for Studio voices",
        "The Cartesia voice model every Studio agent on our own keys speaks with.",
        _OWN_KEYS,
    ),
    "engine_actions_base_url": _m(
        "voice-engine",
        "engine",
        "In-call actions base URL",
        "Our API address agents use to book or look up.",
        details="The public https address of our API, used during a call.",
    ),
    "in_call_model_default": _m(
        "voice-engine",
        "call-settings",
        "Our language model for agents with none chosen",
        "The Gemini model agents on our own model use when they name none.",
        details=(
            "Needs our Google key and an attested price. Gemini 2.5 ids are refused on our Google "
            "project (Google's models page, 13 Oct 2026; REPORTED in agents/assist_leg.py, D-786, "
            "not re-checked since)."
        ),
    ),
    "call_reply_length": _m(
        "voice-engine",
        "call-settings",
        "Longest agent reply, in tokens",
        "Longest reply, 100 to 800 tokens. Keep it high.",
        details="For agents with no length of their own. A reply that reaches it is cut off "
        "mid-sentence. 800 by default.",
    ),
    "call_opening_wait_ms": _m(
        "voice-engine",
        "call-settings",
        "Silence before a waiting opening plays",
        "For agents that wait for hello: the silence before they speak first.",
        details="Unset, the engine's own wait applies.",
    ),
    "call_nudge_after_seconds": _m(
        "voice-engine",
        "call-settings",
        "Quiet before asking if the caller is still there",
        "Silence before an agent asks if the caller is there.",
        details="An agent or account can set its own.",
    ),
    "call_turn_silence_ms": _m(
        "voice-engine",
        "call-settings",
        "Pause before an agent replies",
        "Quiet after the caller's last words that ends their turn.",
        details="An agent or account can set its own. Longer suits callers reading out numbers.",
    ),
    "call_nudge_count": _m(
        "voice-engine",
        "call-settings",
        "Times to ask a quiet caller if they are still there",
        "How many times an agent asks, unless the agent or account sets its own.",
    ),
    "call_end_after_silence_seconds": _m(
        "voice-engine",
        "call-settings",
        "Silence before an agent hangs up",
        "Seconds of caller silence before the agent hangs up.",
        details="An agent or account can set its own.",
    ),
    "call_reask_after_ms": _m(
        "voice-engine",
        "call-settings",
        "Wait before asking an unanswered question again",
        "Wait for an answer before asking again.",
        _NOT_BOLNA,
        details="An agent or account can set its own. An agent or account may choose never; the "
        "platform level always asks again.",
    ),
    "call_acknowledgements": _m(
        "voice-engine",
        "call-settings",
        'Agents say "haan ji" while callers explain',
        "On: a short listening word while the caller pauses mid-explanation.",
        _BOLNA,
        details="Spoken in the agent's voice and billed as voice characters on Studio. Off by "
        "default: the agent waits silently while the caller pauses. Bolna's name for it is "
        "backchanneling.",
    ),
    "call_early_answers": _m(
        "voice-engine",
        "call-settings",
        "Agents start replying before the caller has finished",
        "On: replies start before the caller finishes.",
        _NOT_BOLNA,
        details=(
            "Off: agents wait till the caller is done. A reply dropped because the caller "
            "kept talking is still billed to our Google key, and our own loop counts it in "
            "the call's usage."
        ),
    ),
    "call_interrupt_words": _m(
        "voice-engine",
        "call-settings",
        "Words a caller must say to stop the agent",
        'Fewer stops it on a short answer like "Saturday".',
        details='On our own loop "haan ji" and "okay" never stop it.',
    ),
    "call_temperature_tenths": _m(
        "voice-engine",
        "call-settings",
        "How adventurous agents' wording is",
        "0 to 20. Lower stays closer to the script.",
        details="In tenths. Higher varies the wording more. Every agent's temperature, on "
        "whichever model answers.",
    ),
    "call_thinking_delay_ms": _m(
        "voice-engine",
        "call-settings",
        "Quiet before a filler line",
        "Wait on a slow reply before a short filler line.",
        details="An agent or account can set its own.",
    ),
    "call_thinking_repeat_ms": _m(
        "voice-engine",
        "call-settings",
        "Gap between filler lines",
        "How long after one filler another may be said.",
        _NOT_BOLNA,
        details="1,000 to 10,000 milliseconds.",
    ),
    "qa_sample_percent": _m(
        "voice-engine",
        "quality",
        "Share of calls drawn for review",
        "Percent of each client's calls a week drawn for a person to check.",
        details="A client with any calls always gets at least one drawn.",
    ),
    "reply_time_typical_target_ms": _m(
        "voice-engine",
        "quality",
        "Typical wait for an answer",
        "How long a caller should usually wait for the first word of the answer.",
        details="Judged on each call's typical wait. A filler line does not count as the answer.",
    ),
    "reply_time_slow_target_ms": _m(
        "voice-engine",
        "quality",
        "Slow wait for an answer",
        "A call is over target when more than one wait in ten was longer than this.",
        details="A filler line does not count as the answer.",
    ),
    "public_quality_page_enabled": _m(
        "voice-engine",
        "quality",
        "Public reply speed page",
        "On: a public page shows the platform's reply speed. Off: no public page does.",
        details="The admin Reply speed by language screen shows the figures either way.",
    ),
    "hot_facts_enabled": _m(
        "voice-engine",
        "quality",
        "Agents know the business's facts by heart",
        "On: a client's knowledge sits in each agent's instructions. Off: each fact is looked up.",
        _OWN_KEYS,
        details="Answering from the instructions skips a search and a second pass of the model. "
        "All of it goes in when it fits; otherwise what callers ask about most.",
    ),
    "hot_facts_max_chars": _m(
        "voice-engine",
        "quality",
        "Most characters of facts known by heart",
        "Caps what the facts known by heart add to a call's cost.",
        _OWN_KEYS,
        details="Each character is read again on every reply.",
    ),
    # ---- telephony -------------------------------------------------------------------
    "number_provider": _m(
        "telephony",
        "numbers",
        "Phone-number provider",
        "Which telephony vendor may sell this deployment a phone number.",
        _TEST_ENGINE,
    ),
    # ---- calling limits --------------------------------------------------------------
    "carrier_concurrency": _m(
        "calling-limits",
        "limits",
        "Simultaneous calls on the test engine",
        "Inbound and outbound together, on an engine with no call ceiling of its own.",
        _TEST_ENGINE,
    ),
    "person_daily_call_cap": _m(
        "calling-limits",
        "limits",
        "Calls to one person per day",
        "Calls one account may place to one number a day.",
        details=(
            "Counted over any 24 hours, across every way the account calls. Campaigns, "
            "new-lead calls, call-backs, follow-ups and Make a call all count. A test call to the "
            "owner's own number does not; the trial's daily cap bounds those."
        ),
    ),
    "trial_caller_number": _m(
        "calling-limits",
        "trial",
        "Shared trial number",
        "The number free-trial test calls ring from.",
        details="Held in our own account on the engine in use. A caller ringing back hears that "
        "it only places test calls on Bolna while Answer callers who ring our test numbers back "
        "is on.",
    ),
    "trial_daily_call_cap": _m(
        "calling-limits",
        "trial",
        "Test calls per trial account per day",
        "How many test calls one trial account may place in an IST day.",
    ),
    "trial_call_max_seconds": _m(
        "calling-limits",
        "trial",
        "Longest trial test call",
        "Each trial test call is ended after this long, between 1 and 20 minutes.",
    ),
    "agent_call_cap_default_seconds": _m(
        "calling-limits",
        "limits",
        "Longest call of an agent with no length of its own",
        "The cost guard for every agent whose business has not set its own longest call.",
        details="At most 20 minutes.",
    ),
    "api_daily_calls_trial": _m(
        "calling-limits",
        "limits",
        "API calls a day, trial account",
        "API calls a trial account may place a day. 0: none.",
        details="Counted per India-time day, across the account's API keys. We pay for trial "
        "minutes. Calls from the console do not count.",
    ),
    "api_daily_calls_paid": _m(
        "calling-limits",
        "limits",
        "API calls a day, paying account",
        "Calls one paying account's API keys may place in a day (India time).",
        details="The wallet and spend caps still apply. Calls from the console do not count.",
    ),
    "callback_offer_round_minutes": _m(
        "calling-limits",
        "limits",
        "Offered call-back time, rounded up to",
        "A caller who names only a day is offered this call's time that day, rounded up.",
        details="Asked once as a question; booked only if they agree.",
    ),
    "trial_studio_minutes": _m(
        "calling-limits",
        "trial",
        "Studio minutes per trial account",
        "Minutes of Studio-voice test calls one trial account may make. 0 allows none.",
        details="They cost us more. Once used, Studio test calls are refused and Clear ones go on.",
    ),
    "paid_test_daily_call_cap": _m(
        "calling-limits",
        "trial",
        "Test calls per paying account per day",
        "How many test calls one paying account may place in an IST day.",
        details="Paid test calls are billed like any call. The free trial has its own limit.",
    ),
    "own_number_test_max_seconds": _m(
        "calling-limits",
        "trial",
        "Longest paid test call from the client's own number",
        "Longest test call from a paying client's own number.",
        details=(
            "1 to 20 minutes. The agent's own longest-call setting applies when it is "
            "shorter. Never shorter than the longest trial test call. Test calls on the shared "
            "trial line keep that limit."
        ),
    ),
    "staged_agent_languages_enabled": _m(
        "speech",
        "languages",
        "Extra agent languages offered to clients",
        "Offers the extra agent languages to clients.",
        details="Tamil, Kannada, Malayalam and Marathi, each saying what it still needs. Each "
        "stays hidden until it is reviewed and test-called.",
    ),
    "staged_language_test_tenant_ids": _m(
        "speech",
        "languages",
        "Test accounts for the extra languages",
        "Our own test accounts that may try an extra language.",
        details="Never a client. Offered once that language's sentences are reviewed.",
    ),
    "default_agent_name": _m(
        "speech",
        "default-agent",
        "Name of the first agent",
        "The name of a new account's first agent.",
        details="Used for the free trial's and paid plans' starter agent. Agents already made "
        "keep their own name. The owner can rename theirs.",
    ),
    "default_agent_language": _m(
        "speech",
        "languages",
        "Starting language for new agents",
        "Language a new agent starts in, if none is set.",
        details=(
            "Used when its business names none. Shown first in every picker. Only a language "
            "every client is offered can be chosen. A business profile that names its languages "
            "still decides its own agents; agents already made keep theirs."
        ),
    ),
    "default_agent_voice_id": _m(
        "speech",
        "default-agent",
        "Voice of the first agent",
        "The voice a new account's first agent starts with.",
        details=(
            "Chosen from the voices enabled for clients. Not set, it is the best woman's "
            "voice for the agent's language, Studio first. When an account cannot use the chosen "
            "voice (Studio not open to it, or the voice does not speak its language) it gets that "
            "best voice instead."
        ),
    ),
    "forwarding_test_second_number": _m(
        "calling-limits",
        "trial",
        "Second number for forwarding tests",
        "A rented number that rings with the trial number.",
        details=(
            "Used in a forwarding test. Unset: one call. The test rings the client's number "
            "from both at once, to check two callers get through."
        ),
    ),
    "forwarding_test_daily_cap": _m(
        "calling-limits",
        "trial",
        "Forwarding tests per client per day",
        "Forwarding tests one client may run a day.",
        details="Counted per IST day. Each test is a short call we pay for.",
    ),
    "self_serve_trial_days": _m(
        "calling-limits",
        "trial",
        "Free trial days for a new account",
        "Free trial days for every new account.",
        details="A trial you set for a client replaces it. Applies whether the business signed "
        "itself up or was invited.",
    ),
    "self_serve_trial_free_minutes": _m(
        "calling-limits",
        "trial",
        "Free trial minutes for a new account",
        "Free test-call minutes for every new account.",
        details="A trial you set for a client replaces it. Applies whether the business signed "
        "itself up or was invited.",
    ),
    "agent_engine_retirement_sweep": _m(
        "voice-engine",
        "engine",
        "Hand agents' calling setups to their lines and campaigns",
        "On: every hour, each agent's own setup goes to what uses it, or is removed.",
        details="Off: it runs only when an operator runs it for one client, dry run first.",
    ),
    "agents_hold_engine_agent": _m(
        "voice-engine",
        "engine",
        "Agents hold an engine agent of their own",
        "On: each published agent gets its own engine agent.",
        details=(
            "Off: only live inbound lines and running "
            "campaigns hold an engine agent. An agent that already holds one keeps it until it is "
            "handed to its line or campaign."
        ),
    ),
    "inbound_reserved_lines": _m(
        "calling-limits",
        "limits",
        "Lines kept free for inbound calls",
        "Lines outbound calls may not use. Unset: the automatic share below applies.",
        details="At least one line always stays free.",
    ),
    "campaign_max_concurrency": _m(
        "calling-limits",
        "limits",
        "Most calls at once per campaign",
        "The highest pace a client may set on one campaign. Their lines still cap it.",
        details="At most 20.",
    ),
    "campaign_max_retry_attempts": _m(
        "calling-limits",
        "limits",
        "Most tries per person on a campaign",
        "The most times a client may set a campaign to try one person.",
        details="At most 10. Campaigns already set higher keep their tries.",
    ),
    "campaign_retry_gap_max_minutes": _m(
        "calling-limits",
        "limits",
        "Longest gap between tries",
        "The longest wait a client may choose between two tries on a campaign.",
        details="At most a week. Clients pick from 15 minutes up to this.",
    ),
    "follow_up_max_days": _m(
        "calling-limits",
        "limits",
        "How far a follow-up may reach",
        "Longest a follow-up runs, waits, or starts before or after a date on the lead.",
        details="At most 400 days. Published follow-ups keep their own days.",
    ),
    "campaign_whatsapp_follow_up_wait_minutes": _m(
        "calling-limits",
        "limits",
        "Wait before a campaign's WhatsApp follow-up",
        "How long after a campaign call ends its WhatsApp follow-up sends.",
        details="0 sends at once. Follow-ups already set up keep their own wait.",
    ),
    "inbound_reserve_ratio": _m(
        "calling-limits",
        "limits",
        "Automatic share kept free (when no line count is set)",
        "Used only while 'Lines kept free for inbound calls' is unset.",
    ),
    # ---- language models -------------------------------------------------------------
    "llm_tier_standard_model": _m(
        "language-models",
        "tiers",
        "Standard tier model",
        "The model a client gets when they choose Standard. Only new choices move.",
    ),
    "llm_tier_plus_model": _m(
        "language-models",
        "tiers",
        "Plus tier model",
        "The model a client gets when they choose Plus. Only new choices move.",
    ),
    "llm_tier_pro_model": _m(
        "language-models",
        "tiers",
        "Pro tier model",
        "The model a client gets when they choose Pro. Only new choices move.",
    ),
    "copilot_fast_model": _m(
        "language-models",
        "assistant",
        "Assistant: quick answers model",
        "The Gemini model the in-app assistant answers and looks things up with.",
    ),
    "campaign_script_repair_rounds": _m(
        "language-models",
        "assistant",
        "Assistant: repairs on a campaign script",
        "Times Pip may fix a campaign script it wrote before it gives up.",
        details="Each round uses the client's AI allowance. A campaign script is too long for "
        "the backup assistant, so these rounds are the only tries.",
    ),
    "script_outline_repair_rounds": _m(
        "language-models",
        "assistant",
        "Assistant: repairs on a script's outline",
        "Times Pip may fix a script's outline that drops or bundles the owner's tasks.",
        details="Asked before any step is written. Each round uses the client's AI allowance.",
    ),
    "copilot_number_check_retries": _m(
        "language-models",
        "assistant",
        "Assistant: retries on an unchecked number",
        "Retries when Pip gives a number it cannot back up.",
        details="Times Pip answers again when its answer gives a number nothing in the "
        "conversation shows. After the last one the answer is shown with a line saying a number "
        "was not checked. 0 shows it with that line at once. Each retry uses the client's AI "
        "allowance.",
    ),
    "copilot_number_check_floor": _m(
        "language-models",
        "assistant",
        "Assistant: smallest number checked",
        "Numbers in a Pip answer below this are not checked against the conversation.",
        details="Small numbers are mostly list positions and counts the person can see.",
    ),
    "weekly_summary_repairs": _m(
        "language-models",
        "assistant",
        "Weekly note: repairs",
        "Rewrites when the weekly note gives a wrong number.",
        details="Times the weekly note is written again when it gives a number the week's figures "
        "do not hold. After the last one a plainer note our own code writes from the figures is "
        "used. Each repair is a metered request.",
    ),
    "campaign_best_false_chance": _m(
        "language-models",
        "assistant",
        "Chance of naming the wrong best campaign",
        "How sure we must be before naming a best campaign.",
        details="The improve page names one campaign or line as doing best only past this. Shared "
        "among the campaigns compared: at 5%, two need 97.5% certainty and five 99%. Lower names "
        "a best less often; 'Use what works' copies the one named.",
    ),
    "business_copy_change_settle_seconds": _m(
        "language-models",
        "assistant",
        "Business examples: wait after a change",
        "Wait after a business change before examples are rewritten.",
        details="A change to the profile, facts, overview or knowledge. A burst of edits inside "
        "it is written from once.",
    ),
    "copilot_planning_model": _m(
        "language-models",
        "assistant",
        "Assistant: planning model",
        "The Gemini model for multi-step requests and background jobs.",
    ),
    "copilot_azure_fallback": _m(
        "language-models",
        "assistant",
        "Assistant: use Azure when Gemini is not set up",
        "Use Azure when Gemini is not set up.",
        details=(
            "Off, the assistant answers on the basic fallback instead. Not set up means no "
            "key, price or data-use approval. A Gemini failure mid-question still uses the basic "
            "fallback."
        ),
    ),
    "copilot_daily_message_cap": _m(
        "language-models",
        "assistant",
        "Assistant: questions per account per day",
        "Fair-use cap on questions per account a day.",
        details="Past it, the assistant tells the client and an alarm is raised.",
    ),
    "copilot_daily_ktok_cap": _m(
        "language-models",
        "assistant",
        "Assistant: thousand tokens per account per day",
        "The fair-use cap on model usage, counted alongside the question cap.",
    ),
    "pip_notes_enabled": _m(
        "language-models",
        "assistant",
        "Assistant: notes on its own",
        "Pip leaves short notes on what it notices.",
        details="Notes appear in its panel. Off stops new notes.",
    ),
    "pip_notes_daily_cap": _m(
        "language-models",
        "assistant",
        "Assistant: new notes per account per day",
        "The most new notes Pip leaves for one account in one IST day.",
    ),
    "pip_notes_hot_lead_hours": _m(
        "language-models",
        "assistant",
        "Assistant: hours before a hot lead is noted",
        "A hot lead nobody has called back for this long gets a note.",
    ),
    "pip_notes_runway_days": _m(
        "language-models",
        "assistant",
        "Assistant: days of credit left before a note",
        "Days of credit left that bring a note.",
        details="Worked out at the account's own spending.",
    ),
    "pip_notes_gap_repeat_calls": _m(
        "language-models",
        "assistant",
        "Assistant: calls before an unanswered question is noted",
        "Calls with the same unanswered question before a note.",
        details="Counted over a week.",
    ),
    "pip_notes_good_week_percent": _m(
        "language-models",
        "assistant",
        "Assistant: rise that makes a good week",
        "Rise in calls and new leads that earns a note.",
        details="Both must be up by at least this much on the week before.",
    ),
    "platform_llm_model": _m(
        "language-models",
        "default",
        "Platform default LLM",
        "What an account runs when neither it nor its agent chose a model.",
    ),
    "azure_openai_resource": _m(
        "language-models",
        "azure",
        "Azure OpenAI resource",
        "The Azure OpenAI resource name: the first label of its endpoint hostname.",
    ),
    "azure_openai_deployment": _m(
        "language-models",
        "azure",
        "Azure OpenAI deployment",
        "The deployment id calls address; it must serve the Azure model below.",
    ),
    "azure_openai_model": _m(
        "language-models",
        "azure",
        "Model behind the Azure deployment",
        "The model the Azure deployment was made from.",
        details="Prices the leg; move it with the deployment.",
    ),
    # ---- speech ----------------------------------------------------------------------
    "sarvam_stt_model": _m(
        "speech",
        "stt",
        "Sarvam STT model",
        "The transcriber every agent is published with.",
        _OUR_STT,
    ),
    # ---- knowledge -------------------------------------------------------------------
    "retrieval_provider": _m(
        "knowledge",
        "store",
        "Knowledge search store",
        "Which store answers a knowledge lookup on the dashboard. Calls always search our own.",
    ),
    "supermemory_base_url": _m(
        "knowledge",
        "store",
        "Supermemory URL",
        "Where a self-hosted Supermemory answers, if this deployment has one.",
    ),
    "supermemory_embedding_model": _m(
        "knowledge",
        "store",
        "Supermemory embedding model",
        "The model the Supermemory install embeds with, so its cost can be priced.",
    ),
    "retrieval_shadow_arm": _m(
        "knowledge",
        "shadow",
        "Shadow comparison store",
        "A second store asked the same question quietly.",
        details="It runs in the background; clients are always served by the main one.",
    ),
    "retrieval_shadow_tenant_ids": _m(
        "knowledge",
        "shadow",
        "Accounts in the shadow comparison",
        "Comma-separated account ids whose lookups are compared. Empty means none.",
    ),
    # ---- billing ---------------------------------------------------------------------
    "rate_floor_assumed_prompt_chars": _m(
        "billing",
        "prices",
        "Prompt size assumed for a cost floor",
        "Prompt size a cost floor assumes before agents go live.",
        details="Characters of agent instructions assumed before any agent is live. Once agents "
        "are live or calls are measured, those figures replace it.",
    ),
    "self_serve_inr_per_min": _m(
        "billing",
        "prices",
        "List price per minute",
        "The list price per calling minute on a client's first pack.",
        details="Recording a rate card rewrites it.",
    ),
    "wallet_topup_min_inr": _m(
        "billing",
        "payments",
        "Smallest top-up",
        "The least a client may add in one top-up, first payment or automatic recharge.",
        details="Must not be above the largest top-up.",
    ),
    "wallet_topup_max_inr": _m(
        "billing",
        "payments",
        "Largest top-up",
        "The most a client may add in one top-up.",
        details="A typo guard, not a spending cap. Must not be below the smallest top-up.",
    ),
    "wallet_low_balance_default_inr": _m(
        "billing",
        "payments",
        "Low-credit warning below",
        "Credit below which clients are warned.",
        details="Unless they chose their own line. A warning only: calls stop when credit runs "
        "out.",
    ),
    "credit_pack_expiry_months": _m(
        "billing",
        "prices",
        "Credit expires after (months)",
        "Months until pack credit lapses. Empty: never.",
        details="The Terms promise 12, so fewer is refused.",
    ),
    "platform_fee_enabled": _m(
        "billing",
        "prices",
        "Monthly platform fee",
        "On: clients pay the monthly fee below.",
        details="Clients on a trial or a waiver do not. Off: nobody does. Charged separately from "
        "calling credit.",
    ),
    "platform_fee_inr": _m(
        "billing",
        "prices",
        "Monthly platform fee amount",
        "Monthly fee per client while it is on.",
        details="A fee already raised keeps its amount.",
    ),
    "partner_referral_reward_inr": _m(
        "billing",
        "prices",
        "Partner referral reward",
        "Credit a partner gets when its referral first pays.",
        details="Empty: none is paid or shown. The partner page shows this amount; until it is "
        "set it says rewards are being finalised.",
    ),
    "ai_overage_block_inr": _m(
        "billing",
        "prices",
        "Extra AI help block",
        "Price of one more block of AI help in a month.",
        details="Paid from calling credit. A block already bought keeps its amount.",
    ),
    "extra_call_line_inr_per_month": _m(
        "billing",
        "prices",
        "Price of one more call at once",
        "A client's monthly price for each call at once past the four it adds itself.",
        details=(
            "Shown on the client's Phone number screen; empty, it says the price is not "
            "available yet. Our team still adds such a line."
        ),
    ),
    "usd_inr_rate": _m(
        "billing",
        "prices",
        "Manual USD to INR rate (only if no published rate exists)",
        "Used only before any rate is published, or while the override below is on.",
        details="Dollar costs normally convert at the published rate, even an old one.",
    ),
    "usd_inr_rate_override": _m(
        "billing",
        "prices",
        "Use the manual USD to INR rate instead of the published one",
        "While on, every dollar cost converts at the manual rate above.",
        details="Leave off unless you have a reason to distrust the published rate.",
    ),
    "payment_provider": _m(
        "billing",
        "payments",
        "Payment provider",
        "Which payment provider takes prepaid top-ups.",
    ),
    "razorpay_key_id": _m(
        "billing",
        "payments",
        "Razorpay key ID",
        "The public key id handed to the browser checkout.",
    ),
    "razorpay_mode": _m(
        "billing",
        "payments",
        "Razorpay mode",
        "Test or live. It must match the key ID; production refuses test keys.",
    ),
    "auto_recharge_max_failures": _m(
        "billing",
        "payments",
        "Auto-recharge failures before it switches off",
        "Failed automatic recharges in a row before auto-recharge is turned off.",
    ),
    "number_hold_after_negative_days": _m(
        "billing",
        "payments",
        "Days below zero before numbers are held",
        "Days below zero before a client's numbers are held.",
        details=(
            "No rent is charged while they are held. Calls to them stop, and each is given up "
            "before it renews unless the client tops up."
        ),
    ),
    "razorpay_reconciliation_days": _m(
        "billing",
        "payments",
        "Payment reconciliation window",
        "How many days of Razorpay payments and refunds the daily check compares.",
    ),
    "invoice_issue_delay_days": _m(
        "billing",
        "invoices",
        "Days before a month's invoice is issued",
        "Days after a month ends before its invoice gets its number.",
        details="An issued invoice never changes, so late calls settle into the month first.",
    ),
    "gst_supplier_legal_name": _m(
        "billing",
        "invoices",
        "Supplier legal name",
        "Our legal name as printed on every invoice.",
    ),
    "gst_supplier_address": _m(
        "billing",
        "invoices",
        "Supplier registered address",
        "Our registered address as printed on every invoice.",
    ),
    "gst_supplier_gstin": _m(
        "billing",
        "invoices",
        "Supplier GSTIN",
        "Our GSTIN. Unset while we are not GST-registered.",
        details=(
            "Unset, invoices charge no GST. Set, they are tax invoices, and none is issued "
            "until the legal name, address and SAC are set too."
        ),
    ),
    "gst_supply_sac": _m(
        "billing",
        "invoices",
        "Service accounting code (SAC)",
        "The SAC our supply is classified under, as the accountant decides.",
    ),
    # ---- compliance ------------------------------------------------------------------
    "campaign_consent_max_age_days": _m(
        "compliance",
        "checks",
        "Maximum consent age for a campaign",
        "Oldest consent a campaign list may have.",
        details="A campaign over older consent is refused. 0 turns the age check off.",
    ),
    "campaign_delete_started": _m(
        "compliance",
        "checks",
        "Delete campaigns that already called",
        "Lets clients delete archived campaigns that called.",
        details="For the build phase only. Its calls, recordings and charges are kept; its list "
        "of people and its materials are deleted. Turn this off before launch.",
    ),
    "engine_recording_keep_days": _m(
        "compliance",
        "checks",
        "Days the voice platform keeps a call's recording",
        "Days before an uncopied recording is flagged at risk.",
        details="The voice platform keeps a call's recording this long. The platform does not "
        "publish this. Set it from its written answer.",
    ),
    "pe_verification_max_age_days": _m(
        "compliance",
        "checks",
        "How long a DLT PE verification stays valid",
        "Days a DLT PE registration stays verified.",
        details="After this it must be re-verified. 0 turns the check off.",
    ),
    "ucc_proof_warn_hours": _m(
        "compliance",
        "checks",
        "Warn this long before a complaint's proof is due",
        "You are paged, and the business told, this long before unsent proof is due.",
    ),
    "ucc_complainants_alarm": _m(
        "compliance",
        "checks",
        "Complaints that page you about one business",
        "Complainants about one business that page you.",
        details="Different people within ten days. At five, its calls stop.",
    ),
    "a2p_declaration_enforced_from": _m(
        "compliance",
        "checks",
        "Calling numbers must be confirmed from",
        "Date unconfirmed calling numbers start being refused.",
        details="In IST. A call from a number the client has not confirmed is refused. Before it, "
        "clients are only asked to confirm.",
    ),
    "kyc_verification_provider": _m(
        "compliance",
        "checks",
        "KYC verification provider",
        "The DigiLocker provider. Unset means document review only.",
        details="List it as a sub-processor before setting it.",
    ),
    "kyc_verification_client_id": _m(
        "compliance",
        "checks",
        "KYC provider client ID",
        "The DigiLocker provider's API client ID.",
        details="With the secret, DigiLocker is offered. Absent, clients see DigiLocker as not "
        "available yet.",
    ),
    "kyc_verification_environment": _m(
        "compliance",
        "checks",
        "KYC provider environment",
        "Production for real checks. Sandbox only with a test account.",
    ),
    # ---- integrations ----------------------------------------------------------------
    "google_sheets_provider": _m(
        "integrations",
        "leads",
        "Google Sheets delivery",
        "How leads are appended to a client's Google Sheet.",
    ),
    "meta_lead_retriever": _m(
        "integrations",
        "leads",
        "Meta Lead Ads retrieval",
        "How lead answers are fetched from Meta; unset means they are not fetched.",
    ),
    "google_oauth_client_id": _m(
        "integrations",
        "google",
        "Google OAuth client ID",
        "The platform's Google OAuth client that calendar connections authorise against.",
    ),
    "google_oauth_redirect_uri": _m(
        "integrations",
        "google",
        "Google OAuth redirect URL",
        "Where Google returns a client after they authorise a calendar.",
    ),
    "google_signin_redirect_uri": _m(
        "integrations",
        "google",
        "Google sign-in redirect URL",
        "Where Google returns someone who chose Continue with Google.",
        details="Register it on the same Google OAuth client.",
    ),
    "google_cloud_project_number": _m(
        "integrations",
        "google",
        "Google Cloud project number",
        "The project number the Google file picker uses to share picked sheets with us.",
    ),
    "zoho_oauth_client_id": _m(
        "integrations",
        "crm",
        "Zoho CRM OAuth client ID",
        "The platform's Zoho app that a client's Zoho CRM connection authorises against.",
    ),
    "zoho_oauth_redirect_uri": _m(
        "integrations",
        "crm",
        "Zoho CRM OAuth redirect URL",
        "Where Zoho returns a client after they authorise their CRM.",
    ),
    "zoho_accounts_url": _m(
        "integrations",
        "crm",
        "Zoho accounts server",
        "The Zoho data centre the app is registered in.",
        details="For example https://accounts.zoho.in.",
    ),
    "hubspot_oauth_client_id": _m(
        "integrations",
        "crm",
        "HubSpot OAuth client ID",
        "Our HubSpot app that client connections use.",
        details="The platform's HubSpot app that a client's HubSpot connection authorises against.",
    ),
    "meta_app_id": _m(
        "integrations",
        "client_whatsapp",
        "Meta app ID",
        "WHYB Voice's Meta app that every client's WhatsApp connection is made through.",
    ),
    "whatsapp_signup_config_id": _m(
        "integrations",
        "client_whatsapp",
        "Embedded Signup configuration ID",
        "From Facebook Login for Business > Configurations in the Meta app dashboard.",
    ),
    "whatsapp_onboarding_weekly_limit": _m(
        "integrations",
        "client_whatsapp",
        "New WhatsApp clients per 7 days",
        "Meta's cap on new WhatsApp business customers in a rolling week.",
        details=(
            "10, or 200 once Meta has approved verification, app review and access verification."
        ),
    ),
    "whatsapp_coexistence_enabled": _m(
        "integrations",
        "client_whatsapp",
        "Offer WhatsApp Business app users coexistence",
        "Clients keep the WhatsApp Business app beside us.",
        details="Off until Meta allows it. Waits on Meta confirming coexistence for Indian "
        "numbers.",
    ),
    "whatsapp_reconnect_warning_days": _m(
        "integrations",
        "client_whatsapp",
        "Days of warning before a WhatsApp key expires",
        "The owner is asked to reconnect this many days before Meta's key stops working.",
    ),
    "hubspot_oauth_redirect_uri": _m(
        "integrations",
        "crm",
        "HubSpot OAuth redirect URL",
        "Where HubSpot returns a client after they authorise their account.",
    ),
    # ---- notifications ---------------------------------------------------------------
    "email_provider": _m(
        "notifications",
        "email",
        "Email provider",
        "Which transport sends all mail: resend, or smtp as the fallback.",
    ),
    "smtp_host": _m(
        "notifications",
        "email",
        "SMTP host",
        "Used only when the email provider is smtp.",
    ),
    "smtp_port": _m(
        "notifications",
        "email",
        "SMTP port",
        "Used only when the email provider is smtp.",
    ),
    "smtp_username": _m(
        "notifications",
        "email",
        "SMTP username",
        "Used only when the email provider is smtp.",
    ),
    "smtp_use_tls": _m(
        "notifications",
        "email",
        "SMTP uses TLS",
        "Used only when the email provider is smtp.",
    ),
    "support_contact_phone": _m(
        "notifications",
        "support",
        "Support number",
        "Number clients use to reach a person from Help.",
        details="By WhatsApp or a call. Unset: Help offers none. Shown only once the hours are "
        "set too.",
    ),
    "support_contact_hours": _m(
        "notifications",
        "support",
        "Support hours",
        "When the support number is answered, as clients read it: Mon-Sat, 10am-6pm IST.",
    ),
    "notifications_from": _m(
        "notifications",
        "email",
        "Send mail from",
        "Sender address. Its domain must be verified.",
        details="Verified with the email provider; otherwise mail stops.",
    ),
    "notifications_reply_to": _m(
        "notifications",
        "email",
        "Replies go to",
        "A mailbox a person reads.",
        details="The Reply-To address. Unset sends replies to the sender.",
    ),
    "sender_security": _m(
        "notifications",
        "email",
        "Send sign-in and security mail from",
        "Codes, password resets and account security notices. Unset uses Send mail from.",
    ),
    "sender_billing": _m(
        "notifications",
        "email",
        "Send billing mail from",
        "Fees, top-ups, credit and rate notices. Unset uses Send mail from.",
    ),
    "sender_alerts": _m(
        "notifications",
        "email",
        "Send lead and team alerts from",
        "Hot-lead and caller alerts to a client's team. Unset uses Send mail from.",
    ),
    "sender_operator": _m(
        "notifications",
        "alerts",
        "Send operator alerts from",
        "Alarm mail to our own team. Unset uses Send mail from.",
    ),
    "alerts_email": _m(
        "notifications",
        "alerts",
        "Operator alert email",
        "Where operator alerts are delivered. Unset means alerts are only logged.",
    ),
    "webhook_refusals_alarm_count": _m(
        "notifications",
        "alerts",
        "Refused webhook reports before an alarm",
        "How many reports from one vendor may be refused in a row before an alarm.",
    ),
    "webhook_silence_alarm_hours": _m(
        "notifications",
        "alerts",
        "Quiet webhook before an alarm",
        "How long a vendor that owes us a report may stay silent before an alarm.",
        details="Counted from the first email we sent that Resend has not reported on.",
    ),
    "maintenance_notice_lead_hours": _m(
        "notifications",
        "alerts",
        "Maintenance notice lead time",
        "How far ahead clients are told about a planned maintenance window.",
    ),
    "whatsapp_message_inr": _m(
        "notifications",
        "whatsapp",
        "Cost of one WhatsApp we send",
        "Our cost of one WhatsApp message, in rupees.",
        details="From Meta's rate card. Records the cost of the save-our-number message, which we "
        "absorb.",
    ),
    "whatsapp_enabled": _m(
        "notifications",
        "whatsapp",
        "WhatsApp hot-lead alerts",
        "Send hot-lead alerts on WhatsApp.",
        details="Keep off until the business checklist is done.",
    ),
    "whatsapp_provider": _m(
        "notifications",
        "whatsapp",
        "WhatsApp provider",
        "Which WhatsApp transport sends the alerts.",
    ),
    "whatsapp_template_hot_lead": _m(
        "notifications",
        "whatsapp",
        "Hot-lead template name",
        "The approved template's name as registered with the provider.",
    ),
    "vapid_subject": _m(
        "notifications",
        "alerts",
        "Phone alerts contact",
        "Contact sent with each phone alert.",
        details="A mailto: or https: address. Phone alerts are off until set. Phone alerts also "
        "need the vapid_private_key credential.",
    ),
    "whatsapp_template_locale": _m(
        "notifications",
        "whatsapp",
        "Hot-lead template language",
        "The approved template's language tag.",
    ),
    "whatsapp_cloud_phone_number_id": _m(
        "notifications",
        "whatsapp",
        "WhatsApp sending number ID",
        "The sending number's id from the Meta console.",
    ),
    "whatsapp_cloud_graph_version": _m(
        "notifications",
        "whatsapp",
        "Meta Graph API version",
        "The pinned Graph API version, such as v25.0.",
    ),
    "whatsapp_template_healer_page": _m(
        "notifications",
        "whatsapp",
        "Alarm page template name",
        "The approved template that sends alarm pages on WhatsApp.",
    ),
    "whatsapp_template_line_notice": _m(
        "notifications",
        "whatsapp",
        "Line affected template name",
        "The approved template that tells a client their line was protected.",
    ),
    "whatsapp_template_owner_digest": _m(
        "notifications",
        "whatsapp",
        "Daily summary template name",
        "The approved template for an owner's daily summary.",
    ),
    "whatsapp_template_new_number": _m(
        "notifications",
        "whatsapp",
        "New number step template name",
        "Template telling an owner a new number's next step.",
        details="Must be approved. Empty: not sent.",
    ),
    "whatsapp_template_line_restored": _m(
        "notifications",
        "whatsapp",
        "Line restored template name",
        "The approved template that tells a client their line is back.",
    ),
    # ---- auto-healer -----------------------------------------------------------------
    "healer_enabled": _m(
        "healer",
        "switches",
        "Auto-healer on",
        "Off stops every automatic repair, line hold and scheduled sweep.",
        details="Detection, notices and the health score carry on.",
    ),
    "healer_paused_playbooks": _m(
        "healer",
        "switches",
        "Paused playbooks",
        "Playbooks the healer must not run.",
        details="Comma-separated playbook keys. The healer page lists them.",
    ),
    "healer_founder_whatsapp": _m(
        "healer",
        "paging",
        "WhatsApp number for alarm pages",
        "WhatsApp number for alarm pages, with +91.",
        details="Empty sends pages by email only.",
    ),
    "call_mistake_fix_max_attempts": _m(
        "healer",
        "script-fixes",
        "Fixes per mistake before a person is asked",
        "Times Pip may rewrite the lines behind one mistake before it goes to our team.",
        details="Tried again when the check still finds the mistake.",
    ),
    "call_mistake_fix_wait_minutes": _m(
        "healer",
        "script-fixes",
        "Minutes between looks while a fix waits",
        "Minutes between checks while a fix waits.",
        details="Also how long a problem handed to you waits between checks. A fix waiting for "
        "the owner's draft or the AI allowance is checked again when that changes.",
    ),
    "call_mistake_fix_max_waits": _m(
        "healer",
        "script-fixes",
        "Looks a fix may wait before a person is asked",
        "After this many looks the fix is handed to our team.",
        details="Only for a hand-written script, which the healer never changes.",
    ),
    "speech_heal_min_calls": _m(
        "healer",
        "speech-habits",
        "Calls a habit shows on before it is fixed",
        "Calls a habit must show on before it is fixed.",
        details="A speech habit seen on this many of an agent's calls is written into its call "
        "rules. Counted since the agent's last block went in. Habits: the same opening or ending "
        "words, a line said twice, textbook words, words in brackets, a greeting mid-call, long "
        "turns.",
    ),
    "speech_heal_watch_calls": _m(
        "healer",
        "speech-habits",
        "Calls watched after a block goes in",
        "After this many of the agent's next calls, the block is kept or put back.",
    ),
    "speech_heal_fixed_max_calls": _m(
        "healer",
        "speech-habits",
        "Calls a fixed habit may still show on",
        "Calls a fixed habit may still show on.",
        details="Counted over watched calls. Above this, it goes to our team.",
    ),
    "speech_heal_worse_per_100_calls": _m(
        "healer",
        "speech-habits",
        "Rise in other mistakes that puts a block back",
        "Rise in other mistakes that undoes a block.",
        details="Per 100 calls. If the agent's other mistakes rise by more, the block is put back.",
    ),
    "speech_heal_block_max_chars": _m(
        "healer",
        "speech-habits",
        "Longest speech-habit block",
        "The block is cut to this many characters, keeping each habit's most-used words.",
        details="It is read on every turn of every call, after WHYB Voice's call rules.",
    ),
    "speech_heal_calls_read": _m(
        "healer",
        "speech-habits",
        "Calls read for an agent's habits",
        "The agent's newest calls read for the words it keeps using.",
    ),
    "call_mistake_enough_calls": _m(
        "healer",
        "script-fixes",
        "Calls without a mistake before it counts as gone",
        "Calls in a row that must not show a mistake before it counts as gone.",
        details="Checked calls on the voice engine in use, for each client that had it. Fewer "
        "than this and the Call mistakes page says it cannot judge yet.",
    ),
    "call_mistake_item_min_calls": _m(
        "healer",
        "script-fixes",
        "Calls that open a healer item",
        "Calls that still show a mistake before our team gets a healer item.",
        details="One item per kind of mistake, across every client. It closes by itself once "
        "enough calls do not show it.",
    ),
    "call_mistakes_shown": _m(
        "healer",
        "script-fixes",
        "Mistakes shown before Show all",
        "How many mistakes a client's call page and agent list show before Show all.",
        details="The ones the owner can fix in a script come first, then the most serious and "
        "most frequent. How the agent speaks is said once for the rest.",
    ),
    "healer_voice_probe_max_chars": _m(
        "healer",
        "voice-fallback",
        "Longest voice probe line",
        "The probe speaks the first words of the agent's greeting, cut to this length.",
    ),
    "healer_voice_probe_minutes": _m(
        "healer",
        "voice-fallback",
        "Minutes between voice probes",
        "How often a failed voice is checked again while the agent is on its backup.",
    ),
    "healer_voice_restore_probes": _m(
        "healer",
        "voice-fallback",
        "Passing probes before going back",
        "Passing checks in a row before an agent gets its own voice back.",
    ),
    "healer_voice_clear_recovery_minutes": _m(
        "healer",
        "voice-fallback",
        "Least time on the backup voice",
        "A Clear agent stays on its backup voice at least this long.",
    ),
    "healer_voice_watch_minutes": _m(
        "healer",
        "voice-fallback",
        "Watch after giving a voice back",
        "How long an agent given its own voice back is watched for a relapse.",
    ),
    "healer_voice_switch_window_minutes": _m(
        "healer",
        "voice-fallback",
        "One voice switch per agent within",
        "An agent's voice is switched at most once inside this many minutes.",
    ),
    "healer_voice_breaker_agents": _m(
        "healer",
        "voice-fallback",
        "Agents switched before it stops",
        "Agents switched in the window before switching stops.",
        details="Past this, switching stops and you are paged.",
    ),
    "healer_voice_breaker_minutes": _m(
        "healer",
        "voice-fallback",
        "Window for agents switched",
        "The minutes the count of switched agents is taken over.",
    ),
    "healer_voice_candidates": _m(
        "healer",
        "voice-fallback",
        "Backup voices tried",
        "Backup voices tried in order before the switch is handed to a person.",
    ),
    "healer_page_repeat_minutes": _m(
        "healer",
        "paging",
        "Window for repeated failures",
        "Minutes in which repeated failures count together.",
        details="Failures callers heard inside this window make one page.",
    ),
    "healer_page_spread_agents": _m(
        "healer",
        "paging",
        "Agents with failures that page",
        "Failures callers heard on this many agents inside the window page.",
    ),
    "healer_silent_call_seconds": _m(
        "healer",
        "call-checks",
        "Silent call length",
        "An answered call this long with no conversation at all counts as silent.",
    ),
    "healer_dead_air_seconds": _m(
        "healer",
        "call-checks",
        "Dead air length",
        "A silence this long on a call counts as dead air.",
    ),
    "healer_dead_air_count": _m(
        "healer",
        "call-checks",
        "Long silences that make dead air",
        "This many long silences on one call also count as dead air.",
    ),
    "healer_repeat_call_minutes": _m(
        "healer",
        "call-checks",
        "Caller rings back within",
        "Minutes in which a ring-back counts.",
        details="The same caller ringing again this soon after a short or silent call.",
    ),
    "healer_repeat_call_count": _m(
        "healer",
        "call-checks",
        "Ring-backs that open a line check",
        "This many ring-backs on one agent inside the window below open a line check.",
    ),
    "healer_repeat_call_window_minutes": _m(
        "healer",
        "call-checks",
        "Window for ring-backs",
        "The minutes the ring-backs are counted over.",
    ),
    "healer_domain_agents": _m(
        "healer",
        "call-checks",
        "Agents that make a shared failure",
        "Agents failing together that make one incident.",
        details="On one voice or voice provider. An incident pages.",
    ),
    "healer_domain_window_minutes": _m(
        "healer",
        "call-checks",
        "Window for a shared failure",
        "The minutes those shared failures are counted over.",
    ),
    "healer_slo_target_permille": _m(
        "healer",
        "slo",
        "Call success objective",
        "Share of calls with no failure the caller heard, in thousandths (990 is 99.0%).",
    ),
    "healer_slo_fast_burn_tenths": _m(
        "healer",
        "slo",
        "Fast burn rate that pages",
        "Error-budget burn rate that pages, in tenths.",
        details="144 is 14.4 times.",
    ),
    "healer_slo_fast_long_minutes": _m(
        "healer",
        "slo",
        "Fast burn long window",
        "The long window of the fast burn check.",
    ),
    "healer_slo_fast_short_minutes": _m(
        "healer",
        "slo",
        "Fast burn short window",
        "The short window of the fast burn check.",
    ),
    "healer_slo_slow_burn_tenths": _m(
        "healer",
        "slo",
        "Slow burn rate that raises a ticket",
        "How fast the error budget may burn before a ticket is raised, in tenths.",
    ),
    "healer_slo_slow_long_minutes": _m(
        "healer",
        "slo",
        "Slow burn long window",
        "The long window of the slow burn check.",
    ),
    "healer_slo_slow_short_minutes": _m(
        "healer",
        "slo",
        "Slow burn short window",
        "The short window of the slow burn check.",
    ),
    "healer_slo_min_calls": _m(
        "healer",
        "slo",
        "Calls before the objective is judged",
        "Fewer calls than this in the long window are not judged.",
    ),
    "healer_shadow_playbooks": _m(
        "healer",
        "switches",
        "Playbooks that only record",
        "Comma-separated playbook keys that write what they would do without doing it.",
    ),
    "healer_new_playbook_shadow_days": _m(
        "healer",
        "switches",
        "Days a new playbook only records",
        "Days a new playbook only records. 0 lets it act.",
    ),
    "healer_action_breaker_count": _m(
        "healer",
        "switches",
        "Automatic actions before it stops",
        "Automatic actions in the window before all stop.",
        details="Past this, they all stop and you are paged.",
    ),
    "healer_action_breaker_minutes": _m(
        "healer",
        "switches",
        "Window for automatic actions",
        "The minutes the automatic actions are counted over.",
    ),
    "healer_publish_watch_calls": _m(
        "healer",
        "publish-watch",
        "Calls watched after a publish",
        "Calls watched after a script or voice change.",
        details="An agent's first calls after the change, compared with its usual ones.",
    ),
    "healer_publish_watch_hours": _m(
        "healer",
        "publish-watch",
        "Hours a publish is watched",
        "How long after a script or voice change its calls are watched.",
    ),
    "healer_publish_watch_drop_points": _m(
        "healer",
        "publish-watch",
        "Drop that suggests going back",
        "Score drop that suggests undoing a change.",
        details="Points below the agent's usual score.",
    ),
    "healer_summary_hours": _m(
        "healer",
        "switches",
        "Hours to write an incident summary",
        "A resolved incident gets its draft summary within this many hours.",
    ),
    "healer_overdue_hours": _m(
        "healer",
        "paging",
        "Hours without progress before an email",
        "An open problem that has not moved for this long is emailed once.",
        details="The email says what each problem waits for. It is sent once per problem.",
    ),
    "healer_waiting_recheck_minutes": _m(
        "healer",
        "switches",
        "Minutes between looks at a waiting problem",
        "Minutes between checks of a problem that waits for something else.",
        details="It is checked sooner when the agent, its script, the client's AI allowance or "
        "a setting it waits for changes.",
    ),
    # ---- security --------------------------------------------------------------------
    "first_party_auth_enabled": _m(
        "security",
        "access",
        "Sign-in enabled",
        "The kill switch over all sign-in. Off locks everyone out, operators included.",
    ),
    "self_serve_signup_enabled": _m(
        "security",
        "access",
        "Self-serve sign-up",
        "Whether new clients can sign themselves up.",
    ),
    # ---- infrastructure --------------------------------------------------------------
    "db_pool_size": _m(
        "infrastructure",
        "database",
        "Database connection pool size",
        "Connections each process keeps open.",
        details="Read from the environment at start-up only.",
    ),
    "worker_max_jobs": _m(
        "infrastructure",
        "database",
        "Background jobs at once",
        "Jobs the background worker runs at once.",
        details="Kept below its connection pool. Read from the environment at start-up only.",
    ),
    "db_statement_timeout_ms": _m(
        "infrastructure",
        "database",
        "Database statement timeout",
        "How long one query may run before it is cancelled.",
    ),
    "object_store_endpoint": _m(
        "infrastructure",
        "storage",
        "Object storage URL",
        "The S3-compatible storage endpoint the platform writes files to.",
    ),
    "object_store_bucket": _m(
        "infrastructure",
        "storage",
        "Storage bucket",
        "The bucket the platform writes files to.",
    ),
    "copilot_upload_bucket": _m(
        "infrastructure",
        "storage",
        "Pip uploads bucket",
        "The private bucket for files people attach to Pip. Unset turns attachments off.",
    ),
    "copilot_upload_access_key_id": _m(
        "infrastructure",
        "storage",
        "Pip uploads access key ID",
        "ID of the R2 token for the Pip uploads bucket.",
        details="The token is scoped to that bucket only. Its secret is set under credentials.",
    ),
    # ---- observability ---------------------------------------------------------------
    "otel_exporter_otlp_endpoint": _m(
        "observability",
        "tracing",
        "OpenTelemetry collector URL",
        "Base URL of the OTLP/HTTP collector. Unset means no tracing at all.",
    ),
    "otel_traces_sample_ratio": _m(
        "observability",
        "tracing",
        "Trace sampling ratio",
        "Share of traces kept, from 0 to 1.",
        details="A sampled call is traced end to end.",
    ),
    "release_version": _m(
        "observability",
        "monitoring",
        "Release name",
        "Stamped on every error report and trace so it names the deploy.",
    ),
    "tls_origin_address": _m(
        "observability",
        "monitoring",
        "TLS origin to monitor",
        "host:port of the origin server whose certificate expiry is checked daily.",
    ),
}

# ---- how each setting is edited -------------------------------------------------------
#
# `ops/config_controls.py` derives every setting's control from its `Settings` field: a
# `bool` is a switch, a `Literal` a choice, bounds become a number's min and max, a pattern
# becomes the format a text box checks. What follows is ONLY what the annotation cannot
# say: the human words for an option, a unit, a value that names something which exists
# elsewhere (a rented number, a voice, a client), and which settings are dangerous
# enough to need a typed confirmation. The server's validation is unchanged by any of it.


@dataclass(frozen=True, slots=True)
class OptionLabel:
    value: str
    label: str
    #: One short line under the option, or None.
    hint: str | None = None


@dataclass(frozen=True, slots=True)
class ControlHint:
    #: Overrides the derived kind (see `config_controls.CONTROL_KINDS`).
    kind: str | None = None
    #: The unit a number is counted in, in words: "seconds", "calls", "per minute".
    unit: str | None = None
    #: For a `Literal` field: labels for (a subset of) its members. For a plain string
    #: field whose code reads only a few values: THE choices, which the console offers in
    #: place of a text box. Either way every value must be one the code acts on, which
    #: `tests/ops_config_controls_test.py` checks against each reader's own constant.
    options: tuple[OptionLabel, ...] = ()
    #: Where the choices come from when they exist outside this file: an id the console
    #: maps to a live read (`ENTITY_SOURCES`).
    source: str | None = None
    #: The value is a comma-separated list of choices rather than one.
    multiple: bool = False
    placeholder: str | None = None
    #: One line under the input saying what a valid value looks like.
    help: str | None = None


#: The live reads an entity picker can be fed from, by id, and what each lists.
ENTITY_SOURCES: Final[dict[str, str]] = {
    "trial_numbers": "numbers our own account on the engine in use holds that no client has",
    "tenants": "client accounts on this platform",
    "client_voices": "voices the admin added and enabled for clients",
}

_PROVIDER_ONLY_LOCAL = "For development only; refused outside a local machine."

_RUPEES_OR_DOLLARS: Final = ControlHint(
    options=(OptionLabel("INR", "Rupees"), OptionLabel("USD", "US dollars"))
)

CONTROL_HINTS: Final[dict[str, ControlHint]] = {
    # ---- choices among things that exist elsewhere ----------------------------------
    "trial_caller_number": ControlHint(kind="entity_picker", source="trial_numbers"),
    "forwarding_test_second_number": ControlHint(kind="entity_picker", source="trial_numbers"),
    "retrieval_shadow_tenant_ids": ControlHint(
        kind="entity_picker", source="tenants", multiple=True
    ),
    "warm_hand_over_tenant_ids": ControlHint(kind="entity_picker", source="tenants", multiple=True),
    "gnani_test_tenant_ids": ControlHint(kind="entity_picker", source="tenants", multiple=True),
    "default_agent_voice_id": ControlHint(kind="entity_picker", source="client_voices"),
    "default_agent_name": ControlHint(placeholder="Anjali"),
    # Options filled from `healer/playbooks.PLAYBOOKS` by `config_controls`.
    "healer_paused_playbooks": ControlHint(kind="multi_select", multiple=True),
    "staged_agent_languages_enabled": ControlHint(kind="multi_select", multiple=True),
    # Options filled from `agents/languages` by `config_controls`.
    "default_agent_language": ControlHint(kind="select"),
    "staged_language_test_tenant_ids": ControlHint(
        kind="entity_picker", source="tenants", multiple=True
    ),
    # ---- labelled closed choices ----------------------------------------------------
    "engine": ControlHint(
        options=(
            OptionLabel("bolna", "Bolna", "Hosts the call, on our own speech and model keys."),
            OptionLabel(
                "pipecat",
                "Our own call loop",
                "Our own program runs the call, on a phone carrier and our own keys.",
            ),
            OptionLabel("fake", "Test engine", "Places no real calls."),
        )
    ),
    "own_stack_clear_tts_model": ControlHint(
        kind="select",
        options=(
            OptionLabel("bulbul:v4-flash", "Bulbul v4 Flash", "Starts speaking sooner."),
            OptionLabel("bulbul:v3", "Bulbul v3", "Costs half as much again."),
        ),
    ),
    "bolna_telephony_provider": ControlHint(
        options=(
            OptionLabel("plivo", "Plivo"),
            OptionLabel("exotel", "Exotel"),
            OptionLabel("trunk", "SIP trunk", "A line of our own, connected in Bolna's console."),
        )
    ),
    "voice_worker_runs_on": ControlHint(
        options=(
            OptionLabel("own_server", "Our own server"),
            OptionLabel(
                "pipecat_cloud", "Pipecat Cloud", "Needs its private key in Credentials and keys."
            ),
        )
    ),
    "carrier": ControlHint(
        options=(
            OptionLabel("plivo", "Plivo"),
            OptionLabel("exotel", "Exotel", "Needs a flow made by hand in Exotel's console."),
        )
    ),
    "retrieval_provider": ControlHint(
        options=(
            OptionLabel("compiled-facts", "Compiled facts only", "No search store."),
            OptionLabel("pgvector", "Postgres search", "Searches in our own database."),
            OptionLabel("supermemory", "Supermemory", "A self-hosted Supermemory."),
        )
    ),
    "retrieval_shadow_arm": ControlHint(
        options=(
            OptionLabel("off", "Off"),
            OptionLabel("pgvector", "Postgres search"),
            OptionLabel("supermemory", "Supermemory"),
        )
    ),
    "razorpay_mode": ControlHint(
        options=(
            OptionLabel("test", "Test", "Test keys; no real money moves."),
            OptionLabel("live", "Live", "Real payments."),
        )
    ),
    "kyc_verification_environment": ControlHint(
        options=(
            OptionLabel("production", "Production", "Real verifications."),
            OptionLabel("sandbox", "Sandbox", "Only with a test account."),
        )
    ),
    # ---- free-text fields the code reads as a closed set ----------------------------
    "email_provider": ControlHint(
        kind="select",
        options=(
            OptionLabel("resend", "Resend"),
            OptionLabel("smtp", "SMTP server", "Uses the SMTP settings below."),
        ),
    ),
    "payment_provider": ControlHint(kind="select", options=(OptionLabel("razorpay", "Razorpay"),)),
    "number_provider": ControlHint(
        kind="select",
        options=(
            OptionLabel("plivo", "Plivo"),
            OptionLabel("exotel", "Exotel"),
        ),
    ),
    "whatsapp_provider": ControlHint(
        kind="select",
        options=(
            OptionLabel("meta_cloud_api", "Meta WhatsApp Cloud API"),
            OptionLabel("console", "Console log", _PROVIDER_ONLY_LOCAL),
        ),
    ),
    "google_sheets_provider": ControlHint(
        kind="select",
        options=(
            OptionLabel("client_account", "Each client's own Google account"),
            OptionLabel("console", "Console log", _PROVIDER_ONLY_LOCAL),
        ),
    ),
    "meta_lead_retriever": ControlHint(
        kind="select",
        options=(
            OptionLabel("graph", "Meta Graph API"),
            OptionLabel("recorded", "Recorded examples", _PROVIDER_ONLY_LOCAL),
        ),
    ),
    "kyc_verification_provider": ControlHint(
        kind="select", options=(OptionLabel("cashfree", "Cashfree DigiLocker"),)
    ),
    # ---- units ----------------------------------------------------------------------
    "self_serve_inr_per_min": ControlHint(unit="per minute"),
    "platform_fee_inr": ControlHint(unit="per month"),
    "partner_referral_reward_inr": ControlHint(unit="per referral"),
    "extra_call_line_inr_per_month": ControlHint(unit="per month"),
    "ai_overage_block_inr": ControlHint(unit="per block"),
    "usd_inr_rate": ControlHint(unit="per US dollar"),
    "trial_call_max_seconds": ControlHint(kind="duration", unit="seconds"),
    "db_statement_timeout_ms": ControlHint(kind="duration", unit="milliseconds"),
    "maintenance_notice_lead_hours": ControlHint(unit="hours"),
    "campaign_consent_max_age_days": ControlHint(unit="days", help="0 turns the check off."),
    "engine_recording_keep_days": ControlHint(unit="days"),
    "rate_floor_assumed_prompt_chars": ControlHint(unit="characters"),
    "pe_verification_max_age_days": ControlHint(unit="days", help="0 turns the check off."),
    "ucc_proof_warn_hours": ControlHint(unit="hours", help="4 to 96."),
    "ucc_complainants_alarm": ControlHint(unit="people", help="1 to 5."),
    "a2p_declaration_enforced_from": ControlHint(kind="date", help="A day in IST."),
    "self_serve_trial_days": ControlHint(unit="days"),
    "self_serve_trial_free_minutes": ControlHint(unit="minutes"),
    "credit_pack_expiry_months": ControlHint(unit="months"),
    "wallet_topup_min_inr": ControlHint(unit="rupees"),
    "wallet_topup_max_inr": ControlHint(unit="rupees"),
    "wallet_low_balance_default_inr": ControlHint(unit="rupees"),
    "qa_sample_percent": ControlHint(unit="percent", help="1 to 100."),
    "agent_call_cap_default_seconds": ControlHint(
        kind="duration", unit="seconds", help="60 to 3,600."
    ),
    "call_turn_silence_ms": ControlHint(kind="duration", unit="milliseconds", help="200 to 3,000."),
    "call_nudge_count": ControlHint(unit="times", help="1 to 5."),
    "call_end_after_silence_seconds": ControlHint(
        kind="duration", unit="seconds", help="5 to 180."
    ),
    "call_reask_after_ms": ControlHint(
        kind="duration", unit="milliseconds", help="Whole tenths, 1,500 to 10,000."
    ),
    "razorpay_reconciliation_days": ControlHint(unit="days"),
    "invoice_issue_delay_days": ControlHint(unit="days"),
    "webhook_refusals_alarm_count": ControlHint(unit="reports"),
    "webhook_silence_alarm_hours": ControlHint(unit="hours"),
    "trial_daily_call_cap": ControlHint(unit="calls a day"),
    "person_daily_call_cap": ControlHint(unit="calls in 24 hours"),
    "api_daily_calls_trial": ControlHint(unit="calls a day"),
    "api_daily_calls_paid": ControlHint(unit="calls a day"),
    "trial_studio_minutes": ControlHint(unit="minutes"),
    "callback_offer_round_minutes": ControlHint(unit="minutes", help="1 to 60."),
    "call_mistake_fix_max_attempts": ControlHint(unit="fixes"),
    "call_mistake_fix_wait_minutes": ControlHint(unit="minutes"),
    "call_mistake_fix_max_waits": ControlHint(unit="looks"),
    "speech_heal_min_calls": ControlHint(unit="calls", help="1 to 50."),
    "speech_heal_watch_calls": ControlHint(unit="calls", help="2 to 100."),
    "speech_heal_fixed_max_calls": ControlHint(unit="calls", help="0 to 50."),
    "speech_heal_worse_per_100_calls": ControlHint(unit="per 100 calls", help="0 to 1,000."),
    "speech_heal_block_max_chars": ControlHint(unit="characters", help="200 to 1,500."),
    "caller_memory_calls_recalled": ControlHint(unit="calls", help="1 to 10."),
    "speech_heal_calls_read": ControlHint(unit="calls", help="2 to 100."),
    "call_mistake_enough_calls": ControlHint(unit="calls", help="1 to 1,000."),
    "call_mistake_item_min_calls": ControlHint(unit="calls", help="1 to 100."),
    "call_mistakes_shown": ControlHint(unit="mistakes", help="1 to 10."),
    "campaign_script_repair_rounds": ControlHint(unit="rounds"),
    "script_outline_repair_rounds": ControlHint(unit="rounds", help="1 to 5."),
    "copilot_number_check_retries": ControlHint(unit="times", help="0 to 3."),
    "copilot_number_check_floor": ControlHint(help="1 to 1,000."),
    "weekly_summary_repairs": ControlHint(unit="times", help="0 to 3."),
    "business_copy_change_settle_seconds": ControlHint(
        kind="duration", unit="seconds", help="30 to 3,600."
    ),
    "healer_voice_probe_max_chars": ControlHint(unit="characters"),
    "healer_voice_probe_minutes": ControlHint(unit="minutes"),
    "healer_voice_restore_probes": ControlHint(unit="probes"),
    "healer_voice_clear_recovery_minutes": ControlHint(unit="minutes"),
    "healer_voice_watch_minutes": ControlHint(unit="minutes"),
    "healer_voice_switch_window_minutes": ControlHint(unit="minutes"),
    "healer_voice_breaker_agents": ControlHint(unit="agents"),
    "healer_voice_breaker_minutes": ControlHint(unit="minutes"),
    "healer_voice_candidates": ControlHint(unit="voices"),
    "healer_page_repeat_minutes": ControlHint(unit="minutes"),
    "healer_page_spread_agents": ControlHint(unit="agents"),
    "healer_silent_call_seconds": ControlHint(unit="seconds"),
    "healer_dead_air_seconds": ControlHint(unit="seconds"),
    "healer_dead_air_count": ControlHint(unit="silences"),
    "healer_repeat_call_minutes": ControlHint(unit="minutes"),
    "healer_repeat_call_count": ControlHint(unit="calls"),
    "healer_repeat_call_window_minutes": ControlHint(unit="minutes"),
    "healer_domain_agents": ControlHint(unit="agents"),
    "healer_domain_window_minutes": ControlHint(unit="minutes"),
    "healer_slo_target_permille": ControlHint(unit="thousandths"),
    "healer_slo_fast_burn_tenths": ControlHint(unit="tenths"),
    "healer_slo_fast_long_minutes": ControlHint(unit="minutes"),
    "healer_slo_fast_short_minutes": ControlHint(unit="minutes"),
    "healer_slo_slow_burn_tenths": ControlHint(unit="tenths"),
    "healer_slo_slow_long_minutes": ControlHint(unit="minutes"),
    "healer_slo_slow_short_minutes": ControlHint(unit="minutes"),
    "healer_slo_min_calls": ControlHint(unit="calls"),
    "healer_new_playbook_shadow_days": ControlHint(unit="days"),
    "healer_action_breaker_count": ControlHint(unit="actions"),
    "healer_action_breaker_minutes": ControlHint(unit="minutes"),
    "healer_publish_watch_calls": ControlHint(unit="calls"),
    "healer_publish_watch_hours": ControlHint(unit="hours"),
    "healer_publish_watch_drop_points": ControlHint(unit="points"),
    "healer_summary_hours": ControlHint(unit="hours"),
    "healer_overdue_hours": ControlHint(unit="hours", help="1 to 720."),
    "healer_waiting_recheck_minutes": ControlHint(unit="minutes", help="15 to 10,080."),
    "paid_test_daily_call_cap": ControlHint(unit="calls a day"),
    "own_number_test_max_seconds": ControlHint(kind="duration", unit="seconds"),
    "forwarding_test_daily_cap": ControlHint(unit="tests a day"),
    "whatsapp_message_inr": ControlHint(unit="rupees"),
    "bolna_max_concurrent_calls": ControlHint(unit="calls at once"),
    "bolna_low_wallet_usd": ControlHint(unit="dollars"),
    "pipecat_max_concurrent_calls": ControlHint(unit="calls at once"),
    "plivo_balance_currency": _RUPEES_OR_DOLLARS,
    "plivo_rent_currency": _RUPEES_OR_DOLLARS,
    "plivo_charge_currency": _RUPEES_OR_DOLLARS,
    "plivo_inr_per_usd": ControlHint(unit="rupees per dollar"),
    "plivo_balance_warning": ControlHint(unit="rupees"),
    "plivo_balance_critical": ControlHint(unit="rupees"),
    "carrier_charge_tolerance_pct": ControlHint(unit="percent"),
    "provider_count_tolerance_pct": ControlHint(unit="percent"),
    "own_loop_places_per_business_pct": ControlHint(unit="percent"),
    "hand_over_max_minutes": ControlHint(unit="minutes"),
    "hand_over_tries": ControlHint(unit="per call"),
    "own_loop_reconnects": ControlHint(unit="per call", help="0 to 3."),
    "own_loop_ring_seconds": ControlHint(kind="duration", unit="seconds", help="15 to 60."),
    "own_loop_wake_wait_seconds": ControlHint(
        kind="duration", unit="seconds", help="0 to 45. 0 never waits."
    ),
    "plivo_calls_per_second": ControlHint(unit="calls a second", help="1 to 100."),
    "plivo_lookup_keep_days": ControlHint(unit="days", help="7 to 730."),
    "plivo_price_list_currency": _RUPEES_OR_DOLLARS,
    "plivo_price_drift_pct": ControlHint(unit="percent", help="1 to 100."),
    "hand_over_ring_seconds": ControlHint(kind="duration", unit="seconds", help="10 to 60."),
    "warm_hand_over_accept_seconds": ControlHint(kind="duration", unit="seconds", help="10 to 90."),
    "own_loop_opening_wait_ms": ControlHint(
        kind="duration", unit="milliseconds", help="500 to 10,000."
    ),
    "own_loop_goodbye_wait_ms": ControlHint(
        kind="duration", unit="milliseconds", help="500 to 10,000."
    ),
    "own_loop_nudge_answer_ms": ControlHint(
        kind="duration", unit="milliseconds", help="1,000 to 20,000."
    ),
    "own_loop_wrap_up_seconds": ControlHint(kind="duration", unit="seconds", help="10 to 120."),
    "stopped_agent_call_seconds": ControlHint(kind="duration", unit="seconds", help="30 to 300."),
    "stopped_agent_silence_seconds": ControlHint(kind="duration", unit="seconds", help="3 to 30."),
    "plivo_orphan_grace_minutes": ControlHint(unit="minutes", help="5 to 120."),
    "plivo_queued_max_minutes": ControlHint(unit="minutes", help="1 to 14."),
    "hot_facts_max_chars": ControlHint(unit="letters", help="0 to 12,000."),
    "in_call_knowledge_passages": ControlHint(unit="passages", help="1 to 10."),
    "in_call_knowledge_chars": ControlHint(unit="letters", help="500 to 8,000."),
    "own_loop_turn_detection": ControlHint(
        options=(
            OptionLabel("timer", "Silence", "The pause set in Call handling ends the turn."),
            OptionLabel("ear", "Ear", "It waits when the words are not a whole turn."),
            OptionLabel(
                "timer_v2",
                "Silence + check",
                "As Ear, and the agent's own model is asked when the words cannot say. Each check "
                "is a small charge.",
            ),
        )
    ),
    "own_loop_unfinished_wait_ms": ControlHint(
        kind="duration", unit="milliseconds", help="0 to 5,000. 0 does not wait."
    ),
    "own_loop_number_wait_ms": ControlHint(
        kind="duration", unit="milliseconds", help="0 to 8,000. 0 does not wait."
    ),
    "own_loop_noise_wait_ms": ControlHint(
        kind="duration", unit="milliseconds", help="500 to 10,000."
    ),
    "own_loop_ask_after_quiet_ms": ControlHint(
        kind="duration",
        unit="milliseconds",
        help="0 to 1,000. 0 is off. Costs more model use the lower it is.",
    ),
    "own_loop_speech_threshold_percent": ControlHint(unit="percent", help="5 to 95."),
    "own_loop_min_speech_ms": ControlHint(
        kind="duration", unit="milliseconds", help="50 to 1,000."
    ),
    "own_loop_voicemail_quiet_ms": ControlHint(
        kind="duration", unit="milliseconds", help="300 to 5,000."
    ),
    "own_loop_voicemail_message_wait_ms": ControlHint(
        kind="duration", unit="milliseconds", help="500 to 10,000."
    ),
    "own_loop_keypad_wait_ms": ControlHint(
        kind="duration", unit="milliseconds", help="500 to 10,000."
    ),
    "own_loop_speculation_timeout_ms": ControlHint(
        kind="duration", unit="milliseconds", help="500 to 30,000."
    ),
    "own_loop_ask_again_limit_ms": ControlHint(
        kind="duration", unit="milliseconds", help="500 to 6,000."
    ),
    "own_loop_ask_again_filler_ms": ControlHint(
        kind="duration", unit="milliseconds", help="200 to 5,000."
    ),
    "own_loop_second_request_ms": ControlHint(
        kind="duration", unit="milliseconds", help="0 to 2,900. 0 is off."
    ),
    "own_loop_second_request_share_pct": ControlHint(unit="percent", help="0 to 100."),
    "own_loop_lookup_filler_ms": ControlHint(
        kind="duration", unit="milliseconds", help="1,000 to 10,000."
    ),
    "own_loop_idle_seconds": ControlHint(
        kind="duration", unit="seconds", help="0 to 7,200. 0 never."
    ),
    "own_loop_stall_seconds": ControlHint(
        kind="duration", unit="seconds", help="0 to 600. 0 never."
    ),
    "call_reply_length": ControlHint(unit="tokens"),
    "call_interrupt_words": ControlHint(unit="words"),
    "call_temperature_tenths": ControlHint(unit="tenths", help="3 is 0.3."),
    "call_thinking_delay_ms": ControlHint(
        kind="duration", unit="milliseconds", help="200 to 5,000."
    ),
    "call_thinking_repeat_ms": ControlHint(
        kind="duration", unit="milliseconds", help="1,000 to 10,000."
    ),
    "follow_up_max_days": ControlHint(unit="days", help="1 to 400."),
    "campaign_whatsapp_follow_up_wait_minutes": ControlHint(
        kind="duration", unit="minutes", help="0 to 1,440 (a day)."
    ),
    "campaign_max_concurrency": ControlHint(unit="calls at once", help="1 to 20."),
    "campaign_max_retry_attempts": ControlHint(unit="tries", help="1 to 10."),
    "campaign_retry_gap_max_minutes": ControlHint(
        kind="duration", unit="minutes", help="15 to 10,080 (a week)."
    ),
    "call_opening_wait_ms": ControlHint(
        kind="duration",
        unit="milliseconds",
        help="Whole tenths, 500 to 10,000. Unset, the engine's own wait applies.",
    ),
    "call_nudge_after_seconds": ControlHint(kind="duration", unit="seconds", help="10 to 180."),
    "reply_time_typical_target_ms": ControlHint(kind="duration", unit="milliseconds"),
    "reply_time_slow_target_ms": ControlHint(kind="duration", unit="milliseconds"),
    "carrier_concurrency": ControlHint(unit="calls at once"),
    "inbound_reserved_lines": ControlHint(
        unit="lines", help="Leave unset to use the automatic share."
    ),
    "copilot_daily_message_cap": ControlHint(unit="questions a day"),
    "copilot_daily_ktok_cap": ControlHint(unit="thousand tokens a day"),
    "pip_notes_daily_cap": ControlHint(unit="notes a day"),
    "pip_notes_hot_lead_hours": ControlHint(unit="hours"),
    "pip_notes_runway_days": ControlHint(unit="days"),
    "pip_notes_gap_repeat_calls": ControlHint(unit="calls"),
    "pip_notes_good_week_percent": ControlHint(unit="percent"),
    "auto_recharge_max_failures": ControlHint(unit="failures in a row"),
    "number_hold_after_negative_days": ControlHint(unit="days"),
    "db_pool_size": ControlHint(unit="connections"),
    "worker_max_jobs": ControlHint(unit="jobs"),
    # ---- formats --------------------------------------------------------------------
    "engine_actions_base_url": ControlHint(placeholder="https://api.whybvoice.com"),
    "voice_worker_stream_url": ControlHint(placeholder="wss://ap-south.api.pipecat.daily.co"),
    "voice_worker_service_host": ControlHint(help="name.organisation, as Pipecat Cloud shows it."),
    "voice_worker_standby_url": ControlHint(placeholder="wss://voice.whybvoice.com"),
    "voice_server_disk_percent": ControlHint(unit="percent"),
    "voice_server_steal_percent": ControlHint(unit="percent"),
    "voice_server_certificate_days": ControlHint(unit="days"),
    "pipecat_cloud_env_set": ControlHint(placeholder="whyb-voice-worker-secrets"),
    "bolna_webhook_source_ips": ControlHint(help="Comma separated."),
    "closed_engines": ControlHint(help="Comma separated. Empty: none."),
    "plivo_known_applications": ControlHint(help="Application ids, comma separated."),
    "exotel_api_host": ControlHint(placeholder="api.in.exotel.com"),
    "exotel_flow_id": ControlHint(help="Digits only, from the flow's address in Exotel."),
    "tls_origin_address": ControlHint(placeholder="api.whybvoice.com:443", help="host:port"),
    "google_cloud_project_number": ControlHint(help="Digits only, from the Google Cloud console."),
    "whatsapp_cloud_graph_version": ControlHint(placeholder="v25.0"),
    "whatsapp_template_locale": ControlHint(placeholder="en"),
}

#: Settings whose change can stop calls, move money, lock people out or change what a
#: caller is told, with the sentence the change form shows. These ask the operator to type
#: the new value back; every other setting is confirmed with one click. The server's own
#: step-up check and audit write are the same for both.
HIGH_RISK: Final[dict[str, str]] = {
    "engine": "New calls and publishes go to the engine you choose. Agents already live stay "
    "where they are until the Switch engine screen moves them.",
    "carrier": "New numbers are searched and rented on the carrier you choose. Numbers already "
    "rented keep calling and answering on their own carrier.",
    "bolna_telephony_provider": "Every agent on Bolna is republished onto the carrier you choose.",
    "voice_worker_stream_url": "Calls connect to silence if this address is wrong.",
    "voice_worker_service_host": "Calls connect to silence if this name is wrong.",
    "voice_worker_standby_url": "Calls connect to silence if this address is wrong when they are "
    "moved there. Moving them checks it first.",
    "voice_worker_runs_on": "Calls connect to silence if the loop is not where this says. "
    "Change the address and the name with it.",
    "voice_worker_measure_keys": "On, whoever holds the call loop's secret can read our "
    "provider keys without a call. Turn it off once the measure has run.",
    "bolna_webhook_source_ips": "Call events from an address not listed here are refused.",
    "bolna_trial_line_answers": "Changes what a caller ringing our test numbers back on Bolna "
    "hears. On, every such call is answered and paid for by us.",
    "own_stack_stt_model": "Every agent on our own keys hears callers with the model you name, "
    "from its next call. A wrong name leaves them deaf.",
    "gnani_voices_enabled": "On, clients are offered Gnani's voices. Off, agents on one speak in a "
    "Sarvam voice of the same gender from their next call.",
    "gnani_test_tenant_ids": "Only accounts you own or that agreed: their agents' words go to "
    "Gnani, and clients at large have not been told about it yet.",
    "own_stack_studio_tts_model": "Every Studio agent on our own keys speaks with the model you "
    "name, from its next call. A wrong name leaves them silent.",
    "bolna_backup_stt_model": "Every live agent on Bolna is republished. A wrong name is refused "
    "by Bolna, or leaves calls with no backup when hearing fails.",
    "bolna_backup_llm_model": "Every live agent on Bolna is republished. A wrong name is refused "
    "by Bolna, or leaves calls with no backup when the model fails.",
    "webhook_base_url": "Call events stop arriving if this address is wrong.",
    "engine_actions_base_url": "In-call actions stop working if this address is wrong.",
    "agents_hold_engine_agent": "Off: an agent published for the first time answers only "
    "through its live inbound lines and places calls only through its campaigns.",
    "in_call_model_default": "Changes the model every agent with none of its own answers "
    "calls with on our own model, from its next call.",
    "staged_agent_languages_enabled": "Every client can then give an agent the languages you "
    "choose, and callers hear its notices in them.",
    "self_serve_inr_per_min": "Every client is charged this price.",
    "platform_fee_enabled": "Decides whether every client is asked for a monthly fee.",
    "platform_fee_inr": "Every client is asked for this amount each month while the fee is on.",
    "ai_overage_block_inr": "Every client who buys extra AI help pays this amount.",
    "partner_referral_reward_inr": "Every partner whose referred account first pays is credited "
    "this amount, and the public partner page shows it.",
    "extra_call_line_inr_per_month": "Every client sees this price for a fifth call at once "
    "and more.",
    "usd_inr_rate": "Used only if no rate was ever published, or with the override on.",
    "usd_inr_rate_override": "Every dollar cost converts at your manual rate while this is on.",
    "payment_provider": "Clients pay through the provider you choose.",
    "razorpay_mode": "Live takes real money; test takes none.",
    "campaign_consent_max_age_days": "Decides which contact lists a campaign may call.",
    "campaign_delete_started": "Every client can delete an archived campaign's list of people "
    "for good.",
    "pe_verification_max_age_days": "Decides when a DLT registration must be re-verified.",
    "a2p_declaration_enforced_from": "An earlier date stops every client's calls from "
    "unconfirmed numbers at once.",
    "kyc_verification_environment": "Sandbox verifications are not real identity checks.",
    "healer_enabled": "Off stops every automatic repair.",
    "first_party_auth_enabled": "Off locks everyone out, operators included.",
    "self_serve_signup_enabled": "Decides whether anyone can open an account unaided.",
    "azure_openai_resource": "A resource in another region moves where calls are processed.",
}


#: Words that keep a fixed spelling when a key is humanised. Lower-case key → spelling.
_FIXED_WORDS: Final[dict[str, str]] = {
    "api": "API",
    "url": "URL",
    "urls": "URLs",
    "kek": "KEK",
    "dlt": "DLT",
    "tts": "TTS",
    "stt": "STT",
    "llm": "LLM",
    "id": "ID",
    "ids": "IDs",
    "db": "database",
    "tls": "TLS",
    "otel": "OpenTelemetry",
    "otlp": "OTLP",
    "smtp": "SMTP",
    "gst": "GST",
    "gstin": "GSTIN",
    "sac": "SAC",
    "cps": "CPS",
    "inr": "INR",
    "usd": "USD",
    "kyc": "KYC",
    "pe": "PE",
    "dsn": "DSN",
    "ips": "IPs",
    "oauth": "OAuth",
    "json": "JSON",
}

#: Product names. Pairs rather than entries in `_FIXED_WORDS` because several are engine
#: names, and a dict keyed by them reads to `tests/engine_name_drift_test.py` as a second
#: copy of the engine set, which a spelling table is not.
_BRAND_SPELLINGS: Final[tuple[tuple[str, str], ...]] = (
    ("openai", "OpenAI"),
    ("plivo", "Plivo"),
    ("exotel", "Exotel"),
    ("bolna", "Bolna"),
    ("pipecat", "Pipecat"),
    ("cartesia", "Cartesia"),
    ("sarvam", "Sarvam"),
    ("azure", "Azure"),
    ("redis", "Redis"),
    ("alembic", "Alembic"),
    ("resend", "Resend"),
    ("whatsapp", "WhatsApp"),
)
_FIXED_WORDS.update(_BRAND_SPELLINGS)

#: Words that are always capitalised in a label, whatever position they take.
FIXED_SPELLINGS: Final[frozenset[str]] = frozenset(
    spelling for spelling in _FIXED_WORDS.values() if spelling.lower() != spelling
)


def humanise(key: str) -> str:
    """A plain name for a key with no catalogue entry, acronyms spelled correctly."""
    words = [_FIXED_WORDS.get(word, word) for word in re.split(r"_+", key.strip("_")) if word]
    if not words:
        return key
    first = words[0]
    words[0] = first if first in FIXED_SPELLINGS else first[:1].upper() + first[1:]
    return " ".join(words)


def meta_for(key: str) -> FieldMeta:
    """The catalogue entry for `key`, or an "Other" entry with a humanised label."""
    return FIELD_META.get(
        key,
        FieldMeta(
            OTHER_SECTION,
            "other",
            humanise(key),
            "This release has no description for this setting yet.",
        ),
    )


__all__ = [
    "CONTROL_HINTS",
    "ENTITY_SOURCES",
    "FIELD_META",
    "FIXED_SPELLINGS",
    "HIGH_RISK",
    "OTHER_SECTION",
    "PANEL_DASHBOARD_DATA_USE",
    "PANEL_ENGINE_MINUTE_PRICE",
    "PANEL_FX_RATE",
    "PANEL_MODEL_PRICING",
    "PANEL_NUMBER_PRICE",
    "PANEL_RATE_CARD",
    "PANEL_SERVER_ONLY_KEYS",
    "PANEL_TTS_PLAN_FEE",
    "SECTIONS",
    "ControlHint",
    "EngineScope",
    "FieldMeta",
    "OptionLabel",
    "Section",
    "Subsection",
    "humanise",
    "meta_for",
]
