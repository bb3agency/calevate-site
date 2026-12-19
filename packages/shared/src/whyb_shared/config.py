"""Typed settings. The app fails fast on missing config, never at first use.

Any new environment variable is added here AND to `.env.example` (DEV-SETUP.md §4).
Secrets are never defaulted — a missing secret must raise at startup.
"""

import logging
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Final, Literal, get_args

from pydantic import Field, ValidationError
from pydantic.fields import FieldInfo
from pydantic_core import InitErrorDetails, PydanticCustomError
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict
from pydantic_settings.sources import DotEnvSettingsSource

# The MODEL and ENDPOINT vocabulary lives in the portability contract, not here (D-410).
# `Settings` imports FROM `engine` and never the other way round: which models exist and
# what an Azure resource name may look like are facts about the leg an engine runs, and a
# second spelling of either in this file is the drift that lets the console accept a value
# the endpoint builder then refuses.
from whyb_shared.engine import (
    AZURE_OPENAI_DEFAULT_MODEL,
    AZURE_RESOURCE_PATTERN,
    COPILOT_FAST_MODEL_DEFAULT,
    COPILOT_PLANNING_MODEL_DEFAULT,
    IN_CALL_MODEL_DEFAULT,
    PLATFORM_DEFAULT_LLM_MODEL,
    REPLY_TOKENS_DEFAULT,
    REPLY_TOKENS_MAX,
    REPLY_TOKENS_MIN,
    SARVAM_DEFAULT_STT,
    AzureOpenAIModel,
    GoogleDirectModel,
    LlmModelName,
    SarvamSttModel,
)

log = logging.getLogger(__name__)

#: Environment variables the deployment's `.env` legitimately carries FOR SOMEONE ELSE.
#:
#: botocore resolves these three itself — nothing in this repository passes credentials to
#: boto3 — so they are deliberately not `Settings` fields and never will be
#: (`scripts/check_env_parity.SDK_ENV_KEYS` carries the per-key argument). But
#: DEPLOYMENT §6 tier 1 requires them IN `.env`, and `scripts/vps-deploy.sh::preflight`
#: refuses to deploy a host whose `.env` lacks them.
#:
#: That combination was unbuildable (D-188). `model_config` sets `env_file=".env"` with
#: `extra="forbid"`, and pydantic-settings applies `forbid` to keys read from the DOTENV
#: FILE — not to unrelated `os.environ` entries. So the exact `.env` the deploy demands is
#: one `Settings()` REFUSES to construct: three `extra_forbidden` errors, every time, for
#: any process whose working directory is the deploy root. The containers escaped it only
#: by accident — `.dockerignore` keeps `.env` out of the image and compose delivers the
#: same values as process environment instead — but `scripts/bootstrap_admin.py` runs from
#: the repo root on the VPS by design, so THE FIRST ADMINISTRATOR COULD NOT BE CREATED.
#:
#: The fix is an explicit allow-list rather than `extra="ignore"` or
#: `dotenv_filtering="only_existing"`. Both of those would also swallow a MISSPELLED key —
#: `DATABSE_URL=` would become silence instead of a refusal — and `extra="forbid"` is
#: carrying that typo check for a file operators hand-edit over SSH. This names the three
#: keys that are somebody else's and keeps the refusal for everything else.
SDK_OWNED_ENV_KEYS: frozenset[str] = frozenset(
    {"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_REGION"}
)


#: Tuning settings that no longer exist. A server that still names one starts, with a warning:
#: the line does nothing, as a saved console row of the same name does nothing. A credential or an
#: address that was retired is refused instead (`RETIRED_ENV_KEYS`).
DROPPED_SETTINGS: frozenset[str] = frozenset(
    {
        "SCRIPT_EDIT_REPAIR_ROUNDS",
        "SCRIPT_MISTAKE_REPAIR_PASSES",
        # The developer-workspace test copy's idle limit (D-859): no reader since D-1124.
        "PAID_TEST_COPY_IDLE_DAYS",
        # The retired engine's own switches and limits (D-1124).
        "THINNEST_AGENTS_PER_WORKSPACE",
        "THINNEST_BYOK_ENABLED",
        "THINNEST_CALL_INSTRUCTIONS",
        "THINNEST_CLEAR_VOICE_BAND",
        "THINNEST_CUSTOMER_PLAN",
        "THINNEST_IN_CALL_DEFAULT_MODEL",
        "THINNEST_MAX_CONCURRENT_CALLS",
        "THINNEST_OWN_MODEL",
        "THINNEST_OWN_RULES",
        "THINNEST_TEST_CHAT_CALL_MODE",
        "THINNEST_TIMER_TURN_SILENCE_MS",
        "THINNEST_TURN_DETECTION",
    }
)


class _AppDotEnvSource(DotEnvSettingsSource):
    """`.env` minus the keys that belong to another library and the settings that are gone.

    Subclassed rather than filtered at the `settings_customise_sources` call site so the
    exclusion travels with the source: any future source reordering keeps it.
    """

    def __call__(self) -> dict[str, object]:
        values = super().__call__()
        # Case-insensitively, because pydantic-settings lower-cases dotenv keys before
        # matching them to fields (which is how `AWS_REGION` arrived as `aws_region` in
        # the error this exists to stop).
        not_ours = SDK_OWNED_ENV_KEYS | DROPPED_SETTINGS
        return {k: v for k, v in values.items() if k.upper() not in not_ours}


#: Environment variables whose `Settings` field a decision deleted, mapped to that
#: decision. A key here REFUSES construction, from `.env` and from the process environment
#: alike, with a sentence naming the key, the decision and the fix.
#:
#: Refused rather than ignored for `SDK_OWNED_ENV_KEYS`' reason (D-188): `extra="forbid"`
#: is the typo check on a file operators hand-edit, and a leftover line is a mistake to
#: name, not to absorb — the ones below include a credential for a vendor nothing calls.
#: What this adds over `forbid` is the MESSAGE (pydantic's "Extra inputs are not
#: permitted" does not say the key is obsolete or that deleting it is the whole fix) and
#: the process environment, which `forbid` never inspects and which is where compose's
#: `env_file` puts `.env` inside a container.
#:
#: `scripts/check_deploy_env.py` refuses the same set before migrations, so a deploy
#: stops before the swap rather than crash-looping after it.
RETIRED_ENV_KEYS: Mapping[str, str] = MappingProxyType(
    {
        # D-639 deleted the first Bolna adapter; D-1097 brought the engine back without
        # these (`BOLNA_API_KEY` is a setting again).
        "BOLNA_CALLER_DATA_TOKEN": "D-639",
        "BOLNA_LLM_CREDENTIAL_NAME": "D-639",
        "BOLNA_TTS_CREDENTIAL_NAME": "D-639",
        # D-642 deleted the during-call action address nothing served after D-639.
        "ACTIONS_CALLBACK_BASE_URL": "D-642",
        # D-763 deleted these settings with the code that read them (`GNANI_API_KEY` is a setting
        # again since D-1141).
        "AZURE_OPENAI_DEPLOYMENTS": "D-763",
        "CARRIER_CLAIM_SECRET": "D-763",
        "CARRIER_CPS": "D-763",
        "CARRIER_RECORDING_ENABLED": "D-763",
        "CARRIER_TRANSFER_ENABLED": "D-763",
        "CARTESIA_FROM_NUMBER_ID": "D-763",
        "PIPECAT_STREAM_BASE_URL": "D-763",
        "PIPECAT_WORKER_API_BASE_URL": "D-763",
        "PIPECAT_WORKER_API_TOKEN": "D-763",
        "VOBIZ_API_BASE_URL": "D-763",
        "VOBIZ_AUTH_ID": "D-763",
        "VOBIZ_AUTH_TOKEN": "D-763",
        "VOBIZ_CALLBACK_IPS": "D-763",
        "VOBIZ_CALLBACK_SECRET": "D-763",
        "VOBIZ_CALLBACK_SECRET_RETIRED": "D-763",
        "VOBIZ_SIGNATURE_REQUIRED": "D-763",
        # D-952 moved embeddings to Gemini on `GEMINI_API_KEY`.
        "AZURE_OPENAI_EMBEDDING_DEPLOYMENT": "D-952",
        # D-1124 retired an engine: its key, its address, our workspace there and the addresses
        # its in-call actions came from.
        "THINNEST_ACTION_SOURCE_IPS": "D-1124",
        "THINNEST_API_BASE_URL": "D-1124",
        "THINNEST_API_KEY": "D-1124",
        "THINNEST_DEVELOPER_WORKSPACE_ID": "D-1124",
    }
)

#: The pydantic error type a retired key raises, so a caller can tell it from a field
#: that is merely invalid (`check_deploy_env` reports these under its own code).
RETIRED_ENV_KEY_ERROR = "retired_env_key"

#: Where a container's process environment comes from, said so the operator edits the
#: file that actually holds the line.
_PROCESS_ENVIRONMENT = (
    "the process environment (in a container, that is the host's .env as compose's "
    "env_file delivers it)"
)


def retired_env_keys_in(names: Iterable[str]) -> list[str]:
    """The retired keys among `names`, upper-cased and sorted.

    Case-insensitive because pydantic-settings lower-cases keys when `case_sensitive` is
    off, which it is here.
    """
    return sorted({name.upper() for name in names} & RETIRED_ENV_KEYS.keys())


def retired_env_key_message(key: str, where: str) -> str:
    """The refusal for one retired key. It does not repeat the key: every caller prints
    it beside the message already (pydantic's `loc`, `check_deploy_env`'s `keys`)."""
    return (
        f"was retired by {RETIRED_ENV_KEYS[key]} (docs/ROADMAP.md) and nothing reads it "
        f"any more. Delete it from {where}."
    )


class _RetiredEnvKeyGuard(PydanticBaseSettingsSource):
    """Contributes no values; refuses construction if any source holds a retired key, and warns
    of a dropped setting.

    A source rather than a `model_validator` because a validator sees only the merged
    field values, and the env source never forwards a key that is not a field.
    """

    def __init__(
        self,
        settings_cls: type[BaseSettings],
        watched: Sequence[tuple[str, PydanticBaseSettingsSource]],
    ) -> None:
        super().__init__(settings_cls)
        self._watched = watched

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        errors: list[InitErrorDetails] = []
        for where, source in self._watched:
            env_vars: Mapping[str, object] = getattr(source, "env_vars", {})
            for name in sorted({name.upper() for name in env_vars} & DROPPED_SETTINGS):
                log.warning("%s in %s does nothing any more. Delete the line.", name, where)
            for key in retired_env_keys_in(env_vars):
                message = retired_env_key_message(key, where)
                errors.append(
                    InitErrorDetails(
                        type=PydanticCustomError(RETIRED_ENV_KEY_ERROR, message),
                        loc=(key,),
                        input=where,
                    )
                )
        if errors:
            # `hide_input`: the input is only the source's name, but no value reaches a log
            # through this path even if that changes (hard rule 6).
            raise ValidationError.from_exception_data(
                self.settings_cls.__name__, errors, hide_input=True
            )
        return {}


Environment = Literal["local", "staging", "prod"]
# `bolna` is Bolna's hosted agents and `pipecat` our own call loop (`apps/voice-worker`) on a
# phone carrier (D-1097). An operator switches between them in the console; calls and agents
# made on one engine keep answering to it (`engine_scope.engine_of_handle`); what a retired
# engine left in our records is told apart by `engine_scope.is_retired_handle` (D-1124).
# `pipecat` is the production engine (D-1125). `fake` runs the whole pipeline offline for local
# work and tests, and production refuses it (`apps/api/core/settings.engine_not_chosen`).
#
# THE ONE DEFINITION OF WHAT `ENGINE=` MAY BE (D-103). It is a `Literal` because pydantic
# validates the setting against it and mypy checks every comparison against it, and
# neither can be done with a runtime set — so this is the one spelling of these names on
# the selection axis, and `SELECTABLE_ENGINES` below is how every other module asks.
EngineName = Literal["fake", "bolna", "pipecat"]

#: Engines whose calls run on our own provider keys: Sarvam hears, our Gemini answers, Clear
#: speaks on Sarvam and Studio on Cartesia (`apps/api/engine/own_stack.py`, D-1097).
OwnKeyEngineName = Literal["bolna", "pipecat"]
OWN_KEY_ENGINES: Final[frozenset[str]] = frozenset(get_args(OwnKeyEngineName))

#: The same set as a value, for the callers that need to CHECK membership rather than
#: annotate a field — `get_args` on the Literal, never a second tuple beside it.
#:
#: WHY IT EXISTS AT ALL (D-103). It did not, and the absence is what let three copies of
#: this set grow: `apps/voice-runtime/engine_intake.py` retyped it as its own `Literal`
#: and drifted to a two-member set after `cartesia` was added here, and
#: `apps/api/agents/models.py::ENGINES` was a hand-typed pair too — which was not a cosmetic
#: disagreement, because that tuple renders the `ck_agents_engine_enum` CHECK constraint,
#: so a deployment running `ENGINE=cartesia` could not insert an agent row at all. It
#: imports this now and the constraint was widened in `d7b1c48a2e93` (D-104). A set nobody
#: can import is a set everybody retypes.
#:
#: `tests/engine_name_drift_test.py` walks the tree for a second spelling and fails on
#: one, which is the part that keeps this the ONE definition rather than the first of
#: several. It is a frozenset rather than the raw tuple so no caller can mutate the
#: answer another caller is about to read.
SELECTABLE_ENGINES: frozenset[str] = frozenset(get_args(EngineName))

# HARD CEILINGS ON THE CLIENT LIMITS THE CONSOLE TUNES. Each limit below is a business
# choice the operator moves (`follow_up_max_days`, `campaign_max_concurrency`,
# `campaign_max_retry_attempts`, `campaign_retry_gap_max_minutes`); the ceiling is what no
# console value may pass, held here so the domain modules and the settings bound agree.

