"""Reads and writes for `platform_settings` (PLATFORM-CONFIG §7, §9).

The routes own the HTTP shape and the step-up; this owns the queries, the refusals and
the audit. BACKEND-PATTERNS §1: service.py holds business logic AND queries, no
repository layer.

FIVE PROPERTIES HOLD FOR EVERY WRITE HERE, and each one is a rule from somewhere else
that this module is the local instance of:

1. **The value is validated against the `Settings` model before it is stored** (§7).
   Not against a copy of the field list — against the field's own definition, including
   its `Field(ge=…, le=…)` constraints (`core/platform_config.validate_value`). A value
   the app would reject at boot is refused here, at the boundary, where an operator can
   read why.
2. **A write is CONDITIONAL on the value it is replacing.** Two operators with the
   console open on one key used to both land, last writer winning and the first
   operator's decision vanishing with nothing on any screen. The token is per key (a
   sequence-backed `revision`), the check runs under a per-key advisory lock so
   check-then-write is atomic, and a losing write is REFUSED with the current value in
   the body — never merged.
3. **Writing the value that is already stored is a genuine no-op.** No row is touched,
   so the trigger does not fire, so the sentinel does not move, so no process in the
   fleet re-reads Postgres, and no audit row claims a change nobody made.
4. **The audit row is written in the SAME TRANSACTION as the change** (§8: "money's
   rule, applied to credentials"). `global_db` commits at the end of the request, so the
   row and the record of who moved it land together or neither does.
5. **The sentinel is published after the write** so peers see it on their next poll. The
   BUMP itself is a database trigger, not something written here — see the migration for
   why an application-side bump is the version of this that an operator's psql edit
   walks straight past.

WHAT THIS MODULE REFUSES, in the order it checks:

* a key that is not a `Settings` field at all — a typo, or a field that was renamed;
* a §4 bootstrap key — reading `APP_ENV` from the database would let the database decide
  the security posture;
* a credential-shaped key — those live encrypted in `platform_secrets` (§1), and a
  plaintext row for one is the failure mode the two-table design exists to prevent;
* a key whose stored value could never take effect (`env_only`, e.g. `db_pool_size`) or
  whose effect this build cannot describe (`unclassified`) — storing either produces a
  row an operator believes in and the platform ignores;
* a key the ENVIRONMENT declares — the store cannot win against `os.environ`, so storing
  a row for it would create exactly the field that silently does nothing (§8);
* a value the model rejects;
* a write whose `If-Match` no longer matches the stored revision.

Each refusal names the key and says what to do instead. A generic `invalid_config_key`
would make them all look like the same mistake, and only one of them is a typo.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from calevate_shared.config import Settings
from calevate_shared.model_lifecycle import ATTESTATION_PATH, load_attestation
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.audit import write_audit
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.platform_config import (
    ENV_ONLY,
    LIVE_AGENTS,
    UNCLASSIFIED,
    StoredRow,
    applies_rule,
    committed_value,
    etag_for,
    is_secret_key,
    managed_fields,
    publish_version,
    refresh,
    typed_strict,
    validate_value,
)
from apps.api.core.settings import ENV_ONLY_KEYS, env_declares, env_var_for
from apps.api.reliability.service import enqueue_outbox

log = get_logger(__name__)

# The one managed key whose value decides WHERE the language leg's traffic is processed.
# `azure_openai_resource` becomes each agent's LLM endpoint at publish time, and its region
# is a property of the Azure resource that no automated check in this tree can read from the
# name (`platform_config.py`'s own AppliesRule: "no automated check here can catch" a
# wrong-region resource; `scripts/check_model_residency.py` says the same). So a console
# write of it is gated on a human attestation filed in the repo — the same attestation
# `scripts/check_model_lifecycle.py` already consumes (OPERATIONS §2 gate 20) — which must
# NAME the incoming resource. Without that gate, an operator with console access could point
# the whole product's caller-transcript traffic at a resource in any region, silently.
_RESOURCE_KEY = "azure_openai_resource"

# Repo root, so the attestation JSON (`docs/evidence/…`, a committed file) resolves the same
# way the lifecycle guard resolves it. A module global rather than inlined so a test can aim
# it at a tmp dir; production reads the deployed tree. `parents[3]` walks
# ops → api → apps → repo root.
_ATTESTATION_ROOT = Path(__file__).resolve().parents[3]


def _assert_resource_attested(effective: Any) -> None:
    """Refuse a change to `azure_openai_resource` unless the filed attestation names the
    resource that would be in force afterwards.

    `effective` is the value the write would leave in force: the incoming resource for a
    SET, and the code default (unset) for a REVERT. The attestation is a repo-committed
    reading of the Azure portal (gate 20); requiring it to match means the console alone
    cannot redirect where a client's caller transcripts are processed — a repo change and a
    redeploy are needed, which is the point.

    RAISES a business-rule refusal naming the attested resource versus the incoming one, so
    the operator learns exactly what to file. A malformed attestation is a refusal too, not
    a 500: it is an operator-facing problem with an operator-facing answer.
    """
    try:
        attested = load_attestation(_ATTESTATION_ROOT)
    except Exception as exc:  # malformed file: surface it as a refusal, not a traceback
        raise ProblemError(
            kind="business_rule",
            code="config_resource_attestation_unreadable",
            title="The Azure resource attestation could not be read",
            detail=f"{ATTESTATION_PATH} exists but could not be parsed: {exc}.",
            remediation=(
                f"Fix {ATTESTATION_PATH} so it is valid JSON naming the resource, its "
                "region, deployment and who read the portal, then try again."
            ),
        ) from None
    if attested is None:
        raise ProblemError(
            kind="business_rule",
            code="config_resource_unattested",
            title="This change needs a filed Azure resource attestation",
            detail=(
                f"{_RESOURCE_KEY!r} decides where the language leg is processed, and no "
                f"attestation is on file ({ATTESTATION_PATH})."
            ),
            remediation=(
                f"Have someone confirm the resource in the Azure portal and file "
                f"{ATTESTATION_PATH} naming it. The console cannot "
                "move where calls are processed without that reading."
            ),
        )
    if attested.resource != effective:
        incoming = "its unset default" if effective is None else repr(effective)
        raise ProblemError(
            kind="business_rule",
            code="config_resource_unattested",
            title="This resource is not the attested one",
            detail=(
                f"{ATTESTATION_PATH} attests the resource {attested.resource!r} (in "
                f"{attested.resource_location!r}), but this change would set {_RESOURCE_KEY!r} "
                f"to {incoming}."
            ),
            remediation=(
                "Point it at the attested resource, or file a new attestation naming the "
                "one you intend — the region is a property of the "
                "resource and no automated check here can see it."
            ),
        )


@dataclass(frozen=True, slots=True)
class WriteResult:
    """What actually happened, so the audit row and the response describe the same act.

    `old` and `new` are the JSON forms — what was in the column and what is now — and
    `old` is `None` when there was no row. That distinction is the difference between
    "changed 6.00 to 7.25" and "set 7.25 where the code default had been in force", and
    §9 requires the audit trail to be able to tell them apart.
    """

    key: str
    old: Any
    new: Any
    #: The config version AFTER the write, as the trigger set it. Returned so the console
    #: can tell that its change is the one now propagating.
    version: int
    #: The key's revision after this call — the token the NEXT conditional write sends.
    revision: int
    #: False when the submitted value was ALREADY the stored value and nothing was
    #: written: no row touched, no sentinel bump, no audit row, no fleet re-read. D-82's
    #: convention — "I stored this" and "this was already the value" are different
    #: sentences and a console that collapsed them would report a change nobody made.
    recorded: bool = True
    #: The live-apply run that carries this change onto every live agent (D-720), for a
    #: key classified `live_agents`; None otherwise.
    live_apply_run_id: uuid.UUID | None = None


async def _apply_to_live_agents(
    session: AsyncSession, key: str, actor_id: uuid.UUID
) -> uuid.UUID | None:
    """Queue the platform-wide live apply for a key every live agent carries, in the
    write's transaction, so the change and the promise to apply it commit together."""
    if applies_rule(key).applies != LIVE_AGENTS:
        return None
    from apps.api.agents.live_apply import queue_live_apply

    return await queue_live_apply(session, scope="platform", reason=key, requested_by=actor_id)


