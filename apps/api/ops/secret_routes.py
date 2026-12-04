"""The credential surface (PLATFORM-CONFIG §7).

    GET  /v1/ops/secrets             key, last-4, version, who, when, kek id
    PUT  /v1/ops/secrets/{key}       new version; step-up `set_secret:<key>`
    DELETE /v1/ops/secrets/{key}     a removal version; step-up `remove_secret:<key>`
    POST /v1/ops/secrets/{key}/test  dry-run against the vendor BEFORE it goes live

**THERE IS NO READ-BACK ROUTE AND THERE WILL NOT BE ONE.** §7 states the reason and it
is worth repeating where somebody would be tempted to add one: a console that can display
a credential is a console that leaks every credential through one screenshot or one
compromised session. If an operator needs the value, they hold it already — they are the
one who set it. The response models here have no field a plaintext could be assigned to,
so adding a read-back would be a visible, deliberate act rather than a slip.

**What a compromised session with `platform:secrets` can do**, stated plainly because §10
accepts this trade rather than discovering it: it can BREAK the platform, and it can point
our engine at an attacker's own vendor account. It cannot read what is already installed.
Detection, not prevention, is the answer — every write lands a `platform.secret_set` row
in the hash-chained ledger and fires an alert.

═══ CAN A NORMAL ADMIN SEE ANY OF THIS? NO — NOT EVEN THE MASKED LIST ═══

The question the two-tier admin realm makes concrete, answered here because this is the
surface it is asked about. `platform:secrets` is held by `superadmin` and by nothing else,
and that covers the READ as much as the write:

* **Write** is settled by §10 and is not a lane's call to reopen. The whole risk
  acceptance — "one compromised admin session is enough to steal every vendor credential,
  and that is acceptable" — rests on the sentence "held by fewer people than
  `admin:tenants`". Granting it to every operator does not narrow that trade, it deletes
  the only mitigation it names. Reversing it is a decision-log entry.
* **Read** is the interesting half, because `GET /v1/ops/secrets` returns no plaintext at
  all and looks harmless. It is not: it is an INVENTORY — which vendors we are wired to,
  which credentials are missing, which are shadowed by the environment, which KEK
  generation wraps them and when each was last rotated. That is a targeting document for
  anybody deciding where to push, and it is the same argument D-128 already accepted one
  layer down, where `/healthz/ready`'s `fields[]` was put behind `ops:manage` precisely
  because naming the credentials a deployment has not installed is an oracle.
* **What it costs a normal admin: nothing.** They cannot install, rotate or test a
  credential, so the list answers no question they can act on. A masked row would tell
  them only that somebody else should be called — which is what the 403's remediation
  says already, without the inventory.

THE AMBIGUITY D-457 FLAGGED HERE IS CLOSED, AND THE NARROW READING WAS THE RIGHT ONE.
D-457 could not tell whether "I can add more admins who are NOT super admins and do have
access to some things like the ops config panel where I put in all the API keys" granted
every operator this panel; it shipped the narrow reading because PLATFORM-CONFIG §10 says
the opposite and CLAUDE.md makes the docs win. Asked to name the boundary, the founder
settled it in the same direction and with no ambiguity left: **"only super admin has
access to ops config panel"**, with `platform:secrets` and `platform:config` two of the
four names in `core/rbac.SUPERADMIN_ONLY_PERMISSIONS`. The one-line widening this
paragraph used to hold open is therefore withdrawn rather than still pending, and the
console reflects it — `/admin/ops/config` is the panel's own screen, and its sidebar entry
is the one entry in either shell that is ABSENT for a session that may not use it
(`apps/web/src/app/admin/layout.tsx` argues why this surface, and only this surface, is
the exception to "shown and dead").
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Path, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.audit import write_audit
from apps.api.core.alerting import alert
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import global_db
from apps.api.core.envelope import MASKED, kek_ring, last_four
from apps.api.core.errors import ProblemError
from apps.api.core.rbac import permission_meta
from apps.api.core.stepup import StepUpGate
from apps.api.ops.config_service import propagate
from apps.api.ops.pricing_snapshot import refresh_pricing_snapshot
from apps.api.ops.secret_probes import ProbeOutcome, probe_credential
from apps.api.ops.secret_service import (
    SecretRecord,
    count_tenant_credential_keks,
    read_secrets,
    remove_secret,
    rewrap_all,
    rewrap_tenant_credentials,
    rewrap_voice_consents,
    set_secret,
)
from apps.api.reliability.service import enqueue_outbox_once

router = APIRouter(prefix="/v1/ops/secrets", tags=["ops"])

#: Commits before the response and its tasks (`core/deps.global_db`).
GlobalSession = Annotated[AsyncSession, Depends(global_db, scope="function")]
SecretOperator = Annotated[Principal, Depends(requires("platform:secrets", realm="admin"))]

SecretKey = Annotated[str, Path(max_length=64, pattern=r"^[a-z][a-z0-9_]*$")]


def secret_confirmation(key: str) -> str:
    """The step-up string for installing ONE credential.

    §7 names it (`set_secret:<key>`) and a runbook will print it, so it is a function
    with a test pinning the literal rather than an f-string inline — the same treatment
    `spend_cap_confirmation` gets, for the same reason.

    Bound to the key: consent to rotating the Sarvam key is not consent to replacing the
    Cartesia key with one an attacker controls.
    """
    return f"set_secret:{key}"


class SecretOut(BaseModel):
    """One credential, as much as anyone may ever see of it.

    NO VALUE FIELD, ON ANY ROUTE, EVER. `last_four` is the only fragment that exists, and
    `core/envelope.last_four` masks it entirely below eight characters.

    No field carries a default: the console must not have to write `installed ?? true`
    for a fact that decides whether it offers to rotate or to install.
    """

    model_config = ConfigDict(extra="forbid")

    key: str
    #: The variable that sets this credential in the environment. Shown so an operator
    #: can put it back there if they need to take control from the console.
    env_var: str
    #: False when this deployment has never stored one. Distinct from an empty
    #: `last_four`, which a very short credential also produces.
    installed: bool
    #: 0 when nothing is installed; otherwise the live version.
    version: int
    #: How many versions exist. Rotation history without any of its content.
    versions: int
    #: The last four characters, or `••••` for anything too short to have four.
    last_four: str
    #: Which KEK's wrapping this row carries — a FINGERPRINT of the key, not a counter
    #: (D-96). 0 when nothing is installed. The key-management panel counts DEKs by it.
    kek_id: int
    created_at: str | None
    created_by: str | None
    #: True when the ENVIRONMENT also sets this key, in which case the stored value is
    #: INERT: the environment always wins (§4). Without this the console would let an
    #: operator rotate a credential and watch the platform keep using the old one.
    shadowed_by_env: bool
    #: True when this build can ask the vendor whether a candidate works. False means
    #: `/test` will answer `no_probe` rather than a green tick.
    testable: bool
    #: For a value we make ourselves rather than collect from a vendor: where the same value has
    #: to be put as well. Null for a vendor's own key.
    ours_also_goes: str | None
    #: WHEN A ROTATION ACTUALLY REACHES THE CODE THAT USES THIS CREDENTIAL.
    #:
    #: `live` for most, and `on_restart` for the ones a process captures once, so a key
    #: rotated here does NOT reach the code using it until every process restarts.
    #: Without this field the Secrets panel implied the opposite, and the symptom of the
    #: gap — the vendor rejecting our calls — sends an operator to the vendor's dashboard
    #: rather than to a restart. Same vocabulary and same source as the config panel's
    #: `applies` (`core/platform_config.FIELD_APPLIES`).
    applies: str
    #: What the operator must still do after rotating, or null. Non-null unless `live`.
    caveat: str | None


class SecretsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    secrets: list[SecretOut]


class SecretSetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The credential. It is sealed before anything else touches it and is never
    #: returned, logged or traced (§3 rule 6).
    value: str = Field(min_length=1, max_length=8192)
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _not_whitespace(cls, value: str) -> str:
        stripped = value.strip()
        if len(stripped) < 3:
            raise ValueError("a reason is required — say why this credential changed")
        return stripped


class SecretTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The CANDIDATE. Tested and discarded — this route stores nothing, which is the
    #: whole point of testing before setting.
    value: str = Field(min_length=1, max_length=8192)


class SecretTestOut(BaseModel):
    """The vendor's verdict, in OUR vocabulary.

    `outcome` is one of `accepted` / `rejected` / `unreachable` / `incomplete` /
    `no_probe`, and the last three are deliberately NOT collapsed into a failure: "we could
    not check this" and "the vendor said no" send an operator to different systems.
    """

    model_config = ConfigDict(extra="forbid")

    key: str
    # The server's CLOSED set, declared as one so the console can switch on it
    # exhaustively. It was a bare `str` and the generated TypeScript was therefore
    # `string`, which is the untyped-2xx defect D-84 swept three times: a console
    # indexing a lookup table by it cannot be told at compile time that it has missed a
    # case. Unlike `credit_ledger.reason` (a database enum a migration can widen) this
    # set is exhausted by `ProbeResult` in-process, so narrowing it is honest.
    outcome: ProbeOutcome
    #: The vendor's HTTP status, when there was one. Null otherwise.
    status: int | None
    detail: str
    #: False when this probe's refusal behaviour has not been observed against the live
    #: vendor from this build (OPERATIONS §2). An unverified premise is stated, never
    #: hidden behind a tick.
    verified: bool
    #: The last four characters of the CANDIDATE, echoed so an operator can confirm they
    #: tested the value they are about to install. Four characters they typed seconds
    #: ago, masked below eight, and it is the only fragment any route returns.
    candidate_last_four: str


#: The stored values no vendor issues: we make one and put it in both places.
_OURS_ALSO_GOES: Final[dict[str, str]] = {
    "voice_worker_api_token": (
        "Put the same value on the call loop's server as WORKER_API_TOKEN, then restart the loop."
    ),
    "whatsapp_webhook_verify_token": (
        "Put the same value in Meta's app dashboard: WhatsApp, Configuration, Verify token."
    ),
}


def _out(record: SecretRecord, *, testable: bool) -> SecretOut:
    return SecretOut(
        key=record.key,
        env_var=record.env_var,
        installed=record.installed,
        version=record.version,
        versions=record.versions,
        last_four=record.last_four,
        kek_id=record.kek_id,
        created_at=record.created_at or None,
        created_by=record.created_by,
        shadowed_by_env=record.shadowed_by_env,
        testable=testable,
        ours_also_goes=_OURS_ALSO_GOES.get(record.key),
        applies=record.applies,
        caveat=record.caveat,
    )


def _testable(key: str) -> bool:
    from apps.api.ops.secret_probes import PROBES

    return key in PROBES


@router.get(
    "",
    response_model=SecretsOut,
    openapi_extra=permission_meta("platform:secrets"),
    summary="Which credentials are installed — key, last-4, version, who, when",
    description=(
        "Lists every vendor credential this deployment uses, whether one is installed, "
        "its last four characters and who installed it. **No plaintext, ever, on any "
        "route.** A credential the environment also sets is reported "
        "`shadowed_by_env: true` — the environment wins, so the stored value is inert."
    ),
)
async def list_secrets(session: GlobalSession, _: SecretOperator) -> SecretsOut:
    return SecretsOut(
        secrets=[_out(r, testable=_testable(r.key)) for r in await read_secrets(session)]
    )


@router.post(
    "/{key}/test",
    response_model=SecretTestOut,
    openapi_extra=permission_meta("platform:secrets"),
    summary="Ask the vendor whether a candidate credential works — stores nothing",
    description=(
        "Sends ONE cheap authenticated request to the vendor with the candidate value "
        "and reports whether they accepted it. Nothing is stored, so a wrong key is "
        "refused at the screen rather than at the next call. `no_probe` means this build "
        "cannot test that vendor — which is an answer, not a pass."
    ),
)
async def test_secret(
    payload: SecretTestIn,
    request: Request,
    session: GlobalSession,
    principal: SecretOperator,
    key: SecretKey,
) -> SecretTestOut:
    """No step-up, deliberately, and the asymmetry is the argument.

    Every other write on this router changes what the platform authenticates with. This
    one stores NOTHING — it is a read against a vendor with a value the caller already
    holds. Demanding a typed confirmation to run a check would push operators to skip the
    check and set the key directly, which is the exact behaviour `/test` exists to
    prevent. `GET /v1/ops/audit/verify` is unconfirmed for the same reason.

    IT IS STILL AUDITED. §9 lists `platform.secret_tested`, and it matters more than it
    looks: this route sends an operator-supplied value to a third party, so "who sent
    what, to which vendor, when" has to be answerable. The row records the key and the
    outcome — never the candidate.
    """
    result = await probe_credential(key, payload.value)
    await write_audit(
        session,
        action="platform.secret_tested",
        actor=principal,
        object_type="platform_secrets",
        object_id=key,
        ip=client_request_ip(request),
        # The key, the verdict, and four characters the operator typed. No candidate.
        summary={
            "config_key": key,
            "outcome": result.outcome,
            "vendor_status": result.status,
            "candidate_last_four": last_four(payload.value),
        },
    )
    return SecretTestOut(
        key=key,
        outcome=result.outcome,
        status=result.status,
        detail=result.detail,
        verified=result.verified,
        candidate_last_four=last_four(payload.value) or MASKED,
    )


#: The credential Studio voices speak on, and the ARQ job that pushes a rotation of it to
#: the voice platform (`apps/workers/settings.FUNCTIONS`; `check_job_wiring` holds the name).
STUDIO_VOICE_SECRET = "cartesia_api_key"
PUSH_STUDIO_VOICE_KEY_JOB = "push_studio_voice_key"
#: The credential agents on our own model answer with (D-764), and its rotation job.
OWN_MODEL_SECRET = "gemini_api_key"
PUSH_OWN_MODEL_KEY_JOB = "push_own_model_key"
#: The Sarvam voice key the voice comparison speaks on (D-946), and its rotation job.
COMPARISON_VOICE_SECRET = "sarvam_voice_api_key"
PUSH_COMPARISON_VOICE_KEY_JOB = "push_voice_comparison_key"
#: The keys Bolna's calls run on, which its account holds, and its own, which says which account
#: that is. Saving any of them puts ours there (D-1097, `apps/workers/bolna_keys.py`).
BOLNA_HELD_SECRETS = frozenset(
    {"bolna_api_key", STUDIO_VOICE_SECRET, OWN_MODEL_SECRET, COMPARISON_VOICE_SECRET}
)
PUSH_BOLNA_KEYS_JOB = "push_bolna_keys"


@router.put(
    "/{key}",
    response_model=SecretOut,
    openapi_extra=permission_meta("platform:secrets"),
    summary="Install or rotate a credential (step-up confirmed, audited, alerted)",
    description=(
        "Seals the value with a fresh DEK and stores it as a NEW VERSION — the previous "
        "version is retired, never overwritten, so which key was live when a call was "
        "billed stays answerable. Requires `X-Confirm-Action: set_secret:<key>`. The "
        "value is never returned, logged or traced. Test it first: "
        "`POST /v1/ops/secrets/{key}/test`."
    ),
)
async def set_secret_route(
    payload: SecretSetIn,
    session: GlobalSession,
    request: Request,
    tasks: BackgroundTasks,
    principal: SecretOperator,
    key: SecretKey,
    # Resolved BEFORE this handler body runs, so the session read cannot happen inside an
    # open transaction — `core/stepup.py` on `max_overflow=0`.
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> SecretOut:
    """One version in, one audit row, one alert, and the fleet re-reads within seconds."""
    step_up.require(x_confirm_action, secret_confirmation(key))
    if principal.user_id is None:
        raise ProblemError(
            kind="auth",
            code="secret_actor_unknown",
            title="This session has no admin identity",
            detail="Installing a credential has to be attributable to an operator.",
        )

    record = await set_secret(session, key=key, value=payload.value, actor_id=principal.user_id)
    await write_audit(
        session,
        action="platform.secret_set",
        actor=principal,
        object_type="platform_secrets",
        object_id=key,
        ip=client_request_ip(request),
        # §9: "no value and no fragment beyond last_four".
        summary={
            "config_key": key,
            "version": record.version,
            "last_four": record.last_four,
            "kek_id": record.kek_id,
            "reason": payload.reason,
            "shadowed_by_env": record.shadowed_by_env,
        },
    )
    # §10's RESIDUAL RISK, and the control it rests on. An attacker with an admin session
    # can replace a vendor key with one they control — pointing our engine at their own
    # account — and `/test` makes that easy to do convincingly. Prevention is not
    # available; detection is, and it is not optional: this alert is what makes the
    # residual risk an accepted one rather than an unmonitored one. Fired for every
    # environment, not just production, because a staging deploy that silently rotates a
    # key is the rehearsal nobody would notice either.
    alert(
        "CORE_LOGIC",
        "platform_secret_set",
        detail=(
            f"A platform credential was installed or rotated: {key} "
            f"(version {record.version}). If this was not you, treat it as an incident: "
            "an attacker with an admin session can point this platform at their own "
            "vendor account."
        ),
        config_key=key,
        actor_id=str(principal.user_id),
    )
    if key == STUDIO_VOICE_SECRET:
        # The voice platform holds its own copy of our Cartesia key for Studio voices
        # (D-688): the rotation reaches it through the outbox, in this transaction, once per
        # stored version (`apps/workers/studio_voice_key.py`).
        await enqueue_outbox_once(
            session,
            job=PUSH_STUDIO_VOICE_KEY_JOB,
            payload={"version": record.version},
            dedupe_key=f"studio-voice-key:{record.version}",
        )
    if key == OWN_MODEL_SECRET:
        # The voice platform holds a copy of our Google key in each client workspace on our
        # model (D-764); the rotation reaches each through the outbox, in this transaction.
        await enqueue_outbox_once(
            session,
            job=PUSH_OWN_MODEL_KEY_JOB,
            payload={"version": record.version},
            dedupe_key=f"own-model-key:{record.version}",
        )
    if key == COMPARISON_VOICE_SECRET:
        # The voice-comparison workspace holds its own copy (`ops/voice_comparison`).
        await enqueue_outbox_once(
            session,
            job=PUSH_COMPARISON_VOICE_KEY_JOB,
            payload={"version": record.version},
            dedupe_key=f"comparison-voice-key:{record.version}",
        )
    if key in BOLNA_HELD_SECRETS:
        await enqueue_outbox_once(
            session,
            job=PUSH_BOLNA_KEYS_JOB,
            payload={"key": key, "version": record.version},
            dedupe_key=f"bolna-keys:{key}:{record.version}",
        )
    tasks.add_task(propagate)
    # Which LLM legs hold a key decides which models are offered; refresh it here rather
    # than leave this process offering a leg for one more poll interval.
    tasks.add_task(refresh_pricing_snapshot)
    return _out(record, testable=_testable(key))


def secret_removal_confirmation(key: str) -> str:
    """The step-up string for removing ONE credential. Bound to the key, and distinct
    from `secret_confirmation` so consent to rotating a key is not consent to removing it."""
    return f"remove_secret:{key}"


@router.delete(
    "/{key}",
    response_model=SecretOut,
    openapi_extra=permission_meta("platform:secrets"),
    summary="Remove a stored credential (step-up confirmed, audited, alerted)",
    description=(
        "Appends a REMOVAL version, so the key reads as not set and every leg that needs it "
        "stops being offered; the history of earlier versions is kept. Requires "
        "`X-Confirm-Action: remove_secret:<key>`. A key the server environment sets cannot "
        "be removed here (422 `secret_set_in_environment`): remove it there. The key is "
        "not revoked at the vendor."
    ),
)
async def remove_secret_route(
    session: GlobalSession,
    request: Request,
    tasks: BackgroundTasks,
    principal: SecretOperator,
    key: SecretKey,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> SecretOut:
    """One removal version, one audit row, one alert, and the fleet re-reads within seconds."""
    step_up.require(x_confirm_action, secret_removal_confirmation(key))
    if principal.user_id is None:
        raise ProblemError(
            kind="auth",
            code="secret_actor_unknown",
            title="This session has no admin identity",
            detail="Removing a credential has to be attributable to an operator.",
        )
    record = await remove_secret(session, key=key, actor_id=principal.user_id)
    await write_audit(
        session,
        action="platform.secret_removed",
        actor=principal,
        object_type="platform_secrets",
        object_id=key,
        ip=client_request_ip(request),
        summary={"config_key": key, "version": record.version},
    )
    alert(
        "CORE_LOGIC",
        "platform_secret_removed",
        detail=(
            f"A platform credential was removed: {key} (version {record.version}). "
            "Everything using it stops until a new key is installed. If this was not you, "
            "treat it as an incident."
        ),
        config_key=key,
        actor_id=str(principal.user_id),
    )
    tasks.add_task(propagate)
    tasks.add_task(refresh_pricing_snapshot)
    return _out(record, testable=_testable(key))


class KekOut(BaseModel):
    """The key-management panel's read (§8 panel 4): which KEK is live, and what is
    still wrapped under something else.

    `pending` is the number that decides whether a rotation is FINISHED. While it is
    above zero the retired KEK must stay in the environment, because removing it would
    make those rows permanently unreadable — and that is a decision an operator makes
    from this number, so it is published rather than implied.
    """

    model_config = ConfigDict(extra="forbid")

    #: The fingerprint of the KEK this deployment wraps with (D-96).
    active_kek_id: int
    #: True when PLATFORM_KEK_RETIRED is configured. A rotation needs it; a settled
    #: deployment should not have one.
    has_retired_kek: bool
    #: Secret versions in total.
    versions: int
    #: Versions already wrapped under the ACTIVE key.
    current: int
    #: Versions still wrapped under something else. Zero means the rotation is complete
    #: and the retired key can be removed from the environment.
    pending: int
    #: What clients' accounts hold under the same KEK: saved credentials, KYC files, lead-source
    #: secrets, the secrets their agents' calls to us carry, and calls on our loop now. The
    #: retired key may be removed only when BOTH `pending` and this pending are zero AND
    #: `tenant_credentials_complete` is true.
    tenant_credentials: int
    tenant_credentials_pending: int
    #: False when the per-tenant walk ran out of time, so the pending figure is a floor.
    tenant_credentials_complete: bool


class RewrapOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    examined: int
    rewrapped: int
    #: Versions no configured KEK opens, named. These are the rows that will be lost if
    #: the retired key is removed, so they are reported rather than counted away.
    unreadable: list[str]
    active_kek_id: int
    #: The same three figures for what clients' accounts hold, re-wrapped in the same run.
    #: `tenant_credentials_unreadable` entries are `<tenant_id>:<id>`.
    tenant_credentials_examined: int
    tenant_credentials_rewrapped: int
    tenant_credentials_unreadable: list[str]
    #: False when the walk ran out of time: run the rewrap again until it reads true.
    tenant_credentials_complete: bool


REWRAP_CONFIRMATION = "rewrap_platform_keks"


@router.get(
    "/kek",
    response_model=KekOut,
    openapi_extra=permission_meta("platform:secrets"),
    summary="Which KEK is live, and how many DEKs are still wrapped under another",
)
async def read_kek(session: GlobalSession, _: SecretOperator) -> KekOut:
    ring = kek_ring()
    row = (
        await session.execute(
            text(
                "SELECT count(*), count(*) FILTER (WHERE kek_version = :active) "
                "FROM platform_secrets"
            ),
            {"active": ring.active.kek_id},
        )
    ).first()
    versions = int(row[0]) if row else 0
    current = int(row[1]) if row else 0
    tenant = await count_tenant_credential_keks(ring=ring)
    return KekOut(
        active_kek_id=ring.active.kek_id,
        has_retired_kek=bool(ring.retired),
        versions=versions,
        current=current,
        pending=versions - current,
        tenant_credentials=tenant.total,
        tenant_credentials_pending=tenant.pending,
        tenant_credentials_complete=tenant.complete,
    )


@router.post(
    "/kek/rewrap",
    response_model=RewrapOut,
    openapi_extra=permission_meta("platform:secrets"),
    summary="Re-wrap every DEK under the current KEK (step-up confirmed, audited)",
    description=(
        "Runs after a KEK rotation: every stored secret version has its DEK unwrapped "
        "with whichever configured key opens it and re-wrapped under the current one. "
        "The credentials themselves are NEVER decrypted — only the 32-byte DEKs — so "
        "this is safe to run against a live platform. Requires `X-Confirm-Action: "
        "rewrap_platform_keks`. Until `pending` reaches 0, PLATFORM_KEK_RETIRED must "
        "stay set."
    ),
)
async def rewrap_keks(
    session: GlobalSession,
    request: Request,
    principal: SecretOperator,
    # Resolved BEFORE this handler body runs, so the session read cannot happen inside an
    # open transaction — `core/stepup.py` on `max_overflow=0`.
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> RewrapOut:
    """Superadmin-only by virtue of `platform:secrets`, and confirmed like every write here.

    It writes to every row of an append-only ledger, which is the most invasive thing on
    this router even though it changes no credential — so it is confirmed, audited, and
    reports what it could NOT do rather than only what it did.
    """
    step_up.require(x_confirm_action, REWRAP_CONFIRMATION)
    result = await rewrap_all(session)
    consents, consents_left = await rewrap_voice_consents(session)
    # Its own per-tenant transactions, not this session: clients' tables are FORCE-RLS'd and
    # this global session sees none of them (hard rule 1).
    tenant = await rewrap_tenant_credentials()
    await write_audit(
        session,
        action="platform.kek_rewrapped",
        actor=principal,
        object_type="platform_secrets",
        ip=client_request_ip(request),
        summary={
            "examined": result.examined + consents + len(consents_left),
            "rewrapped": result.rewrapped + consents,
            "unreadable": [*result.unreadable, *consents_left],
            "kek_id": result.kek_id,
            "tenant_credentials_examined": tenant.examined,
            "tenant_credentials_rewrapped": tenant.rewrapped,
            "tenant_credentials_unreadable": list(tenant.unreadable),
            "tenant_credentials_complete": tenant.complete,
        },
    )
    return RewrapOut(
        examined=result.examined + consents + len(consents_left),
        rewrapped=result.rewrapped + consents,
        unreadable=[*result.unreadable, *consents_left],
        active_kek_id=result.kek_id,
        tenant_credentials_examined=tenant.examined,
        tenant_credentials_rewrapped=tenant.rewrapped,
        tenant_credentials_unreadable=list(tenant.unreadable),
        tenant_credentials_complete=tenant.complete,
    )


__all__ = ["REWRAP_CONFIRMATION", "router", "secret_confirmation"]
