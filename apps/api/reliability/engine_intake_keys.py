"""The engine intake key: what the webhook receiver may decrypt, and nothing else (D-678).

voice-runtime deliberately holds no `PLATFORM_KEK` (`compose.prod.yml`: "THE KEK STAYS OUT OF
THE INTERNET-FACING SERVICE"), yet it must prove every delivery before it acks and must not
put a caller's words on the queue in the clear. So a second, narrower key,
`ENGINE_INTAKE_KEK`, is used for exactly four things:

* the secret in the address an engine that signs nothing is given (Bolna, Exotel; Plivo signs and
  carries it as well), derived rather than stored (`engine_callback_secret`);
* the signature on each call's claim our own loop presents (`sign_call_claim`);
* a verified delivery's body, sealed by the receiver for the queue and opened by the worker,
  so it crosses Redis as ciphertext rather than as a caller's words (hard rule 6);
* the token a carrier that signs (Plivo) signs its requests with, sealed by the workers for
  voice-runtime (`reliability/carrier_signing`).

Holding it opens one vendor credential and no other: the carrier's signing token, which checking
the carrier's signature needs (HMAC is symmetric). Every other credential stays under
`PLATFORM_KEK`. Envelope encryption is `core/envelope.py`'s,
reused with a ring built here, so there is still one implementation of AES-GCM in the tree.

`Settings.engine_intake_kek` / `engine_intake_kek_retired` are env-only and are NOT blanked
for voice-runtime in `compose.prod.yml`. Outside `local` an unset key refuses by name, so
nothing seals or verifies under a key nobody configured.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
from collections.abc import Mapping
from functools import lru_cache
from typing import Any, Final

from apps.api.core.envelope import Envelope, Kek, KekRing, seal, unseal
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings

log = get_logger(__name__)

INTAKE_KEK_ENV: Final = "ENGINE_INTAKE_KEK"
INTAKE_KEK_RETIRED_ENV: Final = "ENGINE_INTAKE_KEK_RETIRED"
_KEY_BYTES: Final = 32
#: Public and `local`-only, domain-separated from `PLATFORM_KEK`'s development seed so the
#: two development keys are never the same bytes.
_LOCAL_SEED: Final = b"calevate-local-dev-engine-intake-kek/"


def _unusable(what: str) -> ProblemError:
    return ProblemError(
        kind="dependency",
        code="engine_intake_kek_unusable",
        title="The engine intake key is not usable",
        detail=f"{INTAKE_KEK_ENV} {what}.",
        remediation=(
            f"Set {INTAKE_KEK_ENV} to base64 of 32 random bytes on api, workers AND "
            'voice-runtime: python -c "import base64,os; '
            'print(base64.b64encode(os.urandom(32)).decode())"'
        ),
    )


def _decode(raw: str) -> bytes:
    try:
        material = base64.b64decode(raw.strip(), validate=True)
    except (binascii.Error, ValueError):
        raise _unusable("is not base64") from None
    if len(material) != _KEY_BYTES:
        raise _unusable(f"must decode to exactly {_KEY_BYTES} bytes")
    return material


def _kek(material: bytes) -> Kek:
    digest = hashlib.sha256(b"calevate/engine-intake-kek-id/v1\x00" + material).digest()
    return Kek(kek_id=int.from_bytes(digest[:4], "big") & 0x7FFFFFFF, material=material)


@lru_cache(maxsize=4)
def build_intake_ring(active: str | None, retired: str | None, app_env: str) -> KekRing:
    """The ring from configured strings. Pure and cached on its arguments, so a rotation
    yields a new ring rather than a stale one."""
    if active:
        material = _decode(active)
        if app_env != "local" and material == hashlib.sha256(_LOCAL_SEED + b"local").digest():
            raise _unusable("is the development key this repository publishes")
    elif app_env == "local":
        material = hashlib.sha256(_LOCAL_SEED + app_env.encode()).digest()
    else:
        raise _unusable("is not set")
    retired_keys: tuple[Kek, ...] = ()
    if retired:
        try:
            retired_keys = (_kek(_decode(retired)),)
        except ProblemError:
            # Survivable for `build_ring`'s reason: a broken retired key only loses the
            # ability to open rows not yet rewrapped.
            log.error(
                "engine_intake_kek_retired_unusable", extra={"env_var": INTAKE_KEK_RETIRED_ENV}
            )
    return KekRing(active=_kek(material), retired=retired_keys)


def intake_ring() -> KekRing:
    cfg = get_settings()
    return build_intake_ring(cfg.engine_intake_kek, cfg.engine_intake_kek_retired, cfg.app_env)


# --- engines that sign nothing ----------------------------------------------------------


def _callback_secret(key: Kek, engine: str) -> str:
    return hmac.new(
        key.material, b"calevate/engine-callback-secret/v1\x00" + engine.encode(), hashlib.sha256
    ).hexdigest()


def engine_callback_secret(engine: str) -> str:
    """The secret the address we hand an unsigned engine carries (D-1097).

    Derived from the intake key rather than stored: the api writes it into each published
    agent and voice-runtime checks it, and both already hold this one key."""
    return _callback_secret(intake_ring().active, engine)


def callback_secret_matches(engine: str, presented: str | None, *, ring: KekRing) -> bool:
    """Is `presented` the secret under the active key, or under one being rotated out?"""
    if not presented:
        return False
    return any(
        hmac.compare_digest(_callback_secret(key, engine).encode(), presented.encode())
        for key in (ring.active, *ring.retired)
    )


#: Half of SHA-256's output: 128 bits, the shortest truncation RFC 2104 section 5 allows for it,
#: because the address this rides in has 256 characters in all (`call_claims.stream_address`).
_CLAIM_SIGNATURE_BYTES: Final = 16


def _claim_signature(key: Kek, claim: str) -> str:
    whole = hmac.new(
        key.material, b"calevate/call-claim/v2\x00" + claim.encode(), hashlib.sha256
    ).digest()
    return base64.urlsafe_b64encode(whole[:_CLAIM_SIGNATURE_BYTES]).decode().rstrip("=")


def sign_call_claim(claim: str) -> str:
    """The signature of what a stream address says about its call. The address can be read by
    anyone it passes, so without this a stranger could open a call as any agent."""
    return _claim_signature(intake_ring().active, claim)


def call_claim_key(claim: str, signature: str) -> Kek | None:
    """The key that signed this claim, the active one or one being rotated out; None for a claim
    we did not write."""
    ring = intake_ring()
    if not claim:
        return None
    for key in (ring.active, *ring.retired):
        if hmac.compare_digest(_claim_signature(key, claim).encode(), signature.encode()):
            return key
    return None


# --- sealed deliveries ----------------------------------------------------------------

_DELIVERY_FIELDS: Final = ("ciphertext", "nonce", "dek_wrapped", "dek_nonce")


def delivery_context(engine: str, execution_id: str, event_name: str) -> str:
    """Binds a sealed body to the inbox unit it was claimed under."""
    return f"engine_delivery:{engine}:{execution_id}:{event_name}"


def seal_delivery(
    body: str, *, engine: str, execution_id: str, event_name: str, ring: KekRing | None = None
) -> dict[str, Any]:
    """A verified delivery body as a JSON-safe envelope for a job payload."""
    envelope = seal(
        body,
        context=delivery_context(engine, execution_id, event_name),
        ring=ring or intake_ring(),
    )
    return {**_as_json(envelope), "event_name": event_name}


def _as_json(envelope: Envelope) -> dict[str, Any]:
    sealed: dict[str, Any] = {
        name: base64.b64encode(getattr(envelope, name)).decode() for name in _DELIVERY_FIELDS
    }
    sealed["kek_id"] = envelope.kek_id
    return sealed


def _from_json(sealed: Mapping[str, Any]) -> Envelope:
    """Raises KeyError, TypeError, ValueError or binascii.Error for a malformed one."""
    return Envelope(
        ciphertext=base64.b64decode(sealed["ciphertext"], validate=True),
        nonce=base64.b64decode(sealed["nonce"], validate=True),
        dek_wrapped=base64.b64decode(sealed["dek_wrapped"], validate=True),
        dek_nonce=base64.b64decode(sealed["dek_nonce"], validate=True),
        kek_id=int(sealed["kek_id"]),
    )


def open_delivery(
    sealed: Mapping[str, Any], *, engine: str, execution_id: str, ring: KekRing | None = None
) -> bytes:
    """The delivery body, or a permanent `validation` refusal for a malformed envelope."""
    try:
        event_name = str(sealed["event_name"])
        envelope = _from_json(sealed)
    except (KeyError, TypeError, ValueError, binascii.Error) as exc:
        raise ProblemError(
            kind="validation",
            code="engine_delivery_unreadable",
            title="A queued engine delivery could not be read",
            detail="The job carried a delivery envelope with fields missing or unreadable.",
        ) from exc
    return unseal(
        envelope,
        context=delivery_context(engine, execution_id, event_name),
        ring=ring or intake_ring(),
    ).encode()


# --- a carrier's signing tokens ---------------------------------------------------------

#: Binds the sealed tokens to what they are, so no other sealed value can be passed off as them.
CARRIER_TOKENS_CONTEXT: Final = "carrier_signing_tokens"


def seal_carrier_tokens(tokens: str, *, ring: KekRing | None = None) -> dict[str, Any]:
    """The tokens a carrier signs its requests with, sealed for voice-runtime
    (`reliability/carrier_signing`)."""
    return _as_json(seal(tokens, context=CARRIER_TOKENS_CONTEXT, ring=ring or intake_ring()))


def open_carrier_tokens(sealed: Mapping[str, Any], *, ring: KekRing | None = None) -> str | None:
    """None for an envelope that is malformed or was not sealed under a key of ours."""
    try:
        envelope = _from_json(sealed)
    except (KeyError, TypeError, ValueError, binascii.Error):
        return None
    try:
        return unseal(envelope, context=CARRIER_TOKENS_CONTEXT, ring=ring or intake_ring())
    except ProblemError as exc:
        if exc.code == "engine_intake_kek_unusable":
            raise
        return None


__all__ = [
    "CARRIER_TOKENS_CONTEXT",
    "INTAKE_KEK_ENV",
    "INTAKE_KEK_RETIRED_ENV",
    "build_intake_ring",
    "call_claim_key",
    "callback_secret_matches",
    "delivery_context",
    "engine_callback_secret",
    "intake_ring",
    "open_carrier_tokens",
    "open_delivery",
    "seal_carrier_tokens",
    "seal_delivery",
    "sign_call_claim",
]