#: Puts the agent on our test numbers on Bolna right (`apps/workers/bolna_trial_line.py`).
CONVERGE_LINE_ANSWER_JOB = "converge_bolna_trial_line"


async def _queue_line_answer(session: AsyncSession, key: str) -> None:
    """Queue the test numbers' answering agent on Bolna to be put right, in the write's
    transaction, when the save changes whether it exists or which numbers it answers."""
    from apps.api.campaigns.platform_line_answer import CONVERGE_ON_KEYS

    if key in CONVERGE_ON_KEYS:
        await enqueue_outbox(session, job=CONVERGE_LINE_ANSWER_JOB, payload={"key": key})


async def read_rows(session: AsyncSession) -> dict[str, StoredRow]:
    """Provenance for every stored key: who set it, when, and why.

    The VALUES are deliberately not read here — the console shows what this process is
    actually using, which comes from `get_settings()` through the resolved snapshot. A
    row whose value failed re-validation would otherwise render as if it were in force.
    """
    rows = (
        await session.execute(
            text(
                "SELECT s.key, s.updated_at, s.note, a.name, a.id, s.revision "
                "FROM platform_settings s "
                "LEFT JOIN admin_users a ON a.id = s.updated_by"
            )
        )
    ).all()
    return {
        str(key): StoredRow(
            # The operator's NAME, not their id: this is read by another operator, and a
            # uuid answers "who changed the calling window" with a second lookup. Falls
            # back to the admin id for an operator with no name on file — it used to fall
            # back to the Clerk id, which D-177 stopped writing, so the fallback would
            # have degraded to a blank cell for every operator created since.
            updated_by=name or (str(admin_id) if admin_id is not None else None),
            updated_at=updated_at.isoformat() if updated_at is not None else None,
            note=note,
            revision=int(revision),
        )
        for key, updated_at, note, name, admin_id, revision in rows
    }


