"""The console's values, in every process, without a restart (PLATFORM-CONFIG §6).

`get_settings()` is read on every request in four processes — api, voice-runtime,
workers and the pilot CLI — and **voice-runtime must not pay a database round trip on
its request path** (hard rule 3: ack under 500ms). So the read path here does no IO at
all: it hands back a dict that is already in memory, and everything that touches
Postgres or Redis happens on a background poll.

## The three layers, cheapest first

    read path      core.settings.get_settings()   in-memory, lru_cached, zero IO
    poll (~3s)     Redis GET of one integer       sub-millisecond, no DB connection
    on a change    Postgres SELECT of ~N rows     once per version bump, per process

This is `core/loadshed.py`'s shape — durable truth in Postgres, Redis as the cheap
shared cache, an in-process memo in front of both — reused rather than reinvented,
because two ways to propagate one global fact is how the two end up disagreeing. What
differs is the trigger: load-shed re-reads on a TTL, and this re-reads on a SENTINEL,
because the config payload is 50 rows rather than two booleans and re-reading it every
15 seconds in every process would be a database poll pretending to be a cache.

## The sentinel, and why the DATABASE bumps it

`platform_config_version` holds one integer. Every process remembers which version its
snapshot was built from; a poll compares. Equal — and that is the overwhelmingly common
case — costs one Redis GET and nothing else.

**The migration bumps it with a TRIGGER on `platform_settings`, not the application.**
An application-side bump is correct exactly as long as every writer remembers, and the
writers are not only ours: PLATFORM-CONFIG's own done-when for this phase is "a value
changed in psql reaches all four processes in <10s", and an operator editing a row at
3am is precisely the writer who will not run our bump. A trigger cannot be forgotten,
cannot be bypassed by a second code path, and makes the version a statement ABOUT the
data rather than a claim beside it.

## The propagation arithmetic (target: under 10 seconds)

* the writer bumps the row (trigger) and, after COMMIT, publishes the new integer to
  Redis — so peers usually see it on their very next poll, ≤ `_POLL_INTERVAL_S`;
* if that publish is lost (Redis down, process died between commit and publish), the
  Redis copy expires after `_SENTINEL_TTL_S` and the next poll reads Postgres;
* worst case is therefore `_SENTINEL_TTL_S + _POLL_INTERVAL_S` = 8s, with the normal
  case at 3s. The margin is deliberate: a target met only on the happy path is not met.

## When the store is unreachable

**The last good snapshot keeps serving, and the process alerts.** A config lookup must
never be able to take the phone system down (§6). Two states are told apart because an
operator's next move differs:

* `degraded` — we had a snapshot and cannot refresh it. The values in force are real
  ones, just possibly stale; the risk is that a change made in the console has not
  landed everywhere.
* `never_loaded` — a COLD START that has never reached the store. There is no "last
  good" to serve, so the process runs on `os.environ` + code defaults.

The second is the one that needed a decision, and the decision is: **serve, loudly.**
The alternative — refuse to boot without the store — would make `platform_settings` a
new single point of failure in front of a phone system that has never needed one, and
would do it for a table that is EMPTY on every deployment today. Env plus code defaults
is exactly the configuration every process ran on before this feature existed, the §4
bootstrap set is env-only regardless, and no security posture depends on a store value
(`ENV_ONLY_KEYS` is what guarantees that). So the failure direction is "the platform
runs as it did last release", which is safe, and it is announced with
`platform_config_never_loaded` rather than discovered.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from decimal import Decimal
from types import UnionType
from typing import TYPE_CHECKING, Any, Literal, Union, get_args, get_origin

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import text
from whyb_shared.config import Settings
from whyb_shared.model_lifecycle import is_shut_down

from apps.api.core.alerting import alert
from apps.api.core.logging import REDACT_KEYS, get_logger
from apps.api.core.redis import get_redis
from apps.api.core.settings import (
    ENV_ONLY_KEYS,
    apply_platform_overrides,
    effective_env,
    env_declares,
    env_fixes,
    env_var_for,
)
from apps.api.db.session import untenanted_session

if TYPE_CHECKING:  # a cycle at runtime, a plain name to the type checker
    from sqlalchemy.ext.asyncio import AsyncSession

    from apps.api.ops.secret_service import ResolvedSecrets

log = get_logger(__name__)

#: How often a process asks whether the config changed. See the arithmetic above.
_POLL_INTERVAL_S = 3.0
#: How long the shared sentinel may live in Redis without anyone re-reading Postgres.
#: It is a BACKSTOP, not the mechanism — the writer publishes through on every change —
#: so its only job is bounding staleness when that publish is lost.
_SENTINEL_TTL_S = 5
_SENTINEL_KEY = "whyb:platform_config_version"

#: The version of a database that has never had a config change. Also what a cold start
#: with no store reports, so `version == 0` reads as "nothing from the store yet".
_UNKNOWN_VERSION = 0


# --- what may be managed from the console -------------------------------------
#
# Derived from the `Settings` model itself. There is deliberately NO hand-kept list of
# managed keys: a second list is exactly the drift this repo keeps finding, and it would
# have to be updated by whoever adds a field — which is the person who does not know
# this file exists.

#: `REDACT_KEYS` entries that are about PII IN A LOG PAYLOAD rather than about a
#: credential in a CONFIG FIELD NAME. Subtracted rather than the whole list being
#: re-typed, so extending `REDACT_KEYS` with a new credential pattern extends this too.
#:
#: Each of these would be a false positive here, and two of them are ones we actively
#: want managed: `alerts_email` (where operator alerts go — an operational value, and
#: the one an incident makes you want to change fastest) and `notifications_from`.
_PII_ONLY_REDACT_KEYS: frozenset[str] = frozenset(
    {
        "phone",
        "e164",
        "recipient",
        "transcript",
        "text",
        "body",
        "extraction",
        "payload",
        "email",
    }
)

#: Field-name fragments that mark a value as a CREDENTIAL, and therefore as something
#: `platform_settings` may never hold in plaintext. Those keys are phase 4's business
#: and live encrypted in `platform_secrets`; a plaintext row for one of them is the
#: exact failure mode §1 rejects the single-table design over.
#:
#: The base is `core/logging.REDACT_KEYS` minus the PII-only entries above — the same
#: patterns that decide what must never reach a log line decide what must never reach
#: this table, because both answer one question ("would disclosing this hurt?"). The
#: four additions are the ones a log line does not care about and a plaintext store must:
#:
#:   dsn          `SENTRY_DSN` embeds a project key in a URL.
#:   credential   the naming a future field is likely to use.
#:   private_key  likewise, and it is the one nobody would forgive.
#:   _json        a signing key in a JSON blob (service-account keys).
#:   heartbeat    `BACKUP_HEARTBEAT_URL` is a credential and says so in its own comment:
#:                anyone holding it can silence the backup alarm by pinging it. It is
#:                named specifically because nothing about its SHAPE gives it away.
#:
#: A false POSITIVE costs a key that must be set in the environment (annoying); a false
#: NEGATIVE puts an API key in a plaintext table (catastrophic). The patterns are broad
#: on purpose, and the asymmetry is the reason.
_SECRET_NAME_FRAGMENTS: tuple[str, ...] = tuple(
    sorted(
        (set(REDACT_KEYS) - _PII_ONLY_REDACT_KEYS)
        # `kek`: the key-encryption keys (`PLATFORM_KEK`, `ENGINE_INTAKE_KEK`) are env-only
        # secrets whose names match no other fragment.
        | {"dsn", "credential", "private_key", "_json", "heartbeat", "kek"}
    )
)

# --- WHEN A CHANGE ACTUALLY TAKES EFFECT --------------------------------------
#
# `applies` is the most dangerous field the console publishes. A key reported `live`
# that is really snapshotted at process start is a lie that costs an outage: an operator
# changes it, sees no error, believes it took, and the platform keeps the old value
# until something unrelated restarts. §8's rule — "a field that silently does nothing is
# worse than no field" — applies with more force to a field that silently does nothing
# *for six hours*.
#
# WHY IT IS A TABLE AND NOT A DERIVATION. It is a fact about WHERE a value is read, not
# about what it is, and nothing in the type says whether the reader is `get_settings()`
# at the point of use or a constructor that ran at boot. Every attempt to infer it
# statically has the same failure: it guesses `live` for anything it cannot see through,
# and `live` is the answer that costs the outage. So it is enumerated, per key, with the
# reason — and the enumeration is made unrottable in two ways rather than trusted:
#
#   * `describe()` treats a MISSING entry as `UNCLASSIFIED` and marks the field
#     NOT EDITABLE, so a `Settings` field added tomorrow is never offered as `live` by
#     default. The fail-safe direction is "you cannot edit this yet", never "we assume
#     it works";
#   * `scripts/check_config_applies.py` fails CI on any managed field with no entry, any
#     entry naming a field that is no longer managed, and any entry with no reason.
#
# THE ANSWERS, one per thing an operator must still do after saving:

#: Read through `get_settings()` at the point of use. In force everywhere within one
#: poll interval, no restart.
LIVE = "live"
#: Consumed once, at process start. The value WILL apply after a restart, and does
#: nothing before one.
ON_RESTART = "on_restart"
#: Each live agent carries the value in its vendor-side config, so saving it queues a
#: platform-wide live apply in the same transaction (`agents/live_apply.queue_live_apply`,
#: D-720): every live agent is republished and read back at once, and a call already in
#: progress finishes on the old value. Nobody republishes anything by hand.
LIVE_AGENTS = "live_agents"
#: Saving it is not enough and no republish helps: an operator must do the step the caveat
#: names (re-install a credential in the engine's own store, move the fleet to another
#: engine). The caveat is the instruction.
OPERATOR_STEP = "operator_step"
#: The store can NEVER deliver this value, restart or not — the consumer reads the
#: environment directly, or reads it before the store is reachable. Distinct from
#: `on_restart`, which promises a restart is enough. `editable` is False for these and
#: the write path refuses them by name, because a console that stores a value which can
#: never apply is §8's defect with an extra six-hour delay bolted on.
ENV_ONLY = "env_only"
#: No entry in `FIELD_APPLIES`. Never offered for editing — see above.
UNCLASSIFIED = "unclassified"

APPLIES_VALUES: frozenset[str] = frozenset(
    {LIVE, ON_RESTART, LIVE_AGENTS, OPERATOR_STEP, ENV_ONLY, UNCLASSIFIED}
)


@dataclass(frozen=True, slots=True)
class AppliesRule:
    """One key's answer to "when does changing this actually do anything?".

    `caveat` is `None` only for `LIVE`, where there is nothing left to say. Every other
    classification carries the sentence the console renders beside the field, because a
    caveat in a runbook reaches nobody at the moment they are typing into the box.
    """

    applies: str
    caveat: str | None = None


#: The sentence every `LIVE_AGENTS` caveat ends with: what "now" means for a call.
_NOW = (
    " as soon as it is saved; a call already in progress finishes on the previous value and "
    "the next call, including the next dial of a running campaign, uses the new one."
)

#: EVERY managed key, classified. The guardrail fails if this is not exhaustive.
#:
#: The `LIVE` entries are the ones that were checked rather than assumed: each names a
#: call site that reads `get_settings()` per use. The other three categories are where
#: the audit found the console lying.
FIELD_APPLIES: dict[str, AppliesRule] = {
    # ---- env_only: the store cannot deliver these, and a restart does not help -----
    # The database connection pool is sized when the app first opens a connection, which
    # is BEFORE the console's store can be read (reading the store needs a connection from
    # this very pool). It is built from a bare `Settings()` in db/session.py, which reads
    # the environment only, so a value stored here has no path into it at all.
    "db_pool_size": AppliesRule(
        ENV_ONLY,
        "the database pool is sized from DB_POOL_SIZE in the environment before console "
        "settings are read.",
    ),
    # Read once when `apps.workers.settings` is imported, before the store is loaded, for
    # `db_pool_size`'s reason: arq builds its worker from the class attribute.
    "worker_max_jobs": AppliesRule(
        ENV_ONLY,
        "the worker's job concurrency is read from WORKER_MAX_JOBS in the environment when "
        "the worker starts, before console settings are read.",
    ),
    # ---- on_restart: consumed once, at process start -------------------------------
    # Tracing is initialised once at boot (`init_tracing` returns early when a provider
    # already exists — a second provider would double every span), so the endpoint is read
    # once and held for the life of each process.
    "otel_exporter_otlp_endpoint": AppliesRule(
        ON_RESTART,
        "the tracing exporter is built at startup and held by each server process.",
    ),
    # The trace sampler is fixed when the tracer provider is built at boot, for the same
    # reason as the endpoint above.
    "otel_traces_sample_ratio": AppliesRule(
        ON_RESTART,
        "the trace sampler is built at startup and held by each server process.",
    ),
    # Stamped into the OTel resource, handed to `sentry_sdk.init`, and written to the
    # `service_start` log line at boot; nothing reads it again afterwards.
    "release_version": AppliesRule(
        ON_RESTART,
        "stamped at startup into traces, error reports and the startup log line.",
    ),
    # The typed USD/INR rate and its override switch. Vendor cost is normally converted at
    # the PUBLISHED rate `apps/workers/fx_pull.py` pulls into `fx_rate_observations`; these
    # two decide only the manual rungs of `core/fx.resolve_usd_inr_rate`.
    #
    # Both are read through `core/fx.usd_inr_rate_now` at the point of use, on every
    # conversion, and by `ops/fx_routes.read_fx_rate` per request, so nothing captures
    # either at boot.
    "usd_inr_rate": AppliesRule(LIVE),
    "usd_inr_rate_override": AppliesRule(LIVE),
    # ---- live_agents: carried by each live agent, so saving it updates them all ----
    "webhook_base_url": AppliesRule(
        LIVE_AGENTS,
        "each live agent carries this URL in its engine-side config, so saving it "
        f"updates every live agent{_NOW}",
    ),
    # `get_engine()` sends NEW work to the new engine at once. An agent made on the old one
    # keeps answering there (`engine.engine_for` reads the engine off its handle) until it is
    # made again on the new one.
    # OPERATOR_STEP rather than LIVE_AGENTS: republishing the fleet onto another vendor creates
    # every agent there afresh while each number still answers at the old one, so it is a move
    # somebody runs and watches, not a side effect of a save (runbooks/engine-switch.md).
    "engine": AppliesRule(
        OPERATOR_STEP,
        "each live agent stays on the engine that made it. Move them, and their numbers, from "
        "the Switch engine screen.",
    ),
    # Asked wherever an engine other than the selected one would be reached (`engine.in_reach`).
    "closed_engines": AppliesRule(LIVE),
    "engine_recording_keep_days": AppliesRule(LIVE),
    "rate_floor_assumed_prompt_chars": AppliesRule(LIVE),
    # --- Bolna and our own call loop (D-1097) ---
    # Written into each agent's telephony block at publish.
    "bolna_telephony_provider": AppliesRule(
        LIVE_AGENTS, f"saving it moves every live agent on Bolna onto that carrier{_NOW}"
    ),
    # Read inside each dial's intent transaction and per dispatch tick (`engine/dial_lines`).
    "bolna_max_concurrent_calls": AppliesRule(LIVE),
    "bolna_low_wallet_usd": AppliesRule(LIVE),
    # Saving it queues the line's convergence in the save's transaction, and the job reads the
    # value as committed (`campaigns/platform_line_answer`).
    "bolna_trial_line_answers": AppliesRule(LIVE),
    "pipecat_max_concurrent_calls": AppliesRule(LIVE),
    "own_loop_places_per_business_pct": AppliesRule(LIVE),
    # Read per dial (`engine/pipecat`) and per transfer (voice-runtime's `carrier_routes`).
    "hand_over_max_minutes": AppliesRule(LIVE),
    "hand_over_tries": AppliesRule(LIVE),
    # Read per stream that closes (voice-runtime's `carrier_routes`) and per call opened again
    # (`worker/voice_service`).
    "own_loop_reconnects": AppliesRule(LIVE),
    "own_loop_ring_seconds": AppliesRule(LIVE),
    "own_loop_wake_wait_seconds": AppliesRule(LIVE),
    # Read by each lookup job and by the daily price check (`workers/plivo_reads`).
    "plivo_lookup_on": AppliesRule(LIVE),
    "plivo_lookup_keep_days": AppliesRule(LIVE),
    "plivo_price_list_currency": AppliesRule(LIVE),
    "plivo_rent_currency": AppliesRule(LIVE),
    "plivo_price_drift_pct": AppliesRule(LIVE),
    "hand_over_ring_seconds": AppliesRule(LIVE),
    # Read per hand-over (`worker/voice_service`) and per document (`carrier_routes`).
    "warm_hand_over_tenant_ids": AppliesRule(LIVE),
    "warm_hand_over_accept_key": AppliesRule(LIVE),
    "warm_hand_over_accept_seconds": AppliesRule(LIVE),
    "warm_hand_over_hold_music_url": AppliesRule(LIVE),
    # Sent with each call when it opens (`engine/voice_sessions`).
    "own_loop_opening_wait_ms": AppliesRule(LIVE),
    "own_loop_goodbye_wait_ms": AppliesRule(LIVE),
    "own_loop_nudge_answer_ms": AppliesRule(LIVE),
    "own_loop_wrap_up_seconds": AppliesRule(LIVE),
    "stopped_agent_call_seconds": AppliesRule(LIVE),
    # Read by each filing as it runs (`campaigns/papers_by_itself`).
    "number_papers_auto_send": AppliesRule(LIVE),
    # Read on each sweep (`workers/carrier_reconcile`).
    "plivo_orphan_hang_up": AppliesRule(LIVE),
    "plivo_orphan_grace_minutes": AppliesRule(LIVE),
    "plivo_queued_max_minutes": AppliesRule(LIVE),
    "stopped_agent_silence_seconds": AppliesRule(LIVE),
    # Written into each agent's document at publish (`engine/bolna`).
    "bolna_backup_stt_model": AppliesRule(
        LIVE_AGENTS, f"saving it gives every live agent on Bolna that backup{_NOW}"
    ),
    "bolna_backup_llm_model": AppliesRule(
        LIVE_AGENTS, f"saving it gives every live agent on Bolna that backup{_NOW}"
    ),
    # Read per search (`worker/in_call_knowledge`).
    "in_call_knowledge_passages": AppliesRule(LIVE),
    "in_call_knowledge_chars": AppliesRule(LIVE),
    # Stamped on every agent of our own loop at publish.
    "own_loop_turn_detection": AppliesRule(
        LIVE_AGENTS, f"saving it moves every live agent on our own call loop onto it{_NOW}"
    ),
    # Read when a call's audio arrives (`engine/voice_sessions.build_session`).
    "own_loop_unfinished_wait_ms": AppliesRule(LIVE),
    "own_loop_number_wait_ms": AppliesRule(LIVE),
    "own_loop_noise_wait_ms": AppliesRule(LIVE),
    "own_loop_ask_after_quiet_ms": AppliesRule(LIVE),
    # Read as each call opens, and as an agent is saved.
    "own_loop_opening_ahead": AppliesRule(LIVE),
    "own_loop_speech_threshold_percent": AppliesRule(LIVE),
    "own_loop_min_speech_ms": AppliesRule(LIVE),
    "own_loop_voicemail_hold_opening": AppliesRule(LIVE),
    "own_loop_voicemail_quiet_ms": AppliesRule(LIVE),
    "own_loop_voicemail_message": AppliesRule(LIVE),
    "own_loop_voicemail_message_wait_ms": AppliesRule(LIVE),
    "own_loop_keypad_wait_ms": AppliesRule(LIVE),
    "own_loop_speculation_timeout_ms": AppliesRule(LIVE),
    "own_loop_idle_seconds": AppliesRule(LIVE),
    "own_loop_stall_seconds": AppliesRule(LIVE),
    "own_loop_voice_failover": AppliesRule(LIVE),
    "own_loop_first_sound_ms": AppliesRule(LIVE),
    # Read when a call opens and when a voice is offered (`engine/gnani_voices`).
    "gnani_voices_enabled": AppliesRule(LIVE),
    "gnani_disclosed": AppliesRule(LIVE),
    "gnani_test_tenant_ids": AppliesRule(LIVE),
    "gnani_connection_limit": AppliesRule(LIVE),
    "gnani_connections_spare": AppliesRule(LIVE),
    "own_loop_stop_repeats": AppliesRule(LIVE),
    "own_loop_stop_steps": AppliesRule(LIVE),
    "own_loop_stop_wording": AppliesRule(LIVE),
    "own_loop_stop_guesses": AppliesRule(LIVE),
    "own_loop_ask_again": AppliesRule(LIVE),
    "own_loop_ask_again_limit_ms": AppliesRule(LIVE),
    "own_loop_ask_again_filler_ms": AppliesRule(LIVE),
    "own_loop_second_request_ms": AppliesRule(LIVE),
    "own_loop_second_request_share_pct": AppliesRule(LIVE),
    "own_loop_second_model": AppliesRule(LIVE),
    "own_loop_lookup_filler_ms": AppliesRule(LIVE),
    # `whyb_shared.config.source_addresses`, per delivery in voice-runtime.
    "bolna_webhook_source_ips": AppliesRule(LIVE),
    # `engine/carriers.py` reads these per request, and rebuilds its client when the key changed.
    "carrier": AppliesRule(LIVE),
    "plivo_auth_id": AppliesRule(LIVE),
    "plivo_auth_token": AppliesRule(LIVE),
    # Read per Plivo dial (`engine/dial_pace`).
    "plivo_calls_per_second": AppliesRule(LIVE),
    # Read by each balance reading and each day's charge check (`workers/carrier_balance`,
    # `workers/carrier_charges`) and by the set-up page.
    "plivo_balance_currency": AppliesRule(LIVE),
    "plivo_charge_currency": AppliesRule(LIVE),
    "plivo_inr_per_usd": AppliesRule(LIVE),
    "plivo_balance_warning": AppliesRule(LIVE),
    "plivo_balance_critical": AppliesRule(LIVE),
    "carrier_charge_tolerance_pct": AppliesRule(LIVE),
    "provider_count_tolerance_pct": AppliesRule(LIVE),  # worker/voice_service, per report
    "plivo_known_applications": AppliesRule(LIVE),  # workers/plivo_hygiene, per sweep
    "exotel_account_sid": AppliesRule(LIVE),
    "exotel_api_key": AppliesRule(LIVE),
    "exotel_api_token": AppliesRule(LIVE),
    "exotel_api_host": AppliesRule(LIVE),
    "exotel_flow_id": AppliesRule(LIVE),
    # `engine/carriers.ExotelCarrier.hands_over`, per publish, per dial and per answered call.
    "exotel_flow_transfers": AppliesRule(LIVE),
    # `engine/carriers.stream_address`, per answered call.
    "voice_worker_stream_url": AppliesRule(LIVE),
    "voice_worker_service_host": AppliesRule(LIVE),
    # `whyb_shared.loop_places`, per loop reading and per answered call.
    "voice_worker_standby_url": AppliesRule(LIVE),
    "voice_worker_stand_in": AppliesRule(LIVE),
    # `workers/voice_server_watch`, per look.
    "voice_server_disk_percent": AppliesRule(LIVE),
    "voice_server_steal_percent": AppliesRule(LIVE),
    "voice_server_certificate_days": AppliesRule(LIVE),
    # Read on each request of the delay measure (`worker/voice_measure`).
    "voice_worker_measure_keys": AppliesRule(LIVE),
    # Compared on every request the loop makes (`worker/voice_routes`). The loop holds its own
    # copy in its environment, so a new value here must be put there too.
    "voice_worker_api_token": AppliesRule(
        OPERATOR_STEP,
        "our call loop holds the same secret. On our own server put the new value in the loop's "
        "WORKER_API_TOKEN and restart it, or its calls are refused; on Pipecat Cloud it is put "
        "in the loop's secret set and the loop redeployed for you.",
    ),
    # Read per stream address, loop reading and Pipecat Cloud request
    # (`reliability/call_claims.stream_address`, `engine/loop_health`, `engine/pipecat_cloud`).
    "voice_worker_runs_on": AppliesRule(LIVE),
    "pipecat_cloud_private_key": AppliesRule(LIVE),
    "pipecat_cloud_env_set": AppliesRule(LIVE),
    "bolna_api_key": AppliesRule(LIVE),
    # On Bolna these are written into each agent at publish; our own loop is handed them when a
    # call opens, so there the next call has them.
    "own_stack_stt_model": AppliesRule(
        LIVE_AGENTS, f"saving it moves every live agent on our own keys onto it{_NOW}"
    ),
    "own_stack_studio_tts_model": AppliesRule(
        LIVE_AGENTS, f"saving it moves every live Studio agent on our own keys onto it{_NOW}"
    ),
    # Read as each call starts.
    "caller_memory_calls_recalled": AppliesRule(LIVE),
    # Read by the voice listing and the Clear cost floor.
    "own_stack_clear_tts_model": AppliesRule(LIVE),
    # ---- live: read through get_settings() at the point of use ---------------------
    # The per-statement budget the app's sessions carry. `live`, and checked rather than
    # inherited from `db_pool_size` two lines of settings away, which is `env_only` for a
    # reason that does NOT apply here: the pool is built once, before this store can be
    # read, whereas the timeout is resolved on every session open
    # (`db/session._statement_timeout_ms_value` → `get_settings()`) and installed with
    # `set_config(..., true)` on the transaction that session opens. So the next session
    # after a save carries the new value, with no restart and no pool rebuild.
    "db_statement_timeout_ms": AppliesRule(LIVE),
    "object_store_endpoint": AppliesRule(LIVE),  # workers/storage._client(), per call
    "object_store_bucket": AppliesRule(LIVE),  # workers/storage, per call
    # Pip's uploads (D-781): `workers/storage._upload_client()` rebuilds on any change.
    "copilot_upload_bucket": AppliesRule(LIVE),
    "copilot_upload_access_key_id": AppliesRule(LIVE),
    "copilot_upload_secret_access_key": AppliesRule(LIVE),
    # WHICH email transport this deployment sends through. `live`, and checked rather
    # than assumed: `core/transport.get_transport()` resolves it through
    # `whyb_shared.config.email_transport_reason()` on EVERY send and builds a fresh
    # transport each time — no adapter instance is cached anywhere, unlike `engine`.
    "email_provider": AppliesRule(LIVE),
    "smtp_host": AppliesRule(LIVE),  # core/transport.get_transport(), per send
    "smtp_port": AppliesRule(LIVE),
    "smtp_username": AppliesRule(LIVE),
    "smtp_use_tls": AppliesRule(LIVE),
    "notifications_from": AppliesRule(LIVE),
    "notifications_reply_to": AppliesRule(LIVE),
    # The per-purpose senders (D-933): `email_sender()` reads them inside get_transport().
    "sender_security": AppliesRule(LIVE),
    "sender_billing": AppliesRule(LIVE),
    "sender_alerts": AppliesRule(LIVE),
    "sender_operator": AppliesRule(LIVE),
    "alerts_email": AppliesRule(LIVE),  # core/alerting, per alert
    # HOW FAR AHEAD CLIENTS ARE TOLD ABOUT A MAINTENANCE WINDOW (D-544). `live`, and
    # checked rather than assumed: `workers/maintenance._advance_lead()` calls
    # `get_settings()` on the tick that uses it — every fifteen seconds — so the next tick
    # after a console change reads the new value with no restart.
    #
    # **CHANGING IT NEVER RE-NOTIFIES OR UN-NOTIFIES A WINDOW THAT HAS ALREADY BEEN
    # ANNOUNCED**, which is why there is no caveat here and why `live` is honest rather
    # than merely true. The announcement is a CLAIM on a row (`advance_notice_at`, stamped
    # once by a CAS), not a value recomputed from the setting: shortening the lead cannot
    # retract a mail that has been sent, and lengthening it cannot make an announced window
    # announce again. What the setting decides is exactly one thing — when a window that
    # has NOT yet been announced becomes due.
    "maintenance_notice_lead_hours": AppliesRule(LIVE),
    # workers/tls_expiry reads it inside the daily cron, so the next run uses the new
    # value with no restart.
    "tls_origin_address": AppliesRule(LIVE),
    # workers/push reads both through `get_settings()` on every send (D-1054).
    "vapid_private_key": AppliesRule(LIVE),
    "vapid_subject": AppliesRule(LIVE),
    "whatsapp_enabled": AppliesRule(LIVE),  # workers/whatsapp, per send
    "whatsapp_provider": AppliesRule(LIVE),
    "whatsapp_template_hot_lead": AppliesRule(LIVE),
    "whatsapp_template_locale": AppliesRule(LIVE),
    # The healer reads all six through `get_settings()` on every tick or send (D-701).
    "whatsapp_template_healer_page": AppliesRule(LIVE),
    "whatsapp_template_line_notice": AppliesRule(LIVE),
    "whatsapp_template_owner_digest": AppliesRule(LIVE),
    "whatsapp_template_new_number": AppliesRule(LIVE),
    "whatsapp_template_line_restored": AppliesRule(LIVE),
    "healer_enabled": AppliesRule(LIVE),
    "healer_paused_playbooks": AppliesRule(LIVE),
    "healer_founder_whatsapp": AppliesRule(LIVE),
    # D-985: `workers/mistake_fix` reads all six through `get_settings()` on every step.
    "call_mistake_fix_max_attempts": AppliesRule(LIVE),
    "call_mistake_fix_wait_minutes": AppliesRule(LIVE),
    "call_mistake_fix_max_waits": AppliesRule(LIVE),
    # D-1089: `workers/speech_heal` reads all six through `get_settings()` on every run.
    "speech_heal_min_calls": AppliesRule(LIVE),
    "speech_heal_watch_calls": AppliesRule(LIVE),
    "speech_heal_fixed_max_calls": AppliesRule(LIVE),
    "speech_heal_worse_per_100_calls": AppliesRule(LIVE),
    "speech_heal_block_max_chars": AppliesRule(LIVE),
    "speech_heal_calls_read": AppliesRule(LIVE),
    # Read through `get_settings()` by the Call mistakes board and its hourly watch.
    "call_mistake_enough_calls": AppliesRule(LIVE),
    "call_mistake_item_min_calls": AppliesRule(LIVE),
    # Read through `get_settings()` on every call page and mistakes list.
    "call_mistakes_shown": AppliesRule(LIVE),
    "campaign_script_repair_rounds": AppliesRule(LIVE),
    # D-1086: each read through `get_settings()` where it is used, on every request or run.
    "script_outline_repair_rounds": AppliesRule(LIVE),
    # D-1088: read through `get_settings()` on each call-back tool request.
    "callback_offer_round_minutes": AppliesRule(LIVE),
    "copilot_number_check_retries": AppliesRule(LIVE),
    "copilot_number_check_floor": AppliesRule(LIVE),
    "weekly_summary_repairs": AppliesRule(LIVE),
    "campaign_best_false_chance": AppliesRule(LIVE),
    "business_copy_change_settle_seconds": AppliesRule(
        LIVE, "changes made after the save wait this long; a run already queued keeps its time"
    ),
    # D-987: the voice fallback, paging, call checks, objective, safety and publish watch,
    # each read through `get_settings()` on every healer tick or scored window.
    "healer_voice_probe_max_chars": AppliesRule(LIVE),
    "healer_voice_probe_minutes": AppliesRule(LIVE),
    "healer_voice_restore_probes": AppliesRule(LIVE),
    "healer_voice_clear_recovery_minutes": AppliesRule(LIVE),
    "healer_voice_watch_minutes": AppliesRule(LIVE),
    "healer_voice_switch_window_minutes": AppliesRule(LIVE),
    "healer_voice_breaker_agents": AppliesRule(LIVE),
    "healer_voice_breaker_minutes": AppliesRule(LIVE),
    "healer_voice_candidates": AppliesRule(LIVE),
    "healer_page_repeat_minutes": AppliesRule(LIVE),
    "healer_page_spread_agents": AppliesRule(LIVE),
    "healer_silent_call_seconds": AppliesRule(LIVE),
    "healer_dead_air_seconds": AppliesRule(LIVE),
    "healer_dead_air_count": AppliesRule(LIVE),
    "healer_repeat_call_minutes": AppliesRule(LIVE),
    "healer_repeat_call_count": AppliesRule(LIVE),
    "healer_repeat_call_window_minutes": AppliesRule(LIVE),
    "healer_domain_agents": AppliesRule(LIVE),
    "healer_domain_window_minutes": AppliesRule(LIVE),
    "healer_slo_target_permille": AppliesRule(LIVE),
    "healer_slo_fast_burn_tenths": AppliesRule(LIVE),
    "healer_slo_fast_long_minutes": AppliesRule(LIVE),
    "healer_slo_fast_short_minutes": AppliesRule(LIVE),
    "healer_slo_slow_burn_tenths": AppliesRule(LIVE),
    "healer_slo_slow_long_minutes": AppliesRule(LIVE),
    "healer_slo_slow_short_minutes": AppliesRule(LIVE),
    "healer_slo_min_calls": AppliesRule(LIVE),
    "healer_shadow_playbooks": AppliesRule(LIVE),
    "healer_new_playbook_shadow_days": AppliesRule(LIVE),
    "healer_action_breaker_count": AppliesRule(LIVE),
    "healer_action_breaker_minutes": AppliesRule(LIVE),
    "healer_publish_watch_calls": AppliesRule(LIVE),
    "healer_publish_watch_hours": AppliesRule(LIVE),
    "healer_publish_watch_drop_points": AppliesRule(LIVE),
    "healer_summary_hours": AppliesRule(LIVE),
    "healer_overdue_hours": AppliesRule(LIVE),
    "healer_waiting_recheck_minutes": AppliesRule(LIVE),
    # D-91's Cloud API credentials. `LIVE` was CHECKED, not inherited from the family
    # above, because the classification's whole job is to refuse an assumption: every
    # read goes through `get_settings()` at the point of use — `whatsapp_delivery_status`
    # and `_cloud_api_config` both call it per invocation, `get_whatsapp_transport()` is
    # called inline at the two send sites rather than held anywhere, and
    # `CloudApiWhatsAppTransport` caches nothing (a long-lived system-user token has no
    # refresh flow to cache, unlike the Sheets adapter's hourly mint). So there is no
    # constructed object anywhere that could outlive a change, which is the thing that
    # would have made this `on_restart`.
    #
    # `whatsapp_cloud_access_token` is classified below with the other CREDENTIALS, not
    # here: it seals by name, so it is a `platform_secrets` key rather than a
    # `managed_fields()` one — but `check_config_applies.classified_keys()` is the UNION
    # of both sets, because the Secrets panel makes the same "in force in seconds" promise
    # the config panel does and one question may not have two answers.
    "whatsapp_cloud_phone_number_id": AppliesRule(LIVE),
    "whatsapp_cloud_graph_version": AppliesRule(LIVE),
    "google_sheets_provider": AppliesRule(LIVE),  # workers/sheets_sync, per delivery
    "meta_lead_retriever": AppliesRule(LIVE),  # ingest/meta, per retrieval
    "inbound_reserved_lines": AppliesRule(
        LIVE,
        "read by every dial's line check, and once per dispatch tick for its budget — a "
        "tick that has started keeps the budget it computed, and the next one (≤30s later) "
        "uses the new value",
    ),
    "inbound_reserve_ratio": AppliesRule(
        LIVE, "read with `inbound_reserved_lines`, and only while that is unset"
    ),
    "self_serve_inr_per_min": AppliesRule(LIVE),  # billing/service, per quote
    # Read by the daily fee job when it issues a month's fee, and by the dispatch gate and
    # the client's billing screen per request (D-707). A fee already issued keeps its
    # amount; the next month's is raised at the new one.
    "platform_fee_enabled": AppliesRule(LIVE),
    "platform_fee_inr": AppliesRule(
        LIVE, "a fee already raised keeps its amount; the next month's is raised at the new one"
    ),
    "ai_overage_block_inr": AppliesRule(
        LIVE, "a block already bought keeps its amount; an open screen must reload to buy"
    ),
    # Read when a referred account's first payment is credited to its partner, and by the
    # public partner page (D-1055). A reward already credited keeps its amount.
    "partner_referral_reward_inr": AppliesRule(
        LIVE, "a reward already credited keeps its amount; the next is credited at the new one"
    ),
    # Read per request by the client's Phone number screen (W6.6).
    "extra_call_line_inr_per_month": AppliesRule(LIVE, "an open screen shows it on reload"),
    # Both read through `get_settings()` inside the blocker that uses them, once per
    # launch preview / dispatch tick — so counsel's answer takes effect within one poll
    # interval rather than on the next deploy, which is the whole reason they are config.
    "campaign_consent_max_age_days": AppliesRule(
        LIVE,
        "read once per launch check and once per dispatch tick — a tick already running "
        "keeps the value it read, and the next one (≤30s later) uses the new one",
    ),
    "pe_verification_max_age_days": AppliesRule(LIVE),  # compliance/registration, per check
    # Read by each run of the complaint jobs (`workers/carrier_complaints`).
    "ucc_proof_warn_hours": AppliesRule(LIVE),
    "ucc_complainants_alarm": AppliesRule(LIVE),
    "campaign_delete_started": AppliesRule(LIVE),  # campaigns/archive, per delete
    # Read by every write that is checked against them; what is already saved keeps running.
    "follow_up_max_days": AppliesRule(
        LIVE, "new edits and publishes are held to it; a published Follow-up keeps its own days"
    ),
    "campaign_whatsapp_follow_up_wait_minutes": AppliesRule(
        LIVE, "read when a campaign's WhatsApp follow-up is set up; one already made keeps its wait"
    ),
    "campaign_max_concurrency": AppliesRule(
        LIVE, "new edits are held to it; a campaign already set higher keeps its pace"
    ),
    "campaign_max_retry_attempts": AppliesRule(
        LIVE, "new edits are held to it; a campaign already set higher keeps its tries"
    ),
    "campaign_retry_gap_max_minutes": AppliesRule(
        LIVE, "new edits are held to it; a campaign already set longer keeps its gaps"
    ),
    # Read on every outbound dial and every readiness read (D-941).
    "a2p_declaration_enforced_from": AppliesRule(LIVE),
    "self_serve_signup_enabled": AppliesRule(LIVE),  # tenancy/signup, per request
    # D-170. `authn/routes.py::_require_enabled` reads it per request, so the cutover (and
    # the rollback) takes effect on the next call rather than on the next deploy — which is
    # the property AUTH-MIGRATION §5 step 5 depends on for "flip back" to be a real option.
    "first_party_auth_enabled": AppliesRule(LIVE),
    "payment_provider": AppliesRule(LIVE),  # billing/payments.payment_capability()
    "number_provider": AppliesRule(LIVE),  # campaigns/provisioning, per call
    # Read per request by `campaigns/provisioning.number_provisioning_capability()`;
    # nothing caches it, so an operator who lands the VNO paperwork opens the path
    # without a restart — and one who has to withdraw it closes it just as fast.
    "number_resale_authorization": AppliesRule(LIVE),
    "razorpay_key_id": AppliesRule(LIVE),  # billing/payments, per capability read
    "razorpay_mode": AppliesRule(LIVE),  # billing/payments.payment_capability()
    "auto_recharge_max_failures": AppliesRule(LIVE),  # billing/auto_recharge, per failure
    "number_hold_after_negative_days": AppliesRule(LIVE),  # campaigns/number_holds, per sweep
    "razorpay_reconciliation_days": AppliesRule(LIVE),  # workers, per daily run
    "invoice_issue_delay_days": AppliesRule(LIVE),  # workers/invoices, per daily run
    "gst_supplier_legal_name": AppliesRule(LIVE),  # billing/gst.supplier_identity()
    "gst_supplier_address": AppliesRule(LIVE),
    "gst_supplier_gstin": AppliesRule(LIVE),
    "gst_supply_sac": AppliesRule(LIVE),
    # ---- AZURE OPENAI (D-410). Both LLM surfaces, and NOT all one answer ---------
    #
    # THE ENDPOINT AND THE DEPLOYMENT ARE BAKED INTO EACH PUBLISHED AGENT, which is what
    # makes them `live_agents` rather than `live` and is the distinction this table
    # exists for: saving either republishes every live agent (D-720).
    # `azure_openai_resource` becomes `ModelConfig.llm_base_url` and
    # `azure_openai_deployment` becomes `ModelConfig.llm_model`; both travel into the
    # engine's own agent record at publish time, so an agent that is already live keeps
    # calling the resource it was published against however many times the console is
    # edited. Reporting either `live` would be the outage this file's header describes,
    # on the leg that carries a client's caller's voice.
    # The wrong-region hazard is a data-residency change that no code here can detect:
    # `<resource>.openai.azure.com` names no region (the region is a property of the
    # resource in the Azure portal), so unlike the old Vertex hostname there is nothing in
    # `whyb_shared.engine.AZURE_LOCATION` or the AST for a guard to check against.
    "azure_openai_resource": AppliesRule(
        LIVE_AGENTS,
        "this is each agent's LLM endpoint, so saving it moves every live agent to the new "
        f"resource{_NOW} Pointing it at a resource in a different region silently "
        "moves where calls are "
        "processed, which no automated check here can catch.",
    ),
    "azure_openai_deployment": AppliesRule(
        LIVE_AGENTS,
        f"it is the deployment id each agent calls, so saving it moves every live agent{_NOW}",
    ),
    # LIVE, and it is the ONE of the four that genuinely is: nothing sends this value to
    # anybody. It records which model the deployment was made from, `billing/` reads it
    # per usage event to price the leg, and changing it changes an invoice line within one
    # poll interval. ⚠ It must move WITH `azure_openai_deployment` — pointing this at a
    # model the deployment does not run prices something nobody is calling, which is a
    # wrong invoice rather than an outage and therefore the failure that hides longest.
    "azure_openai_model": AppliesRule(LIVE),
    # WHICH MODEL EVERYBODY RUNS WHEN NOBODY CHOSE — the platform rung, across all three
    # legs. LIVE and genuinely so on the surfaces a person watches: the settings screen
    # resolves it per request, so "the model we run by default" moves within one poll. ⚠ A
    # LIVE AGENT MOVES ON ITS NEXT PUBLISH, not on the poll — `_to_config` resolves this rung
    # at publish time. It is classified LIVE because it only decides what an account inherits — no
    # agent that has ever been
    # published is silently mismatched by it, and the account-default writer re-publishes the
    # agents it moves.
    "platform_llm_model": AppliesRule(LIVE),
    # WHICH MODEL A CLIENT GETS WHEN THEY PICK A TIER (D-680). LIVE because it is read only
    # at the moment a client chooses: the tier is resolved to a model and the MODEL is
    # stored, so no agent and no account moves when this changes — only the next choice.
    "llm_tier_standard_model": AppliesRule(LIVE),
    "llm_tier_plus_model": AppliesRule(LIVE),
    "llm_tier_pro_model": AppliesRule(LIVE),
    # THE ASSISTANT'S MODELS AND ITS FAIR-USE CAP (D-694). LIVE: read per question by
    # `copilot/model_tiers.py` and `copilot/fair_use.py`; nothing is published anywhere.
    "copilot_fast_model": AppliesRule(LIVE),
    "copilot_planning_model": AppliesRule(LIVE),
    "copilot_azure_fallback": AppliesRule(LIVE),
    "copilot_daily_message_cap": AppliesRule(LIVE),
    "copilot_daily_ktok_cap": AppliesRule(LIVE),
    # Pip's notes (D-936): read by the hourly detector run, so a change lands on its next pass.
    "pip_notes_enabled": AppliesRule(LIVE),
    "pip_notes_daily_cap": AppliesRule(LIVE),
    "pip_notes_hot_lead_hours": AppliesRule(LIVE),
    "pip_notes_runway_days": AppliesRule(LIVE),
    "pip_notes_gap_repeat_calls": AppliesRule(LIVE),
    "pip_notes_good_week_percent": AppliesRule(LIVE),
    # Which retrieval store answers a cold lookup (D-502). LIVE because
    # `retrieval/service.get_retriever` is called per request and holds no state — which is
    # what makes this the OFF SWITCH for the store: an operator who sees knowledge search
    # misbehaving sets it back to `compiled-facts` and the next request is served from the
    # compiled block, with no deploy and nothing to unwind. It does not touch the call path
    # under any value.
    "retrieval_provider": AppliesRule(LIVE),
    # WHERE A SELF-HOSTED SUPERMEMORY ANSWERS, and which model it embeds with (TRD §6.3). LIVE for
    # `retrieval_provider`'s own reason and with the
    # same consequence: `get_retriever` is called per request, constructs the adapter fresh
    # and holds no connection, so a corrected URL or a newly attested model is in force on
    # the next question with nothing to restart and nothing to re-publish. Neither touches
    # the call path under any value — the in-call pack is fetched at session start and
    # searched in the worker's own memory.
    "supermemory_base_url": AppliesRule(LIVE),
    "supermemory_embedding_model": AppliesRule(LIVE),
    # The credential, sealed into `platform_secrets` by name. LIVE for the same mechanical
    # reason: `supermemory_t3` reads it out of `get_settings()` each time a retriever is
    # built, and a retriever is built per request — there is no long-lived client holding a
    # stale key. Its own entry rather than a shared one because §8.4 makes it unlike our
    # other vendor keys: on the local build it is ONE auto-generated key addressing every
    # tenant's documents, so rotating it is a whole-store event and an operator should see
    # that said beside the box they are typing into.
    "supermemory_api_key": AppliesRule(LIVE),
    # THE SHADOW READ (TRD §6.3): which store is asked the same
    # question in the dark, and whose questions may be asked. LIVE for `retrieval_provider`'s
    # own mechanical reason — `get_retriever` runs per request and holds no state — and LIVE
    # for a second reason that matters more here: this is the control an operator reaches for
    # when a comparison is costing money or latency they did not expect, and it must stop on
    # the next question rather than on the next deploy. Neither value can change what a
    # client is served: `retrieval/shadow.ShadowReadRetriever` returns the primary arm's own
    # result object and the shadow answer reaches a log line and nothing else.
    "retrieval_shadow_arm": AppliesRule(LIVE),
    "retrieval_shadow_tenant_ids": AppliesRule(LIVE),
    # The model each agent with none of its own answers with, stamped at publish.
    "in_call_model_default": AppliesRule(
        LIVE_AGENTS, f"saving it moves every live agent with no model of its own onto it{_NOW}"
    ),
    # Each agent's `maxReplyTokens` is stamped at publish (D-769), so saving it republishes
    # every live agent; the settings sweep repairs one whose ceiling moved.
    "call_reply_length": AppliesRule(
        LIVE_AGENTS,
        f"saving it moves every live agent with no reply length of its own onto it{_NOW}",
    ),
    # Stamped on every agent at publish (D-901).
    "call_opening_wait_ms": AppliesRule(
        LIVE_AGENTS,
        "saving it moves every live agent that waits for hello and has no wait of its own "
        f"onto it; unset, the engine's own wait applies{_NOW}",
    ),
    "call_acknowledgements": AppliesRule(
        LIVE_AGENTS, f"saving it moves every live agent onto it{_NOW}"
    ),
    # Stamped on every agent at publish (`agents/call_handling.platform_settings`).
    "call_nudge_after_seconds": AppliesRule(
        LIVE_AGENTS,
        f"saving it moves every live agent whose own and account's wait are unset onto it{_NOW}",
    ),
    # WHYB Voice's level of the per-agent and account call settings, stamped at publish
    # (`agents/call_handling.platform_settings`), like the "still there?" wait.
    "call_turn_silence_ms": AppliesRule(
        LIVE_AGENTS,
        f"saving it moves every live agent whose own and account's pause are unset onto it{_NOW}",
    ),
    "call_nudge_count": AppliesRule(
        LIVE_AGENTS,
        f"saving it moves every live agent whose own and account's count are unset onto it{_NOW}",
    ),
    "call_end_after_silence_seconds": AppliesRule(
        LIVE_AGENTS,
        f"saving it moves every live agent whose own and account's hang-up are unset onto it{_NOW}",
    ),
    "call_reask_after_ms": AppliesRule(
        LIVE_AGENTS,
        f"saving it moves every live agent whose own and account's wait are unset onto it{_NOW}",
    ),
    # Stamped at publish as the call cap of every agent with none of its own.
    "agent_call_cap_default_seconds": AppliesRule(
        LIVE_AGENTS,
        f"saving it moves every live agent with no longest call of its own onto it{_NOW}",
    ),
    # Stamped on every agent at publish (D-852).
    "call_early_answers": AppliesRule(
        LIVE_AGENTS, f"saving it moves every live agent onto it{_NOW}"
    ),
    "call_interrupt_words": AppliesRule(
        LIVE_AGENTS, f"saving it moves every live agent onto it{_NOW}"
    ),
    # Stated on every agent at publish (`agents/service._to_config`), like the interrupt words.
    "call_temperature_tenths": AppliesRule(
        LIVE_AGENTS, f"saving it moves every live agent onto it{_NOW}"
    ),
    "call_thinking_delay_ms": AppliesRule(
        LIVE_AGENTS,
        f"saving it moves every live agent whose own and account's wait are unset onto it{_NOW}",
    ),
    "call_thinking_repeat_ms": AppliesRule(
        LIVE_AGENTS, f"saving it moves every live agent onto it{_NOW}"
    ),
    # Read on every load of the Voice response time report (D-770, D-896).
    "reply_time_typical_target_ms": AppliesRule(LIVE),
    "reply_time_slow_target_ms": AppliesRule(LIVE),
    # Read on every load of the admin reply-speed-by-language screen (D-944).
    "public_quality_page_enabled": AppliesRule(LIVE),
    # Each agent's known facts are spliced into its instructions at publish (D-1142), so both
    # republish every live agent. A higher ceiling is filled by the next choice of facts
    # (`apps/workers/hot_facts.py`, nightly or on a knowledge change); a lower one cuts the
    # list at once.
    "hot_facts_enabled": AppliesRule(
        LIVE_AGENTS,
        "saving it republishes every live agent with the business's facts in its instructions "
        f"(on) or every fact looked up during the call (off){_NOW}",
    ),
    "hot_facts_max_chars": AppliesRule(
        LIVE_AGENTS,
        "saving it republishes every live agent; a lower ceiling drops its least asked facts at "
        f"once, a higher one is filled when its facts are next chosen{_NOW}",
    ),
    # Read at each tick of the hourly adoption sweep (D-1019).
    "agent_engine_retirement_sweep": AppliesRule(LIVE),
    # Read by every publish (D-1019); an agent already published is not changed by saving it.
    "agents_hold_engine_agent": AppliesRule(LIVE),
    # Read on every open of the client console's Help menu (W12.3).
    "support_contact_phone": AppliesRule(LIVE),
    "support_contact_hours": AppliesRule(LIVE),
    # The free-trial test-call settings (D-697), read on every trial call.
    "trial_caller_number": AppliesRule(LIVE),
    "trial_daily_call_cap": AppliesRule(LIVE),
    "trial_call_max_seconds": AppliesRule(LIVE),
    "trial_studio_minutes": AppliesRule(LIVE),
    # Read by the dial gate on every outbound call (D-1046).
    "person_daily_call_cap": AppliesRule(LIVE),
    # Read on every call placed with an API key (D-1047).
    "api_daily_calls_trial": AppliesRule(LIVE),
    "api_daily_calls_paid": AppliesRule(LIVE),
    # Read when a new account's first agent is made; existing agents keep their own.
    "default_agent_name": AppliesRule(LIVE),
    "default_agent_voice_id": AppliesRule(LIVE),
    # Read when an agent is made and when a picker is drawn; existing agents keep theirs.
    "default_agent_language": AppliesRule(LIVE),
    # A paying account's test-call limits (D-859, D-904), read on every test call and panel.
    "paid_test_daily_call_cap": AppliesRule(LIVE),
    "own_number_test_max_seconds": AppliesRule(LIVE),
    # Which staged agent languages clients may choose (D-855), read on every request that
    # takes a language and at every publish; nothing already published is republished.
    "staged_agent_languages_enabled": AppliesRule(LIVE),
    "staged_language_test_tenant_ids": AppliesRule(LIVE),
    # The forwarding test (D-746), read on every test and every "save our number" send.
    "forwarding_test_second_number": AppliesRule(LIVE),
    "forwarding_test_daily_cap": AppliesRule(LIVE),
    "whatsapp_message_inr": AppliesRule(LIVE),
    "self_serve_trial_days": AppliesRule(LIVE),  # billing/trials, per new account
    "self_serve_trial_free_minutes": AppliesRule(LIVE),
    # Read when a pack purchase opens its lot (D-840).
    "credit_pack_expiry_months": AppliesRule(LIVE),
    # Read on every top-up, recharge and first-payment check and every top-up form
    # (`billing/topup_band`); a payment already opened keeps its amount.
    "wallet_topup_min_inr": AppliesRule(LIVE),
    "wallet_topup_max_inr": AppliesRule(LIVE),
    # Read on every wallet movement and wallet read (`billing/service.low_balance_line`).
    "wallet_low_balance_default_inr": AppliesRule(LIVE),
    # Read by the weekly QA draw (`quality/sampling`); a week already drawn keeps its sample.
    "qa_sample_percent": AppliesRule(
        LIVE, "the next weekly draw uses it; weeks already drawn keep their sample"
    ),
    # Where an engine's in-call actions call us. Written into each action at publish
    # (`reliability/engine_actions.py`); the drift check repairs a live agent's actions on
    # its next pass, and a republish does it at once.
    "engine_actions_base_url": AppliesRule(
        LIVE_AGENTS,
        "each agent's in-call actions carry this address, so saving it updates every "
        f"live agent{_NOW}",
    ),
    # WHICH SARVAM TRANSCRIBER AGENTS ARE PUBLISHED WITH (D-583). `live_agents` and not
    # `live` for `azure_openai_deployment`'s reason, exactly: `in_call_speech` resolves it at
    # PUBLISH time into the agent object the engine stores, so an agent already live keeps
    # transcribing on the model it was published with however many times this is edited.
    # Saying `live` here would be the outage this file's header describes, on the leg that
    # decides what the caller is heard to have said.
    "sarvam_stt_model": AppliesRule(
        LIVE_AGENTS,
        f"it is the transcriber each agent runs, so saving it moves every live agent{_NOW}",
    ),
    # ---- CREDENTIALS. Same question, higher stakes -------------------------------
    #
    # The Secrets panel implies exactly what the config panel implies — set it and it is
    # in force in seconds — and for some of these that is false. A rotated engine key
    # that never reaches the running adapter presents as "the vendor is rejecting our
    # key", which sends an operator to the vendor's dashboard rather than to a restart.
    # They are classified here, in the SAME table, because there is one question and it
    # should not have two answers in two places.
    #
    # Read per use by the voice adapters (`engine/own_stack`); a rotation reaches Bolna through
    # `workers/bolna_keys`.
    "cartesia_api_key": AppliesRule(LIVE),
    "sarvam_voice_api_key": AppliesRule(LIVE),
    "gnani_api_key": AppliesRule(LIVE),
    # `sentry_sdk.init` runs once at boot (from `init_observability`) with this DSN;
    # nothing reconfigures it afterwards.
    "sentry_dsn": AppliesRule(
        ON_RESTART,
        "error reporting is configured with this DSN at startup.",
    ),
    # Read at the point of use, per call or per request.
    # Read inside every dial's intent transaction (`agents/service.dispatch_call`) and
    # once per dispatch tick for the outbound pool, on an engine with no ceiling of its own.
    "carrier_concurrency": AppliesRule(LIVE),
    "sarvam_api_key": AppliesRule(LIVE),  # workers/extraction.get_extractor(), per job
    # Our Google key. The model picker, the dashboard AI, the in-call leg and document OCR
    # read it per use. Gemini still serves no extraction pass: `GEMINI_EXTRACTION_DEFAULT is False`.
    "gemini_api_key": AppliesRule(LIVE),
    # OpenAI direct (D-456's third declared leg), and the row above's answer for the row
    # above's reason — the in-call leg authenticates from the ENGINE's credential store,
    # not from this process.
    #
    # ⚠ **ITS OLD GROUND WAS FALSE IN THIS TREE, AND THAT IS WORTH MORE THAN THE
    # RECLASSIFICATION.** It justified `live` with "no `openai`-leg model is selectable
    # (`LlmModelSpec` refuses an unverified price), so no adapter is built with it and the
    # engine holds no copy" — but `whyb_shared.engine`'s catalogue carries
    # `gpt-5.4-mini` with `provider="openai"` and **`selectable=True`**. What holds it back
    # is the PRICE ATTESTATION gate, which is a thing an operator opens from the ops
    # console in five minutes, not a property of the code. So the row's own instruction
    # ("the day an `openai`-leg model is switched on, the lane that builds that reader
    # moves this row") named a trigger that fires on a screen nobody would be watching,
    # and the rotation would have been silently stale from that moment.
    #
    # The lesson is hard rule 11's, applied to a classification rather than to a vendor
    # fact: "no model of this provider is selectable" is a claim about a live registry,
    # and a comment that asserts it ages the moment somebody flips a flag. Classify
    # against the SHAPE of the leg (does a copy live somewhere we do not control?), which
    # cannot go stale that way.
    "openai_api_key": AppliesRule(
        OPERATOR_STEP,
        "the model picker and the dashboard AI pick up the new key within seconds, but "
        "the in-call phone leg does not: an OpenAI agent authenticates from the voice "
        "platform's own credential store, so a rotation here does not reach a live call "
        "until the new key is re-installed there. Re-publishing an agent does not do "
        "that — an operator must re-install the credential.",
    ),
    # The Azure OpenAI key (D-410), and the classification is the CONSERVATIVE of the two
    # answers its two surfaces give. The dashboard-AI path reads it through
    # `get_settings()` per request, which is `live`; the in-call leg's copy does not live
    # in this process at all — it is installed into the ENGINE's credential store (by
    # `VoiceEngine.set_llm_credential`), so a rotation here reaches a live phone call only
    # once that install has happened. Publishing an agent does NOT run that install — the
    # platform can only PUSH the credential separately — so republish is not the fix.
    # `live` is the answer that costs an outage (see this file's header), so the row
    # states the weaker of the two truths rather than the flattering one.
    "azure_openai_api_key": AppliesRule(
        OPERATOR_STEP,
        "the dashboard AI picks up the new key on its next request, but the in-call phone "
        "leg does not: the engine keeps its own copy, so a rotation here does not reach a "
        "live call until the new key is re-installed on the engine's credential store. "
        "Re-publishing an agent does not do that — an operator must re-install the "
        "credential.",
    ),
    "audit_chain_secret": AppliesRule(LIVE),  # compliance/audit._active_key(), per write
    "audit_chain_secret_retired": AppliesRule(LIVE),
    "idempotency_scope_secret": AppliesRule(LIVE),
    "impersonation_grant_secret": AppliesRule(LIVE),  # core/impersonation, per mint
    "smtp_password": AppliesRule(LIVE),  # core/transport.get_transport(), per send
    # Read inline by the Resend webhook receiver on every delivery (D-1130).
    "resend_webhook_secret": AppliesRule(LIVE),
    "webhook_refusals_alarm_count": AppliesRule(LIVE),  # workers/webhook_watch, per run
    "webhook_silence_alarm_hours": AppliesRule(LIVE),
    # D-91's Meta token, `live` because nothing caches a WhatsApp transport:
    # `get_whatsapp_transport()` is called inline at both send sites and builds a fresh
    # `CloudApiWhatsAppTransport` per message, and that object holds no token cache of its
    # own — Cloud API issues a long-lived system-user token, so there is no refresh flow
    # to cache (the Sheets adapter mints hourly and caches; this one does not). Checked at
    # the call sites rather than inferred from the neighbours.
    "whatsapp_cloud_access_token": AppliesRule(LIVE),
    "backup_heartbeat_url": AppliesRule(LIVE),
    "meta_page_access_tokens": AppliesRule(LIVE),
    "razorpay_webhook_secret": AppliesRule(LIVE),
    "razorpay_key_secret": AppliesRule(LIVE),
    # All read inline by `kyc_providers.available_provider()` on every start and every
    # webhook — no adapter is cached — so a rotation applies to the next delivery.
    "kyc_verification_provider": AppliesRule(LIVE),
    "kyc_verification_webhook_secret": AppliesRule(LIVE),
    "kyc_verification_client_id": AppliesRule(LIVE),
    "kyc_verification_client_secret": AppliesRule(LIVE),
    "kyc_verification_environment": AppliesRule(LIVE),
    # Google OAuth client for Calendar actions. Read inline by `actions/calendar.py` on
    # each token exchange (no cached client), so a rotation is live on the next connect or
    # refresh.
    "google_oauth_client_id": AppliesRule(LIVE),
    "google_oauth_client_secret": AppliesRule(LIVE),
    "google_oauth_redirect_uri": AppliesRule(LIVE),
    # D-703. Read inline by `authn/google.py` on every sign-in start and finish, and by the
    # Picker config route on every request; nothing caches them.
    "google_signin_redirect_uri": AppliesRule(LIVE),
    "google_picker_api_key": AppliesRule(LIVE),
    "google_cloud_project_number": AppliesRule(LIVE),
    # The CRM OAuth apps (D-700). Read inline by `actions/oauth.py` on every connect and
    # every token refresh; nothing caches a client.
    "zoho_oauth_client_id": AppliesRule(LIVE),
    "zoho_oauth_client_secret": AppliesRule(LIVE),
    "zoho_oauth_redirect_uri": AppliesRule(LIVE),
    "zoho_accounts_url": AppliesRule(LIVE),
    "hubspot_oauth_client_id": AppliesRule(LIVE),
    "hubspot_oauth_client_secret": AppliesRule(LIVE),
    "hubspot_oauth_redirect_uri": AppliesRule(LIVE),
    # WhatsApp Embedded Signup (D-784). Read inline by `whatsapp/signup.py` on every
    # client screen load and every connect, and by the Meta webhook receiver on every
    # delivery; nothing caches them.
    "meta_app_id": AppliesRule(LIVE),
    "meta_app_secret": AppliesRule(LIVE),
    "whatsapp_signup_config_id": AppliesRule(LIVE),
    "whatsapp_webhook_verify_token": AppliesRule(LIVE),
    "whatsapp_onboarding_weekly_limit": AppliesRule(LIVE),
    "whatsapp_coexistence_enabled": AppliesRule(LIVE),
    "whatsapp_reconnect_warning_days": AppliesRule(LIVE),
}

#: The classification a field with no entry gets. Fail-safe by construction.
_UNCLASSIFIED_RULE = AppliesRule(
    UNCLASSIFIED,
    "this build does not record when a change to this key takes effect, so the console "
    "will not offer to change it. Classify it in core/platform_config.FIELD_APPLIES "
    "(scripts/check_config_applies.py fails CI until you do).",
)


def applies_rule(key: str) -> AppliesRule:
    """When a change to this key takes effect, and what the operator must do about it."""
    return FIELD_APPLIES.get(key, _UNCLASSIFIED_RULE)


# --- the per-key concurrency token --------------------------------------------
#
# WHY PER KEY AND NOT THE FLEET SENTINEL. `platform_config_version` already exists and
# is tempting: one integer, already bumped by the trigger, already read by every
# process. It is the wrong granularity for a conditional write, and choosing it would
# make the feature worse than not having it. The console shows 36 fields; two operators
# working on different fields at the same time is the NORMAL case, not the race. With a
# fleet-wide token, operator B's unrelated edit to `alerts_email` invalidates operator
# A's in-flight edit to `usd_inr_rate` — a conflict that is not one. False conflicts are
# not a small cost: they are how people learn to hit retry without reading, which turns
# a 412 back into last-write-wins with extra steps. The token has to be scoped to the
# thing being protected, which is the row.
#
# The token is a strong ETag over the row's `revision`, and `"0"` means "no row". That
# makes CREATE conditional too, with the same header and no second mechanism: two
# operators who both see an unset key both send `If-Match: "0"`, and exactly one wins.
_ETAG_ABSENT = 0


def etag_for(revision: int) -> str:
    """The ETag for a row at this revision. `"0"` is the ETag of an absent row.

    RFC 9110 §8.8.3 shape: an opaque, quoted entity-tag. Opaque is the operative word —
    a caller compares it and sends it back, and nothing outside this module may parse a
    meaning out of it.
    """
    return f'"{revision}"'


def parse_etag(value: str) -> int | None:
    """An `If-Match` value back to a revision, or `None` if it is not one of ours.

    Deliberately strict: no `*`, no weak (`W/`) tags, no comma lists. RFC 9110 permits
    all three, and every one of them would weaken this. `If-Match: *` means "any current
    representation" — for a config write that is exactly the unconditional write this
    exists to refuse. A weak tag is defined as semantic equivalence, which is a claim
    nobody can make about two different values of an FX rate. A list makes "which one
    did I actually overwrite" unanswerable in the audit row.
    """
    token = value.strip()
    if len(token) < 3 or not token.startswith('"') or not token.endswith('"'):
        return None
    digits = token[1:-1]
    return int(digits) if digits.isdigit() else None


#: How a value is rendered and edited in the console. Derived from the annotation, never
#: hand-mapped: a field whose type changes changes its editor with it.
ValueKind = str


@dataclass(frozen=True, slots=True)
class ConfigField:
    """One managed key, as the console needs to see it.

    `source` is the load-bearing field. §4's resolution order puts the environment above
    the store, so a key set in `.env` CANNOT be changed from the console — and a form
    that offered to change it anyway would be "a field that silently does nothing", which
    §8 calls worse than no field. `editable` is computed from it here, once, rather than
    re-derived by the console.
    """

    key: str
    env_var: str
    #: The value in force in THIS process, in its JSON form.
    value: Any
    #: `env` | `db` | `default` — where that value came from.
    source: str
    #: The code default, so the console can say what reverting would restore. `None`
    #: when there is none — read `has_default` to tell that apart from a default that
    #: genuinely IS null, which most optional fields here have.
    default: Any
    #: False for a REQUIRED field (`object_store_endpoint`). Such a field cannot be
    #: reverted — there is nothing to revert to — and in practice is always `env`
    #: sourced, because a process whose environment lacks it cannot construct `Settings`
    #: and therefore cannot boot.
    has_default: bool
    kind: ValueKind
    #: The allowed values, for a `Literal` field (or a union of them). Empty for everything
    #: else. Exactly the set the validator accepts, `null` excluded — see `nullable`.
    options: tuple[str, ...]
    #: Whether `null` ("not set") is a value this field accepts.
    nullable: bool
    editable: bool
    #: `live` | `on_restart` | `live_agents` | `operator_step` | `env_only` | `unclassified`
    #: — when a change to this key actually takes effect. See `FIELD_APPLIES`.
    applies: str
    #: What the operator still has to do after changing it, or `None`. Carries the
    #: reason for every classification except `live`, where there is nothing left to
    #: say. Rendered beside the field, because a caveat in a runbook reaches nobody at
    #: the moment they are typing into the box.
    caveat: str | None
    #: The concurrency token for THIS key: the value a conditional write must send back
    #: in `If-Match`. `"0"` when no row is stored, which is a real state a write can be
    #: conditional on ("I believe nobody has set this") rather than an absence.
    etag: str
    #: Who last set it in the store, and when. Both `None` unless `source == "db"`.
    updated_by: str | None
    updated_at: str | None
    note: str | None


@dataclass(frozen=True, slots=True)
class ConfigSnapshot:
    """What the store contributed, and how much that answer can be trusted."""

    version: int
    overrides: Mapping[str, Any]
    #: `monotonic()` of the last SUCCESSFUL store read; `None` on a cold start that has
    #: never reached it. The two are not the same state — see the module docstring.
    loaded_at: float | None
    #: True when the last refresh attempt failed. `loaded_at is not None and degraded`
    #: is "stale but real"; `loaded_at is None` is "never loaded".
    degraded: bool


_snapshot = ConfigSnapshot(version=_UNKNOWN_VERSION, overrides={}, loaded_at=None, degraded=False)
# One rebuild at a time per process. Not a distributed lock and not trying to be: a
# stampede across processes would be N small SELECTs on a version bump, which is not a
# stampede. What this prevents is the in-process version — the poll loop and a
# write-through refresh arriving together and both rebuilding, which would double the
# work and could install the OLDER of two reads last.
_refresh_lock = asyncio.Lock()
_refresher: asyncio.Task[None] | None = None
#: Does THIS process decrypt the stored credentials on every refresh?
#:
#: Set by `start_config_refresher(with_secrets=...)`, which is the only adoption door
#: this module has. It is a process-wide fact rather than an argument to `refresh`
#: because it is a property of the DEPLOYABLE — api and the worker hold vendor
#: credentials and use them, voice-runtime holds none and calls no vendor — and a
#: per-call argument would let one write-through caller in a process re-open a door its
#: service closed at boot.
#:
#: Default True: every consumer that existed before this flag decrypts, so adopting the
#: poller stays the one line `start_config_refresher`'s docstring promises, and a service
#: that genuinely needs credentials cannot lose them by forgetting a keyword.
_secrets_adopted = True


def snapshot() -> ConfigSnapshot:
    """The current snapshot. Synchronous, zero IO — safe on any request path."""
    return _snapshot


# --- typing a jsonb value back onto a Settings field --------------------------


def managed_fields() -> tuple[str, ...]:
    """Every `Settings` field the console may manage, computed from the model.

    Three exclusions, each structural rather than listed:

    1. **§4's bootstrap set** (`ENV_ONLY_KEYS`) — the keys whose relocation would be a
       security-posture inversion.
    2. **Anything whose NAME says credential** — see `_SECRET_NAME_FRAGMENTS`. These are
       phase 4's business and live encrypted in `platform_secrets`; a plaintext row for
       one of them is the failure mode §1 rejects the single-table design over.
    3. Nothing else. Every remaining field is a candidate, which is what makes ".env goes
       from ~54 keys to 6" a checkable claim rather than an aspiration.
    """
    return tuple(
        name
        for name in Settings.model_fields
        if name not in ENV_ONLY_KEYS and not is_secret_key(name)
    )


def is_secret_key(name: str) -> bool:
    """Does this field's NAME mark it as a credential?

    Substring matching, like the log redactor it borrows from: `cartesia_api_key`,
    `smtp_password` and `meta_page_access_tokens` all have to be caught by a rule nobody
    maintains per field. A false POSITIVE here costs a key that has to be set in the
    environment (annoying); a false NEGATIVE puts an API key in a plaintext table
    (catastrophic). The asymmetry is why the patterns are deliberately broad.
    """
    lowered = name.lower()
    return any(fragment in lowered for fragment in _SECRET_NAME_FRAGMENTS)


def _adapter(field: str) -> TypeAdapter[Any]:
    """A validator for ONE `Settings` field, built from that field's own definition.

    THIS IS THE ANSWER TO "how do you type a jsonb value back onto a Pydantic field
    without a second copy of the field list". `FieldInfo.rebuild_annotation()` returns
    `Annotated[<annotation>, *<constraints>]` — the annotation AND the `Field(ge=…, le=…)`
    metadata, which is the half a bare `TypeAdapter(field.annotation)` would silently
    drop, so `otel_traces_sample_ratio = 5.0` would be stored and then rejected at the
    next boot. That is precisely the failure §7 says must be refused at the boundary.

    Not cached: `TypeAdapter` construction is cheap, this runs on writes and on snapshot
    rebuilds rather than per request, and a cache keyed on a field name would go stale
    against a reloaded model in exactly the tests that matter.

    WHAT THIS DOES NOT COVER, stated because a validator that implies more than it checks
    is worse than none: a cross-field `@model_validator` on `Settings` would not run
    here. There are none today. If one is added, this has to become a whole-model
    validation — and `platform_config_test` pins the field count so that adding one is
    visible.
    """
    return TypeAdapter(Settings.model_fields[field].rebuild_annotation())


def validate_value(field: str, raw: Any) -> Any:
    """Validate a candidate against the `Settings` model and return its JSON form.

    Returns what should be STORED: `dump_python(mode="json")` of the validated value, so
    a `Decimal` lands in `jsonb` as the string `"88.50"` rather than as a JSON double
    that is not 88.50 (hard rule 7). Reading it back through the same adapter recovers
    the `Decimal` exactly.

    Raises `ValidationError` — the caller turns it into problem+json with the field's own
    message, because "engine must be one of fake, bolna" is a sentence an
    operator can act on and "invalid value" is not.
    """
    adapter = _adapter(field)
    return adapter.dump_python(adapter.validate_python(raw), mode="json")


def _typed(field: str, stored: Any) -> Any:
    """A stored JSON value as the Python value `Settings` expects, or `None` if it no
    longer validates (a row written by an older build against a field that has since
    narrowed)."""
    try:
        value = _adapter(field).validate_python(stored)
    except ValidationError:
        return None
    return None if names_a_model_shut_down(value) else value


def names_a_model_shut_down(value: Any) -> bool:
    """A saved model its vendor has turned off since. The type still knows the name, because old
    calls are billed by it, but nothing may run on it: the row counts as one this release does not
    accept, so the default is in force and the alarm asks for another choice."""
    return isinstance(value, str) and is_shut_down(value)


def typed_strict(field: str, stored: Any) -> Any:
    """Like `typed_value`, but a value that does not validate RAISES.

    The write path needs the two cases apart. `typed_value` folds "this row no longer
    parses" into `None`, which is the right answer on a background refresh (drop the row,
    keep serving) and the wrong one when deciding whether an incoming value is ALREADY
    the stored one: a broken row would compare equal to an incoming `null` and the write
    that was meant to repair it would be reported as a no-op.
    """
    return _adapter(field).validate_python(stored)


def typed_value(field: str, stored: Any) -> Any:
    """The public spelling of `_typed`, for a caller that has just validated a write.

    Same function, exported because the write path needs to project its own change onto
    a `Settings` copy before its transaction commits, and reaching into a private name
    from another module is how two definitions of "what does this jsonb mean" appear.
    """
    return _typed(field, stored)


async def committed_value(session: AsyncSession, key: str) -> Any:
    """The value of `key` in force as committed now: its console row, else the environment
    or the code default. A cross-key save check reads this, not `get_settings()`, which is
    this process's last refresh and can predate a save another process has just committed.
    A row the environment shadows, or one this release no longer accepts, is not in force
    (`_resolve`)."""
    row = (
        await session.execute(
            text("SELECT value FROM platform_settings WHERE key = :k"), {"k": key}
        )
    ).first()
    if row is not None and not env_declares(key):
        try:
            value = typed_strict(key, row[0])
            if not names_a_model_shut_down(value):
                return value
        except ValidationError:
            pass
    return getattr(Settings(), key)


def project(overrides: Mapping[str, Any]) -> tuple[Settings, ConfigSnapshot]:
    """What this process WOULD be running with exactly these overrides in force.

    Exists for one caller and one moment: a config write renders its response BEFORE the
    request's transaction commits, so re-reading the snapshot would report the value the
    operator has just replaced. Projecting is honest — this is the configuration one
    commit from now — and it keeps the write path from having to reproduce `describe`'s
    source logic in a second place.

    It changes NO module state. The real snapshot moves when the refresh does.
    """
    base = Settings()
    effective = base.model_copy(update=dict(overrides)) if overrides else base
    return effective, replace(snapshot(), overrides=dict(overrides))


def _is_decimal(field: str) -> bool:
    """Is this field money? — asked of the ANNOTATION, never of the JSON schema.

    THIS USED TO BE A HEURISTIC AND THE HEURISTIC WAS WRONG. It read "string type with a
    `pattern` and no `date-time` format" as `Decimal`, which is true of `Decimal`'s
    serialization schema and equally true of ANY string field carrying a
    `Field(pattern=…)`. The first such field — `webhook_base_url`, whose pattern now
    requires an `http(s)://` scheme — rendered in the console as a money editor. The
    right question is what the field IS, and the annotation answers it exactly.

    `Decimal | None` is unwrapped because an optional money field is still money.
    """
    annotation = Settings.model_fields[field].annotation
    return Decimal in {annotation, *get_args(annotation)}


def _literal_members(annotation: Any) -> tuple[Any, ...] | None:
    """Every value a closed annotation admits, or `None` when it is not closed.

    Walks unions and nested `Literal`s, so `LlmModelName` (a union of three `Literal`s)
    yields all eight model ids. `None` members are dropped: nullability is reported
    separately by `_is_nullable`, and a select offers "not set" from that, not from here.
    """
    if get_origin(annotation) is Literal:
        return get_args(annotation)
    if get_origin(annotation) in {Union, UnionType}:
        members: list[Any] = []
        for arm in get_args(annotation):
            if arm is type(None):
                continue
            inner = _literal_members(arm)
            if inner is None:
                return None
            members.extend(m for m in inner if m not in members)
        return tuple(members) if members else None
    return None


def _is_nullable(field: str) -> bool:
    """Does this field accept `null`? Read from the annotation the validator uses."""
    annotation = Settings.model_fields[field].annotation
    return annotation is None or type(None) in get_args(annotation)


def _kind_of(field: str) -> tuple[ValueKind, tuple[str, ...]]:
    """How the console should render this field, from its annotation.

    Derived rather than declared for the same reason `managed_fields` is: a per-field
    editor table is a second list, and the first field somebody adds without touching it
    renders as a text box that stores a string into an integer.

    The options of a closed field come from the ANNOTATION the validator is built from, not
    from the first branch of its JSON schema. Reading the schema's first `anyOf` branch
    offered only the Azure half of `LlmModelName`, so the console could not select the
    platform's own default (`gemini-2.5-flash-lite`) that the validator accepts.
    """
    # Money first, and from the type: it must stay a string end to end (hard rule 7),
    # so it is its own kind rather than a number the browser could round.
    if _is_decimal(field):
        return "decimal", ()
    members = _literal_members(Settings.model_fields[field].annotation)
    if members is not None:
        return "enum", tuple(str(v) for v in members)
    schema = _adapter(field).json_schema(mode="serialization")
    # `str | None` produces an anyOf; the interesting half is the non-null branch.
    variants = [v for v in schema.get("anyOf", [schema]) if v.get("type") != "null"]
    head = variants[0] if variants else schema
    return str(head.get("type", "string")), ()


# --- reading the store --------------------------------------------------------


async def _read_version() -> int:
    async with untenanted_session() as session:
        row = (
            await session.execute(text("SELECT version FROM platform_config_version WHERE id"))
        ).first()
    # No row = a database whose migration seeded nothing, which is a fresh install, not
    # an emergency: the settings table is empty too, so the honest version is "nothing".
    return int(row[0]) if row is not None else _UNKNOWN_VERSION


async def _read_rows() -> dict[str, Any]:
    async with untenanted_session() as session:
        rows = (await session.execute(text("SELECT key, value FROM platform_settings"))).all()
    return {str(key): value for key, value in rows}


async def _read_secrets() -> ResolvedSecrets:
    """Decrypt the current version of every stored credential, for this process.

    A LOCAL import, and deliberately: `ops.secret_service` imports this module for
    `is_secret_key`, so a module-level import here would be a cycle. Keeping the
    dependency one-way at module level and reaching down inside the one function that
    needs it is the same judgement `apps/api/main.py` makes about its routers — and it
    means a process that never refreshes never imports the crypto path at all.
    """
    from apps.api.ops.secret_service import resolve_secrets

    async with untenanted_session() as session:
        return await resolve_secrets(session)


async def _sentinel() -> int:
    """The current config version, from Redis when it is there and Postgres when it is not.

    Redis is a COST optimisation, never the truth: a miss, a flush or an outage costs one
    small Postgres read and changes no answer. That ordering is what makes a Redis
    incident invisible to config propagation instead of freezing it.
    """
    try:
        cached = await get_redis().get(_SENTINEL_KEY)
        if cached is not None:
            return int(cached)
    except Exception:
        log.warning("platform_config_sentinel_cache_unavailable")
    version = await _read_version()
    await publish_version(version)
    return version


async def publish_version(version: int) -> None:
    """Put the version in Redis with an expiry. Best effort, always expiring.

    Every write of this key carries a TTL — the same rule `core/loadshed` learned the
    hard way: a cached value with no expiry, plus one lost invalidation, is a stale
    answer that outlives the incident that caused it.
    """
    try:
        await get_redis().set(_SENTINEL_KEY, str(version), ex=_SENTINEL_TTL_S)
    except Exception:
        log.warning("platform_config_sentinel_publish_failed")


def _resolve(rows: Mapping[str, Any], environ: Mapping[str, str]) -> dict[str, Any]:
    """Store rows → the override layer, applying §4's resolution order.

    `os.environ` → `platform_settings` → code default. The environment winning is
    implemented HERE, by not offering the key at all, rather than by the settings layer
    preferring one source over another: a value that is never offered cannot be applied
    by a future caller who did not read this comment.

    Rows that no longer belong are dropped with a log line rather than raising: this runs
    on a background refresh in every process, and a single bad row must not be able to
    stop a fleet from picking up the good ones.
    """
    resolved: dict[str, Any] = {}
    managed = set(managed_fields())
    for key, stored in rows.items():
        if key not in managed:
            # A field that was renamed or removed, or a key somebody inserted by hand
            # that the model has never had. Loud, and skipped.
            log.warning("platform_config_row_unmanaged", extra={"config_key": key})
            continue
        if env_fixes(key, environ):
            # The escape hatch doing its job (§4): the environment wins, and the console
            # renders this key read-only with that as the reason.
            continue
        value = _typed(key, stored)
        if value is None and stored is not None:
            log.warning("platform_config_row_invalid", extra={"config_key": key})
            # Alarmed as well as logged: the usual cause is a model id the vendor withdrew
            # (D-786), and an operator who chose it must learn that the default now runs.
            alert(
                "CORE_LOGIC",
                "platform_config_row_invalid",
                detail=(
                    f"The console setting {key} holds a value this release no longer "
                    "accepts, so it is ignored and the server's own default is in force. "
                    "Open the setting in the ops console and choose a current value."
                ),
                episode=key,
                config_key=key,
            )
            continue
        resolved[key] = value
    return resolved


async def refresh(*, force: bool = False) -> ConfigSnapshot:
    """Poll the sentinel and, if it moved, rebuild the snapshot. Safe to call anywhere.

    Never raises. Every caller is either a background loop or a post-write write-through,
    and both have the same correct behaviour on failure: keep the last good snapshot and
    make some noise.

    THE PROMISE IS STRUCTURAL, WHICH IT WAS NOT (D-182). The `try` covered `_sentinel`,
    `_read_rows` and `_read_secrets` and stopped there — `_resolve`, the override merge,
    `apply_platform_overrides` and the snapshot construction were all outside it. None of
    them raises TODAY (`_resolve` logs and skips every bad row; `apply_platform_overrides`
    filters rather than refuses), so the promise held by the current CONTENTS of two other
    functions rather than by this one's shape. The day one of them raised, the exception
    would leave `refresh`, leave `_poll_forever` — which has no guard of its own and whose
    comment says this loop cannot die — and end the task: the process would serve the last
    snapshot for ever, silently, because both alerts for that condition live in the
    `except` that no longer covered the raising code, and asyncio swallows a task's
    exception into a result nobody retrieves. An operator would see a console change
    applied on some processes and not others, with nothing red anywhere.
    """
    global _snapshot
    async with _refresh_lock:
        try:
            version = await _sentinel()
            # Double-checked inside the lock: a caller that queued behind a rebuild for
            # the same version has nothing to do.
            if not force and version == _snapshot.version and _snapshot.loaded_at is not None:
                if _snapshot.degraded:
                    _snapshot = replace(_snapshot, degraded=False)
                return _snapshot
            rows = await _read_rows()
            # NOT UNCONDITIONAL, AND IT USED TO BE — which put `ops.secret_service`, the
            # AES-GCM unseal and a `platform_secrets` SELECT into voice-runtime, a service
            # whose own FORBIDDEN list says "the engine holds our keys, not this service"
            # (`tests/voice_runtime_import_surface_test.py`). `_read_secrets` imports that
            # module lazily, so the boot graph never saw it and the guard never fired: the
            # poll opened the door three seconds after the guard finished looking.
            # `None` rather than an empty `ResolvedSecrets`: that class lives in the
            # module this branch exists to avoid importing, so the empty value could only
            # be built by doing the thing we are declining to do.
            secrets = await _read_secrets() if _secrets_adopted else None

            overrides = _resolve(rows, effective_env())
            # SECRETS RIDE THE SAME SENTINEL AND THE SAME LAYER. §6 proposed resolving them
            # lazily on a shorter TTL of their own; one mechanism is strictly better here —
            # the sentinel is FASTER than any TTL (a rotation propagates in ≤8s rather than
            # in a TTL's worth of luck), it is one thing to reason about rather than two, and
            # a rotation is precisely the change that must not wait. `_read_secrets` already
            # applied §4's precedence, so a key the environment declares never appears.
            #
            # `overrides` now holds live credentials. It is applied to `Settings` and dropped;
            # nothing logs it, nothing serializes it, and `ConfigFieldOut` cannot carry one
            # because `managed_fields()` excludes every credential-shaped key by name.
            if secrets is not None:
                overrides.update(secrets.values)
                if secrets.unreadable:
                    # A row exists and no configured KEK opens it. The platform keeps running on
                    # whatever the environment or the previous snapshot gave it — but an operator
                    # has to know, because the symptom otherwise presents as "the vendor is
                    # rejecting our key" and sends them to the wrong system entirely.
                    alert(
                        "CORE_LOGIC",
                        "platform_secret_unreadable",
                        detail=(
                            "Stored credentials could not be decrypted with this deployment's "
                            "PLATFORM_KEK. Put the outgoing key in PLATFORM_KEK_RETIRED if this "
                            "follows a rotation."
                        ),
                        keys=",".join(secrets.unreadable),
                    )
            apply_platform_overrides(overrides)
            _snapshot = ConfigSnapshot(
                version=version,
                overrides=overrides,
                loaded_at=time.monotonic(),
                degraded=False,
            )
            log.info(
                "platform_config_loaded",
                extra={"config_version": version, "override_count": len(overrides)},
            )
            return _snapshot

        except Exception as exc:
            _snapshot = replace(_snapshot, degraded=True)
            if _snapshot.loaded_at is None:
                # COLD START WITH NO SNAPSHOT — the case the module docstring decides.
                # The process serves env + code defaults and says so; it does not refuse
                # to run, and it does not pretend the store was empty.
                alert(
                    "CORE_LOGIC",
                    "platform_config_never_loaded",
                    detail=(
                        "This process has never read platform_settings, so it is running "
                        "on environment variables and code defaults. Console changes are "
                        "NOT in force here."
                    ),
                    reason=type(exc).__name__,
                )
            else:
                alert(
                    "CORE_LOGIC",
                    "platform_config_stale",
                    detail=(
                        "platform_settings could not be re-read; the last known values "
                        "are still in force. A console change may not have propagated."
                    ),
                    reason=type(exc).__name__,
                )
            return _snapshot


async def _poll_forever() -> None:
    # Refresh FIRST, then sleep: a process that has just started is the one most likely
    # to be running on defaults, and making it wait a full interval before its first
    # read would put every deploy through `_POLL_INTERVAL_S` of stale config for no
    # reason. `refresh` never raises — structurally, since D-182 moved the whole of its
    # body inside its own `try` — so this loop cannot die.
    while True:
        await refresh()
        await asyncio.sleep(_POLL_INTERVAL_S)


def start_config_refresher(*, with_secrets: bool = True) -> None:
    """Begin polling in this process. Idempotent — call it from any lifespan, once or ten
    times.

    `with_secrets=False` adopts CONFIGURATION ONLY: the poll reads `platform_config_version`
    and `platform_settings` and stops there. It is the shape voice-runtime needs and the
    one it now uses, and the reason is hard rule 3 rather than taste — with secrets on, the
    poll imports `ops.secret_service` (a FORBIDDEN prefix for that service), SELECTs
    `platform_secrets` and AES-GCM-unseals every stored vendor credential into a process
    that calls no vendor and whose own guard says "the engine holds our keys, not this
    service". A latency-critical webhook receiver holding decrypted copies of the whole
    credential store is blast radius bought for nothing.

    It is a keyword on the ADOPTION call rather than an argument to `refresh` because it is
    a property of the deployable, not of a moment: a write-through refresh inside `api`
    must not be able to re-open a door voice-runtime shut at boot, and there is exactly one
    line per service where the question is asked.

    THIS IS THE WHOLE ADOPTION SURFACE. A deployable that calls it picks up console
    changes within `_POLL_INTERVAL_S`; one that does not runs on env + defaults, exactly
    as it does today. That is what keeps voice-runtime's adoption a one-line change
    (hard rule 3 forbids putting anything else on its request path) and what lets the
    pilot CLI opt in without inheriting a background task it does not want.

    The first refresh happens INSIDE the loop rather than being awaited here: this is
    called during app startup, and blocking the boot of the latency-critical service on
    a database read is the opposite of the fail-safe direction chosen above. The task
    reference is held in a module global, so it cannot be garbage-collected mid-flight.
    """
    global _refresher, _secrets_adopted
    # Recorded BEFORE the idempotence check, so the answer is the last one a service gave
    # rather than whichever call happened to be first.
    _secrets_adopted = with_secrets
    if _refresher is not None and not _refresher.done():
        return
    # `get_running_loop`, not `get_event_loop`: the latter is deprecated in 3.12 when no
    # loop is running, and it is only ever CORRECT here because a loop always is — saying
    # so is better than depending on it, and it fails loudly rather than creating a second
    # loop nobody polls if this is ever called from synchronous startup code.
    _refresher = asyncio.get_running_loop().create_task(_poll_forever())


async def stop_config_refresher() -> None:
    """Cancel the poll. For shutdown and for tests that must not leak a task.

    Called from every lifespan that starts one (`apps/api/main.py`,
    `apps/voice-runtime/main.py`), for the reason `apps/workers/settings.shutdown` gives
    about its own polls: a poll still running while the session pool it borrows from is
    torn down logs a failure that reads like a real one, and under `--reload` and in tests
    each restart otherwise leaks another task against the same stores.
    """
    global _refresher
    if _refresher is None:
        return
    _refresher.cancel()
    with suppress(asyncio.CancelledError):
        await _refresher
    _refresher = None


def reset_for_test() -> None:
    """Drop the snapshot, the override layer and the credential adoption. Test seam.

    The adoption goes back to its default too: it is a process-global set by
    `start_config_refresher`, so a test that adopted config-only would otherwise leave
    every later test in the same interpreter reading a store it never asked to skip.
    """
    global _snapshot, _secrets_adopted
    _secrets_adopted = True
    _snapshot = ConfigSnapshot(
        version=_UNKNOWN_VERSION, overrides={}, loaded_at=None, degraded=False
    )
    apply_platform_overrides({})


# --- the console's view -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StoredRow:
    """One `platform_settings` row's provenance, as the console shows it."""

    updated_by: str | None
    updated_at: str | None
    note: str | None
    #: The row's per-key revision, which is what an `If-Match` is compared against.
    #: See the migration for why it is a global sequence rather than a per-row counter.
    revision: int = 0