#: How far a Follow-up may reach, in days: open, waiting, or ahead of a lead's date. 400 is a
#: year's renewal (366 days) plus a month's reminder lead time. It stays under the shortest
#: default retention clock a run's copy of the number rides (`lead`, 1,095 days,
#: `scripts/seed.DEFAULT_RETENTION_POLICIES`); every call and message a run places still
#: passes the dial and messaging gates at the moment it goes out, so a long run never
#: outlives the consent it calls on.
FOLLOW_UP_DAYS_CEILING: Final = 400
#: Calls one campaign may have at once, whatever the console says. The dispatcher further holds
#: every campaign to the plan's ceiling, the outbound pool and the engine account's lines
#: (`campaigns/service.effective_concurrency`, `bolna_max_concurrent_calls`).
CAMPAIGN_CONCURRENCY_CEILING: Final = 20
#: Tries per person on a campaign. D-773 sets 5 as the default; past 10 unanswered calls a
#: list is being chased, not reminded, whatever the console says.
CAMPAIGN_RETRY_ATTEMPTS_CEILING: Final = 10
#: The longest gap between two tries, in minutes: one week. A longer gap no longer belongs
#: to one campaign run.
CAMPAIGN_RETRY_GAP_CEILING_MINUTES: Final = 7 * 24 * 60


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="forbid")

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Default precedence, with the dotenv source narrowed to keys that are OURS.

        Order is pydantic-settings' own (init > env > dotenv > secrets) and is restated
        rather than changed: the only edit is swapping the dotenv source for the one that
        drops `SDK_OWNED_ENV_KEYS`. See that constant for why the shipped `.env` was
        otherwise unloadable.

        THE REPLACEMENT IS BUILT FROM THE SOURCE WE WERE HANDED, NOT FROM `model_config`.
        It read `cls.model_config.get("env_file")`, which is the CLASS default and ignores
        what the caller asked for — so `Settings(_env_file=None)`, the documented way to
        say "this process has no dotenv", loaded `.env` anyway. That is not only a broken
        test hook: a production host with a leftover `.env` beside the binary would be read
        by a process that had explicitly disabled it, and `APP_ENV` is exactly the kind of
        key such a file carries. `tests/app_env_required_test.py` caught it, because it
        describes a forgetful deploy as "`_env_file=None` plus this dict and nothing else"
        and the value came back anyway.

        `dotenv_settings` already carries the caller's own resolution of every one of these
        options, so copying them off it keeps the filtering of SDK-owned keys the only
        change to what the dotenv source yields.

        `_RetiredEnvKeyGuard` goes FIRST so a retired key is refused with its own sentence
        before the dotenv source's generic `extra_forbidden` can fire on the same line.
        """
        source = dotenv_settings
        env_file = getattr(source, "env_file", cls.model_config.get("env_file"))
        dotenv = _AppDotEnvSource(
            settings_cls,
            env_file=env_file,
            env_file_encoding=getattr(
                source, "env_file_encoding", cls.model_config.get("env_file_encoding")
            ),
            case_sensitive=getattr(source, "case_sensitive", None),
            env_prefix=getattr(source, "env_prefix", None),
            env_nested_delimiter=getattr(source, "env_nested_delimiter", None),
            env_ignore_empty=getattr(source, "env_ignore_empty", None),
            env_parse_none_str=getattr(source, "env_parse_none_str", None),
        )
        guard = _RetiredEnvKeyGuard(
            settings_cls,
            (
                (_PROCESS_ENVIRONMENT, env_settings),
                (f"the dotenv file {env_file}", dotenv),
            ),
        )
        return (guard, init_settings, env_settings, dotenv, file_secret_settings)

    # NO DEFAULT, ON PURPOSE. The environment is STATED, never inferred.
    #
    # This field used to default to `"local"`, and `"local"` is one of the two facts under
    # which `apps/api/core/auth.py::_verify_dev_token` accepts a `dev:<realm>:<subject-id>`
    # credential — an authentication bypass. `runtime_config_missing_keys` skipped its
    # provider checks under the same branch, so `/healthz/ready` reported a healthy service
    # while doing it. One forgotten variable therefore switched off both the authentication
    # and the alarm, and a deploy that never set APP_ENV looked exactly like one that did.
    #
    # A default that is safe locally and catastrophic in production is not a default;
    # it is a trap with an ergonomics argument attached. Removing it costs one line in
    # `.env.example` (already there) and one line in every deployment's env file, and
    # buys: no configuration can be `local` without someone having typed `local`.
    # `APP_ENV` is in `BOOTSTRAP_REQUIRED` too, so the failure an operator meets is a
    # sentence naming the variable and its allowed values rather than a Pydantic
    # traceback listing every optional model key (BACKEND-PATTERNS §2 step 1).
    app_env: Environment

    # App role (NOSUPERUSER NOBYPASSRLS — RLS depends on it). Migrations use
    # alembic_database_url (owner role) and are the only thing that does.
    database_url: str
    alembic_database_url: str | None = None
    redis_url: str

    # Persistent Postgres connections THIS PROCESS may hold. Per process, not per
    # deployable: every uvicorn worker and every ARQ worker builds its own engine, so
    # the cluster's connection budget is `db_pool_size x (all processes)` and it has to
    # fit under the server's `max_connections` (DEPLOYMENT §2a does that arithmetic).
    #
    # It is a setting rather than a constant because the right value differs by
    # deployable — the webhook receiver holds a connection for ~15ms, an admin request
    # for far longer — and re-sizing a pool during an incident must be an environment
    # change and a restart, not a deploy of the latency-critical service.
    #
    # The default is 16 because that is exactly the ceiling the code already had
    # (SQLAlchemy's default 5 + 10 overflow = 15, plus one), so no deployment loses
    # capacity by adopting it; what changes is that all 16 are POOLED instead of five
    # pooled and ten churning. `apps/api/db/session.py` argues why the overflow is the
    # expensive half.
    # THE UPPER BOUND IS NOT DECORATION. Every value here can now be set from the ops
    # console (D-95), and a type-valid value can still be catastrophic: `DB_POOL_SIZE =
    # 500` on the four voice-runtime processes asks Postgres for 2000 backends against
    # the `max_connections = 200` DEPLOYMENT §2a sizes for, so the first restart after
    # the change is the one that cannot open a connection. 32 is double the largest pool
    # in that table (16) and still cannot exhaust the server from one service alone.
    # `ge=1` stays: one connection is slow, not fatal, and a single-connection CLI is a
    # legitimate configuration.
    db_pool_size: int = Field(default=16, ge=1, le=32)

    # How many ARQ jobs ONE worker process runs at once (`WorkerSettings.max_jobs`). The
    # default is arq 0.28's own (10), so nothing changes where it is unset. A job holds a
    # pooled connection and sometimes a nested second (`db/session.MAX_NESTED_CONNECTIONS`),
    # so on a small box it is kept below the worker's `DB_POOL_SIZE`: more jobs than pooled
    # connections only queue on the pool and fail at its 5s timeout (DEPLOYMENT §2b).
    worker_max_jobs: int = Field(default=10, ge=1, le=32)

    # How long ONE statement on a session from `apps/api/db/session.py` may run before
    # Postgres cancels it. `db_pool_size` bounds how many connections exist and
    # `db/session._POOL_TIMEOUT_S` bounds the WAIT for one; NOTHING bounded what the
    # holder then does with it, so a single unindexable scan could pin a pooled connection
    # for as long as the server was willing to run it and `db_pool_size` of those took the
    # deployable down on a query nobody cancelled.
    #
    # A SETTING RATHER THAN A CONSTANT, and it is the opposite call from `_POOL_TIMEOUT_S`
    # next door. That one is doctrine — every wait on that path is bounded the same way, and
    # nobody re-tunes it during an incident. This one is the number an operator MUST be able
    # to move without a deploy: the day a report page starts timing out, the choice is
    # raising this for an hour while the index is built, or shipping code from a laptop at
    # midnight. It is applied per session open (`db/session._statement_timeout_ms_value`
    # reads `get_settings()`), so a console change takes effect on the next session in every
    # process that runs the config refresher — `applies: live`
    # (`core/platform_config.FIELD_APPLIES`).
    #
    # Ten seconds by default, chosen against what is already true on this path: a caller
    # that has waited `_POOL_TIMEOUT_S` (5s) for a connection has already given up, so a
    # query still holding one at twice that has certainly outlived the request that asked
    # for it. The floor of one second is what stops a typo taking the platform down more
    # thoroughly than the defect this closes — under a second, ordinary healthy writes
    # start failing — and the two-minute ceiling is there because a REQUEST budget past
    # that is not a budget, it is the unbounded case wearing a number. Workers that need
    # longer say so in code (`db/session.long_running_statements`), never by raising this.
    db_statement_timeout_ms: int = Field(default=10_000, ge=1_000, le=120_000)

    # 63 is the S3 bucket-name maximum, and the endpoint bound is a URL's practical
    # ceiling. Both are console-settable, so a value the vendor cannot accept has to be
    # refused at the screen rather than at the first recording upload.
    object_store_endpoint: str = Field(max_length=255)
    object_store_bucket: str = Field(max_length=63)

    # PIP'S UPLOADS BUCKET AND ITS OWN CREDENTIAL (D-781). A bucket of their own, signed by
    # an R2 API token scoped to that bucket alone: the browser PUTs to a presigned URL, and
    # a presigned URL shows the signing access-key id to the uploader (the secret is never
    # sent). Unset means attaching files to Pip is refused. Runbook: runbooks/pip-uploads.md.
    copilot_upload_bucket: str | None = Field(default=None, max_length=63)
    copilot_upload_access_key_id: str | None = Field(default=None, max_length=128)
    copilot_upload_secret_access_key: str | None = None

    # Public base URL of the voice-runtime deployable. It is baked into every agent's
    # config at publish time, so it must be the address the ENGINE can reach — not the
    # API's — and changing it means re-publishing every agent.
    #
    # THE SCHEME IS REQUIRED. This string is concatenated into `webhook_url` and handed
    # to the vendor; `hooks.whybvoice.com` with no scheme produces a URL the engine
    # silently never calls, and the symptom is every call's lead going missing with no
    # error anywhere on our side. A pattern refuses it at the console instead.
    webhook_base_url: str = Field(
        default="http://localhost:8100", max_length=255, pattern=r"^https?://[^\s]+$"
    )

    # `host:port` of the ORIGIN that terminates TLS for our public hostnames — the nginx
    # on the deployment host, reached from inside a container through the gateway
    # `compose.prod.yml` already wires as `host.docker.internal`.
    #
    # IT IS NOT THE PUBLIC HOSTNAME, AND THAT IS THE WHOLE POINT (OPERATIONS §4,
    # `workers/tls_expiry.py`). Traffic is proxied by Cloudflare in Full (strict), so a
    # TLS handshake to `hooks.whybvoice.com` returns CLOUDFLARE's edge certificate, which
    # renews itself and is not ours to lose. The certificate that can actually expire is
    # the origin's — the certbot lineage nginx serves — and the only way to see it is to
    # handshake with the origin directly and name the host in SNI. nginx applies its
    # `deny all` for non-Cloudflare addresses at the HTTP layer, AFTER the handshake, so
    # the certificate is readable from here even though a request would not be served.
    #
    # Defaulted rather than left empty so that a host which configures nothing still
    # checks — the same choice `BACKUP_ALERT_COMMAND` makes for the same reason. The
    # check is a stated no-op under `APP_ENV=local`.
    tls_origin_address: str = Field(
        default="host.docker.internal:443", max_length=255, pattern=r"^[^\s:/]+:\d{1,5}$"
    )

    # The code default is the test double so local work and the test suite run offline
    # (DEV-SETUP.md §3). A deployed server names its engine (`ENGINE=pipecat`, or the one saved
    # on Switch engine); left to this default it stops calls (`engine_not_chosen`).
    engine: EngineName = "fake"
    #: Engines that will never answer again, by name, separated by commas. Written when an operator
    #: confirms that an engine is gone, and cleared of one that is used again. Nothing of ours
    #: asks an engine named here, key or no key, unless it is the one selected.
    closed_engines: str = Field(default="", max_length=128, pattern=r"^([a-z]+(,[a-z]+)*)?$")
    #: Our Cartesia key: the Studio rung speaks on it (`engine/own_stack.py`).
    cartesia_api_key: str | None = None
    #: A Sarvam key for hearing and its voices (Bulbul), on which calls on our own keys run
    #: (D-1097). Not `sarvam_api_key`: that key reads raw transcripts for extraction, and this
    #: one is handed to Bolna to hold.
    sarvam_voice_api_key: str | None = None
    #: A Gnani key (app.gnani.ai), for the Clear voices our own call loop speaks on it. Used only
    #: while `gnani_voices_enabled`, or by the accounts of `gnani_test_tenant_ids`.
    gnani_api_key: str | None = None
    #: Clients may be offered Gnani's voices and calls may speak on them. Off until an operator has
    #: the key, the price, a voice and the founder's word on the disclosure. Turned off with agents
    #: on them, their calls speak in a Sarvam voice of the same gender.
    gnani_voices_enabled: bool = False
    #: Clients have been told that Gnani will be sent what their agents say (DPA clause 5), as an
    #: operator records it. `gnani_voices_enabled` cannot be switched on before.
    gnani_disclosed: bool = False
    #: The accounts that may choose and speak with Gnani's voices before they are on for every
    #: client, so that somebody can hear them on a real phone: comma-separated ids, ours or ones
    #: that agreed, because clients at large have not been told yet. A string for
    #: `retrieval_shadow_tenant_ids`' reason; a malformed id is dropped.
    gnani_test_tenant_ids: str | None = Field(default=None, max_length=2000)
    #: How many Gnani sockets our account may hold at once (20 on their Free and Pay as you go
    #: plans: docs.gnani.ai `resources/limits-and-billing`, read 19 Dec 2026; an Enterprise contract
    #: states its own), and how many of them are left free: a caller who cuts in is given a new
    #: socket while the old one is being closed, and the two count together for a moment.
    gnani_connection_limit: int = Field(default=20, ge=1, le=10_000)
    gnani_connections_spare: int = Field(default=2, ge=0, le=100)
    #: Bolna's API key (Settings -> Developers in their console). A sub-account key works the
    #: same way. Absent means the Bolna engine reports itself unconfigured and cannot be
    #: switched to.
    bolna_api_key: str | None = Field(default=None, max_length=256)
    #: The addresses Bolna sends webhooks and in-call tool requests from, comma separated
    #: (VERIFIED-VENDOR-DOCS, `bolna-findings/snapshots/2026-12-02/pages/docs/post-call/
    #: polling-call-status-webhooks.md`). Bolna does not sign a delivery, so these and the
    #: secret in the webhook address are what prove one.
    bolna_webhook_source_ips: str = Field(
        default="13.203.39.153,13.126.9.249,13.202.133.53", max_length=512
    )
    #: The phone carrier Bolna runs our agents' audio on (`tools_config.input/output.provider`).
    bolna_telephony_provider: Literal["plivo", "exotel", "trunk"] = "plivo"
    #: Our account's simultaneous-call limit at Bolna (`GET /user/me`, `concurrency.max`;
    #: `bolna-findings/snapshots/2026-12-02/pages/docs/api-reference/limits.md`). The default
    #: is the published paid-account starting figure.
    bolna_max_concurrent_calls: int = Field(default=10, ge=1, le=5000)
    #: Dollars left in our Bolna wallet under which an operator is told, hourly; 0 never tells.
    #: An empty wallet places no call and answers none. The default is Bolna's smallest top-up.
    bolna_low_wallet_usd: int = Field(default=10, ge=0, le=100_000)
    #: Whether WHYB Voice's test lines (`trial_caller_number`, `forwarding_test_second_number`)
    #: held in our Bolna account answer a caller with a short fixed message and hang up
    #: (`apps/api/campaigns/platform_line_answer.py`). Off by default because every answered
    #: call is billed by Bolna per minute and runs on our speech and model keys, and no client
    #: pays for it.
    bolna_trial_line_answers: bool = False
    #: The phone carrier our own call loop (`ENGINE=pipecat`) searches and rents NEW numbers on.
    #: A number already held stays on its own carrier, which its handle names, and everything
    #: done with it goes there (`apps/api/engine/carriers.py`).
    carrier: Literal["plivo", "exotel"] = "plivo"
    plivo_auth_id: str | None = Field(default=None, max_length=64)
    plivo_auth_token: str | None = Field(default=None, max_length=128)
    #: Calls a second our dials on Plivo are spaced to (`engine/dial_pace`): the account's plan
    #: CPS, 2 by default on an India Professional account. Above it Plivo queues the dial.
    plivo_calls_per_second: int = Field(default=2, ge=1, le=100)
    #: Whether each newly imported campaign contact is looked up once at Plivo's Lookup API,
    #: which says whether the number is a landline (`apps/workers/plivo_reads`). Off by default:
    #: each lookup is charged, and whether Lookup answers for Indian numbers on our account is
    #: unknown until an operator has tried one in Plivo's console.
    plivo_lookup_on: bool = False
    #: Days a looked-up line type is kept, so a number on several lists is paid for once.
    plivo_lookup_keep_days: int = Field(default=180, ge=7, le=730)
    #: What Plivo's API counts our balance, a call's charge, its price list and a number's rent in,
    #: each confirmed
    #: by an operator against Plivo's console or an invoice; None while nobody has, and then the
    #: figure is shown as stated and never judged (`apps/api/engine/plivo_units`). One each, because
    #: one being dollars proves nothing about the others.
    plivo_balance_currency: Literal["INR", "USD"] | None = None
    plivo_charge_currency: Literal["INR", "USD"] | None = None
    plivo_price_list_currency: Literal["INR", "USD"] | None = None
    plivo_rent_currency: Literal["INR", "USD"] | None = None
    #: The rupees Plivo itself counts for one dollar, for its dollar figures only: our own costs
    #: never convert at it. None until an operator has worked it out from Plivo's console.
    plivo_inr_per_usd: Decimal | None = Field(default=None, gt=1, le=1000)
    #: How far Plivo's published India rate or rent may sit from what an operator attested, in
    #: percent of the attested figure, before the daily check alarms.
    plivo_price_drift_pct: int = Field(default=10, ge=1, le=100)
    #: The rupees of Plivo balance under which an operator is told, and paged, read every five
    #: minutes (`workers/carrier_balance`); 0 never tells. An India account cannot top itself up
    #: and every call stops at nothing. The warning is one smallest card top-up (₹2,000), the
    #: critical figure a quarter of it.
    plivo_balance_warning: int = Field(default=2000, ge=0, le=10_000_000)
    plivo_balance_critical: int = Field(default=500, ge=0, le=10_000_000)
    #: How far, in percent, Plivo's own charges for a day may sit from what our attested line
    #: price makes of the same calls before an operator is told (`workers/carrier_charges`).
    carrier_charge_tolerance_pct: int = Field(default=10, ge=1, le=100)
    #: How far, in percent, our own call loop's count of a call's tokens, voice characters or
    #: audio seconds may sit from the provider's own count before an operator is told
    #: (`worker/voice_service._alarm_on_counts`).
    provider_count_tolerance_pct: int = Field(default=10, ge=1, le=100)
    #: Plivo application ids an operator has looked at and accepted on our account, comma
    #: separated. The daily account sweep (`workers/plivo_hygiene`) alarms on every other
    #: application that our code did not make; it never deletes one.
    plivo_known_applications: str = Field(
        default="", max_length=1024, pattern=r"^([A-Za-z0-9_-]+(,[A-Za-z0-9_-]+)*)?$"
    )
    exotel_account_sid: str | None = Field(default=None, max_length=64)
    exotel_api_key: str | None = Field(default=None, max_length=128)
    exotel_api_token: str | None = Field(default=None, max_length=128)
    #: Exotel's API host for our account's region (`api.in.exotel.com` is Mumbai).
    exotel_api_host: str = Field(
        default="api.in.exotel.com", max_length=64, pattern=r"^[a-z0-9.-]+\.exotel\.com$"
    )
    #: The Exotel flow an answering number runs: one Voicebot step whose address is
    #: `<webhook base>/hooks/v1/carrier/exotel/answer`. Made once by hand in Exotel's console,
    #: because its API makes none.
    exotel_flow_id: str | None = Field(default=None, max_length=32, pattern=r"^\d+$")
    #: That flow has the steps that put a caller through to a person and bring them back
    #: (`runbooks/carriers.md`). Off, a caller on an Exotel line is offered a call-back instead.
    exotel_flow_transfers: bool = False
    #: Simultaneous calls the carrier account may run for our own loop, inbound and outbound.
    pipecat_max_concurrent_calls: int = Field(default=10, ge=1, le=5000)
    #: The most of those one business may have at once, as a share, its callers and its campaigns
    #: together (`engine/business_places`). Its plan's own limit can make it less.
    own_loop_places_per_business_pct: int = Field(default=70, ge=10, le=100)
    #: How long a caller and the person they were put through to may talk. The carrier ends
    #: the call there; the agent's own limit has ended the agent's part long before.
    hand_over_max_minutes: int = Field(default=120, ge=5, le=240)
    #: How many times one caller may be put through. After one that nobody picks up the caller
    #: comes back to the agent, and each try is half a minute of ringing to them.
    hand_over_tries: int = Field(default=1, ge=1, le=3)
    #: How many times one caller whose line to our loop broke is connected to it again. Each time
    #: they hear about two seconds of silence and the agent's sorry; a stream that cannot stay up
    #: is given up after this many, and the business's own phone is rung or the call ends. 0
    #: connects nobody again.
    own_loop_reconnects: int = Field(default=2, ge=0, le=3)
    #: How long a phone our own loop dials rings before the call counts as unanswered, and how
    #: long the person a caller is put through to is rung before the caller comes back.
    own_loop_ring_seconds: int = Field(default=30, ge=15, le=60)
    hand_over_ring_seconds: int = Field(default=30, ge=10, le=60)
    #: With no copy of our loop ready on Pipecat Cloud, how long a dial waits for one to start
    #: before it is put off and tried again (`apps/api/engine/loop_wake.py`). 0 dials at once, and
    #: whoever picks up hears silence until a copy has started.
    own_loop_wake_wait_seconds: int = Field(default=25, ge=0, le=45)
    #: The businesses whose callers are put through warm on Plivo (`engine/plivo_mpc`): the
    #: person hears who is calling and why, and takes the call with a key, before the caller is
    #: joined. Comma-separated account ids; empty means every hand-over is the plain transfer.
    #: A string for `retrieval_shadow_tenant_ids`' reason; a malformed id is dropped.
    warm_hand_over_tenant_ids: str | None = Field(default=None, max_length=2000)
    #: The key the person presses to take a warm hand-over.
    warm_hand_over_accept_key: Literal[
        "0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "*", "#"
    ] = "1"
    #: How long past the ringing a warm hand-over waits for the person to hear who is calling
    #: and press the key, before the caller goes back to the agent.
    warm_hand_over_accept_seconds: int = Field(default=30, ge=10, le=90)
    #: An mp3 or wav address the caller hears while the person is rung on a warm hand-over.
    #: Empty: silence. It must be reachable by the phone company.
    warm_hand_over_hold_music_url: str | None = Field(
        default=None, max_length=500, pattern=r"^https://\S+$"
    )
    #: An opening held for the other person's hello starts after this much silence, where the
    #: client set no wait of their own.
    own_loop_opening_wait_ms: int = Field(default=4000, ge=500, le=10_000, multiple_of=100)
    #: How our own loop ends a call (`voice_session.CallManners`): the quiet after a goodbye, the
    #: least time a person gets to answer "are you still there?", and how long before the limit
    #: the agent is told to finish.
    own_loop_goodbye_wait_ms: int = Field(default=1500, ge=500, le=10_000, multiple_of=100)
    own_loop_nudge_answer_ms: int = Field(default=4000, ge=1000, le=20_000, multiple_of=100)
    own_loop_wrap_up_seconds: int = Field(default=30, ge=10, le=120)
    #: An agent stopped for credit says one sentence and goodbye. These bound a caller who stays:
    #: the whole call, and the silence after which it closes.
    stopped_agent_call_seconds: int = Field(default=60, ge=30, le=300)
    stopped_agent_silence_seconds: int = Field(default=8, ge=3, le=30)
    #: Send a paying, verified client's certificates to the phone company with nobody pressing
    #: (`campaigns/papers_by_itself`, D-1134). Off, each waits for an operator's press.
    number_papers_auto_send: bool = True
    #: Hang up a call Plivo still has live after our records closed it, or that no record of ours
    #: explains (`workers/carrier_reconcile`). Off, each is only reported.
    plivo_orphan_hang_up: bool = True
    #: How long such a call is left first. Our records close a call only after Plivo said it was
    #: over, and Plivo's own list drops a call within seconds, so ten minutes is two live sweeps:
    #: one slow reading never cuts a call.
    plivo_orphan_grace_minutes: int = Field(default=10, ge=5, le=120)
    #: How long a dial may wait in Plivo's queue (calls over the account's calls a second wait
    #: there) before it is cancelled. Kept under the 15 minutes after which a dial nothing was
    #: heard of is closed (`workers/voice_calls.GIVE_UP_AFTER`), so a dial never rings for a call
    #: our records have already closed.
    plivo_queued_max_minutes: int = Field(default=5, ge=1, le=14)
    #: Where a phone call's audio is streamed: our call loop's public `wss://` address. On
    #: Pipecat Cloud it is the regional gateway (`wss://ap-south.api.pipecat.daily.co`), on our
    #: own server its own name. Read when a call is answered, so a change moves the next call.
    voice_worker_stream_url: str | None = Field(
        default=None, max_length=255, pattern=r"^wss://[^\s?]+$"
    )
    #: Pipecat Cloud's name for our deployed loop (`<agent>.<organization>`), sent as
    #: `serviceHost` on the stream address so the gateway starts it. Empty on our own server.
    voice_worker_service_host: str = Field(
        default="", max_length=128, pattern=r"^([a-z0-9-]+\.[a-z0-9-]+)?$"
    )
    #: The secret the call loop presents on every request to our API, and the key the
    #: one-call tokens are signed with. Console-managed; set the same value as the loop's
    #: `WORKER_API_TOKEN`.
    voice_worker_api_token: str | None = Field(default=None, min_length=32, max_length=256)
    #: The call loop's delay measure may fetch our provider keys with the loop's secret alone
    #: (`apps/api/worker/voice_measure.py`). Off, a key reaches the loop only with a real call.
    voice_worker_measure_keys: bool = False
    #: Where our call loop runs. `own_server`: a server of ours at `voice_worker_stream_url`,
    #: asked over its `/healthz`, and nothing is sent to Pipecat Cloud. `pipecat_cloud`: Pipecat
    #: Cloud's gateway in that address, the agent `voice_worker_service_host`, read and run
    #: through its REST API (`apps/api/engine/pipecat_cloud.py`).
    voice_worker_runs_on: Literal["own_server", "pipecat_cloud"] = "own_server"
    #: The address of the place the loop does not run on now, of the same kind as
    #: `voice_worker_stream_url`. Moving the loop swaps the two
    #: (`apps/api/ops/loop_place_routes.py`).
    voice_worker_standby_url: str | None = Field(
        default=None, max_length=255, pattern=r"^wss://[^\s?]+$"
    )
    #: While the loop runs on our own server and that takes no calls, Pipecat Cloud takes the new
    #: ones. Nothing until its address and name are both saved (`whyb_shared.loop_places`).
    voice_worker_stand_in: bool = True
    #: When the loop's own server is said to be in trouble (`workers/voice_server_watch`). The
    #: processor time another machine on the same host took ("steal") is what a shared vCPU costs.
    voice_server_disk_percent: int = Field(default=80, ge=50, le=99)
    voice_server_steal_percent: int = Field(default=10, ge=1, le=100)
    voice_server_certificate_days: int = Field(default=21, ge=1, le=90)
    #: Pipecat Cloud's private API key (Dashboard > Settings > API Keys > Private), which every
    #: route we use takes as a bearer token. Server-side only.
    pipecat_cloud_private_key: str | None = Field(default=None, max_length=256)
    #: The secret set the deployed loop reads `WORKER_API_BASE_URL` and `WORKER_API_TOKEN` from
    #: (`apps/voice-worker/pcc-deploy.toml`). Rotating `voice_worker_api_token` rewrites it.
    pipecat_cloud_env_set: str = Field(
        default="whyb-voice-worker-secrets",
        max_length=255,
        pattern=r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$",
    )
    #: The speech models our own keys run on Bolna and on our own loop. The voice itself is
    #: chosen per agent: Clear speaks on Sarvam, Studio on Cartesia.
    own_stack_stt_model: str = Field(default="saaras:v4", max_length=64)
    own_stack_clear_tts_model: str = Field(default="bulbul:v4-flash", max_length=64)
    own_stack_studio_tts_model: str = Field(default="sonic-3.6", max_length=64)
    #: The models that take over on Bolna when the one that hears (Google's) or the one that
    #: answers (Sarvam's) fails during a call, each on a key of ours.
    bolna_backup_stt_model: str = Field(
        default="gemini-3.5-transcribe-live", min_length=1, max_length=64
    )
    bolna_backup_llm_model: str = Field(
        default="sarvam-105b-conversations", min_length=1, max_length=64
    )
    #: What an agent's search of the business's knowledge hands back during a call, where the
    #: engine searches through us: the most passages, and the most letters of them. The model
    #: reads them between two turns, so more is slower.
    in_call_knowledge_passages: int = Field(default=4, ge=1, le=10)
    in_call_knowledge_chars: int = Field(default=2400, ge=500, le=8000)
    #: How an agent on our own loop knows the caller has finished, when an operator set none of
    #: its own. `timer`: the pause alone. `ear`: it
    #: also waits through a pause in the middle of a sentence or of a phone number, read from the
    #: words. `timer_v2`: as `ear`, and the model is asked when the words cannot say.
    own_loop_turn_detection: Literal["timer", "ear", "timer_v2"] = "ear"
    #: The longest an agent on our own loop waits for a caller who stopped in the middle of a
    #: sentence, and in the middle of a phone number, before it answers what it has.
    own_loop_unfinished_wait_ms: int = Field(default=1200, ge=0, le=5000)
    own_loop_number_wait_ms: int = Field(default=2500, ge=0, le=8000)
    #: A fan or a road can keep the recogniser hearing speech after the caller has finished. With
    #: no new word for this long, they have.
    own_loop_noise_wait_ms: int = Field(default=2000, ge=500, le=10_000)
    #: With early answers, ask the model once the line has been quiet this long, sooner than the
    #: recogniser says so; 0 waits for it. More answers are begun and thrown away, each charged.
    own_loop_ask_after_quiet_ms: int = Field(default=0, ge=0, le=1000, multiple_of=10)
    #: Keep each agent's opening as sound, made when it is saved, so a call need not wait for a
    #: voice to say it (D-1145). Off, every opening is spoken live.
    own_loop_opening_ahead: bool = True
    #: How sure the recogniser must be that a sound is speech, and how long the sound must last.
    #: Both are Sarvam's own defaults
    #: (`own-loop-findings/2026-12-02/sarvam/speech-to-text_realtime-streaming.md`, 0.3 and 250):
    #: higher keeps noise out and may miss a short "haan".
    own_loop_speech_threshold_percent: int = Field(default=30, ge=5, le=95)
    own_loop_min_speech_ms: int = Field(default=250, ge=50, le=1000)
    #: Pipecat's own machinery in our loop (`voice_session.CallManners`, `LoopTuning`). Each
    #: default is the one Pipecat documents (`own-loop-findings/2026-12-11/pipecat-docs/`):
    #: a mailbox check holds the opening until it knows a person answered, judging after
    #: `voicemail_quiet_ms` of quiet (`extensions/voicemail.md:44`, 1.0 s) and leaving a message,
    #: when on, after `voicemail_message_wait_ms` (`:51`, 2.0 s); keys are one entry after
    #: `keypad_wait_ms` (`utilities/dtmf-aggregator.md:36`, 2.0 s); an early answer is dropped
    #: after `speculation_timeout_ms` (`utilities/turn-management/user-turn-strategies.md:582`,
    #: 5.0 s); a call with nothing said either way ends after `idle_seconds`
    #: (`pipeline/pipeline-idle-detection.md:60`, 300; 0 never); a stalled call is reported
    #: after `heartbeat_seconds` (`pipeline/heartbeats.md:69`, 10; 0 never). `voice_failover`
    #: lets a Studio or Gnani voice that fails be stood in for by a Sarvam voice instead of ending
    #: the call. `first_sound_ms` is how long a Gnani voice has to begin a sentence before the
    #: stand-in says it: under the 1.5 s a filler line waits by default, and over what any voice we
    #: have timed takes.
    own_loop_voicemail_hold_opening: bool = True
    own_loop_voicemail_quiet_ms: int = Field(default=1000, ge=300, le=5000, multiple_of=100)
    own_loop_voicemail_message: bool = False
    own_loop_voicemail_message_wait_ms: int = Field(
        default=2000, ge=500, le=10_000, multiple_of=100
    )
    own_loop_keypad_wait_ms: int = Field(default=2000, ge=500, le=10_000, multiple_of=100)
    own_loop_speculation_timeout_ms: int = Field(default=5000, ge=500, le=30_000, multiple_of=100)
    own_loop_idle_seconds: int = Field(default=300, ge=0, le=7200)
    own_loop_stall_seconds: int = Field(default=10, ge=0, le=600)
    own_loop_voice_failover: bool = True
    own_loop_first_sound_ms: int = Field(default=1200, ge=300, le=5000, multiple_of=100)
    #: What our loop stops before a caller hears it, by group (`speech_stops.HANDLING` names the
    #: kinds of each): lines said before, steps given too fast, words a voice should not read out,
    #: and guesses. Off, every sentence of the group is said as the model wrote it.
    own_loop_stop_repeats: bool = True
    own_loop_stop_steps: bool = True
    own_loop_stop_wording: bool = True
    own_loop_stop_guesses: bool = True
    #: When nothing of a reply could be said, the model is asked once more. The limit is how long
    #: that answer may take before the original line is said after all, and the filler is when a
    #: thinking line covers the wait.
    own_loop_ask_again: bool = True
    own_loop_ask_again_limit_ms: int = Field(default=2000, ge=500, le=6000, multiple_of=100)
    own_loop_ask_again_filler_ms: int = Field(default=700, ge=200, le=5000, multiple_of=100)
    #: With no word of an answer after this long the same question is asked again beside the first,
    #: and whichever speaks first is said (`voice_worker/gemini_turns`). Our answers begin in about
    #: a second and one in ten takes much longer. 0 is off: a slow answer is then given up and asked
    #: again after three seconds. The share is the most of those for each hundred answers, so a
    #: Google that is slow for everybody is not asked twice as much.
    own_loop_second_request_ms: int = Field(default=1200, ge=0, le=2900, multiple_of=100)
    own_loop_second_request_share_pct: int = Field(default=25, ge=0, le=100)
    #: Another model of our Google key, asked where the agent's own is slow, busy or failing. Unset,
    #: the same model is asked again. Saving it is refused until its price is attested
    #: (`agents/own_model.assert_second_model_offerable`).
    own_loop_second_model: GoogleDirectModel | None = None
    #: How long after the caller's last sound a waiting line covers an answer that is being looked
    #: up, which asks the model twice. An ordinary reply is heard in about 1.7 seconds (ESTIMATE,
    #: the call audit of 19 Dec 2026), and a line before one of those is what the founder heard too
    #: often (D-1061), so this is half a second past it.
    own_loop_lookup_filler_ms: int = Field(default=2200, ge=1000, le=10_000, multiple_of=100)
    #: Earlier calls with a caller an agent that remembers them is told about, where the engine
    #: keeps no memory of its own (`crm/caller_lookup.earlier_calls`, D-1098). Each is read on
    #: every turn of the call.
    caller_memory_calls_recalled: int = Field(default=3, ge=1, le=10)
    #: The model of our Google key an agent answers calls with when it names none of its own.
    #: Saving it is refused unless `agents/llm_models.own_model_offerable_models` offers it:
    #: key installed, price attested, and no Google access limit (`IN_CALL_MODEL_DEFAULT`,
    #: D-817).
    in_call_model_default: GoogleDirectModel = IN_CALL_MODEL_DEFAULT
    #: The reply ceiling, in tokens, every agent with none of its own is published with
    #: (D-769). A reply that reaches it is cut off mid-sentence, so the default is the top of
    #: the range, not the vendor's 300 (`whyb_shared.engine.REPLY_TOKENS_DEFAULT` says why).
    call_reply_length: int = Field(
        default=REPLY_TOKENS_DEFAULT, ge=REPLY_TOKENS_MIN, le=REPLY_TOKENS_MAX
    )
    #: How long an opening that waits for the person's hello waits through silence before it
    #: plays, in milliseconds on whole tenths (D-901). Unset: the engine's own wait applies, and
    #: clients are not offered their own wait. Set, it is the default every agent without its
    #: own follows. Saving it republishes every live agent.
    call_opening_wait_ms: int | None = Field(default=None, ge=500, le=10_000, multiple_of=100)
    #: Seconds of caller silence before an agent asks whether they are still on the line, for
    #: every agent whose own and account values are unset. The floor is the founder's "at least
    #: 10 seconds" (6 Nov 2026: at 8 s a caller installing an app was asked twice). Saving it
    #: republishes every live agent.
    call_nudge_after_seconds: int = Field(default=15, ge=10, le=180)
    #: WHYB Voice's level of the call settings an agent and its account may each set
    #: (`agents/call_handling.platform_settings`), for every agent whose own and account
    #: values are unset. Each range is the per-agent column's CHECK (`agents/models.py`). Saving
    #: one republishes every live agent.
    #: The pause after the caller's last words (D-751).
    call_turn_silence_ms: int = Field(default=250, ge=200, le=3000)
    #: How many times an agent asks whether a quiet caller is still there (founder F9).
    call_nudge_count: int = Field(default=1, ge=1, le=5)
    #: Seconds of caller silence before the agent hangs up (founder F9, 12 Oct 2026).
    call_end_after_silence_seconds: int = Field(default=20, ge=5, le=180)
    #: Milliseconds before an unanswered question of the agent's is asked again, on whole
    #: tenths (D-835, D-907). "Never" stays a per-agent or account choice: a platform that
    #: never re-asks leaves a caller who missed the question in silence on every agent.
    call_reask_after_ms: int = Field(default=5000, ge=1500, le=10_000, multiple_of=100)
    #: Whether the agent says a short "haan ji" when a caller pauses mid-explanation (Bolna's
    #: `backchanneling`). Off by the founder's decision of 25 Nov 2026: off, the agent waits
    #: silently. Saving it republishes every live agent.
    call_acknowledgements: bool = False
    #: Whether our own call loop starts the model on a turn before the caller has finished
    #: (D-852). On, replies start sooner, but a run discarded because the caller kept talking is
    #: billed to our Google key; off, a reply starts only once the caller has finished, a little
    #: later. Saving it republishes every live agent.
    call_early_answers: bool = True
    #: Words a caller must say over the agent to stop it, 1 to 6. At 3 a one- or two-word answer
    #: ("Saturday", "afternoon") never stops it, so the agent talked over a Telugu caller giving
    #: short answers (founder, 23 Oct 2026). Saving it republishes every live agent.
    call_interrupt_words: int = Field(default=2, ge=1, le=6)
    #: How adventurous every agent's wording is, in tenths (0 to 2). Tenths so the console edits
    #: a whole number. Stated on every agent so a change of an engine's default cannot move it
    #: (D-1088). Saving it republishes every live agent.
    call_temperature_tenths: int = Field(default=3, ge=0, le=20)
    #: Milliseconds of quiet before the filler line is said (200 to 5,000). 3,500: at 900
    #: (D-835, 20 Oct 2026) and again at 2,000 the filler came before most replies, since on
    #: the production call of 29 Nov 2026 the typical wait for an answer was 2.6 s (founder:
    #: the agent "was frequently saying okka second before responding", D-1061). Saving it
    #: republishes every live agent.
    call_thinking_delay_ms: int = Field(default=3500, ge=200, le=5000)
    #: Milliseconds after one filler before another may be said (1,000 to 10,000). Saving it
    #: republishes every live agent.
    call_thinking_repeat_ms: int = Field(default=2500, ge=1000, le=10_000)
    #: The percent of each client's calls per IST week drawn for a person to review
    #: (`quality/sampling.qa_sample_rate`; SURFACES §1 set 5). A tenant with any calls
    #: still gets at least one drawn. Read by the weekly draw; weeks already drawn keep
    #: their sample.
    qa_sample_percent: int = Field(default=5, ge=1, le=100)
    #: How long a caller should wait for a reply, in milliseconds, from the moment they stop
    #: speaking to the first word of the actual answer as the voice platform measures it per
    #: call (`CallQuality.answer_ms_*`; a filler line does not end it, D-902): the TYPICAL
    #: wait (the calls' median) and the SLOW one (the
    #: calls' p90; a call is over target when its own p90 exceeds it). 1,600 / 2,200 are the
    #: founder's targets of 27 Oct 2026 (D-896), which replaced one 500 ms goal the model alone
    #: cannot meet (its first word takes about a second).
    #: The admin "Voice response time" screen judges against them (D-770).
    reply_time_typical_target_ms: int = Field(default=1600, ge=100, le=10_000)
    reply_time_slow_target_ms: int = Field(default=2200, ge=100, le=10_000)
    #: A public page of the fleet's weekly reply speed by language (D-944). The founder has
    #: not decided to publish one, so it is off and no public route serves the figures while
    #: it is; the admin "Reply speed by language" screen shows the data such a page would use.
    public_quality_page_enabled: bool = False
    #: Put the client's published knowledge in each agent's instructions, all of it when it fits
    #: and otherwise what callers ask about most (`apps/api/agents/hot_facts.py`, D-1142), so those
    #: answers need no search mid-call. Off, every fact is looked up. Saving it republishes every
    #: live agent.
    hot_facts_enabled: bool = True
    #: The most characters of it one agent carries. Every character is re-read on every reply,
    #: so this bounds what a reply costs.
    hot_facts_max_chars: int = Field(default=6000, ge=0, le=12_000)
    #: The public `https://` origin of `apps/api` (e.g. `https://api.whybvoice.com`) that an
    #: engine's in-call tools call (`reliability/engine_actions.py`).
    #: Not `webhook_base_url`: that is voice-runtime's face, which may not write the DNC list
    #: or the call-back book (hard rule 3). `https://` only, since the tool request carries the
    #: agent's secret. Baked into each tool at publish.
    engine_actions_base_url: str | None = Field(
        default=None, max_length=255, pattern=r"^https://[^\s]+$"
    )
    #: The hourly sweep that gives each agent's own engine agent to the line or campaign that
    #: uses it, or retires it (D-1019, `agents/engine_retirement`). Off: it runs only when an
    #: operator runs it for one client from the admin console.
    agent_engine_retirement_sweep: bool = False
    #: Whether a publish makes an agent an engine agent of its own (D-1019). Off, an agent is
    #: an employee and holds no slot: only its live inbound lines and its running or paused
    #: campaigns hold engine agents, so a publish writes the agent's row and republishes
    #: those. An agent that already holds one keeps having it updated either way. On by
    #: default until every client's agents have been handed to their lines and campaigns.
    agents_hold_engine_agent: bool = True
    #: THE SHARED TRIAL NUMBER (D-697): the one number every free-trial test call rings
    #: from. It must be a number held on the engine's account (a platform-held number) and
    #: recorded against no client; a trial call places from it, and its own line is a
    #: never-answering agent that tells a caller who rings back what the number is (D-742). Unset,
    #: trial calling says it is not available yet.
    trial_caller_number: str | None = Field(default=None, max_length=13, pattern=r"^\+91\d{10}$")
    #: WHO ANSWERS A CLIENT WHO ASKS FOR A PERSON (W12.3): the WHYB Voice support number,
    #: offered from the console's Help menu as a WhatsApp chat or a call, and the hours it is
    #: answered, in the words the client reads ("Mon-Sat, 10am-6pm IST"). The founder has not
    #: named a support owner, so both are unset and Help offers no way to reach a person
    #: until both are set.
    support_contact_phone: str | None = Field(default=None, max_length=13, pattern=r"^\+91\d{10}$")
    support_contact_hours: str | None = Field(default=None, max_length=80)
    #: How many test calls one trial account may place per IST day (D-697).
    trial_daily_call_cap: int = Field(default=10, ge=1, le=100)
    #: How many calls one account may place to one person in a rolling 24 hours, counted
    #: across every dial path (D-1046, `compliance/pacing`). A test call to the owner's own
    #: attested number is not counted against it: the trial's daily cap above bounds those.
    person_daily_call_cap: int = Field(default=3, ge=1, le=10)
    #: Calls one account's API keys may place in one IST day (D-1047): lower on a free
    #: trial, where we pay for the minutes. The spend caps and the wallet stay the real
    #: ceiling; this bounds how fast a leaked or looping key can dial.
    api_daily_calls_trial: int = Field(default=20, ge=0, le=1000)
    api_daily_calls_paid: int = Field(default=500, ge=1, le=100000)
    #: The longest a trial test call may run (`CallContext.max_call_seconds`, whose bounds
    #: these are).
    trial_call_max_seconds: int = Field(default=180, ge=60, le=1200)
    #: The longest call of an agent that has no length of its own (`agents.
    #: max_call_duration_s`), the cost-runaway guard (SURFACES §2b). The range is the
    #: column's CHECK (`agents/models.CALL_CAP_MIN_S`..`CALL_CAP_MAX_S`); an engine with a
    #: lower ceiling of its own holds it to that (`agents/service.effective_call_cap`).
    #: Saving it republishes every live agent.
    agent_call_cap_default_seconds: int = Field(default=600, ge=60, le=3600)
    #: The Studio minutes one free-trial account may use on test calls (D-727). Studio speaks
    #: on our Cartesia key, so a trial's Studio minutes cost us the voice-only rate plus the
    #: synthesis; once reached, a Studio test call is refused and Clear ones go on. 0 refuses
    #: every Studio test call.
    trial_studio_minutes: int = Field(default=15, ge=0, le=1000)
    #: A caller who names a call-back day but no time is offered this call's own time of day
    #: on that day, rounded up to this many minutes (`calling_window.offer_on_day`, D-1088).
    callback_offer_round_minutes: int = Field(default=30, ge=1, le=60)
    #: How many days after a call the engine is taken to keep its recording, the deadline a
    #: missing copy of ours is counted down to (`workers/recording_watch`). Bolna's
    #: documentation states no retention (bolna-findings/snapshots/2026-12-02), so this is
    #: an operator's figure, set from Bolna's written answer once there is one.
    engine_recording_keep_days: int = Field(default=30, ge=1, le=3650)
    #: The prompt size, in characters, an own-model cost floor is struck at before any live
    #: agent or measured call gives one (`billing/own_model_prompt`, source 3). Neither engine
    #: caps a prompt, so this is an operator's figure; it errs high, raising a floor.
    rate_floor_assumed_prompt_chars: int = Field(default=20_000, ge=1_000, le=200_000)
    #: The name of the agent a new account starts with: the free trial's agent and the paid
    #: tiers' starter agent (founder, 16 Nov 2026; `agents/default_agent`). No full stop or
    #: line break, so `first_run/names.identity_with_name` can find it again in the script.
    default_agent_name: str = Field(
        default="Anjali", min_length=1, max_length=60, pattern=r"^[^.\r\n]+$"
    )
    #: The voice that agent starts with, one the admin added and enabled for clients. Unset,
    #: a new account gets the best woman's voice for its language, Studio first
    #: (`agents/voice_pick`). A write naming a voice not on offer is refused.
    default_agent_voice_id: str | None = Field(default=None, min_length=1, max_length=255)
    #: The language a new agent starts in when nothing about the business names one, and the
    #: first language every picker shows (`agents/languages.platform_default_language`). A
    #: write naming a language not offered to every client is refused. Telugu by default
    #: (BRD §1); `agents.language_primary`'s server default stays the literal "te-IN".
    default_agent_language: str = Field(
        default="te-IN", min_length=5, max_length=5, pattern=r"^[a-z]{2}-IN$"
    )
    #: How many test calls one paying account may place per IST day (D-859), counted apart
    #: from the free trial's `trial_daily_call_cap`, whose default it shares.
    paid_test_daily_call_cap: int = Field(default=10, ge=1, le=100)
    #: The longest a paying account's test call from its own number may run, whatever the
    #: agent's own longest-call setting (D-904); never below `trial_call_max_seconds`. Within
    #: `CallContext.max_call_seconds`' bounds.
    own_number_test_max_seconds: int = Field(default=900, ge=60, le=1200)
    #: The staged agent languages clients may choose (D-855), comma-separated BCP-47 tags
    #: from `whyb_shared.languages.STAGED_LANGUAGE_IDS`. Empty, the default, offers
    #: Telugu, Hindi and English only. A write naming a language whose readiness record is
    #: incomplete is refused (`agents/languages.assert_staged_languages_may_switch_on`), and
    #: a row written around that check still offers nothing unready.
    staged_agent_languages_enabled: str = Field(
        default="", max_length=200, pattern=r"^[A-Za-z, -]*$"
    )
    #: The operator's own test accounts (comma-separated tenant ids) where a staged language
    #: whose sentences are reviewed is offered before it is switched on for everyone, so its
    #: one test call can be made (OPERATIONS §2 L-series). Empty means none. Never a paying
    #: client's account: an agent made there speaks a language not yet signed off.
    staged_language_test_tenant_ids: str | None = Field(default=None, max_length=2000)
    #: The second platform number the forwarding test rings from (D-746), so two calls can
    #: reach a client's published number at once. Held in our own account like the
    #: shared trial number; unset, a test places one call and reports concurrency untested.
    forwarding_test_second_number: str | None = Field(
        default=None, max_length=13, pattern=r"^\+91\d{10}$"
    )
    #: How many forwarding tests one client may run per IST day (D-746).
    forwarding_test_daily_cap: int = Field(default=3, ge=1, le=20)
    #: What one WhatsApp from WHYB Voice's own business account costs us, as the operator
    #: attests it from Meta's rate card (D-746). Unset, a send is metered unpriced.
    whatsapp_message_inr: Decimal | None = Field(default=None, ge=0, le=Decimal("10"))
    #: The free trial every new account starts with, signed up or invited (D-703, D-853).
    #: The `self_serve_` names predate D-853 and are kept because each is the key of a live
    #: console row. An operator's own trial for a client replaces this one. Bounded like
    #: `billing/trials`.
    self_serve_trial_days: int = Field(default=7, ge=1, le=365)
    self_serve_trial_free_minutes: int = Field(default=15, ge=1, le=1000)
    #: Months after purchase that credit bought in a pack lapses (D-840): 12, as Terms clause
    #: 6.1 promises. Applies only to credit bought after a change; the console refuses fewer
    #: than the Terms promise (`billing/credit_expiry.assert_expiry_may_switch_on`), and
    #: clearing it stops credit bought from then on expiring.
    credit_pack_expiry_months: int | None = Field(default=12, ge=1, le=60)
    #: The band one self-serve top-up must fall in (`billing/topup_band`). The floor stops
    #: the tiny test payments that cost more in provider fees than they add, and is also the
    #: least a first payment and a recharge may be; the ceiling is a typo guard, far more
    #: talk time than a small business buys at once. A save that would put the floor above
    #: the ceiling is refused.
    wallet_topup_min_inr: Decimal = Field(
        default=Decimal("100.00"), ge=Decimal("1"), le=Decimal("100000"), decimal_places=2
    )
    wallet_topup_max_inr: Decimal = Field(
        default=Decimal("100000.00"), ge=Decimal("1"), le=Decimal("1000000"), decimal_places=2
    )
    #: The wallet balance below which a client is warned, for every client that has not
    #: chosen its own line (`organizations.low_balance_alert_inr`, which 0 switches off).
    #: A warning, not a block: calls stop only at a balance of zero. At least a rupee, so
    #: the platform level cannot silently switch every client's warning off.
    wallet_low_balance_default_inr: Decimal = Field(
        default=Decimal("200.00"), ge=Decimal("1"), le=Decimal("100000"), decimal_places=2
    )
    #: Simultaneous calls on an engine with no call ceiling of its own (the fake engine), inbound
    #: and outbound together. An engine with its own ceiling uses that instead
    #: (`engine/dial_lines.outbound_line_pool`).
    carrier_concurrency: int = Field(default=3, ge=1, le=1000)
    # USD→INR for every cost a vendor quotes in dollars (number rentals, the console's
    # margin figures), stamped with its source wherever it reaches a ledger row (hard
    # rule 7).
    #
    # THIS IS NORMALLY UNUSED. `apps/workers/fx_pull.py` pulls a PUBLISHED reference rate
    # every five minutes into `fx_rate_observations`, and `core/fx.usd_inr_rate_now` uses
    # the newest published rate whatever its age (labelled stale past
    # `core/fx.MAX_QUOTE_AGE`). This typed value is used only when nothing has ever been
    # published, or when `usd_inr_rate_override` below says to use it regardless.
    #
    # BOUNDED BECAUSE IT IS MONEY AND IT IS CONSOLE-SETTABLE. `0` is type-valid and
    # makes every dollar-quoted cost nothing — the platform bills zero and nobody
    # notices until the month closes — so the floor is EXCLUSIVE. The ceiling is two
    # orders of magnitude above any plausible USD/INR rate: a fat-fingered `8800`
    # would overcharge every client by 100x, and an ops console is exactly where that
    # keystroke happens.
    usd_inr_rate: Decimal = Field(default=Decimal("95.00"), gt=0, le=1000)
    # An operator's explicit decision to convert at `usd_inr_rate` even while a published
    # rate exists — for the day a published source is believed wrong. A separate switch
    # rather than "the typed value wins whenever somebody set one", because the typed value
    # has a default and an old console edit, and neither of those is a decision to override
    # the market.
    usd_inr_rate_override: bool = False

    # BYOK models — canonical stack per D-36: Sarvam does STT + LLM + TTS, and per D-127
    # it also does the FIRST post-call extraction, permanently, because that pass reads
    # the RAW transcript (`workers/pipeline.py` hands `turn.text`, not `redacted.text`, to
    # the extractor so a "callback number" field gets the actual digits) and G-2 forbids
    # raw PII reaching Google. `GEMINI_EXTRACTION_DEFAULT is False` is the greppable form
    # of that sentence (`workers/extraction.py`).
    sarvam_api_key: str | None = None
    # THE GOOGLE AI STUDIO (GEMINI DEVELOPER API) KEY. It is a LIVE credential with real
    # readers: `ops/model_pricing.py` maps the `google` provider to it, the dashboard
    # copilot (`copilot/service.py`) and the OCR leg (`workers/document_ocr.py`) read it. Anyone
    # reasoning that an installed Gemini key is inert is
    # wrong.
    #
    # THERE IS NO REGION TO ASK FOR ON THIS API — VENDOR-PUBLISHED and confirmed. Google's
    # live Gemini discovery document
    # (`generativelanguage.googleapis.com/$discovery/rest?version=v1beta`, revision
    # `20260823`, read 27 Aug 2026) declares ONE global `rootUrl` and contains "region" and
    # "residen" zero times; their own SDK raises
    # `ValueError("Gemini API does not support project/location.")` before a packet leaves
    # the machine (`googleapis/python-genai`, `google/genai/_api_client.py`).
    #
    # THE DATA-USE HALF IS **SECONDARY**, and the label is load-bearing. Every Google host
    # publishing those terms is egress-blocked here (`ai.google.dev`, `policies.google.com`,
    # `aistudio.google.com`, and `web.archive.org` too), so nobody in this tree has read
    # them on a Google host. What is held is two independent verbatim mirrors of the Gemini
    # API Additional Terms, captured May 2025 and March 2026 by unrelated parties and
    # agreeing almost word for word. They say: on the UNPAID tier Google uses submitted
    # content and responses "to provide, improve, and develop Google products and services
    # and machine learning technologies", human reviewers "may read, annotate, and process
    # your API input and output", and "Do not submit sensitive, confidential, or personal
    # information to the Unpaid Services". The EEA/Switzerland/UK carve-out applying the
    # paid terms to free usage does NOT include India. For a Processor holding an Indian
    # SMB's callers' transcripts that is a disclosure we could not make. SECONDARY is strong
    # enough to keep a door SHUT and not strong enough to open one (hard rule 11).
    #
    # ⚠ **PAID DOES NOT MEAN UNLOGGED.** On the same SECONDARY evidence the paid terms log
    # prompts and responses for a limited period for abuse detection, permit authorised
    # employees to read flagged content, and state the data "may be stored transiently or
    # cached in any country" — an explicit disclaimer of residency, not a residency claim.
    # What an operator may attest is that the vendor does not TRAIN on submitted content
    # (`ops/dashboard_data_use_routes.py`, D-477); that is the one property the
    # dashboard-eligibility gate turns on.
    #
    # THE TWO BARS THAT STAND:
    # * The DASHBOARD assist leg. D-127 G-2 is a rule about RAW PII, and the unpaid tier's
    #   human-review disclosure is why this key is not an assist rung by default. D-477
    #   made that a MECHANISM: `agents/llm_models.dashboard_leg_reason` bars the `google`
    #   leg until an operator attests in the ops console that the Cloud project this key
    #   belongs to is on the paid tier AND has not opted its logs back into the unpaid
    #   terms. Attesting does not by itself switch the assistant onto Google — no dashboard
    #   chat leg is built for it — and the console says so.
    # * The FIRST POST-CALL EXTRACTION, which reads the raw transcript.
    #   `GEMINI_EXTRACTION_DEFAULT is False` (`workers/extraction.py`) is the greppable form
    #   of that sentence, and D-410 did not move it.
    #
    # ⚠ **NOTHING HERE GATES THE IN-CALL LEG.** A client who picks a Gemini agent sends RAW
    # CALLER SPEECH through this credential on every turn — strictly worse exposure than the
    # dashboard leg's redacted screen text. That is the founder's question, not a column's:
    # OPERATIONS §2 gate 41 owns it and names what closes it.
    gemini_api_key: str | None = None

    # OPENAI DIRECT — the `openai` leg's credential (D-456's third declared leg). ONE key,
    # unlike Azure's four: OpenAI's own API is a single OpenAI-compatible surface. How an
    # engine is handed it is an ENGINE concern (hard rule 2); this field carries only the
    # value the platform installs.
    #
    # INSTALLED BEFORE ITS LEG IS OFFERABLE, deliberately. A model is offerable only when
    # `agents/llm_models.offerable_models()` finds it selectable AND its provider's
    # credential installed AND its price attested, so a selectable `openai`-leg model
    # (`gpt-5.4-mini`) still reaches no client until this key exists and the founder attests
    # a price from their own OpenAI invoice (`ops/model_pricing.py`). Installing the
    # credential first is the ordinary order of those two operator acts.
    #
    # SEALED OUT OF THE PLAINTEXT TABLE BY ITS NAME (`api_key` is one of
    # `platform_config._SECRET_NAME_FRAGMENTS`), so `manageable_secret_keys()` picks it up
    # with no list to edit and `platform_secrets` holds it encrypted. Injected from the
    # secrets manager at deploy time, never a committed file, never logged. Bounded like the
    # Azure key: 512 is far above any real key and far below the megabyte a jsonb-replicated
    # string could carry.
    #
    # `applies: operator_step` (`core/platform_config.FIELD_APPLIES`): the in-call leg
    # authenticates from the engine's own credential store, so a rotation reaches a live
    # call only once an operator re-installs the key there.
    openai_api_key: str | None = Field(default=None, max_length=512)

    # AZURE OPENAI — BOTH LLM SURFACES, ONE RESOURCE (D-410). The in-call leg the engine
    # calls and the user-triggered dashboard AI read the same four values below.
    #
    # WHY FOUR RATHER THAN TWO, and it is Azure's shape rather than ours: the endpoint is
    # built from a RESOURCE name, the API addresses a DEPLOYMENT, and the deployment is
    # made FROM a model whose identity only the cost model needs. Three different strings
    # that every other OpenAI-compatible provider collapses into one, plus the key.
    #
    # WHAT IS NOT HERE, AND MUST NEVER BE: the REGION.
    # `whyb_shared.engine.AZURE_LOCATION` is a `Final` for the reason it says, and
    # `scripts/check_model_residency.py` fails the build on any `Settings` field whose
    # name says region, location or residency. Azure hides the region inside the resource
    # rather than in the URL, which makes `azure_openai_resource` the value that decides
    # residency in practice — read `AZURE_LOCATION` before changing it, and note that no
    # code here can check it. Since D-449 that constant reads `eastus2` and the product
    # makes NO Indian residency claim on either LLM surface; pointing this resource at an
    # Indian one would not restore the claim, it would just make the tree disagree with
    # its own declared posture.
    #
    # The GOOGLE CREDENTIALS THAT WERE HERE ARE GONE, deleted rather than deprecated:
    # `gcp_project_id` and `gcp_service_account_json` existed for the Vertex AI legs and
    # for nothing else, and D-410 removed the last reader of both. Google Sheets writes with
    # each client's own Google account since D-703, so no platform Google key exists. A
    # credential an operator can still install and then believe in is the `COHERE_API_KEY`
    # defect this file already recorded once.

    # The resource name — the `<resource>` in `https://<resource>.openai.azure.com`.
    #
    # ORDINARY CONFIG, not a credential: it is in every URL the client builds, and it is
    # the value an operator will get wrong first, so it belongs on the console screen
    # where they can see and correct it.
    #
    # BOUNDED BY THE HOSTNAME IT BECOMES, from the ONE pattern in the engine contract
    # rather than a second one typed here: `azure_openai_base_url()` interpolates this at
    # the FRONT of the authority, so a value carrying a `/` or a `.` addresses a different
    # host entirely (`whyb_shared.engine._AZURE_RESOURCE_RE` has the attack in full).
    # Refusing it here means the operator learns at the moment they type it, in a message
    # naming this field, rather than from a builder raising inside a publish.
    azure_openai_resource: str | None = Field(
        default=None, min_length=2, max_length=64, pattern=AZURE_RESOURCE_PATTERN
    )
    # The static API key the v1 surface authenticates with, sent as
    # `Authorization: Bearer <key>` (D-410).
    #
    # THIS FIELD IS THE WHOLE REASON THE VERTEX ROTATION MACHINERY IS GONE. A regional
    # Vertex endpoint took a Google OAuth2 access token and nothing else, so D-404 built a
    # 4-hourly refresher, a dead man watching it and a runbook for when it stopped. Azure
    # takes a string that does not expire; the refresher, its cron registration, its alarm,
    # its runbook and `in_call_llm_heartbeat_url` were deleted in the same change, because
    # a watchdog over a loop that no longer exists still reports health.
    #
    # SEALED OUT OF THE PLAINTEXT TABLE BY ITS NAME: `api_key` is one of
    # `platform_config._SECRET_NAME_FRAGMENTS`, so `managed_fields()` excludes it and
    # `platform_secrets` holds it encrypted. Injected from the secrets manager at deploy
    # time, never a committed file, never logged.
    #
    # Bounded generously rather than tightly. An Azure OpenAI key is short (tens of
    # characters), but a ceiling that tracked today's format would refuse tomorrow's on a
    # value an operator cannot work around; 512 is far above any key and far below the
    # megabyte a jsonb-replicated string could otherwise carry.
    azure_openai_api_key: str | None = Field(default=None, max_length=512)

    # --- Google OAuth (Calendar actions) -------------------------------------------
    # The PLATFORM's Google Cloud OAuth client — the founder holds one Google project and
    # all client calendar connections authorize against it. `..._client_secret` is picked
    # up as a `platform_secrets` value by the "secret" name fragment; the id and redirect
    # are plain config. All three are None until a Google project exists — an EXTERNAL
    # blocker (a vendor account), which is why Calendar actions refuse cleanly rather than
    # half-working when they are unset.
    google_oauth_client_id: str | None = Field(default=None, max_length=256)
    google_oauth_client_secret: str | None = Field(default=None, max_length=512)
    google_oauth_redirect_uri: str | None = Field(default=None, max_length=512)
    #: Where Google returns a person who chose "Continue with Google" (D-703): the sign-in
    #: page, not the Calendar connection page, so the two flows never share a callback. Same
    #: OAuth client as above; both addresses are registered on it.
    google_signin_redirect_uri: str | None = Field(default=None, max_length=512)
    #: The browser key Google's Picker needs to show a client their spreadsheets (D-703). Not
    #: a secret in the browser — Google restricts it by website — but kept out of plaintext
    #: config like every other key.
    google_picker_api_key: str | None = Field(default=None, max_length=256)
    #: The Google Cloud PROJECT NUMBER, which the Picker takes as its app id so the sheets a
    #: client picks are shared with this app (`drive.file`).
    google_cloud_project_number: str | None = Field(
        default=None, max_length=32, pattern=r"^\d{6,20}$"
    )

    # --- Zoho CRM and HubSpot OAuth (client CRM actions, D-700) -----------------------
    # The PLATFORM's own OAuth apps, which every client's CRM connection authorises
    # against, exactly like the Google client above. `..._client_secret` is a
    # `platform_secrets` value by its name fragment. None until the founder registers the
    # app (OPERATIONS gates A-1..A-3); the CRM connect buttons then say "not available yet".
    # `zoho_accounts_url` is the data centre the app is registered in; a client in another
    # Zoho data centre is answered through the `accounts-server` their consent returns
    # (zoho.com/accounts/protocol/oauth/multi-dc.html, read 9 Oct 2026).
    zoho_oauth_client_id: str | None = Field(default=None, max_length=256)
    zoho_oauth_client_secret: str | None = Field(default=None, max_length=512)
    zoho_oauth_redirect_uri: str | None = Field(default=None, max_length=512)
    zoho_accounts_url: str = Field(default="https://accounts.zoho.in", max_length=128)
    hubspot_oauth_client_id: str | None = Field(default=None, max_length=256)
    hubspot_oauth_client_secret: str | None = Field(default=None, max_length=512)
    hubspot_oauth_redirect_uri: str | None = Field(default=None, max_length=512)

    # --- WhatsApp through Meta's Embedded Signup (D-784) ------------------------------
    # WHYB Voice's OWN Meta app, through which every client connects their own WhatsApp
    # Business Account with WHYB Voice as the Tech Provider. Until the founder completes
    # Meta's business verification, app review and access verification and sets these,
    # the client's WhatsApp screen shows the paste-a-key path instead of a broken button
    # (`whatsapp/signup.signup_availability`). The app secret signs Meta's webhooks and
    # exchanges each client's signup code; it seals into `platform_secrets` by its name
    # fragment, as does the webhook verify token.
    meta_app_id: str | None = Field(default=None, max_length=32, pattern=r"^[0-9]{5,32}$")
    meta_app_secret: str | None = None
    #: The Embedded Signup configuration made in Facebook Login for Business > Configurations.
    whatsapp_signup_config_id: str | None = Field(
        default=None, max_length=32, pattern=r"^[0-9]{5,32}$"
    )
    #: The string pasted into App Dashboard > WhatsApp > Configuration > Verify token.
    whatsapp_webhook_verify_token: str | None = None
    #: Meta's rolling 7-day cap on new business customers: 10 by default, 200 once business
    #: verification, app review and access verification are complete
    #: (embedded-signup/overview.md, read 15 Oct 2026). Raised here by the operator when Meta
    #: raises it; the client screen stops offering signup when the week's count reaches it.
    whatsapp_onboarding_weekly_limit: int = Field(default=10, ge=1, le=100000)
    #: Offer clients on the WhatsApp Business app Meta's coexistence signup (send-only).
    #: Off until Meta confirms it is available for Indian numbers (OPERATIONS gate W-6).
    whatsapp_coexistence_enabled: bool = False
    #: How many days before Meta's stated expiry of a client's business token the owner is
    #: asked to reconnect, and the operator alarmed (`workers/whatsapp_meta.check_whatsapp_token`).
    whatsapp_reconnect_warning_days: int = Field(default=14, ge=1, le=60)

    # The DEPLOYMENT id — what the API actually addresses, and NOT the model name.
    #
    # ITS OWN FIELD BECAUSE AZURE MAKES IT ONE. Elsewhere `model` names a model; on Azure
    # an operator deploys a model under a name of their choosing and the request carries
    # THAT name, so it cannot be derived from `azure_openai_model` and must not be guessed
    # from it. `ModelConfig.llm_model` is where this value lands on the wire.
    #
    # ⚠ **THE ENGINE READS THIS NAME AND INFERS THE MODEL FROM IT.** VERIFIED-VENDOR-DOCS,
    # `bolna-findings/mirror/pages/providers/llm-model/azure-openai.md:69`: *"Azure
    # deployment names are chosen freely, so `model` here is often not the model name.
    # Keep the underlying model name inside the deployment name — `prod-gpt-5.4-mini`
    # rather than `prod-voice-01`. Bolna resolves the deployment to the model it serves,
    # and that resolution is what selects GPT-5 handling and the right default
    # `reasoning_effort`. A name it cannot resolve is treated as a non-GPT-5 model and
    # gets the wrong defaults."*
    #
    # HARMLESS FOR US TODAY AND A TRAP THE DAY IT IS NOT. `AzureOpenAIModel` is closed to
    # two GPT-4-class models, and "treated as a non-GPT-5 model" is the CORRECT handling
    # for both — so an opaque deployment id costs nothing right now. It stops being free
    # the moment a GPT-5 model is added to that Literal: a deployment named `prod-voice-01`
    # would then be served with GPT-4-era defaults on a GPT-5 model, silently, with no
    # error anywhere. Naming deployments after the model they serve costs nothing and
    # removes the failure in advance, so it is the instruction OPERATIONS §2's Azure gates
    # carry. The other half of that trap is in `AzureOpenAIModel`'s own comment.
    #
    # Bounded to the shape Azure accepts for a deployment id — letters, digits, hyphens
    # and underscores, up to 64 — so a value with a slash or a space cannot reach a URL.
    azure_openai_deployment: str | None = Field(
        default=None, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
    )
    # WHICH RETRIEVAL STORE ANSWERS A COLD LOOKUP (D-502). `compiled-facts` is T0 alone —
    # what shipped while the D-28 bake-off was open — and `pgvector` adds the T3 hybrid
    # store in the Postgres we already run.
    #
    # A SETTING RATHER THAN A CONSTANT because it is the seam the founder's exit clause
    # depends on: moving to a managed vendor is a third value here plus one adapter module,
    # with no caller touched. It is also the switch that turns the store OFF in one poll if
    # it misbehaves, without a deploy.
    #
    # It does not touch a call: the search an agent makes during one always asks our own store,
    # whatever this says (`worker/in_call_knowledge.py`, D-1142).
    #
    # A closed `Literal` rather than a bounded string: a typo must be refused at the console
    # and at boot, not resolved to a silent fallback, and a new store is a decision-log entry
    # rather than a value somebody typed.
    retrieval_provider: Literal["compiled-facts", "pgvector", "supermemory"] = "compiled-facts"
    # WHERE A SELF-HOSTED SUPERMEMORY ANSWERS, or None on every deployment that has none.
    #
    # `supermemory` is the third value above (TRD §6.3): box 3, running ON box 2 until the
    # first client. **It is never on the call path** — nothing in `apps/voice-runtime` reads
    # this.
    #
    # THREE FIELDS RATHER THAN ONE, because they fail differently and an operator fixes them
    # in different places: this is a URL on our own box, the next is a credential the vendor
    # generates at install, and the third names a MODEL whose price hard rule 7 has to be
    # able to look up. A deployment missing any of them runs the Postgres retriever and says
    # which one was missing (`retrieval/service.get_retriever`).
    #
    # ⚠ NOTHING IN THIS REPOSITORY HAS READ SUPERMEMORY'S API DOCUMENTATION. `supermemory.ai`
    # is egress-blocked from the build container (§8.5) and the product is not installed, so
    # every path, request key and response key the adapter uses is an ASSUMPTION collected in
    # `apps/api/retrieval/supermemory_wire.ASSUMED_CONTRACT`. That is why this is a BASE URL
    # and not a full endpoint: the half we know (which host and port an operator started it
    # on) is config, and the half we are guessing is in one correctable object.
    supermemory_base_url: str | None = Field(default=None, max_length=200, pattern=r"^https?://")
    # THE CREDENTIAL. Auto-generated at install and, on the local build, the ONE key for the
    # whole server — §8.4: scoped per-tenant keys are an Enterprise feature, so this key
    # addresses every tenant's documents and the tenant wall stays on our side of the wire.
    # Sealed into `platform_secrets` by name (`core/platform_config._SECRET_NAME_FRAGMENTS`
    # matches `api_key`), never plaintext in `platform_settings`.
    supermemory_api_key: str | None = None
    # WHICH MODEL THE SUPERMEMORY INSTALL EMBEDS WITH — read by hard rule 7's pre-flight, and
    # never sent. Spelled exactly as `billing/rates.llm_price_is_billable` expects (the same
    # identifier `usage_events.meta.model` would carry), because a search costs an embedding
    # on OUR vendor account and an unpriced one cannot reach `unit_cost_paid`.
    #
    # NO DEFAULT, deliberately. §8.3 mandates a non-local embedding provider on box 2's
    # current shape (a CPU-bound local encoder would contend with Postgres and the API for
    # the same core), and `SUPERMEMORY_EMBEDDING_MODEL` is set in THEIR environment — which
    # GitHub issue #1336 reports is sometimes ignored outright, state UNVERIFIED. Defaulting
    # this would be asserting which model is running on evidence we do not have; leaving it
    # None means the provider is not selected until an operator has looked.
    supermemory_embedding_model: str | None = Field(default=None, max_length=100)
    # WHICH STORE IS ASKED THE SAME QUESTION IN THE DARK, AND WHOSE QUESTIONS MAY BE ASKED.
    #
    # TRD §6.3. Step 15 retires `kb_chunks` in favour of box 3, and
    # nothing in this tree can yet say whether that trade wins or loses answers. These two
    # run the challenger against live traffic WITHOUT serving it: `retrieval/shadow.py`
    # returns the primary arm's own result object and writes the difference to a log line.
    #
    # `off` is the default and is the value an operator sets back to once they have their
    # number. The other two name the store that is asked SECOND — naming the store that is
    # already serving is a no-op the selector drops, because comparing an arm with itself
    # measures nothing and costs a round trip.
    retrieval_shadow_arm: Literal["off", "pgvector", "supermemory"] = "off"
    # WHOSE QUESTIONS. Comma-separated tenant uuids; **empty means nobody, so the switch
    # above spends nothing on its own.** Two settings rather than one because a shadow
    # search BUYS AN EMBEDDING and meters it against the tenant whose question it was — so
    # a platform-wide shadow switch would spend every client's AI quota on an experiment
    # they did not ask for. Enrolment is an operator act against a named account: ours, or
    # one that agreed.
    #
    # A STRING rather than a parsed list because `platform_settings` stores scalars and
    # every other list-shaped setting in this file takes the same shape; `retrieval/shadow.
    # shadowed_tenants` parses it and DROPS a malformed entry with a log line rather than
    # raising, because this is read on the request path and a typo must cost a comparison,
    # never an answer.
    retrieval_shadow_tenant_ids: str | None = Field(default=None, max_length=2000)
    # WHICH MODEL THE DEPLOYMENT WAS MADE FROM — read by the cost model, never sent.
    #
    # **THIS IS THE `gpt-4.1-mini` SWITCH** and the reason it is config rather than a
    # constant. Both allow-listed models are documented available in `AZURE_LOCATION` on
    # the mandated Regional Standard SKU since D-449 moved it to `eastus2`, so what
    # separates them is price — `gpt-4.1-mini` is 2.7x — and the operator who decides the
    # quality is worth it flips this and creates a matching deployment, with no deploy of
    # ours. (It shipped as a switch for a WEAKER reason: under `southindia` the default's
    # own regional availability was unconfirmed and, on the vendor's matrix, absent. See
    # `AZURE_OPENAI_DEFAULT_MODEL`.)
    #
    # `applies: live`, and the pairing is the part to get right: this and
    # `azure_openai_deployment` must move TOGETHER. Changing the model here without
    # pointing the deployment at a matching one prices a model nobody is running — which
    # is a WRONG INVOICE rather than an outage, and therefore the failure that would go
    # unnoticed longest.
    #
    # BOUNDED BY ITS TYPE rather than by a length: `AzureOpenAIModel` is the closed set in
    # the engine contract, so pydantic refuses an unknown identifier at the write path,
    # the boot-time load and the console alike, and a new model is a decision-log entry
    # rather than a typo.
    azure_openai_model: AzureOpenAIModel = AZURE_OPENAI_DEFAULT_MODEL
    # WHAT AN ACCOUNT RUNS WHEN NEITHER IT NOR ITS AGENT CHOSE — the PLATFORM rung, across
    # all three declared legs.
    #
    # **IT IS NOT `azure_openai_model`, AND THE SEPARATION IS THE POINT.** That field is
    # typed `AzureOpenAIModel` and answers which model the AZURE DEPLOYMENT was made from
    # (read by the cost model, pushed to the engine's credential store as
    # `AZURE_OPENAI_MODEL`). This one answers which model everybody runs by default, across
    # all three declared legs — including the Google one the founder chose
    # (`PLATFORM_DEFAULT_LLM_MODEL`), which the Azure Literal cannot hold.
    #
    # `applies: live` for the same reason the field above is: nothing publishes this value on
    # its own: `GET /v1/organization/llm-defaults` resolves it per request, so an operator
    # changing it moves the picker's "the model we run by default" within one config poll.
    #
    # ⚠ CHANGING IT DOES NOT CHANGE ANY CLIENT'S BILL. The plan rate is struck against
    # `billing/rates.BASE_RATE_LLM_MODEL`, deliberately frozen at `AZURE_OPENAI_DEFAULT_MODEL`
    # so that an operator's flip cannot silently re-classify what an account is charged for
    # (D-455) — and an account that FOLLOWS the platform default is never surcharged whatever
    # it resolves to.
    #
    # BOUNDED BY ITS TYPE, like the field above: `LlmModelName` is the union of the three leg
    # Literals, so pydantic refuses an unknown identifier at the console write path, at the
    # boot-time load and on every snapshot rebuild. It deliberately does NOT refuse a model
    # this repository currently withholds on merit: `selectable` is a live property that a
    # release can flip either way, and a stored value that stops validating BRICKS THE BOOT
    # of a running deployment rather than reporting a problem. An unofferable default is
    # reported instead, where it can be acted on — the picker marks the row unavailable with
    # its ground and the ops console shows why.
    platform_llm_model: LlmModelName = PLATFORM_DEFAULT_LLM_MODEL
    # WHICH MODEL EACH CLIENT-FACING TIER RESOLVES TO (D-680). A client picks a tier —
    # Standard, Plus or Pro — and never a model; `apps/api/agents/llm_tiers.py` turns the
    # tier into one of these at the moment of choosing and STORES THE MODEL, so changing a
    # value here moves the next choice made and never an account that has already chosen.
    # Typed like `platform_llm_model` and for its reason: an unknown identifier is refused
    # at the console write and at boot, and an unofferable one is reported as an
    # unavailable tier rather than bricking anything. Defaults are the cost ladder of the
    # offered set (`LLM_MODELS`): the platform default at the bottom, `gpt-5.4-mini` at
    # the top.
    llm_tier_standard_model: LlmModelName = PLATFORM_DEFAULT_LLM_MODEL
    llm_tier_plus_model: LlmModelName = "gpt-4.1-mini"
    llm_tier_pro_model: LlmModelName = "gpt-5.4-mini"
    # WHICH MODEL THE IN-APP ASSISTANT RUNS, BY TASK (D-694). Typed to the GOOGLE leg only:
    # the founder's "Gemini only at first", made a property of the type so the console
    # cannot offer anything else. A value is used only while it is in `offerable_models()`
    # (selectable, credential installed, price attested) and its data-use attestation is
    # recorded; otherwise the assistant falls back and says so (D-127 G-6). The fast model
    # answers and looks things up; the planning model takes multi-step requests and
    # background jobs (`copilot/model_tiers.route_tier` is the rule).
    copilot_fast_model: GoogleDirectModel = COPILOT_FAST_MODEL_DEFAULT
    copilot_planning_model: GoogleDirectModel = COPILOT_PLANNING_MODEL_DEFAULT
    # MAY THE ASSISTANT ANSWER ON AZURE WHEN ITS GEMINI TIER CANNOT SERVE AT ALL (no key, no
    # attested price or no data-use attestation for that model)? On by default, with the
    # substitution disclosed. It is decided before the question is sent (`assist_capability`,
    # `allow_azure`). A Gemini request that FAILS mid-question falls to the disclosed Sarvam
    # standby whatever this says: Pip's backup is Sarvam only (founder, 18 Oct 2026, D-819).
    copilot_azure_fallback: bool = True
    # THE FAIR-USE CAP (D-694). The assistant is free; each account may ask this many
    # questions, and spend this many thousand tokens, per IST day before it is told the
    # day's allowance is used. Counted on `usage_events` rows under the `copilot` feature.
    copilot_daily_message_cap: int = Field(default=300, ge=1, le=100_000)
    copilot_daily_ktok_cap: int = Field(default=3_000, ge=1, le=10_000_000)
    # PIP SPEAKS UP ON ITS OWN (D-936): the hourly detectors that leave a short note at the
    # top of Pip's panel (`copilot/notes.py`). In-app only; nothing here sends a message. Off
    # stops new notes; open ones stay until they clear or are dismissed.
    pip_notes_enabled: bool = True
    # At most this many NEW notes per account per IST day, so a bad morning is a few lines.
    pip_notes_daily_cap: int = Field(default=3, ge=1, le=20)
    # A hot lead nobody has called back for this many hours is noted.
    pip_notes_hot_lead_hours: int = Field(default=4, ge=1, le=72)
    # Credit forecast to run out within this many days at the account's own spending
    # (`billing/wallet.read_runway`) is noted while it is still above the low-credit line.
    pip_notes_runway_days: int = Field(default=5, ge=1, le=60)
    # One open knowledge gap asked on at least this many calls in seven days is noted.
    pip_notes_gap_repeat_calls: int = Field(default=3, ge=2, le=100)
    # Calls AND new leads both up at least this many percent on the week before: a good week.
    pip_notes_good_week_percent: int = Field(default=20, ge=5, le=500)
    # WHICH SARVAM TRANSCRIBER EVERY AGENT IS PUBLISHED WITH (D-583).
    #
    # A SETTING RATHER THAN THE CONSTANT IT WAS, AND THE REASON IS A LIVE REFUSAL. The
    # engine's validator enforces a per-model LANGUAGE MATRIX that no published page
    # states and no API exposes:
    #
    #     400 POST /v2/agent — "Provided language: te-IN is not available for the
    #     model: saaras:v3"
    #
    # (live account, 11 Sep 2026). Their own OpenAPI declares `model` and `language` as
    # INDEPENDENT enums with `saaras:v3` and `te-IN` both present
    # (`api-reference/agent/v2/create.md:1071-1091`), and their transcriber page says in
    # prose that all four models support all eleven languages
    # (`providers/transcriber/sarvam.md` §5) — so the two documents we have both say this
    # publish should work, and the validator says it does not. A live 400 outranks a
    # mirrored doc: a documented example is what a vendor CHOSE to print, a 400 is what
    # their validator ENFORCES. (That engine was deleted by D-639; the matrix it enforced is
    # why the value is a setting and not a constant.)
    #
    # There is no STT discovery endpoint to ask — `voice-config` is TTS-only
    # (`api-reference/voice/overview.md`) — so the only instrument is the validator, and
    # the only question is how many DEPLOYS it costs to consult it. As a constant: one
    # build and one deploy per attempt, on a Telugu-first product that cannot currently
    # publish an agent. As a setting: a console edit and a re-publish. That is the whole
    # justification — a documented value and a live account's actual value are different
    # claims.
    #
    # **THE DEFAULT DOES NOT MOVE**, and that is deliberate rather than timid.
    # `SARVAM_DEFAULT_STT` is `saaras:v3` on grounds that are still good and are written
    # out where it is defined: `saaras:v4` cannot stream (Sarvam's own Model Catalogue),
    # `saaras:v2.5` translates to English and is banned by `SARVAM_TRANSLATING_STT`, and
    # `saaras:v3-realtime` is a Sarvam-direct endpoint the rented engine did not list. Which of the
    # remaining models serves Telugu is UNKNOWN here (hard rule 11), and moving a default
    # onto a guess is what that rule forbids. When the validator answers, the default
    # moves WITH the evidence and this comment records it.
    #
    # BOUNDED BY ITS TYPE for `platform_llm_model`'s reason: `SarvamSttModel` is the
    # vendor's own four-member enum, so a console write of a model their schema has never
    # heard of is refused where it is typed rather than at the next publish. It does NOT
    # exclude the translating model — `require_speech_leg` refuses that by name, with a
    # message about what it would do to Telugu transcripts, which is a better error than
    # a type failure on a screen.
    sarvam_stt_model: SarvamSttModel = SARVAM_DEFAULT_STT
    # `COHERE_API_KEY` WAS HERE AND IS GONE, for the reason the paragraph below gives
    # about Clerk. It was declared, classified `applies: live` in `platform_config`, and
    # therefore offered to an operator on the ops console as a key they could install —
    # and NOTHING in this repository ever read it. D-28 makes retrieval a managed API
    # service that owns its own embeddings, so no code path has ever needed one. A knob
    # that does nothing is worse than no knob: an operator who installs it believes the
    # embeddings leg is configured. If a future retrieval provider requires us to embed,
    # the field comes back in the same change as the code that reads it.

    # THE SIX `CLERK_*` FIELDS THAT WERE HERE ARE GONE (D-177). Two publishable keys, two
    # secret keys, a frontend-API hostname and a Svix webhook secret — the whole vendor
    # configuration surface for authentication, removed rather than deprecated, because a
    # setting nothing reads is a value an operator can still install and then believe in.
    # Authentication is first-party and configures nothing: see `apps/api/authn/`.

    # HMAC material for the audit hash chain (BACKEND-PATTERNS §7). REQUIRED outside
    # `local`: it used to fall back to the constant `local-dev:{app_env}` in EVERY
    # environment, so a prod deploy that forgot it signed its tamper-evident ledger
    # with a key printed in this repository. `apps/api/compliance/audit.py` now refuses
    # to write or verify without it anywhere but `local`, and
    # `runtime_config_missing_keys` reports it at `/healthz/ready`.
    #
    # ROTATING IT NO LONGER STARTS A NEW CHAIN — the previous claim here, and the reason
    # rotation was described as a drill. `verify_chain` walks a KEY RING and each entry
    # is verified under the newest key that reproduces it, so history keeps verifying
    # across a rotation as long as the outgoing key moves to the field below.
    audit_chain_secret: str | None = None

    # The PREVIOUS `AUDIT_CHAIN_SECRET`, kept only so entries signed with it still
    # verify. Never used to sign. Unset is the normal state — the ring always contains
    # the pre-requirement `local-dev:{app_env}` fallback as its oldest generation
    # without any configuration, which is what makes the deploy that introduced this
    # requirement produce zero new breaks.
    #
    # DELIBERATELY NOT LENGTH-CHECKED, unlike the active key. A key that is already in
    # the ledger cannot be made longer retroactively; refusing it would convert a weak
    # historical key into an unverifiable one, which is strictly worse. The floor
    # applies where it can still change an outcome: the key we are about to sign with.
    audit_chain_secret_retired: str | None = None

    # HMAC material for idempotency scope fingerprints (BACKEND-PATTERNS §4). ITS OWN
    # SECRET, not the audit chain's, which is what it used to share.
    #
    # WHY IT IS SPLIT. `scope_key` is a PSEUDONYM — §4 forbids storing raw tenant/user
    # ids in `idempotency_records`, and a keyed hash is only a pseudonym while the key
    # is secret (EDPS/AEPD, "Introduction to the hash function as a personal data
    # pseudonymisation technique", §4: a plain hash over an enumerable identifier space
    # is reversible, and the fix is to enlarge the preimage space with a secret key).
    # That makes it a different PURPOSE from tamper-evidence, and NIST SP 800-57 Part 1
    # Rev. 5 §5.2 asks for one key per purpose.
    #
    # The operational half matters more here. The fingerprint has to be STABLE: change
    # the material and every in-flight `Idempotency-Key` stops matching its stored
    # record, so a client retry re-executes instead of replaying — for
    # `POST /v1/leads/{id}/call` that is a second call placed to a real person. While
    # this shared the audit chain's key, an audit-key rotation silently carried that
    # cost. This slice makes audit rotation a supported operation for the first time, so
    # welding a client-visible side effect to it would have been the wrong moment.
    # Unset is a derived constant under APP_ENV=local ONLY; anywhere else it is refused.
    idempotency_scope_secret: str | None = None

    # HMAC material for D-22 view-as grants (`apps/api/core/impersonation.py`). ITS OWN
    # SECRET, not a subkey of the one above, so that rotating it — which costs at most
    # one grant lifetime of re-minting — is not coupled to the audit chain's rotation,
    # which has to carry its outgoing value forward for history to keep verifying.
    # Unset is a derived constant under APP_ENV=local ONLY; anywhere else an
    # absent value refuses to mint or verify, because a guessable key here is forgeable
    # access to a client's data rather than an unverifiable ledger.
    impersonation_grant_secret: str | None = None

    # WHICH email transport this deployment uses. THE statement, and the only one:
    # `email_transport_reason()` below is the single resolver and `core/transport
    # .get_transport()` is its only consumer, so "which transport is this deployment
    # using?" has exactly one answer and it is this field.
    #
    # It exists as CONFIG rather than being inferred from "is there an API key" for the
    # same reason `payment_provider` and `google_sheets_provider` do: a credential is not
    # a statement that a capability exists, and two independent reads of "is SMTP_HOST
    # set?" eventually disagree. Credential-presence sniffing also cannot express the
    # state this migration creates — a deployment that still HAS smtp_* rows and has
    # moved to Resend — without inventing a precedence order nobody can see.
    #
    # A SEAM, NOT A SWITCH, exactly as `whatsapp_provider` is: the names with an adapter
    # behind them are `resend` (the founder's choice, Aug 2026) and
    # `smtp` (kept as the escape hatch — see core/transport.py for why). Any other
    # name resolves to `provider_not_implemented` and refuses to send, loudly, rather
    # than looking configured. `console` is deliberately NOT a name here: the local dev
    # sink is selected by APP_ENV=local with no provider set, which is what it already
    # was, and making it typeable would let a staging host silently deliver to a log.
    email_provider: str | None = Field(default=None, max_length=64)

    # The Resend API key (`re_…`). **ENV-ONLY, and NOT for the usual bootstrap reason** —
    # `core/settings.ENV_ONLY_REASONS` carries the argument and
    # `tests/resend_env_only_test.py` pins it. This comment shipped saying the opposite
    # ("lives encrypted in `platform_secrets`, set from `admin.whybvoice.com/ops`"), which
    # was the right home for a vendor credential and the wrong one for THIS credential:
    # `scripts/host_alert.py` runs on the database host, opens no database connection, and
    # is what pages a human when a backup fails — so it can only ever read this key from
    # its own environment. Offering the console as a second home would mean an operator
    # rotating it on a screen, seeing it accepted, and watching mail keep going out under
    # the old key, because the environment silently wins in `apply_platform_overrides`.
    #
    # `EMAIL_PROVIDER` above is deliberately NOT env-only: selection is exactly the change
    # the console exists for. One fact, two hosts, no shared secret.
    #
    # Unset with `EMAIL_PROVIDER=resend` is a refusal by name (`no_resend_api_key`),
    # never a transport that reports success having sent nothing.
    resend_api_key: str | None = None
    #: The `whsec_` signing secret of the Resend webhook that reports bounces and complaints
    #: (D-1130, `notifications/resend_hook_routes.py`). Sealed into `platform_secrets` by its
    #: name fragment; unset, the webhook refuses every delivery.
    resend_webhook_secret: str | None = Field(default=None, max_length=256)
    #: When a webhook that is set up is alarmed about (`workers/webhook_watch.py`): after this
    #: many vendor-signed deliveries refused in a row, and after this many hours with no word
    #: from a vendor that owes us one (an email sent and never reported on).
    webhook_refusals_alarm_count: int = Field(default=3, ge=1, le=100)
    webhook_silence_alarm_hours: int = Field(default=24, ge=1, le=336)

    # SMTP, kept as the escape hatch (`EMAIL_PROVIDER=smtp`). Any SMTP provider works,
    # which is what keeps a Resend outage or a suspended account a configuration change
    # rather than a deploy. Unreachable unless the provider names it — `smtp_host` alone
    # no longer selects anything, because selection is the field above.
    smtp_host: str | None = Field(default=None, max_length=253)
    # 1..65535 is the whole legal port space. `0` is type-valid, is what an empty box
    # submits as an integer, and would make every hot-lead alert fail at connect.
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = Field(default=None, max_length=320)
    smtp_password: str | None = None
    smtp_use_tls: bool = True
    # THE SENDER, for hot-lead notifications and for operator alerts alike — one address,
    # because a client who allowlists one and not the other has half a channel.
    #
    # DEFAULTED RATHER THAN NULL, and defaulted HERE. `get_transport()` used to carry an
    # inline `or "alerts@whybvoice.com"`, so the platform had two spellings of its own
    # return address and the console showed neither. The default now lives with the field:
    # one definition, visible in `GET /v1/ops/config`, editable without a deploy.
    #
    # `support@whybvoice.com` is the founder's choice and is the address the WHYB Voice
    # domain is being verified for. A sender whose DOMAIN the provider has not verified is
    # not a soft failure — Resend refuses the send outright (403) — so changing this to an
    # unverified domain stops mail rather than sending it to spam. `core/transport.py`
    # logs that refusal under its own event name for exactly that reason.
    #
    # 320 is the RFC 5321 maximum for an addr-spec (64 local + @ + 255 domain).
    notifications_from: str | None = Field(default="support@whybvoice.com", max_length=320)

    # WHERE A REPLY GOES, WHICH IS NOT WHERE THE MAIL CAME FROM (D-518).
    #
    # The published contact address in the legal documents is a mailbox a human actually
    # reads; `notifications_from` is a mailbox a PROVIDER will accept as a sender. Those
    # are different requirements and it was a mistake to assume one address could satisfy
    # both. Resend refuses a send outright (403) when the sender's DOMAIN is unverified,
    # and no one can verify a public webmail domain — so pointing `notifications_from` at
    # the published mailbox would not redirect the mail, it would STOP IT, silently, for
    # hot leads, low-balance warnings and operator alerts alike.
    #
    # Reply-To is the header that exists for exactly this split: the message is sent from
    # the verified domain, and a client pressing Reply reaches the mailbox we read. Unset
    # means no header is added and a reply goes to the From address, which is the correct
    # behaviour for a deployment whose sender IS its read mailbox.
    #
    # 320 is the RFC 5321 maximum for an addr-spec (64 local + @ + 255 domain).
    notifications_reply_to: str | None = Field(default="support@whybvoice.com", max_length=320)

    # THE SENDER PER PURPOSE (D-933). `email_sender()` below resolves each one, and an
    # unset purpose sends from `notifications_from`, so until somebody sets one every mail
    # still comes from that one address. Per purpose rather than one sender because a
    # reader filters and trusts by sender: a sign-in code from the address that also sends
    # weekly summaries is easier to spoof and easier to lose. Each domain must be verified
    # with the provider, exactly as `notifications_from`'s is, or that purpose's mail stops.
    sender_security: str | None = Field(default=None, max_length=320)
    sender_billing: str | None = Field(default=None, max_length=320)
    sender_alerts: str | None = Field(default=None, max_length=320)
    sender_operator: str | None = Field(default=None, max_length=320)

    # WHERE OPERATOR ALERTS GO (OPERATIONS §4; §8's pre-launch gate "alerts firing to
    # Sri's phone"). `apps/api/core/alerting.py` delivers through the SAME transport as
    # hot-lead notifications — one thing to configure, one thing to be broken.
    #
    # Unset means alerts are logged and delivered NOWHERE, which is the right local and
    # test default and is announced at boot (`alert_delivery_unconfigured`) rather than
    # discovered during an incident. Setting it is the pre-launch gate; a phone gets the
    # alert through its mail app until a BSP is chosen and the WhatsApp seam in
    # `apps/workers/whatsapp.py` can carry the second channel §4 also promises.
    alerts_email: str | None = Field(default=None, max_length=320)

    # THE EXTERNAL DEAD MAN (D-50's open residual, now closed). The ping URL of ONE
    # hosted dead-man check, pinged by `scripts/backup/backup-health.sh` only when every
    # backup check passed. Silence — a failed check, a dead host, a stopped systemd — is
    # what pages; there is deliberately no failure signal. The vendor comparison and the
    # rejected alternatives are argued in `scripts/host_heartbeat.py`; the schedule to
    # configure on the vendor side is in `infra/backup/README.md` §5.
    #
    # IT IS A CREDENTIAL: anyone holding it can silence the alarm by pinging it, which
    # is exactly the property that makes it usable from a shell with no auth header. So
    # it is injected from the secrets manager like every other one here, never committed,
    # and never logged (`host_heartbeat` prints a digest prefix instead).
    #
    # UNSET is the correct local, CI and test value and means the heartbeat is a no-op
    # that SAYS SO once rather than passing silently — a "configured" heartbeat that
    # reaches nobody is the exact defect this closes.
    backup_heartbeat_url: str | None = None

    # `IN_CALL_LLM_HEARTBEAT_URL` WAS HERE AND IS GONE (D-410), TWO HOURS AFTER IT WAS
    # BUILT, and it is worth one comment because deleting a watchdog normally is the
    # wrong move. D-408 added a second dead man because the in-call LLM bearer was
    # rotated every four hours by a job of ours, and the one failure that job could not
    # report was itself not running — a stopped worker meant nothing rotated, nothing
    # paged, and every client's LLM leg went dark within twelve hours. Azure OpenAI takes
    # a STATIC key, so there is no rotation loop; a dead man watching a loop that does
    # not exist is strictly worse than none, because silence is what it reports health
    # with and it would go on being silent forever. The refresher, the cron entry, the
    # alarm and the runbook went in the same change.

    # WhatsApp transport for hot-lead alerts (ROADMAP M2). OFF by default and it must
    # stay off until the human checklist in workers/whatsapp.py is done: WABA + business
    # verification, an APPROVED template, and a recorded per-tenant opt-in.
    #
    # D-91 CHOSE META CLOUD API DIRECT, and this comment said the opposite for as long as
    # the three keys below were missing: "No BSP has been chosen in the decision log, so
    # `whatsapp_provider` is a seam, not a switch: any name other than `console` resolves
    # to `provider_not_implemented`". A decision WAS taken (Cloud API over the Indian BSP
    # layer, argued at length in `apps/workers/whatsapp_cloud.py`), the adapter was
    # written, and `meta_cloud_api` selects it. What stayed true is the refusal for every
    # OTHER name — naming a BSP we have not written still fails loudly rather than looking
    # configured.
    # PHONE ALERTS BY WEB PUSH (D-1054). The application server's VAPID signing key (RFC 8292):
    # the P-256 private scalar, base64url without padding (43 characters), as
    # `scripts/generate_vapid_key.py` prints it. The public half is derived from it and served
    # to browsers, so there is no second value to keep in step. Unset means phone alerts are
    # off and the Alerts screen says so. Rotating it invalidates every phone's subscription;
    # each one subscribes again the next time its owner opens the console.
    vapid_private_key: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{43}$")
    # The VAPID `sub` claim: a contact the push services can reach us at. Apple's push service
    # refuses a token without a valid one, so push stays off until it is set.
    vapid_subject: str | None = Field(
        default=None, max_length=320, pattern=r"^(mailto:[^\s@]+@[^\s@]+|https://\S+)$"
    )
    whatsapp_enabled: bool = False
    whatsapp_provider: str | None = Field(default=None, max_length=64)
    # The approved template's name and language, as registered with the provider. Here
    # rather than in code because re-approval is an operational event, not a deploy.
    # A template name is an identifier at the provider, and a locale is a language tag;
    # neither is free text, and an EMPTY one would send a message naming no template.
    whatsapp_template_hot_lead: str = Field(default="whyb_hot_lead_v1", max_length=128)
    whatsapp_template_locale: str = Field(default="en", max_length=16)
    # The auto-healer's three utility templates on WHYB Voice's own account (D-701): the page
    # to the founder, and the two notices to a client owner whose line is affected.
    whatsapp_template_healer_page: str = Field(default="whyb_alarm_page_v1", max_length=128)
    whatsapp_template_line_notice: str = Field(default="whyb_line_notice_v1", max_length=128)
    whatsapp_template_line_restored: str = Field(default="whyb_line_restored_v1", max_length=128)
    # The owner's daily summary (D-944): counts and rupees only, no caller's details.
    whatsapp_template_owner_digest: str = Field(default="whyb_daily_summary_v1", max_length=128)
    # The next step of a client's new number (D-1117). Empty until Meta has approved the draft in
    # `notifications/owner_whatsapp_templates.json`: the email and the bell carry it meanwhile.
    whatsapp_template_new_number: str | None = Field(default=None, max_length=128)

    # ---- Auto-healer (D-701) --------------------------------------------------------
    # The global kill switch. Off stops every automatic repair, every line hold and every
    # scheduled sweep the healer runs; detection, the health score and notices carry on.
    healer_enabled: bool = True
    # Per-playbook kill switches: comma-separated playbook keys
    # (`apps/api/healer/playbooks.PLAYBOOKS`). The healer page flags a key it does not know.
    healer_paused_playbooks: str = Field(default="", max_length=1000, pattern=r"^[a-z0-9_, ]*$")
    # Where the founder's pages go on WhatsApp, E.164. Empty means pages go by email only.
    healer_founder_whatsapp: str | None = Field(
        default=None, max_length=16, pattern=r"^\+[1-9][0-9]{7,14}$"
    )
    # Fixing a mistake on real calls as a Pip draft on its line or campaign (D-985, D-1005,
    # playbook `call_mistake_fix`). Each is read per healer tick.
    # Drafts one mistake may get written before a person is asked.
    call_mistake_fix_max_attempts: int = Field(default=2, ge=1, le=10)
    # Minutes between looks while a fix waits (a Pip draft already open on the line or
    # campaign, the AI allowance, the fix being written or reviewed).
    call_mistake_fix_wait_minutes: int = Field(default=30, ge=1, le=1440)
    # Looks a fix may wait through, for a script only a person may change, before one is asked.
    call_mistake_fix_max_waits: int = Field(default=48, ge=1, le=1000)
    # Fixing an agent's speech habits in its call rules (D-1089, playbook `speech_habit_fix`).
    # Each is read on every run of the hourly sweep and of each agent's step.
    # Calls a habit must show on, since the agent's block in force went in, before the
    # agent's block is written again with it.
    speech_heal_min_calls: int = Field(default=2, ge=1, le=50)
    # Calls after a block goes in that decide whether it held.
    speech_heal_watch_calls: int = Field(default=8, ge=2, le=100)
    # Of those calls, the most that may still show a habit for it to count as fixed.
    speech_heal_fixed_max_calls: int = Field(default=1, ge=0, le=50)
    # How far the agent's other mistakes may rise, per 100 calls, before the block is put
    # back as making the agent worse.
    speech_heal_worse_per_100_calls: int = Field(default=50, ge=0, le=1000)
    # The longest block, in characters. Every character is in the prompt of every reply.
    speech_heal_block_max_chars: int = Field(default=600, ge=200, le=1500)
    # The agent's newest calls read for the words of its habits.
    speech_heal_calls_read: int = Field(default=20, ge=2, le=100)
    # Mistakes a client's call page and an agent's "Mistakes on real calls" list show before
    # "Show all": the ones most worth the owner's attention (`call_mistakes.call_rank`).
    call_mistakes_shown: int = Field(default=3, ge=1, le=10)
    # Checked calls without a mistake, on the voice engine in use, before it counts as gone:
    # what every state on the Call mistakes board is worked out from.
    call_mistake_enough_calls: int = Field(default=20, ge=1, le=1000)
    # Calls that still show a mistake before the healer opens its one item for our team.
    call_mistake_item_min_calls: int = Field(default=3, ge=1, le=100)
    # Repairs Pip may ask for when a campaign script it writes breaks a rule, before it gives
    # up; a whole script is too long for the standby, so these are the only tries it has.
    campaign_script_repair_rounds: int = Field(default=2, ge=1, le=5)
    # Repairs of a script's outline that drops or bundles the owner's tasks, asked before any
    # step's words are written (`workers/script_writer.OUTLINE_REPAIR_ROUNDS`, D-1086).
    script_outline_repair_rounds: int = Field(default=2, ge=1, le=5)
    # Times Pip is sent back when its answer gives a figure nothing in the conversation
    # shows; past them the answer is shown with a line saying a number was not checked
    # (`copilot/service._run_tool_loop`, `copilot/grounding`, D-1075, D-1086). 0 shows it at once.
    copilot_number_check_retries: int = Field(default=1, ge=0, le=3)
    # Figures below this in a Pip answer are not checked against the conversation: list
    # positions, ordinals and the count of a short list (`copilot/grounding`).
    copilot_number_check_floor: int = Field(default=10, ge=1, le=1000)
    # Repairs a weekly summary gets when it breaks `insight_check`; past them our own
    # paragraph is used (`workers/weekly_summary`). 0 uses ours at once.
    weekly_summary_repairs: int = Field(default=1, ge=0, le=3)
    # The chance of naming a best campaign or line that is not really ahead, shared among
    # the measured ones (Bonferroni; `campaigns/account_improve.best_verdict`): with 0.05,
    # two need 97.5% and five 99%. Lower names a best less often.
    campaign_best_false_chance: float = Field(default=0.05, gt=0.0, lt=0.5)
    # Seconds a change to what the business copy is written from waits, so a burst of edits
    # is written from once (`tenancy/business_copy.change_bucket`).
    business_copy_change_settle_seconds: int = Field(default=120, ge=30, le=3600)
    # Moving an agent off a voice callers cannot hear (D-987, playbook `voice_fallback`).
    # Every one is read per healer tick or per scored window.
    # Longest probe line, in characters: a Studio probe is spoken on our key and billed per
    # character, so it is the first words of the agent's own greeting, cut to this.
    healer_voice_probe_max_chars: int = Field(default=40, ge=5, le=200)
    # Minutes between probes of the failed voice while an agent is on its backup.
    healer_voice_probe_minutes: int = Field(default=10, ge=1, le=1440)
    # Passing probes in a row before an agent goes back to its own voice.
    healer_voice_restore_probes: int = Field(default=3, ge=1, le=50)
    # A Clear agent stays on its backup at least this long before it may go back.
    healer_voice_clear_recovery_minutes: int = Field(default=60, ge=5, le=10080)
    # How long an agent given its voice back is watched for a relapse.
    healer_voice_watch_minutes: int = Field(default=120, ge=5, le=10080)
    # At most one voice switch per agent inside this many minutes.
    healer_voice_switch_window_minutes: int = Field(default=360, ge=5, le=10080)
    # More than this many agents switched within `healer_voice_breaker_minutes` is an
    # outage: no further switches, and a page.
    healer_voice_breaker_agents: int = Field(default=3, ge=1, le=1000)
    healer_voice_breaker_minutes: int = Field(default=60, ge=1, le=1440)
    # Backup voices tried in order before the switch is handed to a person.
    healer_voice_candidates: int = Field(default=3, ge=1, le=20)
    # Paging on failures callers hear (D-987): a second one on one agent, or one each on
    # this many agents, inside this many minutes, pages.
    healer_page_repeat_minutes: int = Field(default=60, ge=1, le=1440)
    healer_page_spread_agents: int = Field(default=2, ge=2, le=1000)
    # Silent and dead-air calls, from the call's own quality figures (D-987).
    # An answered call at least this long with no turn at all is a silent call.
    healer_silent_call_seconds: int = Field(default=10, ge=1, le=600)
    # A silence at least this long, or this many long silences, is dead air.
    healer_dead_air_seconds: int = Field(default=8, ge=1, le=600)
    healer_dead_air_count: int = Field(default=3, ge=1, le=100)
    # The same caller ringing again within this many minutes of a short or silent call...
    healer_repeat_call_minutes: int = Field(default=10, ge=1, le=1440)
    # ...this many times on one agent within this many minutes opens a line check.
    healer_repeat_call_count: int = Field(default=2, ge=1, le=100)
    healer_repeat_call_window_minutes: int = Field(default=60, ge=1, le=1440)
    # Agents on one voice provider or one catalogue voice whose callers heard a failure
    # within the window: this many make one incident and one page.
    healer_domain_agents: int = Field(default=2, ge=2, le=1000)
    healer_domain_window_minutes: int = Field(default=30, ge=1, le=1440)
    # The objective "calls with no failure the caller heard", in thousandths (990 = 99.0%),
    # and its burn-rate alarms over two windows each (Google SRE workbook, alerting on
    # SLOs): fast burn pages, slow burn is a ticket. Rates in tenths (144 = 14.4x).
    healer_slo_target_permille: int = Field(default=990, ge=500, le=999)
    healer_slo_fast_burn_tenths: int = Field(default=144, ge=10, le=10000)
    healer_slo_fast_long_minutes: int = Field(default=60, ge=5, le=10080)
    healer_slo_fast_short_minutes: int = Field(default=5, ge=1, le=1440)
    healer_slo_slow_burn_tenths: int = Field(default=60, ge=10, le=10000)
    healer_slo_slow_long_minutes: int = Field(default=360, ge=5, le=10080)
    healer_slo_slow_short_minutes: int = Field(default=30, ge=1, le=1440)
    # Fewer calls than this in a long window are not judged.
    healer_slo_min_calls: int = Field(default=10, ge=1, le=100000)
    # The healer's own safety (D-987). Playbooks that only write what they would do.
    healer_shadow_playbooks: str = Field(default="", max_length=1000, pattern=r"^[a-z0-9_, ]*$")
    # Days a playbook first shipped stays in that mode; 0 lets it act from its first day.
    healer_new_playbook_shadow_days: int = Field(default=0, ge=0, le=90)
    # More acting steps than this across every playbook within the minutes below stops
    # every automatic action and pages.
    healer_action_breaker_count: int = Field(default=30, ge=1, le=10000)
    healer_action_breaker_minutes: int = Field(default=10, ge=1, le=1440)
    # Watching an agent's first calls after a script or voice publish (D-987).
    healer_publish_watch_calls: int = Field(default=5, ge=1, le=200)
    healer_publish_watch_hours: int = Field(default=24, ge=1, le=168)
    healer_publish_watch_drop_points: int = Field(default=25, ge=1, le=100)
    # A resolved incident gets its draft summary within this many hours.
    healer_summary_hours: int = Field(default=24, ge=1, le=168)
    # How long an open problem may go without progress before one email says what it waits for.
    healer_overdue_hours: int = Field(default=24, ge=1, le=720)
    # The slow look at a problem waiting on something outside the healer. A change to what it
    # waits for brings the look forward.
    healer_waiting_recheck_minutes: int = Field(default=360, ge=15, le=10080)

    # ---- Meta Cloud API credentials (D-91) ----------------------------------------
    #
    # THESE THREE ARE WHAT MADE `WHATSAPP_PROVIDER=meta_cloud_api` A DEAD CONFIGURATION.
    # `apps/workers/whatsapp.py` carried a block headed "TEMPORARY SHIM — DELETE THE
    # `getattr`s WHEN THE SETTINGS KEYS LAND", reading them through
    # `getattr(settings, ..., "")` because this file was owned elsewhere. The keys never
    # landed, and `Settings` is `extra="forbid"` — so no environment variable, no console
    # row and no test could set them, `whatsapp_delivery_status()` returned
    # `cloud_api_access_token_missing` on every deployment for ever, and
    # `CloudApiWhatsAppTransport` was unreachable code with an operator being told to go
    # and mint a token that had nowhere to go. A shim whose stated exit condition never
    # happens is the half-wired feature the quality bar names.
    #
    # NONE OF THIS IS THE VENDOR'S HALF. The WABA, the business verification and the two
    # approved templates are external and stay external — they are the operational gate on
    # `whatsapp_cloud.CLOUD_API_CONFIRMED_AGAINST_LIVE_WABA`, and `whatsapp_enabled` stays
    # False until a person closes it. Declaring the keys is what makes that gate the only
    # thing left, instead of the second of two.

    # The Meta system-user access token. A CREDENTIAL, and it seals BY NAME rather than by
    # anyone remembering to say so: `platform_config._SECRET_NAME_FRAGMENTS` carries the
    # bare fragment `token`, so `is_secret_key` is True, it is excluded from
    # `managed_fields()` and it lands in the encrypted `platform_secrets` path with
    # `last_four` as the only thing the console ever renders back. Verified rather than
    # assumed — the fragment list is a substring match and reading it is cheaper than
    # discovering a plaintext credential later.
    #
    # LONG-LIVED, so there is nothing to refresh: Cloud API uses a system-user token
    # rather than a refresh flow, which is why `CloudApiWhatsAppTransport` caches nothing
    # (unlike `google_sheets.GoogleSheetsTransport`, which mints hourly). NO max_length:
    # every genuine credential in this model is an opaque `str | None`, because a bound
    # guessed at a vendor's token format is a bound that refuses a valid token one
    # rotation from now.
    whatsapp_cloud_access_token: str | None = None
    # The sending number's id, from the Meta console — the `<phone-number-id>` path
    # segment of `POST /{version}/{phone-number-id}/messages`.
    #
    # NOT A CREDENTIAL and deliberately not named as one, exactly like `razorpay_key_id`
    # next to `razorpay_key_secret`: it identifies which number sends, it authenticates
    # nothing, and an operator working the WABA checklist needs to SEE it to check it
    # against the console. Meta's ids are numeric strings; the bound is generous because
    # the failure it guards is a paste of the wrong thing entirely, not a length.
    whatsapp_cloud_phone_number_id: str | None = Field(default=None, max_length=64)
    # Which Graph API version to call. PINNED, never floating: Meta versions the Graph
    # API, unversioned calls are not a supported form, and a floating version changes
    # behaviour under us on their release schedule.
    #
    # CONFIG HERE, CODE IN `ingest/graph.py`, AND THE DIFFERENCE IS ARGUED RATHER THAN
    # DRIFT. `GRAPH_API_VERSION` is a `Final` in the Lead Ads reader with a test saying
    # raising it "is a code change with a test run, never an environment variable" — and
    # that is right THERE, because the version decides the shape of the response that
    # module PARSES, so a bump can silently change what a lead's answers mean. This one
    # addresses a `POST` whose request body and error envelope we construct ourselves,
    # and the event that forces a bump is Meta deprecating a version on their clock —
    # the same kind of external operational event that put the template name and locale
    # above in config rather than in code.
    #
    # THE PATTERN IS THE PIN. `v` and two numbers, so `latest`, `22.0`, an empty string
    # and a pasted URL are all refused at the console boundary with the field's own
    # message — `ops/config_service.validated_value` enforces it on the write path, which
    # is the enforcement point a constraint on a console-settable field has to have. The
    # rejected alternative was a bare `max_length`: it admits every one of those values,
    # and each of them fails as an opaque 4xx from Meta mid-send instead of as a sentence
    # while somebody is typing.
    #
    # The default is the version clients' own WhatsApp is pinned to
    # (`actions/whatsapp.META_GRAPH_VERSION`): Meta serves v25.0 until 29 July 2028 and
    # stops v22.0 on 20 May 2027 (developers.facebook.com/docs/graph-api/changelog/versions,
    # read 18 Dec 2026).
    whatsapp_cloud_graph_version: str = Field(
        default="v25.0", max_length=8, pattern=r"^v[0-9]{1,3}\.[0-9]{1,2}$"
    )

    # Google Sheets delivery for outbound CRM sync (D-23, `outbound_webhooks.kind =
    # 'google_sheets'`). Same seam as `whatsapp_provider`: `console` is the local dev
    # sink (refused outside APP_ENV=local), `client_account` (or unset outside local) is
    # the real adapter in `apps/workers/google_sheets.py`, writing with each client's own
    # Google account (D-703), and any other name resolves to `provider_not_implemented`
    # and refuses to append rather than pretending. Unset is the dev sink locally.
    #
    # This exists as CONFIG rather than as `app_env == "local"` — which is what
    # selection used to key off — because "are we on a laptop" is not a statement about
    # Google Sheets, and the client-facing config surface has to gate on something that
    # is. `apps/api/integrations/routes.py` refuses to create a sheets endpoint when
    # this says the deployment cannot deliver to one.
    #
    google_sheets_provider: str | None = Field(default=None, max_length=64)

    # Meta Lead Ads answer retrieval (SURFACES §2b). Same seam as the two above and for
    # the same reason: `graph` is the only name with an adapter behind it
    # (`apps/api/ingest/graph.py`), any other name resolves to
    # `provider_not_implemented` and refuses to read rather than pretending, and unset
    # means this deployment does not fetch lead answers at all — the receiver still
    # verifies and records every delivery, and says so on the client's own setup card.
    #
    # A STATEMENT ABOUT THE CAPABILITY, never a credential: the tokens below are
    # separate and each lead source still needs its own.
    meta_lead_retriever: str | None = Field(default=None, max_length=64)

    # The Page access tokens the `graph` retriever reads with: a JSON object keyed by
    # LEAD SOURCE id (`inbound_webhooks.id`), `{"<uuid>": "<page-access-token>"}`,
    # injected from the secrets manager at deploy time like every other vendor key
    # (DEV-SETUP §4). Unset with the retriever selected is not a half-configuration: no
    # source holds a credential, so every source reports
    # `meta_page_token_not_configured` and no lead is invented out of metadata.
    #
    # WHY KEYED BY LEAD SOURCE AND NOT BY PAGE ID, which is the obvious choice and the
    # wrong one. A Page id arrives INSIDE a notification, and a notification is signed
    # with the app secret of the tenant it was sent to — so a tenant who names another
    # tenant's Page would have their lead read with the other tenant's token and written
    # into their own CRM. Keying on the lead source id makes that unexpressible: the id
    # is in the callback URL, we minted it, and it already resolves to exactly one
    # tenant. The credential is then also the boundary AT THE VENDOR — a token that
    # cannot read another Page's leads cannot leak them, whatever we ask Meta for. Same
    # shape as the Sheets argument above, one level in.
    #
    # NO KEY MATERIAL IN THE DATABASE (hard rule, SEC-COMP §5) and no reference column
    # either, because there is nothing for one to disambiguate: the reference IS the
    # lead source's own id, which the row already is. A stored copy of a value derived
    # from the primary key is a second thing that can drift — the same argument
    # `ingest/meta.py::verify_token_for` makes for deriving the verify token rather than
    # storing a second secret beside the first.
    #
    # ROTATION AND REVOCATION are operator actions on this one secret, with no database
    # write and no release: replace an entry to rotate, drop it to revoke. A long-lived
    # Page token has no expiry date but IS invalidated by a password change, a revoked
    # permission or an app-review downgrade, so `meta_page_token_invalid` is a refusal
    # the adapter must be able to name — it is not a hypothetical.
    meta_page_access_tokens: str | None = None

    # NO LANGFUSE OR POSTHOG KEYS HERE, DELIBERATELY. Both existed as settings with no
    # client anywhere in the tree: they would have been no-ops WITH real credentials,
    # and a settings field that looks like a credential is a claim that something is
    # wired. The next person reads `LANGFUSE_SECRET_KEY` in `.env.example`, fills it in,
    # and believes per-call token cost is being recorded. It is not. Removed rather than
    # faked, per TRD §2's own correction ("Langfuse is a SEAM ... PostHog is a config key
    # with no client either").
    #
    # TO RESTORE LANGFUSE: it is a vendor decision plus credentials, not a wiring job.
    # The v3 Python SDK is an OpenTelemetry SDK — `Langfuse(public_key=..., secret_key=
    # ..., host=...)` then `get_client()`, exporting spans to a Langfuse project
    # (https://github.com/langfuse/langfuse-python, https://pypi.org/project/langfuse/).
    # That makes it a SECOND tracing pipeline next to the OTel one this repo already
    # ships, so the decision is (a) a Langfuse project + keys, (b) a Decision-Log entry
    # choosing it over exporting the existing OTel spans to a Langfuse OTLP endpoint,
    # and (c) a call site — `apps/workers/extraction.py` is the only place that talks to
    # an LLM, and its payload must be redacted (hard rule 6) before it leaves the
    # process. That last clause used to name `observability.redact_trace_payload`, a
    # hand-called hook which has since been DELETED: the redaction now happens
    # automatically in `_RedactingSpanExporter`, on every span leaving the process,
    # because a hook each call site must remember is the one that gets forgotten. So a
    # Langfuse restoration inherits the guarantee only if it exports through that same
    # pipeline; a direct Langfuse SDK client would be a second, UNFILTERED path, which is
    # the exact defect `traces_sample_rate` turned out to be. Weigh that in (b).
    #
    # TO RESTORE POSTHOG: product analytics is a BROWSER concern and never belonged in
    # backend Settings. It restores as `NEXT_PUBLIC_POSTHOG_KEY` in `apps/web`, with a
    # DPDP sub-processor entry and the same field masking the teardown note records for
    # the competitor (docs/evidence/outpero-teardown-aug2026.md §9) — not as a Python
    # config field.
    sentry_dsn: str | None = None
    # Stamped onto every error so a report names the deploy that produced it.
    # CI sets it from the commit sha; unset is fine and reads as 'dev'.
    release_version: str = Field(default="dev", max_length=64)

    # OpenTelemetry (TRD §2). Base URL of an OTLP/HTTP collector — the exporter appends
    # `/v1/traces`. UNSET IS THE LOCAL DEFAULT AND MEANS NO TRACING AT ALL: no SDK
    # import, no middleware, no background exporter thread, so `uv run pytest` and a
    # dev box need nothing running (same contract as an absent SENTRY_DSN).
    otel_exporter_otlp_endpoint: str | None = Field(default=None, max_length=255)
    # Head sampling ratio for ROOT traces; child hops inherit the decision through the
    # traceparent, so a sampled call stays whole from webhook to Postgres. 10% because
    # the SLO BREACH is already caught on 100% of calls by the pipeline-lag metric —
    # traces are for diagnosing one, and a diagnosis needs a representative sample, not
    # every call. Config so an incident can raise it to 1.0 with a restart, not a deploy.
    otel_traces_sample_ratio: float = Field(default=0.1, ge=0.0, le=1.0)

    # How many of the account's simultaneous lines outbound dials may not use, as a count an
    # operator can read at a glance. Unset keeps `inbound_reserve_ratio` of the lines instead;
    # either way at least one line always stays open for a caller
    # (`engine/dial_lines.outbound_line_pool`).
    inbound_reserved_lines: int | None = Field(default=None, ge=1, le=10_000)
    # The share kept free only while `inbound_reserved_lines` is unset:
    # `max(1, ceil(lines * ratio))`. Kept as a setting, not folded into a constant, because
    # existing .env files set it and Settings refuses unknown keys.
    inbound_reserve_ratio: float = Field(default=0.3, ge=0.0, le=1.0)

    #: How far ahead of a planned maintenance window clients are told about it, in HOURS
    #: (D-544, and the founder's decision that this is an operator's dial rather than a
    #: constant).
    #:
    #: **24 IS THE DEFAULT AND IT IS THE PROMISE WE HAVE ALREADY MADE**: the Terms say we
    #: give "reasonable notice of planned maintenance where we can"
    #: (`apps/web/src/lib/legal/terms.ts`), and a day is long enough that a client who
    #: builds a calling list every morning sees the banner before they build tomorrow's.
    #:
    #: **BOUNDED AT BOTH ENDS, AND NEITHER BOUND IS DECORATION.** `ge=1`: zero or negative
    #: is not a shorter notice, it is NO notice — the advance mail would go out at or after
    #: the window opened, which is the surprise outage this whole feature exists to prevent,
    #: dressed as a setting. `le=720` (30 days): the ceiling is the one that bites quietly.
    #: The tick announces a window as soon as `now >= starts_at - lead`, so a lead longer
    #: than the furthest a window may be scheduled (`ops/maintenance.MAX_LEAD_TIME`, 90
    #: days) would announce EVERY window the moment it is created — turning the setting
    #: into "always announce immediately" with no error anywhere. 30 days is comfortably
    #: inside that and comfortably beyond any notice period a client would ask for.
    maintenance_notice_lead_hours: int = Field(default=24, ge=1, le=720)

    # THE SELF-SERVE LIST PRICE PER CALLING MINUTE, INR — AND SINCE D-547 IT IS A
    # PROJECTION OF THE RATE CARD, NOT AN INDEPENDENT NUMBER.
    #
    # ⚠ **IT MUST EQUAL THE ENTRY RUNG'S CLEAR RATE**
    # (`apps/api/billing/credit_packs.PACK_CATALOGUE[0].clear_inr_per_min`, ₹4.00 since
    # D-601, 14 Sep 2026). That is not a coincidence to preserve by hand — it is the
    # DEFINITION the rest of the money path uses: `ops/config_routes._record_card` writes
    # `list_rates.card_list_rate(card)` into this key in the same transaction as every card
    # it records, and `payment_routes.CreditPacksOut.list_rate_inr_per_min` publishes the
    # same cell to the marketing site. The number is repeated here rather than imported
    # because `whyb_shared` may not import `apps.api` (the layering runs the other way),
    # so `tests/credit_packs_test.py` asserts the equality instead.
    #
    # WHAT BREAKS IF THEY DISAGREE, and it bit exactly once: a wallet is debited from the
    # CARD (`billing/service.rate_card_at(...).list_rates()` via the lot), while
    # `list_rates.self_serve_rate_at` falls back to THIS value whenever no card row covers
    # the instant — which is every month on a deployment whose console has never written a
    # card. A closed month's statement and the admin margin panel would then price minutes
    # a rupee above what the wallet actually paid. D-601 cut the card to ₹4.00 and left this
    # at ₹5.00 for one commit; `tests/client_rate_billing_test.py` caught it.
    #
    # It exists in config (rather than as a constant) so the runway framing ("about N
    # minutes left") and the top-up flow price from the SAME source and an operator can move
    # it without a deploy. Since D-707 it is THE list price for every client: there is one
    # pricing model, and the key keeps its name only because renaming a money setting is a
    # migration of `platform_settings` with nothing on the other side. ⚠ There are TWO
    # client rates since D-547 (one per voice rung); this key carries the CHEAPER one.
    #
    # BOUNDED FOR THE SAME REASON `usd_inr_rate` IS, one surface closer to the client:
    # `0` is type-valid and would price every self-serve minute at nothing, so the
    # runway framing says "unlimited" and the top-up flow charges zero. Exclusive floor.
    # The ceiling is absurd on purpose — nobody sells a minute for ₹10,000 — and its job
    # is to catch a decimal point in the wrong place before it reaches a wallet.
    self_serve_inr_per_min: Decimal = Field(default=Decimal("4.50"), gt=0, le=10_000)

    # THE MONTHLY PLATFORM FEE (D-707). One platform-wide switch and one amount: on, every
    # live client that is not on a free trial and has no operator waiver is raised a fee
    # each IST month, collected as a separate payment and never taken from calling credit;
    # off, nobody is. It is never per plan or per client. The amount is the founder's
    # decision, so it has no default figure: switching the fee on without one issues
    # nothing and alarms (`apps/workers/billing.issue_platform_fees`). Bounded like the list
    # price above, to catch a misplaced decimal point before it reaches a client. Whole
    # paise, like every rupee amount a client pays here: the order is made for the amount
    # rounded to paise and `platform_fee.record_payment` requires the payment to equal the
    # fee, so a sub-paisa fee could never be settled and would pause outbound for good.
    platform_fee_enabled: bool = False
    platform_fee_inr: Decimal | None = Field(default=None, gt=0, le=1_000_000, decimal_places=2)
    #: THE PARTNER REFERRAL REWARD (D-1055), in rupees of calling credit, credited to the
    #: referring account when an account it referred makes its first payment. The founder's
    #: figure, so it has no default: unset, no amount is published anywhere and a reward that
    #: falls due raises `partner_reward_unpriced` for an operator. Capped below
    #: `billing/service.LARGE_GRANT_INR` so an automatic grant never needs the typed-twice
    #: confirmation a person's grant does.
    partner_referral_reward_inr: Decimal | None = Field(
        default=None, ge=1, le=50_000, decimal_places=2
    )

    # THE PRICE OF ONE MORE CALL AT ONCE beyond what a client adds itself, in rupees a month
    # (W6.6). The founder's figure: the engine has not stated what concurrency above our
    # account's ceiling costs us (OPERATIONS question Q7), so there is no default, and the
    # Phone number screen says "not available yet" until it is set.
    extra_call_line_inr_per_month: Decimal | None = Field(
        default=None, gt=0, le=100_000, decimal_places=2
    )

    # THE EXTRA BLOCK OF DASHBOARD AI a client may buy once a month from calling credit, in
    # rupees (`billing/ai_quota`). A client-facing price, so the founder's console setting
    # rather than a code constant (audit of 5 Nov 2026, G8-1); ₹500 is the figure the founder
    # set. A block already bought keeps the amount it was bought at (its ledger row). Whole
    # paise: the screen publishes it rounded and the purchase must echo it exactly.
    ai_overage_block_inr: Decimal = Field(
        default=Decimal("500.00"), gt=0, le=100_000, decimal_places=2
    )

    # HOW OLD A LIST'S CONSENT MAY BE BEFORE A CAMPAIGN OVER IT IS REFUSED, in days.
    #
    # **THE NUMBER IS NOT OURS AND THE CODE SAYS SO WHEREVER IT IS READ.** What is ours is
    # the MECHANISM: `campaigns.consent_collected_at` has been a validated, non-future,
    # source-paired column since the provenance gate shipped and NOTHING read it, so a
    # list collected in 2019 launched today with a green gate. That is the half this
    # repository can fix. The THRESHOLD is a legal question — our own research records
    # that the TCCCPR Second Amendment (12 Feb 2025) time-boxed consent in both directions
    # (transaction-tied consent to seven days; inferred consent to the life of the
    # relationship it was inferred from) without stating a period for a marketing list of
    # the kind a client uploads (`apps/api/compliance/consent.py`, the researched note) —
    # so the figure belongs to counsel, routed through LEGAL-OPS-PLAYBOOK §20, and this is
    # a config row precisely so their answer is a value change rather than a release.
    #
    # 365 IS A STATED DEFAULT, NOT A FINDING. It is the same window the messaging leg
    # already applies (`consent.MESSAGING_CONSENT_VALIDITY_DAYS`, itself the outer edge of
    # the 6-12 month re-confirmation guidance), chosen so the two legs of one product do
    # not disagree about how long a consent lasts while counsel is deciding. Nobody has
    # told us 365 is the lawful figure for voice, and no sentence in this tree may say
    # they have (hard rule 11).
    #
    # `0` DISABLES THE AGE CHECK, and is offered because "we do not yet know" is a real
    # operator position and is better held explicitly than by an operator typing 36500.
    # Every other blocker on the list — provenance recorded, source not purchased — keeps
    # running at 0.
    campaign_consent_max_age_days: int = Field(default=365, ge=0, le=36_500)
    # While the product is being built (founder, 16 Nov 2026: "this is still development phase
    # and let's delete till the app is finalized"), an archived campaign that already called
    # people can be deleted. Its calls, recordings, charges and ledgers are kept; its list of
    # people and its materials go. Turn off before launch: TRAI and billing want the record.
    campaign_delete_started: bool = True
    # CLIENT LIMITS: business choices with a code ceiling each (the constants above
    # `Settings`). A lower value refuses new edits beyond it; what is already saved keeps
    # running as saved.
    #
    #: The furthest a Follow-up may reach, in days: how long a run stays open
    #: (`settings.max_days`), the longest wait step, and how far before or after a lead's
    #: date it may start.
    follow_up_max_days: int = Field(default=30, ge=1, le=FOLLOW_UP_DAYS_CEILING)
    #: How long after a campaign's call ends its WhatsApp follow-up sends, as the card sets
    #: it up (`follow_ups/campaign_whatsapp`). 0 sends at once; the owner can change the
    #: wait on the Follow-up afterwards.
    campaign_whatsapp_follow_up_wait_minutes: int = Field(default=10, ge=0, le=1440)
    #: The most calls one campaign may ask to have at once (its slider).
    campaign_max_concurrency: int = Field(default=10, ge=1, le=CAMPAIGN_CONCURRENCY_CEILING)
    #: The most tries a campaign may make per person (D-773).
    campaign_max_retry_attempts: int = Field(default=5, ge=1, le=CAMPAIGN_RETRY_ATTEMPTS_CEILING)
    #: The longest gap a campaign may leave between two tries, in minutes. The gaps offered
    #: are `campaigns/service.RETRY_GAP_MENU` up to this.
    campaign_retry_gap_max_minutes: int = Field(
        default=1440, ge=15, le=CAMPAIGN_RETRY_GAP_CEILING_MINUTES
    )

    # HOW LONG A PE REGISTRATION VERIFICATION STAYS GOOD FOR, in days.
    #
    # `dlt_registrations.verified_at` records when an operator last checked the registrar
    # against the client's entity. It was SELECTed, returned and never compared to
    # anything, so a registration verified once was verified forever — while the national
    # DND scrub beside it expires at midnight (`preference_scrub.scrub_expiry`) and
    # `KYC_STATUSES` carries `expired`, both for the same reason: a stale compliance
    # verdict is worse than none, because it is indistinguishable from a fresh one.
    #
    # OURS, AND SAID PLAINLY. No registrar publishes an expiry for a PE registration and
    # this default does not claim one exists — it is the cadence at which WE re-look, and
    # a registration can be suspended by the registrar on any day between two looks. 365
    # days matches the annual re-verify rhythm OPERATIONS already keeps for vendor and
    # regulatory facts. `0` disables the staleness blocker for an operator who wants the
    # status alone to govern.
    pe_verification_max_age_days: int = Field(default=365, ge=0, le=36_500)

    #: How long before a phone company's complaint must be answered the operator is paged and
    #: the business told, while no proof has been sent (`workers/carrier_complaints`).
    ucc_proof_warn_hours: int = Field(default=48, ge=4, le=96)
    #: Different people complaining about one business inside ten days that page the operator.
    #: At five the carrier suspends the business's calling at once (plivo.com/docs/voice/
    #: concepts/ucc-management.md, read 11 Dec 2026), so this pages before that.
    ucc_complainants_alarm: int = Field(default=3, ge=1, le=5)

    #: The first IST day the dial gate refuses an outbound call from a number the client has
    #: not declared (D-941, `compliance/autodialer.py`). The TCCCPR amendment of 18 Sep 2026
    #: makes the declaration a 60-day item, about 17 Nov 2026; the Gazette date is not
    #: verified, so the date is an operator's to move, not a constant.
    a2p_declaration_enforced_from: date = date(2026, 11, 17)

    # R-11's kill switch. Self-serve signup is the sharp edge of D-34 (anyone can sign
    # up and dial), so the public intake is OFF unless someone turned it on, and
    # closing it during an incident is an environment change, not a deploy.
    self_serve_signup_enabled: bool = False

    # D-166: first-party authentication is THE authentication this product has. Clerk is
    # being removed, not run beside it, so this is a KILL SWITCH rather than a cutover flag
    # — the same role `self_serve_signup_enabled` plays, and it sits here for the same
    # reason: closing a front door during an incident is an environment change, not a
    # deploy.
    #
    # DEFAULT TRUE, unlike every other switch in this block, and the asymmetry is the
    # point. The others gate a FEATURE, so off is the safe default and a deployment that
    # forgot them still works. This one gates the only way anybody signs in: a fresh VPS
    # that came up with it off would have no authentication at all, and the operator who
    # had to diagnose that would be locked out of the console that reports it. Off is
    # therefore an incident action taken deliberately, never a state a deployment reaches
    # by omission.
    #
    # Routes are MOUNTED either way and refuse with `first_party_auth_disabled` when this
    # is off — a conditionally-mounted router is invisible to `scripts/check_wiring.py`,
    # absent from the OpenAPI contract, and answers 404 where "switched off" and "wrong
    # path" must be distinguishable.
    first_party_auth_enabled: bool = True

    # Razorpay prepaid top-ups (D-34). NOTE: no Razorpay account has been provisioned
    # and the vendor contract is UNVERIFIED — see apps/api/billing/payments.py, which
    # isolates every assumption about their signing scheme and payload shape.
    #
    # WHICH payment provider this deployment has. Exists as CONFIG rather than being
    # inferred from "is there a key id" for the same reason `google_sheets_provider`
    # does: a key id is a credential, not a statement that the capability exists, and
    # every surface that needs to know whether payment works was left reading the
    # credential and deciding for itself. `apps/api/billing/payments.py` owns the ONE
    # selector; the only name with anything behind it today is `razorpay`, and any
    # other name resolves to `provider_not_implemented` rather than looking configured.
    payment_provider: str | None = Field(default=None, max_length=64)
    # WHICH carrier a client's own connection is held with (Model B). Config rather than an
    # inference from a credential, for the same reason `payment_provider` is: a key is not
    # a statement that the capability exists. No adapter reaches a CLIENT'S own carrier account
    # for any value (`apps/api/campaigns/provisioning.py` owns the one selector; our own carrier
    # accounts are `engine/carriers`), so this setting decides only WHICH refusal an operator
    # sees. A name
    # outside {exotel, plivo} resolves to `provider_not_implemented` rather than
    # looking configured; that module's comment carries the evidence for each name,
    # including why `twilio` is deliberately not one of them.
    number_provider: str | None = Field(default=None, max_length=64)
    # **THE GO-LIVE GATE ON MODEL A, AND IT IS NOT A FEATURE FLAG (D-537).**
    #
    # The founder decided on 4 Sep 2026 that WHYB Voice buys Indian DIDs through the voice
    # engine and a client forwards their own published number to one. The CODE for that is
    # built. Whether it is LAWFUL for this business to do it is a different fact, and the
    # playbook's condition on the decision is not waived, it is sequenced: "If you ever do
    # it: incorporate first, get written VNO/reseller status from a licensed operator"
    # (`docs/legal/LEGAL-OPS-PLAYBOOK.md:621`; stop-list items 1 and 10 at `:600-614`).
    # Neither exists today.
    #
    # So this holds the REFERENCE of that written status — an authorisation number, an
    # agreement id, whatever the licensed operator issues — and its presence is what opens
    # the purchase path. It is deliberately a free-text reference and NOT a boolean: a
    # `True` is a checkbox somebody ticks, and what an auditor and the next reader need to
    # see is WHICH instrument was relied on. It is also deliberately not a secret: it names
    # a document, it is printed back to an operator on the numbers screen, and
    # `platform_config.is_secret_key` must not encrypt it out of view.
    #
    # UNSET IS THE ONLY SAFE DEFAULT and is the state of every deployment today: the
    # purchase route refuses with `number_resale_not_authorized`, the search route refuses
    # with it, and the screen says which document is missing. OPERATIONS §2 gate 47 is what
    # fills it in. Nothing about a client's OWN connection (Model B) is affected — that
    # path never touches this.
    number_resale_authorization: str | None = Field(default=None, max_length=200)
    # The PUBLIC key id, handed to the browser's checkout. Unset = the top-up intent
    # answers "payments not configured" rather than returning an unusable intent.
    razorpay_key_id: str | None = Field(default=None, max_length=128)
    # The webhook signing secret from their dashboard. Unset means the payment
    # receiver FAILS CLOSED — an unverifiable payment feed credits wallets on
    # anyone's say-so, which is worse than no feed at all.
    razorpay_webhook_secret: str | None = None
    # The PRIVATE half of the key pair, used server-to-server to create orders
    # (`apps/api/billing/payments.py::RazorpayOrders`). Unset = `creates_orders` is False
    # with reason `no_api_secret` and no order is ever created — which is the state of
    # every deployment today. Kept apart from `razorpay_key_id` deliberately: the id goes
    # to a browser and this never does. It needs no `.env.example` line — that file is
    # the 8-key bootstrap set now (D-95), and because the NAME contains `secret`,
    # `platform_config.is_secret_key` classifies it automatically into the encrypted
    # `platform_secrets` path with no allowlist to edit.
    razorpay_key_secret: str | None = None
    # Which Razorpay mode the three values above belong to (D-699). Razorpay issues separate
    # keys and a separate webhook secret per mode (`api/authentication.md`,
    # `webhooks/setup-edit-payments.md`, read 9 Oct 2026). `billing/payments.payment_mode_problem`
    # refuses a key id from the other mode and refuses `test` on `APP_ENV=prod`, so a test
    # key can never take a real client's payment. Unset is allowed off production only.
    razorpay_mode: Literal["test", "live"] | None = None
    # Auto-recharge (D-699): how many failed recharges in a row switch it off, with a
    # message to the client. Razorpay itself retries a failed UPI/card debit when we let it
    # send the pre-debit notification (`api/payments/recurring-payments/upi/
    # create-subsequent-payments.md`), so each of ours is already a retried attempt.
    auto_recharge_max_failures: int = Field(default=3, ge=1, le=10)
    # D-860: days a prepaid wallet stays below zero before the client's rented numbers are
    # held (calls stopped, no rent, released before the next renewal). 7 was proposed to the
    # founder and not confirmed. Read on every hold sweep.
    number_hold_after_negative_days: int = Field(default=7, ge=1, le=60)
    # How many days back the daily Razorpay reconciliation compares payments and refunds.
    razorpay_reconciliation_days: int = Field(default=3, ge=1, le=30)
    # Days after an IST month ends before its invoice is issued and numbered
    # (`billing/invoice_series.py`). An issued invoice never changes, so the wait lets a
    # call that ended just before midnight settle into the month first. Capped below Rule
    # 47's thirty days from the supply, which binds once a GSTIN is set.
    invoice_issue_delay_days: int = Field(default=1, ge=0, le=25)

    # WHICH licensed aggregator a client verifies themselves through (D-635). A member of
    # `compliance.kyc_providers.KYC_PROVIDERS`, or unset — which is every deployment
    # today, and makes `available_provider()` answer `no_provider_configured` so the
    # client's screen says the self-service route is unavailable and the operator path
    # (D-47) carries the whole load.
    kyc_verification_provider: str | None = Field(default=None, max_length=32)
    # The provider's webhook signing secret. Unset means the receiver FAILS CLOSED, and
    # the reason is sharper than the payment one beside it: this endpoint marks a client
    # VERIFIED, so an unverifiable feed grants identity on anyone's say-so — a forged
    # payment costs money, a forged verification costs the defence the record exists to
    # provide. Because the NAME contains `secret`, `platform_config.is_secret_key`
    # classifies it into the encrypted `platform_secrets` path with no allowlist to edit.
    kyc_verification_webhook_secret: str | None = None
    # Cashfree Secure ID API credentials (D-692), from the provider's own dashboard. Absent
    # by default, and then the DigiLocker option reads "not available yet" while manual
    # document review carries the load. The client secret also signs Cashfree's webhooks.
    # Both names contain `client_`; the secret's contains `secret`, so
    # `platform_config.is_secret_key` routes it to the encrypted `platform_secrets` path.
    kyc_verification_client_id: str | None = Field(default=None, max_length=128)
    kyc_verification_client_secret: str | None = None
    # Which of the provider's two bases to call. `sandbox` is for a test account only.
    kyc_verification_environment: Literal["sandbox", "production"] = "production"

    # WHO WHYB VOICE IS ON AN INVOICE (SLICE AL). Rule 46 of the CGST Rules makes the
    # supplier's legal name, registered address and GSTIN mandatory particulars of a tax
    # invoice, and Rule 46(g) makes the HSN/SAC of the supply one too. The LEGAL PERSON
    # is settled — WHYB Voice is a trade name of a sole proprietor (`docs/legal/
    # LEGAL-OPS-PLAYBOOK.md:16`, `:80-96`) — but the REGISTRATION is not: we are not
    # registered for GST, being below the registration threshold (D-659), so there is no
    # GSTIN to print and no tax to collect. They are therefore config with NO DEFAULT
    # and no placeholder. A hardcoded specimen GSTIN would be the worst possible outcome: an
    # official-looking document that fails validation in the recipient's return months
    # later, and CGST s.32 prohibits an unregistered person from collecting tax at all.
    #
    # NOT SECRETS, and deliberately not treated as such: a GSTIN and a registered address
    # are printed on every invoice we will ever issue and are published on the GST
    # portal. They are here rather than in the database because they describe the
    # DEPLOYMENT's own legal identity, not a tenant's — one entity issues every invoice —
    # and because changing them is a corporate event that should move with the deploy
    # that ships the new letterhead, not a row somebody can edit in a console.
    #
    # UNSET IS A SUPPORTED STATE, it is what every environment is in today, and while we
    # are not GST-registered it is the CORRECT state rather than a gap:
    # `billing/gst.py::SupplierIdentity.is_registered` is False and the document renders
    # as a BILL OF SUPPLY (CGST Rule 49) carrying `gst.GST_STATUS_SENTENCE`. Only the
    # operator's copy names these keys; a client never sees a setting name. It does NOT
    # change what the client owes.
    gst_supplier_legal_name: str | None = Field(default=None, max_length=200)
    gst_supplier_address: str | None = Field(default=None, max_length=1000)
    # 15 characters. Its first two digits are the supplier's State and are what decides
    # CGST+SGST vs IGST, so this field is the single source of our place of supply —
    # there is deliberately no separate state setting to drift from it.
    # LENGTH-CAPPED AND DELIBERATELY NOT LENGTH-CHECKED. A GSTIN is exactly 15
    # characters, and an exact `min_length=15` here was WRONG — caught by
    # `invoice_gst_test`, which feeds a 14-character value on purpose. `billing/gst.py`
    # already degrades gracefully on a malformed one: `parse_gstin` treats it as ABSENT,
    # the document renders as a bill of supply naming the missing key, and nothing about what
    # the client owes moves. Enforcing the exact length in the MODEL converts that
    # designed degradation into a process that will not boot, because `Settings()` is
    # constructed before anything can explain itself. The rule this field settles for
    # every bound added in this wave: a model-level bound exists to cap BLAST RADIUS
    # (what one value can do to the store and to every process that re-reads it), and it
    # must never be stricter than a consumer that already fails gracefully.
    gst_supplier_gstin: str | None = Field(default=None, max_length=32)
    # The Service Accounting Code our supply is classified under. 4 digits up to ₹5
    # crore aggregate turnover, 6 above it (Notification 78/2020-CT). WHICH code an AI
    # voice-agent subscription falls under is the accountant's call, not this repo's.
    # Capped, not checked, for the same reason as the GSTIN above: `_SAC_RE` in
    # `billing/gst.py` is the semantic gate and it degrades to a bill of supply.
    gst_supply_sac: str | None = Field(default=None, max_length=16)

    # THE KEY THAT OPENS THE CREDENTIAL STORE (PLATFORM-CONFIG §3). Base64 of exactly 32
    # random bytes; `apps/api/core/envelope.py` owns the encoding, the length rule and
    # the refusal, and is the only module that reads these two.
    #
    # A §4 BOOTSTRAP KEY: it can never move into `platform_settings`, because that is
    # the store it unlocks — a database holding both the lock and the key is encryption
    # as theatre. `core/settings.ENV_ONLY_KEYS` enforces that in code; the CI guardrail
    # that enforces it against future edits is §13 phase 6.
    #
    # Unset is a public, deterministic constant under APP_ENV=local ONLY, exactly like
    # the three HMAC secrets above; anywhere else an absent OR SHORT value is one
    # condition — "there is no usable key here" — and every read refuses.
    platform_kek: str | None = None

    # The PREVIOUS `PLATFORM_KEK`, kept only so DEKs wrapped under it still unwrap.
    # NEVER used to wrap, exactly as `audit_chain_secret_retired` is never used to sign
    # (D-86) — one rotation story, reused rather than reinvented. Unset is the normal
    # state. A value here that cannot be decoded is DROPPED with a log line rather than
    # refused: it only ever helps, so a typo in a decommissioned key must not be an
    # outage.
    platform_kek_retired: str | None = None

    # THE ENGINE INTAKE KEY (D-678), base64 of 32 bytes, and its previous generation. It
    # seals the verified delivery bodies queued for the worker
    # (`apps/api/reliability/engine_intake_keys.py`), so voice-runtime can hold it while
    # `PLATFORM_KEK` stays out of that service. ENV-ONLY (`core/settings.ENV_ONLY_REASONS`):
    # voice-runtime never opens the credential store.
    # Unset is a public development key under APP_ENV=local only.
    engine_intake_kek: str | None = None
    engine_intake_kek_retired: str | None = None


# --- email: the one selector ---------------------------------------------------
#
# The provider names that have an adapter behind them in `core/transport.py`.
# `console` is absent on purpose — see `Settings.email_provider`.
EMAIL_PROVIDER_RESEND = "resend"
EMAIL_PROVIDER_SMTP = "smtp"
SELECTABLE_EMAIL_PROVIDERS: frozenset[str] = frozenset({EMAIL_PROVIDER_RESEND, EMAIL_PROVIDER_SMTP})

# AUTHORED reason codes for "this deployment cannot deliver email". Ours, never a
# vendor's error string, and greppable — each one is a sentence an operator can act on
# and a token a log search can find. Same shape as `billing/payments.py`'s codes.
NO_EMAIL_PROVIDER_REASON = "no_email_provider"
EMAIL_PROVIDER_NOT_IMPLEMENTED_REASON = "provider_not_implemented"
NO_SENDER_ADDRESS_REASON = "no_sender_address"
NO_RESEND_API_KEY_REASON = "no_resend_api_key"
NO_SMTP_HOST_REASON = "no_smtp_host"


def setting_default(name: str) -> Any:
    """The shipped default of setting `name`, for a module that names the value as a
    constant (a test's expectation, a derived window) without writing the number again.
    The live value is `get_settings().<name>`; this is never a substitute for it."""
    return Settings.model_fields[name].default


def email_transport_reason(settings: Settings) -> str | None:
    """Why this deployment can deliver no email, or None when it can. ONE resolver.

    Both halves of the email question call THIS — `core/transport.get_transport()`, which
    builds the transport, and `core/observability.init_observability`, which warns at boot
    that alerts have nowhere to go — because a second read of the same fields is a second
    answer waiting to disagree, and the disagreement here reads as "the boot line said
    alerts were fine and no alert ever arrived".

    IT LIVES HERE, BESIDE THE FIELDS, rather than with the transports, and that is not
    tidiness. `apps/voice-runtime` calls `init_observability` at boot and is forbidden to
    import `apps.workers` (hard rule 3, pinned by
    tests/voice_runtime_import_surface_test.py) — so a resolver that lived with the
    transports could not be the one the boot check uses, and the boot check would have to
    re-derive it. `whyb_shared.config` is already in every deployable's boot graph.

    Returns an AUTHORED code, never a vendor string. None means a real transport is
    selectable — which under APP_ENV=local with no provider set includes the console
    sink, because a message logged to a developer's terminal genuinely was delivered.
    """
    provider = (settings.email_provider or "").strip().lower()
    if not provider:
        # The local dev sink. Unchanged from before this field existed: nothing
        # configured on a laptop is the console transport, and anywhere else it is a
        # deployment that cannot mail anybody and must say so.
        return None if settings.app_env == "local" else NO_EMAIL_PROVIDER_REASON
    if provider not in SELECTABLE_EMAIL_PROVIDERS:
        # `EMAIL_PROVIDER=sendgrid` fails loudly rather than looking configured. The name
        # rides along because "which one did you mean" is the operator's next question.
        return f"{EMAIL_PROVIDER_NOT_IMPLEMENTED_REASON}:{provider}"
    if not (settings.notifications_from or "").strip():
        # A provider with no return address cannot send, and both adapters would fail
        # obscurely rather than clearly: Resend answers 422 on a missing `from`, and
        # `EmailMessage["From"] = None` raises inside smtplib. The field is defaulted, so
        # reaching here means somebody explicitly blanked it — which is a configuration
        # mistake, and the boot check names it as one.
        return NO_SENDER_ADDRESS_REASON
    if provider == EMAIL_PROVIDER_RESEND:
        return None if settings.resend_api_key else NO_RESEND_API_KEY_REASON
    return None if settings.smtp_host else NO_SMTP_HOST_REASON


class EmailPurpose(StrEnum):
    """Why a message is sent, which decides the address it is sent FROM (D-933).

    `docs/EMAILS.md` names the purpose of every email the platform sends.
    """

    SECURITY = "security"
    NOTIFICATIONS = "notifications"
    BILLING = "billing"
    ALERTS = "alerts"
    OPERATOR = "operator"


#: The setting each purpose reads. `NOTIFICATIONS` is `notifications_from` itself, which is
#: also what every unset purpose falls back to.
EMAIL_SENDER_FIELDS: Mapping[EmailPurpose, str] = MappingProxyType(
    {
        EmailPurpose.SECURITY: "sender_security",
        EmailPurpose.NOTIFICATIONS: "notifications_from",
        EmailPurpose.BILLING: "sender_billing",
        EmailPurpose.ALERTS: "sender_alerts",
        EmailPurpose.OPERATOR: "sender_operator",
    }
)


def email_sender(settings: Settings, purpose: EmailPurpose) -> str:
    """The From address for `purpose`: its own setting, else `notifications_from`.

    Empty only when `notifications_from` is blank too, which `email_transport_reason`
    refuses as `no_sender_address` before any transport is built.
    """
    own = (getattr(settings, EMAIL_SENDER_FIELDS[purpose]) or "").strip()
    return own or (settings.notifications_from or "").strip()


def engine_is_closed(settings: Settings, engine: str) -> bool:
    """Has an operator said this engine is gone? Never true of the one selected."""
    return engine != settings.engine and engine in settings.closed_engines.split(",")


def source_addresses(settings: Settings, engine: str) -> frozenset[str]:
    """The addresses an engine that signs nothing sends from; empty when it publishes none."""
    if engine != "bolna":
        return frozenset()
    return frozenset(
        part.strip() for part in settings.bolna_webhook_source_ips.split(",") if part.strip()
    )


__all__ = [
    "EMAIL_PROVIDER_NOT_IMPLEMENTED_REASON",
    "EMAIL_PROVIDER_RESEND",
    "EMAIL_PROVIDER_SMTP",
    "EMAIL_SENDER_FIELDS",
    "NO_EMAIL_PROVIDER_REASON",
    "NO_RESEND_API_KEY_REASON",
    "NO_SENDER_ADDRESS_REASON",
    "NO_SMTP_HOST_REASON",
    "RETIRED_ENV_KEYS",
    "RETIRED_ENV_KEY_ERROR",
    "SELECTABLE_EMAIL_PROVIDERS",
    "SELECTABLE_ENGINES",
    "EmailPurpose",
    "EngineName",
    "Environment",
    "OwnKeyEngineName",
    "Settings",
    "email_sender",
    "email_transport_reason",
    "engine_is_closed",
    "retired_env_key_message",
    "retired_env_keys_in",
    "setting_default",
    "source_addresses",
]