def _refuse_unmanaged(key: str) -> None:
    """The four ways a key can be off-limits, each with its own answer."""
    if key not in Settings.model_fields:
        raise ProblemError(
            kind="not_found",
            code="config_key_unknown",
            title="No such setting",
            detail=f"{key!r} isn't a setting Calevate recognises.",
            remediation=(
                "Check the name against the settings list, which shows every field you "
                "can manage here. A field that used to exist may have been renamed."
            ),
        )
    if key in ENV_ONLY_KEYS:
        raise ProblemError(
            kind="business_rule",
            code="config_key_bootstrap",
            title="This setting can only come from the environment",
            detail=(
                f"{key!r} is a bootstrap key: it is read before, or in order to reach, this store."
            ),
            remediation=(
                f"Set {env_var_for(key)} in the deployment's environment and restart. It "
                "cannot be managed from here — the store cannot hold the key that opens "
                "it, or the value that decides whether this deployment is production."
            ),
        )
    if is_secret_key(key):
        raise ProblemError(
            kind="business_rule",
            code="config_key_is_a_secret",
            title="Credentials are not stored here",
            detail=f"{key!r} is a credential, so it can't be stored here in plain text.",
            remediation=(
                "Set it under Secrets instead, which stores it encrypted and shows only "
                "its last four characters."
            ),
        )
    if key not in managed_fields():  # pragma: no cover - the three above are exhaustive
        raise ProblemError(
            kind="business_rule",
            code="config_key_unmanaged",
            title="This setting is not managed here",
            detail=f"{key!r} cannot be set from the console.",
            remediation=f"Set {env_var_for(key)} in the environment instead.",
        )
    rule = applies_rule(key)
    if rule.applies == ENV_ONLY:
        # A ROW HERE WOULD BE INERT FOREVER, which is worse than the env-shadowed case
        # below: that one becomes live the day the variable is removed, and this one
        # never does. `db_pool_size` is the instance — `db/session.py` builds the engine
        # from a bare `Settings()`, before this store can be read at all — and a console
        # that stored it would report a value the platform has never used.
        raise ProblemError(
            kind="business_rule",
            code="config_key_env_only",
            title="This setting can only take effect from the environment",
            detail=f"{key!r} is never read from here. {rule.caveat}",
            remediation=(
                f"Set {env_var_for(key)} in the deployment's environment. Storing it "
                "here would have no effect, now or after a restart."
            ),
        )
    if rule.applies == UNCLASSIFIED:
        # Fail-closed on a field nobody has classified. The alternative is to guess
        # `live` and let an operator discover the guess was wrong during an incident.
        raise ProblemError(
            kind="business_rule",
            code="config_key_unclassified",
            title="This build cannot say when a change here would take effect",
            detail=(
                f"{key!r} has not been classified yet, so Calevate cannot say "
                "when a change to it would take effect."
            ),
            remediation=(
                "Classify it (live / on_restart / live_agents / operator_step / env_only) with the "
                "reason, and ship that with the field. Until then the console will not "
                "offer a change it cannot describe."
            ),
        )