def describe(
    settings: Settings,
    *,
    rows: Mapping[str, StoredRow] | None = None,
    snap: ConfigSnapshot | None = None,
) -> list[ConfigField]:
    """Every managed key with its value, its SOURCE and whether it can be edited.

    The source is computed from the same two facts the RESOLUTION uses — does the
    environment declare it, and did the store contribute it — so the console can never
    be told a key is editable while the layer is refusing to apply it. That symmetry is
    the whole point of §8's read-only-with-the-reason rule.

    `value` is read off the `Settings` object the caller passes rather than recomputed
    from the layers, so what the console displays is literally what this process is
    using. A key whose row exists but whose value failed re-validation therefore shows
    its EFFECTIVE value (the env/default one) with `source: "default"` — which is the
    truth, and is what an operator needs to see when a row has gone bad.

    `rows` carries provenance and is optional: the ops route passes it (it has a
    session), and a caller that only wants values and sources need not open one.
    """
    current = snap or snapshot()
    environ = effective_env()
    provenance = rows or {}
    fields: list[ConfigField] = []
    for key in managed_fields():
        info = Settings.model_fields[key]
        adapter = _adapter(key)
        from_env = env_fixes(key, environ)
        if not from_env and key in current.overrides:
            source = "db"
        else:
            # `env_declares` and not `from_env`: a `CONSOLE_FIRST_KEYS` value nobody has saved.
            source = "env" if env_declares(key, environ) else "default"
        # A REQUIRED field has no code default to fall back to, and `PydanticUndefined`
        # is not a value that can be serialized or shown. It reports `None`, and
        # `has_default` is what the console and the revert route read instead of
        # guessing from a null — `null` is a legitimate default for every optional
        # field here, so the two are not the same fact.
        default = None if info.is_required() else info.get_default(call_default_factory=True)
        kind, options = _kind_of(key)
        # Provenance is read for any key that HAS a row, not only for `source == "db"`:
        # an env-shadowed key or one whose stored value failed re-validation still has a
        # row, and its `etag` is what a conditional write has to match. Reporting `"0"`
        # for a key that does have a row would make every write to it fail forever.
        stored = provenance.get(key)
        rule = applies_rule(key)
        fields.append(
            ConfigField(
                key=key,
                env_var=env_var_for(key),
                value=adapter.dump_python(getattr(settings, key), mode="json"),
                source=source,
                has_default=not info.is_required(),
                default=(None if default is None else adapter.dump_python(default, mode="json")),
                kind=kind,
                options=options,
                nullable=_is_nullable(key),
                # Three independent reasons a field cannot be edited here, and the
                # console renders the reason from `applies`/`caveat`: the environment
                # already decides it, the store could never deliver it, or this build
                # does not know when a change would take effect.
                editable=not from_env and rule.applies not in {ENV_ONLY, UNCLASSIFIED},
                applies=rule.applies,
                caveat=rule.caveat,
                etag=etag_for(stored.revision if stored else 0),
                updated_by=stored.updated_by if stored and source == "db" else None,
                updated_at=stored.updated_at if stored and source == "db" else None,
                note=stored.note if stored and source == "db" else None,
            )
        )
    return fields


__all__ = [
    "APPLIES_VALUES",
    "ENV_ONLY",
    "FIELD_APPLIES",
    "LIVE",
    "LIVE_AGENTS",
    "ON_RESTART",
    "OPERATOR_STEP",
    "UNCLASSIFIED",
    "AppliesRule",
    "ConfigField",
    "ConfigSnapshot",
    "StoredRow",
    "applies_rule",
    "committed_value",
    "describe",
    "etag_for",
    "is_secret_key",
    "managed_fields",
    "names_a_model_shut_down",
    "parse_etag",
    "project",
    "publish_version",
    "refresh",
    "reset_for_test",
    "snapshot",
    "start_config_refresher",
    "stop_config_refresher",
    "typed_value",
    "validate_value",
]
