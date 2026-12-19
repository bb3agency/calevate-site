"""Storing, resolving and re-wrapping platform credentials (PLATFORM-CONFIG §5, §7).

The plaintext of a credential exists in exactly three places in this module and nowhere
else in the repo: the argument to `set_secret`, the return of `resolve_secrets`, and the
value inside a `Settings` object. §3 rule 6 governs all three — never logged, never
traced, never in a response body — and the shapes here are built so that obeying it is
the path of least resistance rather than a rule to remember:

* `SecretRecord` (what the console reads) HAS NO VALUE FIELD. There is nothing to leak.
* `set_secret` takes the plaintext and returns a `SecretRecord`. The value cannot escape
  through its own return type.
* `rewrap_all` never decrypts a secret at all — it re-wraps DEKs, which is the whole
  reason the envelope exists.

THERE IS NO READ-BACK FUNCTION AND THERE WILL NOT BE ONE. `resolve_secrets` exists to
load values into this PROCESS's settings; it is not reachable from any route, and §7
records the argument: a console that can display a credential is a console that leaks
every credential through one screenshot or one compromised session.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.config import Settings

from apps.api.core.envelope import (
    Envelope,
    KekRing,
    envelope_from_row,
    kek_ring,
    last_four,
    rewrap,
    seal,
    unseal,
)
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.platform_config import applies_rule, is_secret_key
from apps.api.core.settings import ENV_ONLY_DISPLAY, ENV_ONLY_KEYS, env_declares, env_var_for
from apps.api.db.result import rowcount_of
from apps.api.ops.config_service import validated_value

log = get_logger(__name__)


def secret_context(key: str) -> str:
    """The AAD one credential is sealed under. ONE definition.

    It binds the ciphertext to the row it belongs in, so an attacker with database write
    access cannot move the ciphertext of a key they control into ours and have every tag
    still verify (`core/envelope.seal` argues it at length). Derived from the key name
    rather than stored, for the reason `ingest/meta.verify_token_for` derives its verify
    token: a stored copy of a value computed from the primary key is a second thing that
    can drift.

    The `platform_secret:` prefix is what keeps §11's `tenant_secrets` from ever
    colliding with this namespace — a tenant credential seals under
    `tenant_secret:<tenant_id>:<key>` and therefore cannot be swapped in here.
    """
    return f"platform_secret:{key}"


@dataclass(frozen=True, slots=True)
class SecretRecord:
    """What the console may know about an installed credential.

    NO VALUE, NO CIPHERTEXT, NO DEK. `last_four` is the only fragment of the secret this
    type can carry, and `core/envelope.last_four` masks it entirely below eight
    characters. The type is the enforcement: there is no field for a plaintext to be
    accidentally assigned to.
    """

    key: str
    env_var: str
    version: int
    last_four: str
    kek_id: int
    created_at: str
    created_by: str | None
    #: True when the ENVIRONMENT also sets this key. The environment wins (§4), so the
    #: stored value is INERT — the console has to say so, or an operator rotates a key
    #: here and the platform keeps using the one in `.env`.
    shadowed_by_env: bool
    #: How many versions exist, including this one. Rotation history, so an operator can
    #: see that a key has been rotated without being able to read any of it.
    versions: int
    #: `live` | `on_restart` | ... — when a ROTATION actually reaches the code that uses
    #: this credential. From the same `FIELD_APPLIES` table the config panel reads, so
    #: the two surfaces cannot answer one question differently.
    applies: str
    #: What the operator must still do, or `None`. Non-null for everything but `live`.
    caveat: str | None
    #: Whether the newest version is a credential rather than a removal. `version` alone
    #: cannot say it: a removed key keeps its version number, because the removal IS a
    #: version (migration c2b7e5a94d18), and its `created_*` say who removed it and when.
    installed: bool


def manageable_secret_keys() -> tuple[str, ...]:
    """Every `Settings` field that belongs in `platform_secrets`.

    The EXACT COMPLEMENT of `platform_config.managed_fields()` within the non-bootstrap
    fields: a key is managed as plaintext config, or encrypted as a secret, and never
    both. One predicate (`is_secret_key`) decides, so the two surfaces cannot disagree
    about where a key lives and no key can fall between them.
    """
    return tuple(
        name for name in Settings.model_fields if name not in ENV_ONLY_KEYS and is_secret_key(name)
    )


def _refuse_unmanageable(key: str) -> None:
    if key not in Settings.model_fields:
        raise ProblemError(
            kind="not_found",
            code="secret_key_unknown",
            title="No such credential",
            detail=f"{key!r} isn't a credential WHYB Voice recognises.",
            remediation="The Secrets list shows every credential this deployment uses.",
        )
    if key in ENV_ONLY_KEYS:
        # THE REASON IS THE KEY'S OWN, NOT A SENTENCE ABOUT THE BOOTSTRAP SET (D-614).
        # This refusal used to say "must be in place before WHYB Voice starts", which is
        # true of the six bootstrap keys and false of every other member of
        # `ENV_ONLY_KEYS`: `resend_api_key` is env-only because the host that sends the
        # most important email cannot reach this store. Telling an operator
        # the wrong reason sends them to the wrong place — and `ENV_ONLY_DISPLAY` already
        # carries the right one, per key, in the words the console renders.
        raise ProblemError(
            kind="business_rule",
            code="secret_key_bootstrap",
            title="This key can only come from the environment",
            detail=f"{key!r} cannot be stored here: {ENV_ONLY_DISPLAY[key]}",
            remediation=(
                f"Set {env_var_for(key)} where that value is read. PLATFORM_KEK in "
                "particular can never live here: it is the key that opens this store."
            ),
        )
    if not is_secret_key(key):
        raise ProblemError(
            kind="business_rule",
            code="secret_key_is_plain_config",
            title="This setting is not a credential",
            detail=f"{key!r} is plain configuration and is readable.",
            remediation=(
                "Set it under Platform configuration, where its value is visible and "
                "revertible. Encrypting a value nobody needs hidden only makes it harder "
                "to audit."
            ),
        )


async def read_secrets(session: AsyncSession) -> list[SecretRecord]:
    """Every credential this deployment could hold, installed or not.

    Returns a row for keys with NO stored version too — as `version=0` with an empty
    `last_four` — because "we have never installed a Sarvam key" is exactly the answer an
    operator needs and an absent row would render as a blank space they have to interpret.
    """
    rows = (
        await session.execute(
            text(
                "SELECT DISTINCT ON (s.key) s.key, s.version, s.last_four, s.kek_version, "
                "s.created_at, a.name, a.id, s.removed, "
                "(SELECT count(*) FROM platform_secrets c WHERE c.key = s.key) AS versions "
                "FROM platform_secrets s "
                "LEFT JOIN admin_users a ON a.id = s.created_by "
                "ORDER BY s.key, s.version DESC"
            )
        )
    ).all()
    installed = {
        str(r[0]): SecretRecord(
            key=str(r[0]),
            env_var=env_var_for(str(r[0])),
            version=int(r[1]),
            last_four=str(r[2]),
            kek_id=int(r[3]),
            created_at=r[4].isoformat(),
            created_by=r[5] or (str(r[6]) if r[6] is not None else None),
            shadowed_by_env=env_declares(str(r[0])),
            versions=int(r[8]),
            applies=applies_rule(str(r[0])).applies,
            caveat=applies_rule(str(r[0])).caveat,
            installed=not r[7],
        )
        for r in rows
    }
    return [
        installed.get(
            key,
            SecretRecord(
                key=key,
                env_var=env_var_for(key),
                version=0,
                last_four="",
                kek_id=0,
                created_at="",
                created_by=None,
                shadowed_by_env=env_declares(key),
                versions=0,
                applies=applies_rule(key).applies,
                caveat=applies_rule(key).caveat,
                installed=False,
            ),
        )
        for key in manageable_secret_keys()
    ]


async def set_secret(
    session: AsyncSession, *, key: str, value: str, actor_id: uuid.UUID
) -> SecretRecord:
    """Seal a credential and INSERT it as a new version. Never an UPDATE.

    The caller MUST have step-up confirmed and MUST write the audit row on this same
    session. The plaintext is sealed before anything else touches it and is not held
    beyond this frame.

    `MAX(version) + 1` under an advisory lock on the KEY, not a read-then-write: two
    operators installing the same credential at the same instant would otherwise both
    compute the same next version and one INSERT would fail on the primary key — a 500
    where the honest answer is "you were second, and both attempts are recorded". The
    lock is the house primitive (BACKEND-PATTERNS §5) and is released by COMMIT or
    ROLLBACK, so there is no TTL to tune.
    """
    _refuse_unmanageable(key)
    if not value.strip():
        raise ProblemError(
            kind="validation",
            code="secret_value_empty",
            title="A credential cannot be empty",
            detail="An empty value would install nothing while looking like a rotation.",
            remediation=(
                "To stop using a credential, remove it from the environment and leave "
                "this unset — an empty row would read as installed."
            ),
        )
    # AND AGAINST THE FIELD'S OWN DEFINITION, which this path did not do and the rest of
    # the system assumed it did. `core/settings._current_settings` installs the override
    # layer with `model_copy(update=...)` — no re-validation — and says so, on the stated
    # ground that "every value in the layer was validated against THIS model's own field
    # definition before it was stored". That was true for `config_service.set_value` and
    # false here: emptiness was the only check, so a credential field's constraints were
    # decoration on the one path an operator actually uses. `azure_openai_api_key` carries
    # `max_length=512` today; the sharper case is the next `pattern=` somebody adds to a
    # credential, which would silently do nothing. A constraint a sibling code path
    # bypasses is worse than no constraint, because the model reads as if it holds.
    #
    # `validated_value`, not a second converter: one refusal vocabulary for both console
    # write paths, and it is documented not to echo the input into the problem body.
    validated_value(key, value)

    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"platform_secret:{key}"},
    )
    envelope = seal(value, context=secret_context(key))
    fragment = last_four(value)
    row = (
        await session.execute(
            text(
                "INSERT INTO platform_secrets (key, version, ciphertext, nonce, dek_wrapped, "
                "dek_nonce, kek_version, last_four, created_by) "
                "SELECT :k, COALESCE(MAX(version), 0) + 1, :ct, :n, :dw, :dn, :kek, :l4, :by "
                "FROM platform_secrets WHERE key = :k "
                "RETURNING version, created_at"
            ),
            {
                "k": key,
                "ct": envelope.ciphertext,
                "n": envelope.nonce,
                "dw": envelope.dek_wrapped,
                "dn": envelope.dek_nonce,
                "kek": envelope.kek_id,
                "l4": fragment,
                "by": actor_id,
            },
        )
    ).one()
    # `.one()`, not `.first()` plus a `row is None` guard. `INSERT ... SELECT` over an
    # aggregate always yields exactly one row, so that guard was unreachable and had to be
    # excluded from coverage to keep the ratchet honest — and an excluded branch is a
    # branch nobody will ever see fail. `.one()` deletes the branch instead of hiding it:
    # if the impossible ever happens, SQLAlchemy raises `NoResultFound` here, which the
    # error ladder turns into the same 500 the hand-written `ProblemError` produced, with
    # a traceback that points at this line rather than at a message we invented.
    version = int(row[0])
    # Every PREVIOUS version of this key is retired in the same transaction. Retirement
    # is a fact about which version is live, and leaving it to a later job would mean a
    # window where two versions both look current to anything reading `retired_at`.
    await session.execute(
        text(
            "UPDATE platform_secrets SET retired_at = now() "
            "WHERE key = :k AND version < :v AND retired_at IS NULL"
        ),
        {"k": key, "v": version},
    )
    # Ids and a four-character fragment. No value, no ciphertext (hard rule 6).
    log.info("platform_secret_set", extra={"config_key": key, "secret_version": version})
    return SecretRecord(
        key=key,
        env_var=env_var_for(key),
        version=version,
        last_four=fragment,
        kek_id=envelope.kek_id,
        created_at=row[1].isoformat(),
        created_by=str(actor_id),
        shadowed_by_env=env_declares(key),
        versions=version,
        applies=applies_rule(key).applies,
        caveat=applies_rule(key).caveat,
        installed=True,
    )


async def remove_secret(session: AsyncSession, *, key: str, actor_id: uuid.UUID) -> SecretRecord:
    """Stop using a stored credential by appending a REMOVAL version. Never an UPDATE.

    The caller MUST have step-up confirmed and MUST write the audit row on this same
    session, exactly as for `set_secret`.

    A removal is a version for the table's own reason (hard rule 4): which key was live
    when a call was billed stays answerable, and a later install simply lands one version
    higher. The tombstone seals the empty string rather than leaving the envelope empty, so
    `rewrap_all` treats every row alike.

    Refused when the ENVIRONMENT sets the key: the environment wins (§4), so a removal here
    would leave the key in force while the console reported it gone. Refused when nothing
    is installed, because a second tombstone records a change nobody made.
    """
    _refuse_unmanageable(key)
    if env_declares(key):
        raise ProblemError(
            kind="business_rule",
            code="secret_set_in_environment",
            title="This key is set in the server environment",
            detail=(
                f"{key!r} is set on the server as {env_var_for(key)}, and the server's own "
                "setting always wins, so removing it here would change nothing."
            ),
            remediation=f"Remove {env_var_for(key)} from the server environment and restart.",
        )
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"platform_secret:{key}"},
    )
    current = (
        await session.execute(
            text(
                "SELECT removed FROM platform_secrets WHERE key = :k ORDER BY version DESC LIMIT 1"
            ),
            {"k": key},
        )
    ).first()
    if current is None or current[0]:
        raise ProblemError(
            kind="conflict",
            code="secret_not_installed",
            title="There is no stored key to remove",
            detail=f"{key!r} has no stored value in force, so there is nothing to remove.",
            remediation="Reload the list: somebody may have removed it already.",
        )
    envelope = seal("", context=secret_context(key))
    row = (
        await session.execute(
            text(
                "INSERT INTO platform_secrets (key, version, ciphertext, nonce, dek_wrapped, "
                "dek_nonce, kek_version, last_four, created_by, removed) "
                "SELECT :k, MAX(version) + 1, :ct, :n, :dw, :dn, :kek, '', :by, true "
                "FROM platform_secrets WHERE key = :k "
                "RETURNING version, created_at"
            ),
            {
                "k": key,
                "ct": envelope.ciphertext,
                "n": envelope.nonce,
                "dw": envelope.dek_wrapped,
                "dn": envelope.dek_nonce,
                "kek": envelope.kek_id,
                "by": actor_id,
            },
        )
    ).one()
    version = int(row[0])
    await session.execute(
        text(
            "UPDATE platform_secrets SET retired_at = now() "
            "WHERE key = :k AND version < :v AND retired_at IS NULL"
        ),
        {"k": key, "v": version},
    )
    log.info("platform_secret_removed", extra={"config_key": key, "secret_version": version})
    return SecretRecord(
        key=key,
        env_var=env_var_for(key),
        version=version,
        last_four="",
        kek_id=envelope.kek_id,
        created_at=row[1].isoformat(),
        created_by=str(actor_id),
        shadowed_by_env=False,
        versions=version,
        applies=applies_rule(key).applies,
        caveat=applies_rule(key).caveat,
        installed=False,
    )


@dataclass(frozen=True, slots=True)
class ResolvedSecrets:
    """What the store contributed, and what it could not.

    `values` never reaches a response model — `platform_config` applies it to `Settings`
    and drops it. `unreadable` is the operational half: a key whose row exists but which
    no configured KEK opens is a deployment misconfiguration an operator has to be told
    about, and silently omitting it would present as "the vendor rejected our key".
    """

    values: dict[str, str]
    unreadable: tuple[str, ...]


async def resolve_secrets(session: AsyncSession, *, ring: KekRing | None = None) -> ResolvedSecrets:
    """Decrypt the CURRENT version of every stored credential, for this process.

    Called only from the config refresh (`core/platform_config`), never from a route.
    The environment still wins: keys the environment declares are skipped here exactly as
    they are for plain config, so a `.env` value is never shadowed by a stored one.

    A row that will not open does NOT stop the others. One credential written under a KEK
    this deployment no longer has must not be able to blank every other credential in the
    fleet — that would turn a rotation mistake into a total outage, which is the failure
    direction §6 forbids.
    """
    keys = kek_ring() if ring is None else ring
    rows = (
        await session.execute(
            text(
                "SELECT DISTINCT ON (key) key, ciphertext, nonce, dek_wrapped, dek_nonce, "
                "kek_version, removed FROM platform_secrets ORDER BY key, version DESC"
            )
        )
    ).all()
    values: dict[str, str] = {}
    unreadable: list[str] = []
    for key, ciphertext, nonce, dek_wrapped, dek_nonce, kek_version, removed in rows:
        name = str(key)
        # A removal is the newest version and means "not set": omitting the key lets
        # `apply_platform_overrides` put the code default back in force.
        if (
            removed
            or name not in Settings.model_fields
            or name in ENV_ONLY_KEYS
            or env_declares(name)
        ):
            continue
        envelope = envelope_from_row((ciphertext, nonce, dek_wrapped, dek_nonce, kek_version))
        assert envelope is not None  # the five columns are NOT NULL
        try:
            values[name] = unseal(envelope, context=secret_context(name), ring=keys)
        except ProblemError:
            # Named, never valued. The alert is raised by the caller, which knows
            # whether this is a cold start or a degradation.
            log.error("platform_secret_unreadable", extra={"config_key": name})
            unreadable.append(name)
    return ResolvedSecrets(values=values, unreadable=tuple(unreadable))


#: The most replaced versions `replaced_values` opens: more than this many rotations inside one
#: vendor's retry window is not a rotation.
REPLACED_MAX: Final = 3


async def replaced_values(session: AsyncSession, *, key: str, within: timedelta) -> tuple[str, ...]:
    """The values `key` held until they were replaced inside `within`, newest first.

    For a vendor that signs a retry with the secret it had when the event happened. A value
    here was replaced, possibly because it leaked, so a caller may take a match as a reason to
    ask the vendor itself and never as proof of what the delivery says. Empty where the
    environment sets the key: the stored versions were never in force.
    """
    if env_declares(key):
        return ()
    rows = (
        await session.execute(
            text(
                "SELECT ciphertext, nonce, dek_wrapped, dek_nonce, kek_version "
                "FROM platform_secrets WHERE key = :k AND NOT removed "
                "AND retired_at > now() - :within ORDER BY version DESC LIMIT :most"
            ),
            {"k": key, "within": within, "most": REPLACED_MAX},
        )
    ).all()
    ring = kek_ring()
    values: list[str] = []
    for row in rows:
        envelope = envelope_from_row(tuple(row))
        assert envelope is not None  # the five columns are NOT NULL
        try:
            values.append(unseal(envelope, context=secret_context(key), ring=ring))
        except ProblemError:
            log.warning("platform_secret_replaced_unreadable", extra={"config_key": key})
    return tuple(values)


@dataclass(frozen=True, slots=True)
class RewrapResult:
    """What a KEK rotation actually moved."""

    examined: int
    rewrapped: int
    #: Rows no configured KEK opens. NOT re-wrapped and NOT skipped silently: they are
    #: the rows that will become unreadable if the retired KEK is removed, so the
    #: operator has to see the count before they clean up their environment.
    unreadable: tuple[str, ...]
    kek_id: int


async def rewrap_all(session: AsyncSession, *, ring: KekRing | None = None) -> RewrapResult:
    """Re-wrap EVERY DEK under the active KEK. The rotation half of §13 phase 5.

    ═══ THIS FUNCTION MUST NEVER FILTER ON `kek_version`. ═══

    The obvious optimisation is `WHERE kek_version <> :active` — skip the rows already
    under the current key. Do not add it. `kek_version` is a REPORTING field (D-96): it
    is a fingerprint of the key that wrapped the row, written by whoever wrote the row,
    and the entire reason it is a fingerprint rather than an operator-maintained counter
    is that a LABEL must never decide what work happens. The moment this filters on it,
    a row whose label is wrong for any reason — a bug, a hand-written INSERT, a restore
    from a backup taken mid-rotation — is skipped by every rotation from then on, and the
    rotation AFTER that removes the only KEK that could still open it. That is silent,
    unrecoverable data loss, and it is the exact failure mode the counter design had.

    So: every row, every time. Trial-unwrap over the ring, re-wrap under the active KEK,
    write the fresh fingerprint. The cost is one AES-GCM decrypt and one encrypt of 32
    bytes per secret version — microseconds each, on a table with tens of rows.

    THE PLAINTEXT IS NEVER TOUCHED. `ciphertext` and `nonce` are not read, not written
    and not decrypted; only the DEK is unwrapped and re-wrapped. That is what makes a
    rotation cheap (§3 rule 3) and what keeps this operation safe to run while the
    platform is serving.

    CONCURRENCY. The whole run holds one advisory lock, so two rotations cannot
    interleave, and each row's UPDATE is guarded on the wrapping it read (`WHERE
    dek_wrapped = :old`) — a compare-and-swap, so a `set_secret` that landed a new
    version underneath us loses the race for that row rather than being overwritten. The
    lock is released by COMMIT or ROLLBACK; there is no TTL to tune (BACKEND-PATTERNS §5).
    """
    keys = kek_ring() if ring is None else ring
    active = keys.active
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('platform:kek', 0))"))
    rows = (
        await session.execute(
            text("SELECT key, version, dek_wrapped, dek_nonce FROM platform_secrets ORDER BY key")
        )
    ).all()

    rewrapped = 0
    unreadable: list[str] = []
    for key, version, dek_wrapped, dek_nonce in rows:
        name, number = str(key), int(version)
        context = secret_context(name)
        try:
            # `rewrap` copies the payload through UNREAD — a rotation never decrypts a
            # credential, which is what makes it safe to run against a live platform by
            # an operator who is not entitled to read what they are re-wrapping.
            fresh = rewrap(
                Envelope(
                    ciphertext=b"",
                    nonce=b"",
                    dek_wrapped=bytes(dek_wrapped),
                    dek_nonce=bytes(dek_nonce),
                    kek_id=0,
                ),
                context=context,
                ring=keys,
            )
        except ProblemError:
            log.error(
                "platform_secret_rewrap_unreadable",
                extra={"config_key": name, "secret_version": number},
            )
            unreadable.append(f"{name}#{number}")
            continue
        result = await session.execute(
            text(
                "UPDATE platform_secrets SET dek_wrapped = :dw, dek_nonce = :dn, "
                "kek_version = :kek WHERE key = :k AND version = :v AND dek_wrapped = :old"
            ),
            {
                "dw": fresh.dek_wrapped,
                "dn": fresh.dek_nonce,
                "kek": active.kek_id,
                "k": name,
                "v": number,
                "old": bytes(dek_wrapped),
            },
        )
        # rowcount 0 = another writer moved this row between our read and our write. Not
        # an error: their wrapping is at least as new as ours, and the next run catches
        # anything left (BACKEND-PATTERNS §5 — treat a lost race as a skip, not a fault).
        rewrapped += rowcount_of(result)

    return RewrapResult(
        examined=len(rows),
        rewrapped=rewrapped,
        unreadable=tuple(unreadable),
        kek_id=active.kek_id,
    )


async def rewrap_voice_consents(
    session: AsyncSession, *, ring: KekRing | None = None
) -> tuple[int, tuple[str, ...]]:
    """Re-wrap the signed consent of every voice we cloned (`agents/voice_consent`), which is kept
    as an object and not a row: how many moved, and the ones that did not. A store that does not
    answer is reported as a document not moved, so the retired key is kept."""
    from apps.api.agents.voice_consent import rewrap_consent_document
    from apps.workers.storage import StorageUnavailableError

    keys = kek_ring() if ring is None else ring
    moved = 0
    left: list[str] = []
    for voice_id, key in (
        await session.execute(
            text(
                "SELECT voice_id, consent_document_key FROM platform_voice_catalog "
                "WHERE consent_document_key IS NOT NULL ORDER BY voice_id"
            )
        )
    ).all():
        try:
            moved += await rewrap_consent_document(voice_id=voice_id, key=key, ring=keys)
        except (ProblemError, StorageUnavailableError) as exc:
            log.error(
                "voice_consent_not_rewrapped",
                extra={"voice_id": voice_id, "error": type(exc).__name__},
            )
            left.append(f"voice_consent:{voice_id}")
    return moved, tuple(left)


# --- What else is sealed under PLATFORM_KEK ------------------------------------------
#
# `platform_secrets` is one store of several. Every other that keeps a sealed value for good is
# listed here, because the console's `pending` reaching 0 is what an operator removes
# `PLATFORM_KEK_RETIRED` on, and a store the walk does not reach is unreadable from that moment:
# clients' saved credentials, their KYC files, the secrets their lead sources present, and the
# secret each published agent's calls to us are checked with. The per-agent call-start secrets the
# retired engine used are not walked: nothing reads them, and the next release drops them.
#
# A call our own loop has on the line is counted and not moved: what its row holds is cleared days
# after it ends, and the retired key has to stay only until the call is settled.
#
# The tables are tenant-scoped under FORCE RLS (hard rule 1), so they are reached one tenant at
# a time through `tenant_session`, with the directory read under `admin_session` — the only
# session that can enumerate `organizations`. Soft-deleted tenants are INCLUDED: their
# rows exist until erasure removes them, and a rotation that skipped them would strand
# exactly the credentials nobody is watching.

#: Wall-clock bound on one walk. The walk is per-tenant, so it grows with the client list;
#: past this the result says `complete=False` rather than reporting a subset as the whole,
#: and re-running continues to make progress because already-moved rows are cheap.
TENANT_WALK_BUDGET_S = 20.0

_TENANT_DIRECTORY = "SELECT id FROM organizations ORDER BY id"


@dataclass(frozen=True, slots=True)
class TenantCredentialKekCounts:
    """How many tenant credentials exist, and how many are under another KEK."""

    total: int
    pending: int
    #: False when the walk ran out of `TENANT_WALK_BUDGET_S`: `pending` is then a floor.
    complete: bool


@dataclass(frozen=True, slots=True)
class TenantCredentialRewrap:
    examined: int
    rewrapped: int
    #: `<tenant_id>:<credential_id>` for rows no configured KEK opens. Ids only (hard rule 6).
    unreadable: tuple[str, ...]
    complete: bool


async def _tenant_directory() -> list[uuid.UUID]:
    from apps.api.db.session import admin_session

    async with admin_session() as directory:
        rows = (await directory.execute(text(_TENANT_DIRECTORY))).all()
    return [uuid.UUID(str(row[0])) for row in rows]


#: A store whose envelope is four columns and a label: what to read (a name for the report, what
#: the context is made from, the wrapping) and how to write the new wrapping, as a CAS on the one
#: that was read. `engine_agent_routes` is readable across tenants, so it names its own.
_SEALED_ROWS: Final[tuple[tuple[str, str, str], ...]] = (
    (
        "integration_credential",
        "SELECT id, NULL, dek_wrapped, dek_nonce FROM integration_credentials "
        "WHERE tenant_id = :tid ORDER BY id",
        "UPDATE integration_credentials SET dek_wrapped = :dw, dek_nonce = :dn, "
        "kek_version = :kek WHERE id = :id AND dek_wrapped = :old",
    ),
    (
        "kyc_document",
        "SELECT id, NULL, dek_wrapped, dek_nonce FROM kyc_documents "
        "WHERE tenant_id = :tid ORDER BY id",
        "UPDATE kyc_documents SET dek_wrapped = :dw, dek_nonce = :dn, "
        "kek_version = :kek WHERE id = :id AND dek_wrapped = :old",
    ),
    (
        "engine_action_secret",
        "SELECT engine_agent_ref, engine, action_secret_dek_wrapped, action_secret_dek_nonce "
        "FROM engine_agent_routes WHERE tenant_id = :tid "
        "AND action_secret_dek_wrapped IS NOT NULL ORDER BY engine_agent_ref",
        "UPDATE engine_agent_routes SET action_secret_dek_wrapped = :dw, "
        "action_secret_dek_nonce = :dn, action_secret_kek_version = :kek "
        "WHERE engine_agent_ref = :id AND action_secret_dek_wrapped = :old",
    ),
)

_COUNT_SQL: Final = (
    "SELECT count(*), count(*) FILTER (WHERE kek <> :active) FROM ("
    "SELECT kek_version AS kek FROM integration_credentials WHERE tenant_id = :tid "
    "UNION ALL SELECT kek_version FROM kyc_documents WHERE tenant_id = :tid "
    "UNION ALL SELECT action_secret_kek_version FROM engine_agent_routes "
    "WHERE tenant_id = :tid AND action_secret_dek_wrapped IS NOT NULL "
    "UNION ALL SELECT (dial_sealed->>'kek_id')::bigint FROM voice_calls "
    "WHERE tenant_id = :tid AND settled_at IS NULL AND dial_sealed IS NOT NULL) AS sealed"
)
_SOURCES_SQL: Final = (
    "SELECT id, secret_ref, previous_secret_ref FROM inbound_webhooks "
    "WHERE tenant_id = :tid ORDER BY id"
)


def _sealed_context(store: str, tenant_id: uuid.UUID, key: Any, engine: str | None) -> str:
    """What each store bound its value to when it sealed it."""
    from apps.api.actions.credentials import credential_context
    from apps.api.compliance.kyc_documents import document_context
    from apps.api.reliability.engine_actions import action_secret_context

    if store == "integration_credential":
        return credential_context(tenant_id, key)
    if store == "kyc_document":
        return document_context(tenant_id, key)
    return action_secret_context(str(engine), str(key))


async def count_tenant_credential_keks(
    *,
    ring: KekRing | None = None,
    budget_s: float = TENANT_WALK_BUDGET_S,
    tenant_ids: Sequence[uuid.UUID] | None = None,
) -> TenantCredentialKekCounts:
    """Per-tenant count of sealed values and of those not under the active KEK.

    Counts by the key each value is LABELLED with, the same reporting field `/kek` already counts
    `platform_secrets` by. The rewrap itself never trusts the label (`rewrap_all`'s D-96
    argument); this count is the console's progress figure, not the work list.
    """
    import time

    from apps.api.db.session import tenant_session
    from apps.api.ingest.sealed_secret import source_secret_kek

    active = (kek_ring() if ring is None else ring).active.kek_id
    deadline = time.monotonic() + budget_s
    total = pending = 0
    complete = True
    directory = list(tenant_ids) if tenant_ids is not None else await _tenant_directory()
    for tenant_id in directory:
        if time.monotonic() > deadline:
            complete = False
            break
        async with tenant_session(tenant_id) as session:
            # An ungrouped aggregate always returns exactly one row, so `.one()`.
            row = (
                await session.execute(text(_COUNT_SQL), {"active": active, "tid": tenant_id})
            ).one()
            sources = (await session.execute(text(_SOURCES_SQL), {"tid": tenant_id})).all()
        labels = [source_secret_kek(value) for source in sources for value in source[1:]]
        held = [label for label in labels if label is not None]
        total += int(row[0]) + len(held)
        pending += int(row[1]) + sum(kek != active for kek in held)
    return TenantCredentialKekCounts(total=total, pending=pending, complete=complete)


async def rewrap_tenant_credentials(
    *,
    ring: KekRing | None = None,
    budget_s: float = TENANT_WALK_BUDGET_S,
    tenant_ids: Sequence[uuid.UUID] | None = None,
) -> TenantCredentialRewrap:
    """Re-wrap every tenant's sealed values under the active KEK. `rewrap_all`'s twin.

    Same rules as `rewrap_all`, for the same reasons: every row every time (never filtered
    on the label), the payload copied through unread, and each UPDATE a CAS on the
    wrapping it read so a concurrent `rotate_credential` wins its row rather than being
    overwritten. One transaction per tenant, so a failure in one tenant leaves the others
    moved and the next run picks up what is left.
    """
    import time

    from apps.api.db.session import tenant_session

    keys = kek_ring() if ring is None else ring
    deadline = time.monotonic() + budget_s
    examined = rewrapped = 0
    unreadable: list[str] = []
    complete = True
    directory = list(tenant_ids) if tenant_ids is not None else await _tenant_directory()
    for tenant_id in directory:
        if time.monotonic() > deadline:
            complete = False
            break
        async with tenant_session(tenant_id) as session:
            for one in (_rewrap_rows, _rewrap_lead_sources):
                seen, moved, lost = await one(session, tenant_id, keys)
                examined += seen
                rewrapped += moved
                unreadable += [f"{tenant_id}:{key}" for key in lost]
    return TenantCredentialRewrap(
        examined=examined,
        rewrapped=rewrapped,
        unreadable=tuple(unreadable),
        complete=complete,
    )


def _note_unreadable(store: str, tenant_id: uuid.UUID, key: object) -> None:
    log.error(
        "tenant_sealed_value_unreadable",
        extra={"store": store, "tenant_id": str(tenant_id), "key": str(key)},
    )


async def _rewrap_rows(
    session: AsyncSession, tenant_id: uuid.UUID, keys: KekRing
) -> tuple[int, int, list[str]]:
    seen = moved = 0
    lost: list[str] = []
    for store, read, write in _SEALED_ROWS:
        for key, engine, dek_wrapped, dek_nonce in (
            await session.execute(text(read), {"tid": tenant_id})
        ).all():
            seen += 1
            try:
                fresh = rewrap(
                    Envelope(
                        ciphertext=b"",
                        nonce=b"",
                        dek_wrapped=bytes(dek_wrapped),
                        dek_nonce=bytes(dek_nonce),
                        kek_id=0,
                    ),
                    context=_sealed_context(store, tenant_id, key, engine),
                    ring=keys,
                )
            except ProblemError:
                _note_unreadable(store, tenant_id, key)
                lost.append(str(key))
                continue
            result = await session.execute(
                text(write),
                {
                    "dw": fresh.dek_wrapped,
                    "dn": fresh.dek_nonce,
                    "kek": keys.active.kek_id,
                    "id": key,
                    "old": bytes(dek_wrapped),
                },
            )
            moved += rowcount_of(result)
    return seen, moved, lost


async def _rewrap_lead_sources(
    session: AsyncSession, tenant_id: uuid.UUID, keys: KekRing
) -> tuple[int, int, list[str]]:
    """A lead source's present and previous secret, each one text value (`ingest/sealed_secret`)."""
    from apps.api.ingest.sealed_secret import is_sealed, rewrap_source_secret

    seen = moved = 0
    lost: list[str] = []
    for source_id, current, previous in (
        await session.execute(text(_SOURCES_SQL), {"tid": tenant_id})
    ).all():
        fresh: list[str | None] = []
        for value in (current, previous):
            if not is_sealed(value):
                fresh.append(value)
                continue
            seen += 1
            try:
                fresh.append(
                    rewrap_source_secret(
                        value, tenant_id=tenant_id, webhook_id=source_id, ring=keys
                    )
                )
            except ProblemError:
                _note_unreadable("inbound_webhook", tenant_id, source_id)
                lost.append(str(source_id))
                fresh.append(value)
        changed = sum(new != old for new, old in zip(fresh, (current, previous), strict=True))
        if not changed:
            continue
        result = await session.execute(
            text(
                "UPDATE inbound_webhooks SET secret_ref = :new, previous_secret_ref = :before "
                "WHERE id = :id AND secret_ref IS NOT DISTINCT FROM :held "
                "AND previous_secret_ref IS NOT DISTINCT FROM :held_before"
            ),
            {
                "new": fresh[0],
                "before": fresh[1],
                "id": source_id,
                "held": current,
                "held_before": previous,
            },
        )
        moved += changed if rowcount_of(result) else 0
    return seen, moved, lost


__all__ = [
    "TENANT_WALK_BUDGET_S",
    "ResolvedSecrets",
    "RewrapResult",
    "SecretRecord",
    "TenantCredentialKekCounts",
    "TenantCredentialRewrap",
    "count_tenant_credential_keks",
    "manageable_secret_keys",
    "read_secrets",
    "resolve_secrets",
    "rewrap_all",
    "rewrap_tenant_credentials",
    "rewrap_voice_consents",
    "secret_context",
    "set_secret",
]