def _refuse_env_shadowed(key: str) -> None:
    """The environment wins, so a row for an env-declared key would be inert.

    Refused rather than stored-and-ignored, and that is the whole §8 argument in one
    branch: a console that accepted the write, showed the new value and changed nothing
    is worse than one that says no. The refusal names the variable to change instead, so
    an operator who genuinely wants the new value knows exactly where it lives.
    """
    if env_declares(key):
        raise ProblemError(
            kind="conflict",
            code="config_key_set_in_environment",
            title="This setting is fixed by the environment",
            detail=(
                f"{key!r} is set as {env_var_for(key)} on this deployment, and the "
                "environment always wins over the store."
            ),
            remediation=(
                f"Change {env_var_for(key)} in the deployment's environment and restart, "
                "or remove it there to let this console manage the value. Storing it "
                "here would have no effect."
            ),
        )


def validated_value(key: str, raw: Any) -> Any:
    """Validate a console-supplied value against its own `Settings` field, or refuse.

    PUBLIC, AND THE SECOND CALLER IS WHY. This was `_validated`, private to the
    non-secret write path — and `ops/secret_service.set_secret` had no equivalent, so a
    console-set CREDENTIAL was checked for non-emptiness and nothing else. That is not a
    gap in coverage, it is a constraint that a different code path silently bypasses:
    `azure_openai_api_key` declares `max_length=512` and the secret path would seal a
    megabyte, and the day a credential field grows a `pattern=` the pattern would do
    nothing at all. `core/settings._current_settings` uses `model_copy(update=...)` —
    which does not re-validate — on the stated grounds that everything in the layer was
    validated before storage, and that ground was true for rows and false for secrets.
    One function, both doors.

    NOTHING FROM THE VALUE REACHES THE REFUSAL. Only `type` and `msg` are read off
    `ValidationError.errors()`; the `input` key it also carries is deliberately not
    touched, because on this path the input is a credential and a problem+json body is a
    response, a log line and a screenshot in a support ticket.
    """
    try:
        return validate_value(key, raw)
    except ValidationError as exc:
        # The model's OWN message, per field. "engine must be one of fake, thinnest"
        # is a sentence an operator can act on; "invalid value" is not.
        raise ProblemError(
            kind="validation",
            code="config_value_invalid",
            title="That value would not be accepted at boot",
            detail=f"{key!r} cannot be set to that value.",
            remediation=(
                "This is validated against the same model the application loads at "
                "startup, so a value refused here is one that would have taken the next "
                "deploy down."
            ),
            fields=[
                {
                    "field": key,
                    "rule": str(error.get("type", "value_error")),
                    "message": str(error.get("msg", "")),
                }
                for error in exc.errors()
            ],
        ) from None


@dataclass(frozen=True, slots=True)
class _Current:
    """The stored row as the write path needs it: its value and its concurrency token.

    `revision == 0` and `value is None` is the ABSENT row, which is a state a
    conditional write can legitimately be made against ("I believe nobody has set this")
    rather than a missing precondition.
    """

    value: Any
    revision: int


async def _lock_key(session: AsyncSession, key: str) -> None:
    """Serialize writers of ONE key for the rest of this transaction.

    THE VERSION COLUMN ALONE IS NOT ENOUGH, and this is the part a version column
    usually ships without. Two writers that both read revision 7 both satisfy the
    precondition and both write; the second silently wins, which is the bug the
    precondition exists to remove, now with a column to make it look handled. The lock
    makes read-then-write atomic per key, so the second writer reads the FIRST writer's
    revision and is refused.

    Scoped to the key, not the table: an operator changing `alerts_email` must never
    queue behind one changing `usd_inr_rate`. `pg_advisory_xact_lock` is the house
    primitive (BACKEND-PATTERNS §5, `secret_service.set_secret` uses the same shape) and
    is released by COMMIT or ROLLBACK, so there is no TTL to tune and no lock to leak.
    """
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"platform_config:{key}"},
    )


async def _current(session: AsyncSession, key: str) -> _Current:
    row = (
        await session.execute(
            text("SELECT value, revision FROM platform_settings WHERE key = :k"), {"k": key}
        )
    ).first()
    return _Current(value=None, revision=0) if row is None else _Current(row[0], int(row[1]))


async def current_revision(session: AsyncSession, key: str) -> int:
    return (await _current(session, key)).revision


def _is_noop(key: str, *, current: _Current, incoming: Any) -> bool:
    """Is this write storing the value that is already stored?

    COMPARED AS TYPED VALUES, NOT AS JSON. Found by a test that expected the opposite:
    `9.5` and `"9.50"` are the same money and validate to the same `Decimal`, but their
    JSON forms are the strings `"9.5"` and `"9.50"`. A byte comparison calls those two
    different values, so a form that formats its number differently from the one that
    stored it would bump the sentinel, make every process in the fleet re-read Postgres
    and write an audit row — for a change nobody made. `Decimal("9.5") == Decimal("9.50")`
    is the comparison the domain actually means.

    A row that no longer PARSES is never a no-op, whatever it compares to: repairing it
    is exactly what the operator is doing, and `typed_value`'s lenient `None` would make
    a broken row look equal to an incoming `null`.
    """
    if current.revision == 0:
        return False
    try:
        stored_value = typed_strict(key, current.value)
    except ValidationError:
        return False
    return bool(stored_value == typed_strict(key, incoming))


async def _refuse_stale(
    session: AsyncSession, key: str, *, expected: int, current: _Current
) -> None:
    """A conditional write whose token no longer matches is REFUSED, never merged.

    412 rather than 409, and the difference is not cosmetic: RFC 9110 §15.5.13 defines
    412 as "one or more conditions given in the request header fields evaluated to
    false", which is exactly what happened, and a typed client can act on it without
    reading prose. 409 is what this repo raises when two resources conflict; a stale
    precondition is a conflict with a KNOWN remedy, and the remedy is in this response.

    THE REFUSAL CARRIES WHAT THE VALUE IS NOW, and that is the whole point. A bare
    "conflict" makes an operator retry blindly, which is last-write-wins with a round
    trip in front of it. This names the current value, who set it and when, and returns
    the fresh token in the `ETag` header so the console can re-arm the form against a
    value the operator has actually seen. Deciding is the operator's job; being able to
    decide is ours.
    """
    if expected == current.revision:
        return
    if current.revision == 0:
        now = "nothing is stored for it any more — it was reverted to its default"
    else:
        # The provenance read happens ONLY here, on the losing path. It is a small join
        # over a table of tens of rows, and putting it on the happy path would make
        # every config write pay for a message almost none of them render.
        row = (await read_rows(session)).get(key)
        who = row.updated_by if row and row.updated_by else "another operator"
        when = f" at {row.updated_at}" if row and row.updated_at else ""
        now = f"it is now {json.dumps(current.value)}, set by {who}{when}"
    raise ProblemError(
        kind="conflict",
        status=412,
        code="config_value_changed",
        title="Somebody else changed this setting first",
        detail=(
            f"{key!r} moved between the value you read and this request, so nothing was "
            f"written — {now}."
        ),
        remediation=(
            "Reload the setting to see the new value, decide whether your change still "
            "applies to it, and save it again with the fresh If-Match token from that "
            "reload. Your value was NOT stored and the other operator's was NOT overwritten."
        ),
        headers={"ETag": etag_for(current.revision)},
        fields=[
            {
                "field": key,
                "rule": "if_match",
                "message": (
                    f"expected revision {expected}, the stored revision is {current.revision}"
                ),
            }
        ],
    )


@dataclass(frozen=True, slots=True)
class Sentinel:
    """The config version, and WHEN it last moved.

    `bumped_at` is read rather than merely written, and it earns its place on one
    question an operator asks while a change is not appearing: is the version I am
    looking at recent? "Version 42, bumped four seconds ago" and "version 42, bumped
    four days ago" are the difference between "my write landed and a peer is behind" and
    "my write never happened". The value comes from the trigger, so it is the database's
    own account of when the configuration last changed — not any row's `updated_at`,
    which a DELETE takes away with the row.
    """

    version: int
    changed_at: str | None


async def read_sentinel(session: AsyncSession) -> Sentinel:
    row = (
        await session.execute(
            text("SELECT version, bumped_at FROM platform_config_version WHERE id")
        )
    ).first()
    if row is None:
        # A database whose migration seeded nothing. The settings table is empty too, so
        # the honest answer is "nothing has ever changed" rather than a fabricated time.
        return Sentinel(version=0, changed_at=None)
    return Sentinel(version=int(row[0]), changed_at=row[1].isoformat() if row[1] else None)


async def _version(session: AsyncSession) -> int:
    return (await read_sentinel(session)).version


def _refuse_engine_outside_switch(key: str) -> None:
    """The engine in use is changed on the engine switch screen, which checks that the new one
    is ready, shows what moves and moves every agent (D-1097). Saved here it would leave each
    agent on the engine it was on until somebody happened to edit it."""
    if key != "engine":
        return
    raise ProblemError.conflict(
        "engine_changed_on_its_own_screen",
        "This is changed on the Switch engine screen.",
        remediation="Open Switch engine: it checks the new engine and moves every agent.",
    )


async def set_value(
    session: AsyncSession,
    *,
    key: str,
    value: Any,
    note: str,
    actor_id: uuid.UUID,
    expected_revision: int,
    through_switch: bool = False,
) -> WriteResult:
    """Store one setting, CONDITIONALLY on the revision the caller read.

    The caller MUST have step-up confirmed and MUST write the audit row on this same
    session. `through_switch` is the engine switch (`engine_switch_routes`), the one caller
    that may write the engine in use.

    THIS USED TO BE AN UNCONDITIONAL UPSERT, and the comment that defended it said there
    was "no invariant spanning the two writes to protect". There is: the operator decided
    using a value they had read. Two consoles open on `usd_inr_rate`, one operator
    correcting 88 → 91 while another corrects 88 → 84, and the loser's change disappears
    with nothing on any screen and nothing in any log to say a decision was discarded.
    The audit chain records both, which answers the question a WEEK later and not the one
    the operator has NOW.

    Three properties, in the order they are checked:

    1. **Stale token ⇒ refused, never merged** (`_refuse_stale`), with the current value
       in the body and the fresh token in the `ETag` header.
    2. **Identical value ⇒ a genuine no-op.** No row is touched, so the statement trigger
       does not fire, so the sentinel does not move, so no process in the fleet re-reads
       Postgres, and no audit row claims a change nobody made. A double-clicked Save
       costs one SELECT. `recorded=False` says so out loud rather than letting the
       console infer it from an unchanged value.
    3. **Otherwise the write lands**, under the per-key lock taken before the read.

    Note that idempotency is decided on the VALUE and not on the note: rewriting the same
    number with a fresh reason is not a configuration change, and treating it as one
    would put a sentinel bump and a fleet-wide re-read behind an operator fixing a typo
    in their own justification. The note that stays is the one that came with the value
    that is actually in force, which is the honest answer to "why is this value here".
    """
    _refuse_unmanaged(key)
    if not through_switch:
        _refuse_engine_outside_switch(key)
    _refuse_env_shadowed(key)
    stored = await _gated_value(session, key, validated_value(key, value))
    # The lock comes FIRST — before the read whose result the precondition is checked
    # against — or the check-then-write is not atomic and the precondition is decoration.
    await _lock_key(session, key)
    current = await _current(session, key)
    await _refuse_stale(session, key, expected=expected_revision, current=current)

    if _is_noop(key, current=current, incoming=stored):
        log.info("platform_config_write_noop", extra={"config_key": key})
        return WriteResult(
            key=key,
            old=current.value,
            new=current.value,
            version=await _version(session),
            revision=current.revision,
            recorded=False,
        )

    await session.execute(
        text(
            "INSERT INTO platform_settings (key, value, updated_by, note) "
            "VALUES (:k, CAST(:v AS jsonb), :by, :note) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, "
            "updated_by = EXCLUDED.updated_by, note = EXCLUDED.note, updated_at = now()"
        ),
        # `json.dumps` rather than handing psycopg the Python object: the column is
        # jsonb and the value may be a bare string ("88.50"), which has to arrive as a
        # JSON string rather than as a bare SQL text literal.
        {"k": key, "v": _json(stored), "by": actor_id, "note": note},
    )
    run_id = await _apply_to_live_agents(session, key, actor_id)
    await _queue_line_answer(session, key)
    # Read AFTER the write and on the same connection, so it reflects the trigger's bump
    # inside this transaction rather than a version another request produced.
    return WriteResult(
        key=key,
        old=current.value,
        new=stored,
        version=await _version(session),
        revision=await current_revision(session, key),
        live_apply_run_id=run_id,
    )


#: The shared trial number and the forwarding test's second number: each save is checked
#: against the other, under one lock for both, because the console's lock is per key and two
#: saves of the same number to the two keys would each read the other's old value and land.
_PLATFORM_LINE_KEYS: tuple[str, str] = ("trial_caller_number", "forwarding_test_second_number")
_PLATFORM_LINE_LOCK = "platform_config:platform_lines"


async def _refuse_same_platform_line(session: AsyncSession, key: str, stored: Any) -> None:
    """Refuse a platform line equal to the other one as committed now. Holds the pair's lock
    until the caller's transaction, which writes the row, ends."""
    if stored is None:
        return
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": _PLATFORM_LINE_LOCK},
    )
    trial_key, second_key = _PLATFORM_LINE_KEYS
    other = await committed_value(session, second_key if key == trial_key else trial_key)
    if stored != other:
        return
    if key == trial_key:
        raise ProblemError.business_rule(
            "forwarding_second_number_is_trial_number",
            "The shared trial number must be a different number from the forwarding "
            "test's second number.",
            remediation="Pick another number, or change the second number first.",
        )
    raise ProblemError.business_rule(
        "forwarding_second_number_is_trial_number",
        "The second number must be a different number from the shared trial number.",
        remediation="Pick another number our developer workspace holds.",
    )


async def _gated_value(session: AsyncSession, key: str, stored: Any) -> Any:
    """Refuse a value a key's own business gate refuses; return the value to store.

    Shared by a set and a revert, because a revert puts the code default in force and that
    default must pass the same gate: reverting `thinnest_clear_voice_band` to `studio`
    would otherwise sell Clear on a band the last refresh proved is not listed.

    Runs before the per-key lock: every refusal depends only on the value and live reads
    that do not need it, so it fails fast and never holds the lock.
    """
    # WHERE THE LANGUAGE LEG RUNS is gated on a filed attestation.
    if key == _RESOURCE_KEY:
        _assert_resource_attested(stored)
    # Credit may lapse no sooner than the Terms promise (D-840, Terms 6.1).
    if key == "credit_pack_expiry_months":
        from apps.api.billing.credit_expiry import assert_expiry_may_switch_on

        assert_expiry_may_switch_on(stored)
    # The smallest top-up may not pass the largest, or no amount could be paid.
    if key in ("wallet_topup_min_inr", "wallet_topup_max_inr"):
        from apps.api.billing.topup_band import assert_band_holds

        await assert_band_holds(session, key, stored)
    # A staged agent language may be offered only once its sentences are reviewed, its test
    # call checked and ThinnestAI has confirmed it (D-855).
    if key == "staged_agent_languages_enabled":
        from apps.api.agents.languages import assert_staged_languages_may_switch_on

        assert_staged_languages_may_switch_on(stored)
    if key == "default_agent_language":
        from apps.api.agents.languages import assert_default_language_offered

        assert_default_language_offered(stored)
    # THE SHARED TRIAL NUMBER must be one the developer workspace holds and no client has
    # recorded (D-697), read live from the voice platform; the console offers only those.
    # The forwarding test's second number is the same kind of number (D-746). The two must
    # differ, because the forwarding test rings from both at once.
    if key in _PLATFORM_LINE_KEYS:
        from apps.api.ops.trial_number import assert_trial_number_selectable

        await assert_trial_number_selectable(stored)
        await _refuse_same_platform_line(session, key, stored)
    # Clear may not be moved onto a voice band the last refresh showed the account is not
    # listed: on pay-as-you-go ThinnestAI lists no Studio voice, so Clear would sell nothing.
    if key == "thinnest_clear_voice_band":
        from apps.api.agents.hosted_voices import assert_clear_band_listed

        await assert_clear_band_listed(session, stored)
    # A new account's first agent may be given only a voice clients can be given.
    if key == "default_agent_voice_id":
        from apps.api.agents.default_agent import assert_default_voice_offered

        await assert_default_voice_offered(session, stored)
    if key == "default_agent_name":
        from apps.api.agents.default_agent import assert_default_name_usable

        assert_default_name_usable(stored)
        stored = stored.strip()
    # The in-call default must be a model the engine lists as fast enough for calls, open to
    # our plan and with its price band on record. A console name is stored as its id.
    if key == "thinnest_in_call_default_model":
        from apps.api.agents.engine_choice import resolve_in_call_default

        stored = await resolve_in_call_default(session, stored)
    # Our own model may not go on before its key, its price, its data-use attestation and
    # the Studio minute it bills at are in place (D-764); its default must be offerable.
    if key == "thinnest_own_model":
        from apps.api.agents.own_model import assert_own_model_ready

        await assert_own_model_ready(session, stored)
    if key == "thinnest_own_model_default":
        from apps.api.agents.own_model import assert_own_model_default_offerable

        await assert_own_model_default_offerable(stored)
    return stored


async def clear_value(
    session: AsyncSession, *, key: str, actor_id: uuid.UUID, expected_revision: int
) -> WriteResult | None:
    """Revert one setting to its code default. `None` when there was no row to remove.

    `None` rather than a silent success, because the two are different acts and only one
    of them is worth an audit row: reverting a key that was never overridden changed
    nothing, and recording `platform.config_reverted` for it would put a change nobody
    made into a tamper-evident ledger.

    CONDITIONAL FOR THE SAME REASON A SET IS, and arguably a stronger one: a revert puts
    a value nobody has looked at in months back into force, and doing that to a row
    somebody replaced ten seconds ago is the most expensive version of a lost update on
    this surface.
    """
    _refuse_unmanaged(key)
    _refuse_engine_outside_switch(key)
    await _lock_key(session, key)
    current = await _current(session, key)
    await _refuse_stale(session, key, expected=expected_revision, current=current)
    if current.revision == 0:
        return None
    # A revert puts the CODE DEFAULT back in force, so it is gated the same way a set is
    # (`_gated_value`). Gated after the no-op check so reverting a key that has no row is free.
    await _gated_value(
        session, key, Settings.model_fields[key].get_default(call_default_factory=True)
    )
    await session.execute(text("DELETE FROM platform_settings WHERE key = :k"), {"k": key})
    run_id = await _apply_to_live_agents(session, key, actor_id)
    await _queue_line_answer(session, key)
    return WriteResult(
        key=key,
        old=current.value,
        new=None,
        version=await _version(session),
        revision=0,
        live_apply_run_id=run_id,
    )


def _json(value: Any) -> str:
    """The value as a JSON DOCUMENT, for a `jsonb` parameter.

    Not the Python object: a validated `Decimal` arrives here as the string `"88.50"`,
    and handing psycopg a bare `str` for a jsonb cast produces the SQL text `88.50`,
    which is not valid JSON. `json.dumps` is what puts the quotes on.
    """
    return json.dumps(value)


async def propagate() -> int:
    """Make this process, and every peer, pick the change up.

    Two things, in this order, and both AFTER the caller's transaction has committed:
    this process rebuilds its own snapshot (so the response it is about to return
    describes the configuration it is now actually running), and the new version goes
    into Redis so peers see it on their next poll rather than waiting for the cached
    sentinel to expire.

    Never raises: a config write that succeeded must not report failure because Redis
    was unavailable. The durable truth is the row and the trigger's bump; this is the
    fast path, and the poll finds the change either way (§6).
    """
    snapshot = await refresh(force=True)
    await publish_version(snapshot.version)
    return snapshot.version


async def audit_config_write(
    session: AsyncSession,
    result: WriteResult,
    *,
    actor: Principal,
    ip: str | None,
    action: str,
    reason: str,
) -> None:
    """§9's row for a console setting change: actor, key, old → new, source and the stated
    reason. Every path that writes a console setting records it through here, so a test
    line cleared by giving its number to a client reads like the same change made on the
    settings screen.

    Written on the caller's session, so the change and the record of who made it land
    together or neither does (BACKEND-PATTERNS §4 applied to configuration).

    The VALUES are in the summary because they are the change itself and this table holds
    no credentials by construction (`is_secret_key` refuses those at the boundary). The
    summary goes through `redact_mapping` on its way to the log stream like every other
    one, so a value that does look secret-shaped is masked there anyway.
    """
    await write_audit(
        session,
        action=action,
        actor=actor,
        object_type="platform_settings",
        object_id=result.key,
        ip=ip,
        summary={
            "config_key": result.key,
            "old": result.old,
            "new": result.new,
            # Where the value will now come FROM. `db` for a set, and for a revert
            # whichever layer takes over — which is the fact an operator needs, because
            # "reverted" does not mean "back to the code default" on a deployment that
            # also sets the variable in its environment.
            "source": "db" if result.new is not None else "env_or_default",
            "reason": reason,
            "config_version": result.version,
        },
    )


__all__ = [
    "Sentinel",
    "WriteResult",
    "audit_config_write",
    "clear_value",
    "current_revision",
    "propagate",
    "read_rows",
    "read_sentinel",
    "set_value",
    "validated_value",
]
