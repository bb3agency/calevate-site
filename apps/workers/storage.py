"""Object storage for recordings and raw vendor payloads.

Two rules from the blueprint drive this module:

1. **The recording copy starts FIRST in the pipeline, always** (TRD §8, FLOWS §3), and
   no later stage's failure can abandon it (`pipeline._post_call_stages` waits for it).
   The engine keeps its copy of a recording on the vendor's terms, not ours, so that
   copy is not our system of record; ours is. Everything downstream can be re-run; a
   recording we failed to copy may simply be gone, and TRAI's 90-day floor is our
   obligation, not theirs.
2. **Raw vendor payloads go to object storage as refs, never into typed columns**
   (hard rule 2). They exist for debugging and are never read by app code — but they
   are PERSONAL DATA all the same (the raw payload carries the caller's number and the
   transcript), so their key names the tenant and the call and a DPDP erasure reaches
   them by prefix, exactly as it reaches a delivered body (D-126, see `payload_key`).
3. **Delivered webhook bodies are PERSONAL DATA with a clock and an erasure duty**
   (D-23, SEC-COMP §4). Unlike the two above they are read back — by support, by the
   retention sweep and by the DPDP erasure worker — so their key SHAPE is part of the
   contract: see `delivery_body_key`.

Presigned URLs only, 5-minute TTL, never public (TRD §2).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import threading
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterable, Mapping, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

import boto3
import httpx
from arq import Retry
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from apps.api.agents.models import CALL_CAP_MAX_S
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.engine.recording_source import RecordingFetchRules
from apps.api.integrations.egress_guard import (
    EgressRefusedError,
    assert_public_http_url,
    egress_client,
)

log = get_logger(__name__)

PRESIGN_TTL_S = 300
DOWNLOAD_TIMEOUT_S = 60.0
#: How many `Location` hops a recording fetch will follow, each one re-vetted. A
#: presigned URL redirecting once to a CDN is ordinary; a chain is not, and an
#: unbounded one is a redirect loop a worker would sit in until its timeout.
#: WHICH of a call's recordings. A call the AI handled alone has one; a call that was
#: handed to a person has two, because the voice platform records the transferred leg as an
#: object of its own (D-533). Closed, because each value is an object KEY and a free-form
#: string here would be a key nobody derived.
RecordingLeg = Literal["call", "transfer"]

RECORDING_REDIRECT_LIMIT = 3
#: The largest recording we will pull off a vendor's link. DERIVED, not picked: the
#: platform refuses to run a call longer than `CALL_CAP_MAX_S` (one hour), and 32 kB/s is
#: 16 kHz 16-bit mono PCM — twice the 8 kHz telephony rate every recording we have seen
#: is encoded at, so the headroom is for a format we have not met rather than for a
#: length that cannot happen. Above it the fetch is abandoned.
#:
#: WHY THIS EXISTS AT ALL: `response.content` read whatever was sent, and the address the
#: bytes come from is a THIRD PARTY'S (see below). "A job slot held hostage by a third
#: party" is the sentence that justifies `RECORDING_REDIRECT_LIMIT`, and it describes an
#: unbounded body at least as well as it describes an unbounded redirect chain — a
#: worker's memory is the shared resource in one case and its slot in the other.
MAX_RECORDING_BYTES = CALL_CAP_MAX_S * 32_000
#: An empty body is refused: storing it would set `recording_url` on a copy that holds no
#: audio. Only emptiness is refused because it is the one size that
#: is certainly not audio; a floor above it would be a guess about the smallest real file.
MIN_RECORDING_BYTES = 1
#: Every hop, every lookup and every byte of one recording copy, inside ONE deadline.
#:
#: `DOWNLOAD_TIMEOUT_S` is not this and cannot be: httpx applies it PER OPERATION, so a
#: sender dripping one byte every 59 seconds never trips it, and with up to
#: `RECORDING_REDIRECT_LIMIT + 1` hops in front of it there was no total bound on this
#: function at all. The number has to be read against `WorkerSettings.job_timeout` (300s),
#: which is the whole post-call pipeline's budget and not just this stage's — the
#: recording copy starts first and runs beside extraction, the lead upsert and metering,
#: but the CRM fan-out waits for it, so the job ends no sooner than this deadline plus that
#: last transaction. `recording_source_egress_test` asserts the relationship rather than
#: trusting this comment.
RECORDING_FETCH_DEADLINE_S = 120.0
# A recording copy is worth waiting for: the vendor's S3 link has no documented expiry
# but no promise either, so a retry should be soon enough to beat a link going away and
# far enough out to let a storage blip finish.
RECORDING_RETRY_DEFER_S = 30.0
#: The upload of a fetched recording, as one deadline. botocore's own default is 60s to
#: connect and 60s per read, retried three times, which alone outlasts `job_timeout`; arq
#: never retries a job it timed out, so a stalled store would lose the copy instead of
#: deferring it. This frees the job; `STORE_CONNECT_TIMEOUT_S` and `STORE_READ_TIMEOUT_S`
#: end the thread it leaves behind.
RECORDING_UPLOAD_DEADLINE_S = 60.0
#: How much of a recording is held while it is copied. A multipart upload's parts must be at
#: least 5 MiB, all but the last (S3 and R2 alike).
RECORDING_PART_BYTES = 8 * 1024 * 1024
STORE_CONNECT_TIMEOUT_S = 10.0
STORE_READ_TIMEOUT_S = 30.0
#: botocore counts these as retries after the first attempt.
STORE_RETRIES = 3
#: Every other single call into the store (a payload archive, a delivered body, a copilot
#: upload's part or chunk, a knowledge document, a HEAD), as one deadline, for the
#: recording upload's reason: the per-operation timeouts above, retried `STORE_RETRIES`
#: times, outlast `WorkerSettings.job_timeout` on their own.
STORE_CALL_DEADLINE_S = 60.0
#: A listing or a batch delete walks pages of keys, so it gets twice as long. Still well
#: inside `job_timeout`, so an erasure or retention sweep that meets a stalled store fails
#: into its own retry rather than being killed with its work half recorded.
STORE_BULK_DEADLINE_S = 120.0


class StoreDeadlineError(BotoCoreError):  # type: ignore[misc]  # botocore ships untyped
    """A store call that outlived its whole-call deadline.

    A `BotoCoreError`, like botocore's own `ReadTimeoutError`, so every caller's existing
    botocore branch treats it as the outage it is: the best-effort writers log and return
    None, the rest raise `StorageUnavailableError` into the retry ladder."""

    fmt = "Object storage did not answer within {deadline_s:.0f}s"


async def _in_thread[T](work: Callable[[], T], *, deadline_s: float) -> T:
    """`work` (a blocking boto3 call) off the event loop, bounded as a whole.

    The deadline frees the job; the thread it leaves running is ended by the client's own
    timeouts, and can only finish the same idempotent request (a PUT to a fixed key, a
    read, a delete of named keys), so the retry that follows is safe."""
    try:
        async with asyncio.timeout(deadline_s):
            return await asyncio.to_thread(work)
    except TimeoutError as exc:
        raise StoreDeadlineError(deadline_s=deadline_s) from exc


def _store_config() -> Config:
    return Config(
        signature_version="s3v4",
        retries={"max_attempts": STORE_RETRIES},
        connect_timeout=STORE_CONNECT_TIMEOUT_S,
        read_timeout=STORE_READ_TIMEOUT_S,
    )


class StorageUnavailableError(Retry):
    """Raised so the ARQ retry ladder can do its job — a failed recording copy must
    retry, never be swallowed.

    It subclasses `arq.Retry` because that sentence was not true before: arq 0.28 only
    retries a job for `Retry`, `RetryJob` or `CancelledError`, and a plain
    `RuntimeError` — which is what this used to be — finishes the job after ONE attempt.
    The post-call pipeline re-raises this exception with the comment "Re-raise so ARQ
    retries", and it now does.

    Of everything in the pipeline this is the failure least tolerable to drop: the
    recording copy starts FIRST precisely because the engine keeps its copy on its own
    terms, so a copy we quietly gave up on is a call recording
    that is simply gone — against a 90-day TRAI floor that is our obligation, not the
    vendor's.

    `Retry` is still a `RuntimeError`, so every existing `except StorageUnavailableError`
    and `except RuntimeError` keeps working.
    """

    def __init__(self, message: str, *, defer_s: float = RECORDING_RETRY_DEFER_S) -> None:
        super().__init__(defer=defer_s)
        self.message = message

    def __str__(self) -> str:
        # arq's Retry stringifies as "<Retry defer 30.00s>"; the alert in the pipeline
        # logs str(exc) and needs to say what actually broke.
        return self.message


#: What botocore will sign requests as. Read here rather than left to the SDK's own
#: lookup so the client cache below can notice a change; the SESSION is still what
#: resolves them, exactly as before. These are botocore's documented variable names and
#: deliberately NOT `Settings` fields — the other consumer of this bucket,
#: `infra/object-lifecycle/apply_lifecycle.py`, is a standalone script that runs with no
#: database and therefore cannot read a console-managed secret, and one credential with
#: two sources is the drift `check_env_parity` exists to prevent.
_CREDENTIAL_ENV = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE")

#: One client per process, rebuilt only when its inputs change. `_lock` guards the build
#: rather than the read: botocore's own guidance is that a low-level client IS thread safe
#: and should be instantiated once and shared, while a `Session` is NOT
#: (boto3 "Resources" guide, §Multithreading/multiprocessing).
_client_lock = threading.Lock()
_cached_client: tuple[str, Any] | None = None


def _client_fingerprint(endpoint: str, region: str) -> str:
    """Identity of the connection: which store, in which region, as whom.

    HASHED rather than stored, because a secret access key held in a module-level tuple
    is a secret that any traceback rendering locals can print (hard rule 6's reasoning
    applied to a credential rather than to a phone number). The digest answers the only
    question the cache asks — "are these the same inputs as last time?" — and answers
    nothing else.
    """
    parts = (endpoint, region, *(os.environ.get(name, "") for name in _CREDENTIAL_ENV))
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()


def _client() -> Any:
    """The S3 client, cached.

    **`boto3.Session().client(...)`, never the module-level `boto3.client(...)`** — the
    same choice `infra/object-lifecycle/apply_lifecycle.py` made for D-106, and for the
    same reason: that helper reuses a process-global `DEFAULT_SESSION`, so the FIRST
    caller anywhere in the process fixes the credentials every later caller signs with,
    and the resolution is cached against a changed environment. In a script that was
    benign until a second module built a client first; in a worker that runs alongside
    the lifecycle script's own tests it produced `InvalidAccessKeyId` against a store
    whose credentials were right there in the environment.

    **REGION IS EXPLICIT.** botocore needs one for the sigv4 credential scope and, for
    s3 alone, silently falls back to `us-east-1` when nothing supplies it — so this was
    not a crash, it was a signature scoped to a region nobody chose. Production object
    storage is Cloudflare R2 (DEPLOYMENT §1), which documents `auto` for its S3 API;
    `AWS_REGION` overrides it for a store that wants its own datacenter slug. Same
    expression as `apply_lifecycle.py`, because two clients against one bucket disagreeing
    about the region is a `SignatureDoesNotMatch` nobody would look for here.

    **AND `auto` IS THE CREDENTIAL SCOPE, NOT WHERE THE BYTES LIVE (D-450).** Nothing this
    module does places an object anywhere. R2 fixes a bucket's physical placement once, at
    the first `CreateBucket` for that NAME, from an optional location hint we have decided
    is `apac`; a delete-and-recreate of the same name reuses the original placement, so the
    decision has no undo short of copying every object to a differently-named bucket. That
    decision is a human checklist step (`infra/README.md` §5 item 2) precisely because no
    code path in this repository creates a bucket. The tempting edit here — "we want APAC,
    so set the region to `apac`" — changes the string SigV4 is computed over, moves nothing,
    and fails every request with `SignatureDoesNotMatch`.

    **CACHED, and that is a 500x difference on the one call site that is not threaded.**
    Constructing a session and client loads botocore's s3 service model: ~90ms, measured,
    every time. `presigned_url` is called synchronously from an API route, so that was 90ms
    of event-loop CPU per recording playback — blocking every tenant's request, not just
    the one asking. Signing on a reused client is 0.17ms. Keyed on the fingerprint rather
    than held forever so that changing the environment changes the client, which is what
    makes this safe under test and honest under a credential rotation.
    """
    settings = get_settings()
    endpoint = settings.object_store_endpoint
    region = os.environ.get("AWS_REGION", "auto")
    fingerprint = _client_fingerprint(endpoint, region)

    global _cached_client
    cached = _cached_client
    if cached is not None and cached[0] == fingerprint:
        return cached[1]
    with _client_lock:
        # Re-checked under the lock: two threads that missed together must not both pay
        # the 90ms, and the loser must not overwrite the winner with an identical client.
        cached = _cached_client
        if cached is not None and cached[0] == fingerprint:
            return cached[1]
        client = boto3.Session().client(
            "s3",
            endpoint_url=endpoint,
            region_name=region,
            config=_store_config(),
        )
        _cached_client = (fingerprint, client)
        return client


def recording_key(tenant_id: UUID, call_id: UUID) -> str:
    """Tenant-prefixed so a bucket policy or a lifecycle rule can be scoped per tenant,
    and so an accidental cross-tenant read is visible in the key itself.

    **A PURE FUNCTION OF (tenant, call), and the wall clock is deliberately not an input
    any more (D-148).** This used to interpolate `datetime.now(UTC).strftime("%Y/%m")`, which made
    the key for one call depend on WHEN the copy ran. Two copies of one call therefore
    landed under two keys whenever they straddled a month boundary — and they can: the
    pipeline crashes between the PUT and the `calls.recording_url` commit, or an operator
    replays a call that ended at 23:58 on the 31st. The database holds ONE key, so the
    other object is unreachable by every mechanism that works from it: the retention
    sweep (`WHERE recording_url IS NOT NULL`) and, worse, the DPDP erasure — which would
    destroy one copy of the caller's voice and issue a certificate saying the recording
    was destroyed while the other copy sat in the bucket. Only the bucket's own lifecycle
    rule would ever reach it, on a clock nobody asked about.

    The date segment bought nothing, and `payload_key` already removed its own for the
    same reason, stated there: the lifecycle rule expires on object AGE, not on a key, and
    `LastModified` answers "when was this written" more honestly than a path an uploader
    chose. The `recordings/` prefix every lifecycle rule is scoped to is unchanged
    (`object_lifecycle_test` pins that), and the key still names the tenant and the call,
    which is what an erasure enumerates by.
    """
    return f"recordings/{tenant_id}/{call_id}.wav"


def transfer_recording_key(tenant_id: UUID, call_id: UUID) -> str:
    """The TRANSFERRED LEG's audio for the same call — the second recording (D-533).

    A SIBLING OF `recording_key`, NOT A SECOND SCHEME, and every property that function
    argues for is inherited deliberately:

    * **The same `recordings/` prefix**, so the object-lifecycle rule that bounds this
      bucket's growth already covers it and no new rule is written (`object_lifecycle_test`
      pins that the prefix is what the rule is scoped to). A `transfer-recordings/` prefix
      would have been an unbounded bucket nobody noticed for seven years.
    * **A pure function of (tenant, call)**, with no wall clock — D-148's whole argument. A
      key that depended on WHEN the copy ran would give one call two objects across a month
      boundary, of which the database names one, and the DPDP erasure would destroy that one
      and certify the destruction while the other sat in the bucket.
    * **The tenant and the call in the key**, which is what an erasure enumerates by.

    The suffix is what makes it a DIFFERENT object from the first leg's. It has to be: this
    is a second recording of the same conversation, not a replacement, and writing it to
    `recording_key`'s key would silently destroy the audio of the part of the call the AI
    handled — which no notice, no retention policy and no certificate would ever mention.
    """
    return f"recordings/{tenant_id}/{call_id}-transfer.wav"


ENGINE_PAYLOAD_PREFIX = "engine-payloads"


def payload_key(*, tenant_id: UUID, call_id: UUID, engine: str, execution_id: str) -> str:
    """`engine-payloads/{tenant}/{call}/{engine}-{execution}.json`.

    THE TENANT AND THE CALL ARE LOAD-BEARING, for the reason `delivery_body_key` spells
    out about its subject segment: a DPDP erasure arrives naming a PERSON, resolves them
    to calls, and can only reach an object it can enumerate. This key used to be
    `engine-payloads/{engine}/{YYYY}/{MM}/{DD}/{execution_id}.json`, which named neither
    — so the archive was a personal-data store (the raw payload carries the number and
    the transcript) that no erasure and no retention category could ever reach. Nothing
    was at risk only because nothing called this yet; the key is fixed BEFORE the first
    caller rather than after, because afterwards the unreachable objects already exist.

    The date segment is gone with no loss: the lifecycle rule expires on object age, not
    on a key, and `LastModified` answers "when was this written?" more honestly than a
    path an uploader chose.

    `execution_id` is vendor-controlled and stays LAST on purpose. Object keys are opaque
    byte strings — no store resolves `..` or collapses `/` — so the worst a hostile id
    can do is create a deeper path INSIDE this call's prefix, which the erasure's prefix
    listing still reaches. It cannot escape the tenant or the call.
    """
    return f"{ENGINE_PAYLOAD_PREFIX}/{tenant_id}/{call_id}/{engine}-{execution_id}.json"


def payload_call_prefix(*, tenant_id: UUID, call_id: UUID) -> str:
    """Every archived payload for one call. Ends in `/` so the prefix stops at the
    path segment.

    Weaker than `delivery_body_subject_prefix`'s reason and deliberately said so: two
    call ids are uuids of the same length, so neither can be a strict prefix of the
    other and the slash separates no two calls that exist today. What it bounds is the
    SEGMENT — a future key layout that appends to the call component (`{call}-raw/`, a
    per-attempt suffix) is outside this prefix rather than silently inside it, so an
    erasure's reach cannot widen because a key changed shape."""
    return f"{ENGINE_PAYLOAD_PREFIX}/{tenant_id}/{call_id}/"


def _carries_auth(url: str, auth_hosts: frozenset[str]) -> bool:
    """May a request to `url` carry the source's credential? Only over https, and only to
    a host that is one of `auth_hosts` or a subdomain of one."""
    parsed = httpx.URL(url)
    if parsed.scheme != "https":
        return False
    host = parsed.host.lower().rstrip(".")
    return any(host == base or host.endswith(f".{base}") for base in auth_hosts)


#: Audio containers by their leading bytes, because a recording's container need not match
#: its extension or content type. An MP3 frame sync is 11 bits — `0xFF` then the top three
#: bits set — so `0xFF 0xE3` (MPEG-2.5 Layer III) is valid.
def sniff_audio_content_type(head: bytes) -> str:
    """The content type the stored object is served with, decided from its bytes.

    Unknown bytes keep `audio/wav`, the type every recording was stored with before.
    """
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if head[:3] == b"ID3":
        return "audio/mpeg"
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
        return "audio/mpeg"
    return "audio/wav"


class RecordingUnavailableError(Exception):
    """The source answered that there is NO recording to copy, and waiting will not change
    that: `not_recorded`, `gone` (deleted by the vendor's retention) or `host_refused` (an
    address outside the source's own hosts). Not an `arq.Retry`: the caller records the
    outcome and the rest of the post-call pipeline carries on."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class RecordingNotReadyError(StorageUnavailableError):
    """The source said the audio has not landed yet and when to ask again. A wait, not a
    failure: retried after that delay, and not alarmed."""


#: The wait taken from a source's "not ready yet" `Retry-After`, bounded so a malformed
#: header can neither hammer the source nor park the job past the pipeline's patience.
NOT_READY_MIN_DEFER_S = 15.0
NOT_READY_MAX_DEFER_S = 300.0


def _host_allowed(url: str, hosts: frozenset[str]) -> bool:
    """Exactly one of `hosts`, over https. No subdomain match: the source names its host."""
    parsed = httpx.URL(url)
    return parsed.scheme == "https" and parsed.host.lower().rstrip(".") in hosts


#: The most of an error answer parsed to find its `code`; an error envelope is a sentence.
_ERROR_BODY_MAX_BYTES = 4096


def _error_code(response: httpx.Response) -> str | None:
    """The `code` of a read `{error, code}` body, or None for any other body."""
    try:
        body = json.loads(response.content[:_ERROR_BODY_MAX_BYTES])
    except (httpx.ResponseNotRead, ValueError):
        return None
    code = body.get("code") if isinstance(body, dict) else None
    return code if isinstance(code, str) else None


def _apply_source_rules(response: httpx.Response, rules: RecordingFetchRules) -> None:
    """A source's own answers for "not yet", "none" and "deleted", and its audio type."""
    status = response.status_code
    if rules.not_ready_status is not None and status == rules.not_ready_status:
        retry_after = response.headers.get("retry-after")
        code = _error_code(response) if rules.misaddressed_codes else None
        if code in rules.misaddressed_codes:
            raise StorageUnavailableError(f"recording source refused: {code}")
        if retry_after is None:
            raise RecordingUnavailableError("not_recorded")
        try:
            wait = float(retry_after.strip())
        except ValueError:
            wait = RECORDING_RETRY_DEFER_S
        # `float` also accepts "nan", which the clamp below cannot bound (every comparison
        # with NaN is false) and which then fails converting to arq's millisecond defer.
        if math.isnan(wait):
            wait = RECORDING_RETRY_DEFER_S
        raise RecordingNotReadyError(
            "recording not ready yet",
            defer_s=min(max(wait, NOT_READY_MIN_DEFER_S), NOT_READY_MAX_DEFER_S),
        )
    if rules.gone_status is not None and status == rules.gone_status:
        raise RecordingUnavailableError("gone")
    if response.is_success:
        media_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if media_type not in rules.content_types:
            raise StorageUnavailableError(f"recording served as {media_type or 'nothing'}")


async def _recording_chunks(
    source_url: str,
    *,
    auth_headers: Mapping[str, str] | None = None,
    auth_hosts: frozenset[str] = frozenset(),
    rules: RecordingFetchRules | None = None,
) -> AsyncGenerator[bytes, None]:
    """The audio at `source_url` as it arrives, vetting every hop and refusing an oversized
    body.

    Split out of `copy_recording` so the deadline can wrap the WHOLE fetch — hops
    included — rather than each hop separately, which is a bound a redirect chain walks
    straight past.

    STREAMED RATHER THAN `.content`, and the cap is checked as the bytes arrive. Reading
    the whole body and measuring it afterwards is not a limit: the memory is already spent
    by the time the number is known, and the sender chooses the number. `Content-Length`
    is consulted first when it is present, so an honest oversized body costs one request
    and no bytes, but it is a HINT — a chunked response declares none and a hostile one
    can lie — so the running total is what actually enforces the cap.
    """
    async with egress_client(timeout=DOWNLOAD_TIMEOUT_S, follow_redirects=False) as client:
        url = source_url
        for _hop in range(RECORDING_REDIRECT_LIMIT + 1):
            vetted = await assert_public_http_url(url, field="recording_url")
            if rules is not None and not _host_allowed(vetted.url, rules.allowed_hosts):
                raise RecordingUnavailableError("host_refused")
            # Per hop: a carrier credential goes only to the carrier's own hosts, so a
            # redirect to a presigned link elsewhere is followed without it.
            headers = (
                dict(auth_headers)
                if auth_headers and _carries_auth(vetted.url, auth_hosts)
                else None
            )
            # `vetted.url`, not `url`: what was judged is what is requested.
            async with client.stream("GET", vetted.url, headers=headers) as response:
                if response.is_redirect and response.has_redirect_location:
                    url = str(response.next_request.url) if response.next_request else ""
                    continue
                if rules is not None:
                    if rules.misaddressed_codes and response.status_code == rules.not_ready_status:
                        # An error answer from the source's own host: its code is read.
                        await response.aread()
                    _apply_source_rules(response, rules)
                response.raise_for_status()
                declared = response.headers.get("content-length")
                if (
                    declared is not None
                    and declared.isdigit()
                    and int(declared) > MAX_RECORDING_BYTES
                ):
                    raise StorageUnavailableError(
                        f"recording declares {declared} bytes, over the {MAX_RECORDING_BYTES} cap"
                    )
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_RECORDING_BYTES:
                        raise StorageUnavailableError(
                            f"recording exceeded the {MAX_RECORDING_BYTES} byte cap"
                        )
                    yield chunk
                return
    raise StorageUnavailableError(f"recording fetch exceeded {RECORDING_REDIRECT_LIMIT} redirects")


async def _fetch_recording(url: str) -> bytes:
    """A short piece of audio, whole. A call's recording is never held whole: it is passed on
    in parts (`copy_recording`)."""
    async with aclosing(_recording_chunks(url)) as arriving:
        return b"".join([chunk async for chunk in arriving])


class _RecordingUpload:
    """Puts a recording in the store as it arrives, holding at most one part of it.

    An hour of audio is 115 MB, and several calls ending together would hold it for each of them
    in a worker of 1.5 GB whose `/tmp` is memory too. One that fits a single part is one plain
    PUT; a longer one is a multipart upload, which no reader sees until it is complete.

    Uploading does not eat the fetch's deadline: the clock of `fetching` stops while a part is
    sent, and what all parts may take together is `RECORDING_UPLOAD_DEADLINE_S`."""

    def __init__(self, key: str, fetching: asyncio.Timeout) -> None:
        self._where = {"Bucket": get_settings().object_store_bucket, "Key": key}
        self._fetching = fetching
        self._left_s = RECORDING_UPLOAD_DEADLINE_S
        self._held = bytearray()
        self._upload_id = ""
        self._parts: list[dict[str, Any]] = []
        self.size = 0

    async def _send[T](self, work: Callable[[], T]) -> T:
        loop = asyncio.get_running_loop()
        began, due = loop.time(), self._fetching.when()
        self._fetching.reschedule(None)
        try:
            return await _in_thread(work, deadline_s=self._left_s)
        finally:
            spent = loop.time() - began
            self._left_s -= spent
            if due is not None:
                self._fetching.reschedule(due + spent)

    def _how(self) -> dict[str, str]:
        # SSE at rest (TRD §2). The bucket also enforces it; belt and braces.
        return {
            "ContentType": sniff_audio_content_type(bytes(self._held[:16])),
            "ServerSideEncryption": "AES256",
        }

    async def add(self, chunk: bytes) -> None:
        self._held += chunk
        self.size += len(chunk)
        if len(self._held) >= RECORDING_PART_BYTES:
            await self._put_part()

    async def _put_part(self) -> None:
        if not self._upload_id:
            how = self._how()

            def _begin() -> str:
                return str(_client().create_multipart_upload(**self._where, **how)["UploadId"])

            self._upload_id = await self._send(_begin)
        body, self._held = bytes(self._held), bytearray()
        number = len(self._parts) + 1

        def _put() -> str:
            sent = _client().upload_part(
                **self._where, UploadId=self._upload_id, PartNumber=number, Body=body
            )
            return str(sent["ETag"])

        self._parts.append({"PartNumber": number, "ETag": await self._send(_put)})

    async def finish(self) -> None:
        if not self._upload_id:
            body, how = bytes(self._held), self._how()

            def _put() -> None:
                _client().put_object(**self._where, Body=body, **how)

            await self._send(_put)
            return
        if self._held:
            await self._put_part()

        def _complete() -> None:
            _client().complete_multipart_upload(
                **self._where, UploadId=self._upload_id, MultipartUpload={"Parts": self._parts}
            )

        await self._send(_complete)

    async def abandon(self) -> None:
        """Let go of the parts already sent. Best effort: the bucket drops an unfinished upload
        by itself after a week (`infra/README.md`), and nothing can read one meanwhile."""
        if not self._upload_id:
            return

        def _abort() -> None:
            _client().abort_multipart_upload(**self._where, UploadId=self._upload_id)

        try:
            await _in_thread(_abort, deadline_s=STORE_CONNECT_TIMEOUT_S)
        except (BotoCoreError, ClientError) as exc:
            log.warning("recording_upload_not_abandoned", extra={"error": type(exc).__name__})


async def copy_recording(
    *,
    source_url: str,
    tenant_id: UUID,
    call_id: UUID,
    leg: RecordingLeg = "call",
    auth_headers: Mapping[str, str] | None = None,
    auth_hosts: frozenset[str] = frozenset(),
    rules: RecordingFetchRules | None = None,
) -> str:
    """Stream the engine's recording into our bucket. Returns the object key.

    `leg` NAMES WHICH RECORDING OF THIS CALL, and it is a closed two-value type rather than
    a `key: str` parameter (D-533). A caller that could pass a key could pass any key, and
    the one invariant this function has always had — that the object it writes is at a
    location derived from (tenant, call) and from nothing a caller chose — is what D-148's
    whole argument rests on. Naming the LEG keeps the derivation here.

    THE URL IS THE VENDOR'S, AND IT IS VETTED LIKE ANY OTHER (D-129). `source_url` arrives
    on an engine payload or a poller snapshot, so it is not ours and not a tenant's — it
    is a third party's, which is the category this repo trusts least in every OTHER place
    it appears (hard rule 2 keeps vendor shapes out of typed columns for the same reason).
    This was the one outbound path in the tree still fetching an externally supplied
    address with no address check and `follow_redirects=True`, which is the whole SSRF
    shape: a compromised or merely wrong vendor response naming `169.254.169.254` — or
    redirecting to it — would have been fetched by a worker inside our network.

    EVERY HOP IS VETTED, NOT JUST THE FIRST. `follow_redirects=True` would have let httpx
    chase a `Location` nobody judged, which is exactly how the guard is beaten elsewhere
    and why `integrations.service.deliver` sets it False. So the redirects are followed by
    hand, bounded, with `assert_public_http_url` re-run on each hop. A presigned URL that
    redirects to a CDN still works; one that redirects inward does not.

    AND THE OTHER TWO THINGS A THIRD PARTY WAS CHOOSING FOR US: how many bytes we read and
    how long we read for. The hop bound exists because "an unbounded chain is a worker
    sitting in a redirect loop until its 60s timeout — a job slot held hostage by a third
    party", and that sentence was true of the body too: `.content` read whatever was sent
    into a worker's memory, and httpx's timeout is PER OPERATION, so a slow drip trips
    nothing. `MAX_RECORDING_BYTES` and `RECORDING_FETCH_DEADLINE_S` close both, and the
    deadline is the one that makes this stage's cost a number the pipeline's 300s
    `job_timeout` can be checked against.

    `EgressRefusedError` is a `ProblemError`, and this is a worker, so it is converted to
    `StorageUnavailableError` — the failure the pipeline already knows how to record
    against the call rather than a 422 nobody is listening for.

    `auth_headers` are for a source that is not a public link (`engine/recording_source`);
    they go only to hops `_carries_auth` admits.
    The key keeps its `.wav` suffix whatever the container, because the key is a pure
    function of (tenant, call) and every erasure and sweep derives it; the CONTENT TYPE is
    decided from the bytes (`sniff_audio_content_type`), which is what a player reads.

    `rules` are an engine's own source rules (`engine/recording_source.py`): every hop on
    its hosts, its audio type, its "not ready" answer as a deferred retry, and
    `RecordingUnavailableError` for "no recording" and "deleted", which no retry fixes.
    """
    key = (
        recording_key(tenant_id, call_id)
        if leg == "call"
        else transfer_recording_key(tenant_id, call_id)
    )
    upload: _RecordingUpload | None = None
    stored = False
    try:
        # ONE deadline over the whole fetch — hops, lookups and bytes. See
        # `RECORDING_FETCH_DEADLINE_S`: httpx's timeout is per operation, so without this
        # a sender that never stops sending, and never pauses long enough to trip a read
        # timeout, holds the job until arq cancels the entire pipeline.
        async with asyncio.timeout(RECORDING_FETCH_DEADLINE_S) as fetching:
            upload = _RecordingUpload(key, fetching)
            async with aclosing(
                _recording_chunks(
                    source_url, auth_headers=auth_headers, auth_hosts=auth_hosts, rules=rules
                )
            ) as arriving:
                async for chunk in arriving:
                    await upload.add(chunk)
            if upload.size < MIN_RECORDING_BYTES:
                # Raised as a storage failure so it takes the same retry ladder: a carrier
                # still writing the file answers better a minute later.
                raise StorageUnavailableError("recording body is empty")
            # A thread the deadline leaves running can only finish the same write to the same
            # key (a pure function of tenant and call), so the retry that follows is safe.
            await upload.finish()
        stored = True
    except TimeoutError as exc:
        raise StorageUnavailableError(
            f"recording fetch exceeded {RECORDING_FETCH_DEADLINE_S:.0f}s"
        ) from exc
    except EgressRefusedError as exc:
        # The vendor named somewhere we will not go. Not transient, and worth the id in
        # the log rather than the address (hard rule 6 permits neither a phone nor a
        # transcript here, and the address is the vendor's, not a subject's).
        log.error("recording_source_refused", extra={"call_id": str(call_id), "rule": exc.code})
        raise StorageUnavailableError(f"recording source refused: {exc.code}") from exc
    except httpx.HTTPError as exc:
        raise StorageUnavailableError(f"recording fetch failed: {type(exc).__name__}") from exc
    except StoreDeadlineError as exc:
        raise StorageUnavailableError(
            f"recording upload exceeded {RECORDING_UPLOAD_DEADLINE_S:.0f}s"
        ) from exc
    except (BotoCoreError, ClientError) as exc:
        raise StorageUnavailableError(f"recording upload failed: {type(exc).__name__}") from exc
    finally:
        if upload is not None and not stored:
            await upload.abandon()
    # Key only — never the URL, and never the phone number in the log line. `leg` is ours
    # and names which of a call's two recordings this was, so an operator reading the log
    # of an escalated call can tell one fetch from the other.
    log.info("recording_stored", extra={"call_id": str(call_id), "bytes": upload.size, "leg": leg})
    return key


async def archive_payload(
    *, tenant_id: UUID, call_id: UUID, engine: str, execution_id: str, document: bytes
) -> str | None:
    """Best-effort archive of the raw vendor payload. Returns the key, or None.

    Best-effort on purpose: this is a debugging aid. Failing a call's pipeline because
    a debug artifact could not be written would be the tail wagging the dog.

    **`document` IS BYTES, NOT A DICT, AND THAT IS HARD RULE 2 RATHER THAN A CONVENIENCE.**
    The only caller is `apps/workers/pipeline`, which may not see a vendor field name; a
    `dict[str, Any]` parameter would put the vendor's keys in a worker's hands and
    `payload["telephony_data"]` needs no import for anyone to write. The adapter seals the
    document (`apps.api.engine.document.engine_document`, which also bounds its size) and
    what crosses is bytes this function does nothing to but store. That also removes the
    serializer from here, where it had no business deciding what a vendor payload is.

    **AWAITED, because boto3 blocks and this runs in an async worker.** The ARQ worker is
    one event loop running many jobs; a synchronous `put_object` stalls every other job for
    the round trip. `asyncio.to_thread` covers the client construction too — `_client()`
    builds a botocore session, which reads config files. (The rest of this module is still
    called synchronously from async code, which is the same defect at older call sites; it
    is not fixed here because moving them is a change to `retention`, `outbound_webhooks`
    and two route modules at once. What is not shipped here is a NEW instance of it.)

    THE TENANT AND CALL ARE REQUIRED ARGUMENTS, and that is a deliberate constraint on
    whoever wires the first caller. The payload is personal data (D-126); an archive
    written where the call is not yet known would be an object no erasure can reach, and
    a defaulted or optional id is exactly how that happens. `calls.engine_payload_ref` —
    the column this key is stored in — says the same thing in the schema: the writer is
    the post-call pipeline, where the call row exists, not the webhook ack path, which is
    untenanted by design (hard rule 3).

    **THE WRITE ORDER IS PART OF THE CONTRACT, and it is the opposite of
    `store_delivery_body`'s.** Commit `calls.engine_payload_ref = payload_key(...)` FIRST,
    then call this. The reference is what tells `retention._erase_engine_payloads` there
    is anything under this call's prefix worth a listing, so:

      * reference committed, PUT never happened → the erasure lists a prefix and deletes
        nothing. Harmless: deleting an absent key is a no-op, and a debug reference that
        resolves to nothing is the same "gone" answer `read_delivery_body` already
        establishes as a real one rather than an error.
      * object PUT, reference never committed → an object holding a caller's number and
        transcript that the erasure has no reason to look for. That is the D-126 defect
        reintroduced one crash at a time.

    A delivered body can be written object-first because its key names the SUBJECT, so a
    listing finds it with no help from the database. This key names the call, and the
    erasure reaches calls, not archives — so here the reference is the index and it is
    written first.
    """
    key = payload_key(
        tenant_id=tenant_id, call_id=call_id, engine=engine, execution_id=execution_id
    )

    def _put() -> None:
        _client().put_object(
            Bucket=get_settings().object_store_bucket,
            Key=key,
            Body=document,
            ContentType="application/json",
            ServerSideEncryption="AES256",
        )

    try:
        await _in_thread(_put, deadline_s=STORE_CALL_DEADLINE_S)
    except (BotoCoreError, ClientError):
        # Ids, an engine name and nothing else. Never one byte of the document — the thing
        # that could not be written is a phone number and a transcript (hard rule 6).
        log.warning("payload_archive_failed", extra={"engine": engine, "call_id": str(call_id)})
        return None
    return key


# --- delivered webhook bodies (D-23) ------------------------------------------
#
# WHAT THIS STORE IS, SAID PLAINLY: a copy of the CRM payload we POSTed to a client's
# own endpoint — the lead's name, their (usually masked) number and every extracted
# field. It exists because `webhook_deliveries` could previously prove only that a POST
# happened, so "you sent us the wrong lead" and "the field is empty in our CRM" were
# both unanswerable. Retaining it is therefore a deliberate act that ADDS a personal-data
# store, and three properties are what make it defensible rather than a liability:
#
#   * it is ERASABLE BY SUBJECT — the key names whose data it is, so the DPDP worker can
#     find every object for one person without a second index to keep in step;
#   * it EXPIRES on the tenant's own `retention_policies` row (`lead` category, the same
#     clock as `call_extractions.data`, which is the same class of thing);
#   * it is BOUNDED — `MAX_RETAINED_BODY_BYTES` per delivery, truncation declared inside
#     the object rather than guessed at by whoever reads it.
#
# NOT stored, ever: the endpoint URL (clients do put tokens in webhook query strings),
# the signing secret, the signature header. The forensic question is what we SENT, and
# none of those are part of it.


KB_UPLOAD_PREFIX = "kb-uploads"


def kb_object_key(*, tenant_id: UUID, upload_id: UUID, slot: str, suffix: str) -> str:
    """`kb-uploads/{tenant}/{upload}/{slot}.{suffix}` — the client's document, by tenant.

    THE TENANT AND THE UPLOAD ARE LOAD-BEARING, for `payload_key`'s reason exactly: an
    uploaded price list is the client's own business data and may carry their customers'
    names, so an enumeration must be possible, and an enumeration can only work from a key
    that names its subject.

    Two readers enumerate it: `kb/uploads.py::remove_upload` (one upload, through
    `kb_upload_prefix`) and `workers/retention.py::execute_tenant_erasure` (the whole
    account, through `kb_tenant_prefix`). The per-subject DPDP erasure does not, because
    a subject is a phone number and nothing in this key names one.

    `slot` is `original` or `document` — the two artefacts of one upload (what the client
    sent, and what the engine was handed; the same object twice when the client sent a
    PDF). Two slots under ONE prefix rather than two prefixes, so deleting an upload is one
    prefix listing and cannot leave the other half behind.

    NEITHER SEGMENT IS CALLER-CONTROLLED. `suffix` is chosen from our own extension map and
    the client's filename never reaches the key — it is stored in a column, where a
    hostile one is a string rather than a path. That is stricter than `payload_key`, which
    can afford a vendor-controlled last segment because it is still inside the call's
    prefix; here the file NAME is attacker-chosen in a way an execution id is not.
    """
    return f"{KB_UPLOAD_PREFIX}/{tenant_id}/{upload_id}/{slot}.{suffix}"


def kb_upload_prefix(*, tenant_id: UUID, upload_id: UUID) -> str:
    """Every object of one upload. Ends in `/` so the prefix stops at the path segment."""
    return f"{KB_UPLOAD_PREFIX}/{tenant_id}/{upload_id}/"


def kb_tenant_prefix(*, tenant_id: UUID) -> str:
    """Every uploaded document of ONE ACCOUNT, across every upload of it.

    The account-level prefix, which is what an offboarding needs and what nothing had.
    Deliberately ONE list rather than one per `kb_uploads` row: iterating rows reaches only
    objects a row points at, and the residue `kb/uploads.py` documents — an object stored
    before a transaction that then rolled back — is by definition the one with no row. The
    key layout is what makes a single list correct here, and `tenant_id` is a uuid so it
    cannot widen the prefix past the segment.
    """
    return f"{KB_UPLOAD_PREFIX}/{tenant_id}/"


async def store_kb_object(*, key: str, data: bytes, content_type: str) -> str:
    """Put one uploaded document. RAISES when the store refuses, and that is the
    difference from `store_delivery_body`.

    A delivery body is a copy of something that already happened, so losing it is a
    degraded audit trail. This IS the artefact: if it is not stored, there is nothing to
    convert, nothing to hand the engine and nothing for a reviewer to read, and answering
    201 to the client would promise a document we do not have. So the failure is loud and
    the request fails — `StorageUnavailableError` is an `arq.Retry`, so the same call from
    a worker retries instead.

    AWAITED off the loop for `store_delivery_body`'s reason: boto3 blocks, and one of the
    two callers is an API request handler, where a synchronous round trip freezes every
    tenant's request rather than only this one.
    """

    # The key's TENANT and UPLOAD segments are ids; the filename is not in the key and
    # not in the log line this raises through (hard rule 6).
    return await _put_document(
        key=key,
        data=data,
        content_type=content_type,
        log_event="kb_object_store_failed",
        refusal="Object storage refused the knowledge upload",
    )


async def _put_document(
    *, key: str, data: bytes, content_type: str, log_event: str, refusal: str
) -> str:
    """One encrypted PUT of a document somebody uploaded, awaited off the loop.

    Shared by every "these bytes ARE the artefact" caller — a knowledge upload, a carrier
    compliance document — rather than copied per caller: the encryption, the thread
    handoff and the refuse-loudly contract are the same three decisions each time, and a
    second copy is where one of them silently stops being made. What differs is only what
    an operator should read when it fails, so that is what the caller passes.

    Never logs the key: it names a tenant's document (hard rule 6 keeps ids, not content,
    and a filename is content).
    """

    def _put() -> None:
        _client().put_object(
            Bucket=get_settings().object_store_bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            ServerSideEncryption="AES256",
        )

    try:
        await _in_thread(_put, deadline_s=STORE_CALL_DEADLINE_S)
    except (BotoCoreError, ClientError) as exc:
        log.warning(log_event, extra={"bytes": len(data), "error": type(exc).__name__})
        raise StorageUnavailableError(refusal) from exc
    return key


async def read_kb_object(key: str) -> bytes | None:
    """The stored bytes, or None when the object is GONE.

    Gone and unreachable are different answers and this keeps them apart, exactly as
    `read_delivery_body` does: `None` means the object is not there (expired, erased,
    never written), and `StorageUnavailableError` means we could not look. A publisher that
    merged them would upload nothing to the engine and report success.
    """

    def _get() -> bytes:
        response = _client().get_object(Bucket=get_settings().object_store_bucket, Key=key)
        body: bytes = response["Body"].read()
        return body

    try:
        return await _in_thread(_get, deadline_s=STORE_CALL_DEADLINE_S)
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in ("NoSuchKey", "404", "NotFound"):
            return None
        log.warning("kb_object_read_failed", extra={"reason": code or type(exc).__name__})
        raise StorageUnavailableError("Object storage is unavailable") from exc
    except BotoCoreError as exc:
        log.warning("kb_object_read_failed", extra={"error": type(exc).__name__})
        raise StorageUnavailableError("Object storage is unavailable") from exc


async def read_engine_payload(key: str) -> bytes | None:
    """An archived engine document (`archive_payload`), or None when it is GONE.

    `read_kb_object`'s contract on the other prefix. Its one reader rebuilds a snapshot for
    a call the engine will not serve by id (`engine_delivery.post_call_truth`), where the
    archived signed delivery is the only record left.
    """
    if not key.startswith(f"{ENGINE_PAYLOAD_PREFIX}/"):
        raise ValueError("not an engine payload key")
    try:
        return await read_kb_object(key)
    except StorageUnavailableError:
        log.warning("engine_payload_read_failed", extra={"prefix": ENGINE_PAYLOAD_PREFIX})
        raise


# --- voice previews (D-687) ----------------------------------------------------

#: Where a hosted voice's preview clip lives: one object per catalogue voice, served by our
#: own authenticated route so a vendor link never reaches a browser. Platform-scoped, like
#: the catalogue row it belongs to: a voice sample is not a data principal's data.
VOICE_PREVIEW_PREFIX = "voice-previews"

#: A preview is a short clip; a clone's source recording is at most 10 MB by the vendor's own
#: rule, so a preview larger than that is not a preview.
MAX_VOICE_PREVIEW_BYTES = 10 * 1024 * 1024


def voice_preview_key(voice_id: str) -> str:
    """The object key for one catalogue voice's preview. A digest of the id, because a
    voice id is partly a vendor's alphabet and a key segment should not have to trust it."""
    return f"{VOICE_PREVIEW_PREFIX}/{hashlib.sha256(voice_id.encode()).hexdigest()}"


async def fetch_voice_preview(url: str) -> bytes:
    """The clip at a vendor's short-lived preview link, through the same vetted, streamed,
    capped fetch a recording copy uses. The host is the vendor's to choose and is not
    documented, so no host allow-list applies; `egress_client` still refuses a private one.
    Under the same overall deadline as a recording copy, for the same reason: httpx's
    timeouts are per operation and a sender that drips never trips one."""
    try:
        async with asyncio.timeout(RECORDING_FETCH_DEADLINE_S):
            data = await _fetch_recording(url)
    except TimeoutError as exc:
        raise RecordingUnavailableError("preview_unusable") from exc
    if not data or len(data) > MAX_VOICE_PREVIEW_BYTES:
        raise RecordingUnavailableError("preview_unusable")
    return data


async def store_voice_preview(*, key: str, data: bytes, content_type: str) -> str:
    """Put one preview clip. Raises when the store refuses: the catalogue row must not claim
    a preview we do not hold."""
    return await _put_document(
        key=key,
        data=data,
        content_type=content_type,
        log_event="voice_preview_store_failed",
        refusal="Object storage refused the voice preview",
    )


async def read_voice_preview(key: str) -> bytes | None:
    """A stored preview clip, or None when it is gone (`read_kb_object`'s contract)."""
    if not key.startswith(f"{VOICE_PREVIEW_PREFIX}/"):
        raise ValueError("not a voice preview key")
    return await read_kb_object(key)


#: The signed consent of a person whose voice was cloned (D-721), one object per voice, sealed
#: under the platform key (`agents/voice_consent.py`): it names a real person.
VOICE_CONSENT_PREFIX = "voice-consents"


def voice_consent_key(voice_id: str) -> str:
    return f"{VOICE_CONSENT_PREFIX}/{hashlib.sha256(voice_id.encode()).hexdigest()}"


async def store_voice_consent(*, key: str, data: bytes) -> str:
    """Put one sealed consent document. Raises when the store refuses."""
    return await _put_document(
        key=key,
        data=data,
        content_type="application/octet-stream",
        log_event="voice_consent_store_failed",
        refusal="Object storage refused the consent document",
    )


async def read_voice_consent(key: str) -> bytes | None:
    """A sealed consent document, or None when it is gone."""
    if not key.startswith(f"{VOICE_CONSENT_PREFIX}/"):
        raise ValueError("not a voice consent key")
    return await read_kb_object(key)


# --- carrier compliance documents (reseller stage; evidence doc §5.2) ---------

#: Where a tenant's carrier compliance paperwork was filed while we ran our own carrier
#: (before D-763). Nothing writes here any more; the account closure still sweeps what an
#: account left (`retention.py`, `carrier_tenant_prefix`). A DPDP subject erasure does not
#: reach it: these are the business's own registration documents, not a data principal's.
CARRIER_DOCUMENT_PREFIX = "carrier-compliance"


def carrier_tenant_prefix(*, tenant_id: UUID) -> str:
    """Every carrier compliance document of ONE ACCOUNT, across every application.

    What an account closure sweeps.
    """
    return f"{CARRIER_DOCUMENT_PREFIX}/{tenant_id}/"


KYC_DOCUMENT_PREFIX = "kyc-documents"


def kyc_document_key(*, tenant_id: UUID, document_id: UUID, suffix: str) -> str:
    """`kyc-documents/{tenant}/{document}.{suffix}` (D-692).

    One object per upload, keyed by the `kyc_documents` row id, so a replacement never
    overwrites the file an admin reviewed. Neither segment is caller-controlled: `suffix`
    comes from `compliance.kyc_documents`' own type map and the client's filename lives in
    a column.
    """
    return f"{KYC_DOCUMENT_PREFIX}/{tenant_id}/{document_id}.{suffix}"


def kyc_tenant_prefix(*, tenant_id: UUID) -> str:
    """Every KYC document of one account — what an account closure sweeps."""
    return f"{KYC_DOCUMENT_PREFIX}/{tenant_id}/"


async def store_kyc_document(*, key: str, data: bytes, content_type: str) -> str:
    """Put one KYC document. RAISES when the store refuses, for `store_carrier_document`'s
    reason: answering 201 without the bytes would tell the client their paperwork is with
    us when it is not."""
    return await _put_document(
        key=key,
        data=data,
        content_type=content_type,
        log_event="kyc_document_store_failed",
        refusal="Object storage refused the verification document",
    )


DELIVERY_BODY_PREFIX = "webhook-bodies"

# Per delivery. A lead payload is a few hundred bytes; 64 KiB is room for an unusually
# large extraction schema and still small enough that a client with a busy integration
# cannot turn this into a storage bill nobody noticed. Bodies above it are stored
# TRUNCATED and say so — a silent prefix would be a forensic record that lies.
MAX_RETAINED_BODY_BYTES = 64 * 1024

# S3's DeleteObjects caps one request at 1000 keys (AWS S3 API reference, DeleteObjects).
_DELETE_BATCH = 1000


def delivery_body_key(
    *, tenant_id: UUID, subject_type: str, subject_id: str, delivery_id: UUID
) -> str:
    """`webhook-bodies/{tenant}/{subject}/{delivery}.json`.

    THE SUBJECT SEGMENT IS LOAD-BEARING, and it is why this key is not shaped like
    `recording_key`'s date prefix. A DPDP erasure arrives naming a PERSON, not a date,
    and an object nobody can enumerate for that person is a breach waiting for its first
    request. Putting the subject in the key makes the object store itself the index the
    erasure walks (`keys_under`), so an object written by a worker that then
    crashed before recording the reference is still reachable — a DB-side index would
    have missed exactly those.

    The tenant segment is first for the reason `recording_key`'s is: a prefix is what a
    bucket policy can be scoped by, and a cross-tenant read is visible in the key.
    """
    return f"{DELIVERY_BODY_PREFIX}/{tenant_id}/{subject_type}-{subject_id}/{delivery_id}.json"


def delivery_body_subject_prefix(*, tenant_id: UUID, subject_type: str, subject_id: str) -> str:
    """Everything stored for one subject in one tenant. Ends in `/` deliberately: without
    it `lead-<uuid>` would also prefix-match a longer id that starts with the same bytes.
    """
    return f"{DELIVERY_BODY_PREFIX}/{tenant_id}/{subject_type}-{subject_id}/"


def build_delivery_body_document(
    *,
    delivery_id: UUID,
    endpoint_id: UUID,
    event: str,
    subject_type: str,
    subject_id: str,
    body: str,
) -> tuple[bytes, int, bool]:
    """The object we store, as `(bytes, original_bytes, truncated)`.

    Truncation is applied to the ENCODED bytes, because the cap is about storage and
    slicing a str would cap characters instead — 64k Telugu characters is 192 KiB. The
    partial character at the cut is DROPPED (`errors="ignore"`) rather than replaced:
    `errors="replace"` would put a U+FFFD in the record, which is a character we invented,
    is not what we sent, and is three bytes wide — so the "truncated" copy would come back
    slightly LARGER than the cap it was truncated to.

    The stored document stays valid JSON either way — the delivered body rides inside it
    as a STRING, so a truncated payload cannot make the record itself unparseable.
    """
    encoded = body.encode()
    original_bytes = len(encoded)
    truncated = original_bytes > MAX_RETAINED_BODY_BYTES
    kept = encoded[:MAX_RETAINED_BODY_BYTES].decode(errors="ignore") if truncated else body
    document = {
        "delivery_id": str(delivery_id),
        "endpoint_id": str(endpoint_id),
        "event": event,
        "subject_type": subject_type,
        "subject_id": subject_id,
        "stored_at": datetime.now(UTC).isoformat(),
        "content_type": "application/json",
        "original_bytes": original_bytes,
        # Declared, not inferred. A reader comparing `len(body)` against a constant would
        # be reading OUR cap at the time they read, not the cap that applied when the
        # object was written.
        "truncated": truncated,
        "body": kept,
    }
    return json.dumps(document, separators=(",", ":")).encode(), original_bytes, truncated


async def store_delivery_body(
    *,
    key: str,
    delivery_id: UUID,
    endpoint_id: UUID,
    event: str,
    subject_type: str,
    subject_id: str,
    body: str,
) -> str | None:
    """Best-effort. Returns the key, or None when the store refused.

    BEST-EFFORT IS THE WHOLE POINT: the delivery job exists to deliver, and a client's
    lead must reach their CRM whether or not we managed to keep a copy of it. So this
    never raises and never retries — the caller records the delivery either way, and the
    missing reference is made visible by the caller's alert rather than by a failed job.

    AWAITED for `archive_payload`'s reason, which was always true here too: boto3 blocks,
    the only caller is an arq job, and one event loop runs every job in the worker. The
    document-building above stays on the loop because it is pure CPU on bytes we already
    hold; only the round trip moves.
    """
    document, original_bytes, truncated = build_delivery_body_document(
        delivery_id=delivery_id,
        endpoint_id=endpoint_id,
        event=event,
        subject_type=subject_type,
        subject_id=subject_id,
        body=body,
    )

    def _put() -> None:
        _client().put_object(
            Bucket=get_settings().object_store_bucket,
            Key=key,
            Body=document,
            ContentType="application/json",
            ServerSideEncryption="AES256",
        )

    try:
        await _in_thread(_put, deadline_s=STORE_CALL_DEADLINE_S)
    except (BotoCoreError, ClientError) as exc:
        # Ids, byte counts and an exception TYPE. Never the key's subject segment as a
        # separate field and never one byte of the body (hard rule 6).
        log.warning(
            "delivery_body_store_failed",
            extra={
                "delivery_id": str(delivery_id),
                "bytes": original_bytes,
                "error": type(exc).__name__,
            },
        )
        return None
    log.info(
        "delivery_body_stored",
        extra={"delivery_id": str(delivery_id), "bytes": original_bytes, "truncated": truncated},
    )
    return key


async def read_delivery_body(key: str) -> dict[str, Any] | None:
    """The stored document, or None when the object is GONE.

    Gone and unreachable are DIFFERENT answers to "what did we send?" and this function
    refuses to merge them: an erased or expired body is a fact about our retention, a
    storage outage is a fact about today. `None` is the first; `StorageUnavailableError`
    is the second, and every caller has to say which it is telling the reader.

    **THIS ONE IS AN API REQUEST HANDLER, WHICH MAKES IT THE WORST OF THE SET.** The other
    blocking callers were arq jobs stalling their sibling jobs; this is read by
    `integrations/routes.py`, so a synchronous `get_object` froze the entire API event
    loop — every tenant's request, not just this one — for the length of one object-store
    round trip. The read of `response["Body"]` moves into the thread with it: that is a
    streaming handle, so calling `.read()` back on the loop would have moved the socket
    traffic and left only the request behind.
    """

    def _get() -> bytes:
        response = _client().get_object(Bucket=get_settings().object_store_bucket, Key=key)
        return bytes(response["Body"].read())

    try:
        raw = await _in_thread(_get, deadline_s=STORE_CALL_DEADLINE_S)
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        # `NoSuchKey` is S3's; MinIO answers the same, and a 404 status covers a store
        # that names it differently.
        if code in ("NoSuchKey", "404", "NotFound"):
            return None
        raise StorageUnavailableError(
            f"delivery body read failed: {code or 'ClientError'}"
        ) from exc
    except BotoCoreError as exc:
        raise StorageUnavailableError(f"delivery body read failed: {type(exc).__name__}") from exc
    try:
        document = json.loads(raw)
    except ValueError:
        # Something is in our bucket under our key that we did not write. Not a body we
        # can show anyone, and not an outage either.
        log.warning("delivery_body_unreadable")
        return None
    return document if isinstance(document, dict) else None


@dataclass(frozen=True, slots=True)
class StoredObject:
    """One object as the store reports it: its key and when the store says it was written.

    `last_modified` is the STORE's clock, not ours: the age of an immutable object, never an
    instant to compare against a database timestamp.

    `None` is possible and is NOT read as "new": a store that gives no timestamp is a
    store we cannot age an object against, and every caller must fail closed on it
    (`kb/orphans._too_new` takes the same position for the same reason).
    """

    key: str
    last_modified: datetime | None


async def objects_under(prefix: str) -> list[StoredObject]:
    """Every object under one prefix, with its store-reported write time.

    THE ONE LISTING IN THIS MODULE. `keys_under` below is a projection of this, not a
    second implementation: two paginators would be two failure contracts for one question.

    RAISES on failure, deliberately. The DPDP erasure calls this (through `keys_under`),
    and an erasure that treats "the store did not answer" as "there was nothing there"
    writes a certificate claiming a deletion it did not perform. Loud and retried beats
    quiet and false.

    Not delivery-body-specific — the archived engine payloads (D-126) are enumerated by
    their own `{tenant}/{call}` prefix through here too, exactly as `delete_objects` is
    already shared by every store in this module.

    THE WHOLE PAGINATION RUNS IN ONE THREAD HOP, not one hop per page. `paginate` returns
    a lazy iterator that issues a request per `next()`, so awaiting page by page would put
    a thread handoff behind every step of the loop and multiply them by the page count for
    no benefit — an erasure listing a tenant's prefix wants one answer, not a hundred
    yields.
    """

    def _list() -> list[StoredObject]:
        found: list[StoredObject] = []
        paginator = _client().get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=get_settings().object_store_bucket, Prefix=prefix):
            for item in page.get("Contents", []):
                stamp = item.get("LastModified")
                found.append(
                    StoredObject(
                        key=str(item["Key"]),
                        # botocore returns an aware datetime; anything else is a stub or a
                        # store that omitted the field, and both mean "age unknown".
                        last_modified=stamp if isinstance(stamp, datetime) else None,
                    )
                )
        return found

    try:
        return await _in_thread(_list, deadline_s=STORE_BULK_DEADLINE_S)
    except (BotoCoreError, ClientError) as exc:
        raise StorageUnavailableError(f"object list failed: {type(exc).__name__}") from exc


async def keys_under(prefix: str) -> list[str]:
    """Every object key under one prefix. RAISES on failure — `objects_under`'s contract.

    Kept as its own name because every erasure caller asks only "which keys", and making
    each of them drop a field it does not use would put the projection in five places
    instead of one.
    """
    return [obj.key for obj in await objects_under(prefix)]


async def delete_objects(keys: Sequence[str]) -> int:
    """Delete objects by key; returns how many were asked for. RAISES on failure.

    Raising rather than reporting a partial success is what lets every caller be correct
    with one implementation: the erasure must retry rather than certify, and the retention
    sweep must leave the reference (`payload_ref`, `recording_url`) pointing at an object
    it failed to delete — a cleared reference to a surviving object is an orphan nothing
    can ever reach again.

    Not delivery-body-specific and its messages no longer say so: recordings and the
    scheduled destructions of `recording_erasure_holds` come through here too.

    ALL CHUNKS IN ONE THREAD HOP, and the partial-failure contract is why that is safe to
    do rather than merely cheaper. `StorageUnavailableError` mid-way already means "some
    of these may be gone and some may not, retry the whole list" — every caller is written
    to re-drive rather than reconcile — so a batch that raises on chunk three behaves
    identically whether the earlier chunks ran on this thread or that one.
    """
    if not keys:
        return 0
    bucket = get_settings().object_store_bucket

    def _delete() -> None:
        client = _client()
        for chunk in _chunks(keys, _DELETE_BATCH):
            response = client.delete_objects(
                Bucket=bucket, Delete={"Objects": [{"Key": key} for key in chunk], "Quiet": True}
            )
            errors = response.get("Errors") or []
            if errors:
                # Keys are not logged: a delivery-body key contains the subject's row id,
                # and a recording key names one of the client's calls (hard rule 6).
                raise StorageUnavailableError(f"object delete refused {len(errors)} key(s)")

    try:
        await _in_thread(_delete, deadline_s=STORE_BULK_DEADLINE_S)
    except (BotoCoreError, ClientError) as exc:
        raise StorageUnavailableError(f"object delete failed: {type(exc).__name__}") from exc
    return len(keys)


#: The error codes a HEAD answers for an object that is not there. A HEAD has no body, so
#: botocore reports the bare HTTP status as the code; `NoSuchKey` is the GET-shaped name
#: some S3-compatible stores send anyway.
_ABSENT_CODES = frozenset({"404", "NoSuchKey", "NotFound"})


async def object_exists(key: str) -> bool:
    """Whether one object is in the bucket, by a HEAD. RAISES when the store did not answer.

    "Not there" and "could not ask" are kept apart because the caller destroys the only
    other copy on a True: the carrier's recording is deleted only after ours is seen, so an
    outage must never read as either answer.
    """
    bucket = get_settings().object_store_bucket

    def _head() -> bool:
        try:
            _client().head_object(Bucket=bucket, Key=key)
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code")) in _ABSENT_CODES:
                return False
            raise
        return True

    try:
        return await _in_thread(_head, deadline_s=STORE_CALL_DEADLINE_S)
    except (BotoCoreError, ClientError) as exc:
        raise StorageUnavailableError(f"object head failed: {type(exc).__name__}") from exc


async def seen_recording(key: str) -> str:
    """The key of a recording that was put in our own store, once a HEAD shows sound in it.
    RAISES as a failed copy does, so a missing one is retried and alarmed on like any other."""
    bucket = get_settings().object_store_bucket

    def _size() -> int:
        return int(_client().head_object(Bucket=bucket, Key=key)["ContentLength"])

    try:
        size = await _in_thread(_size, deadline_s=STORE_CALL_DEADLINE_S)
    except (BotoCoreError, ClientError) as exc:
        raise StorageUnavailableError(f"recording head failed: {type(exc).__name__}") from exc
    if size < MIN_RECORDING_BYTES:
        raise StorageUnavailableError("recording body is empty")
    return key


def _chunks(keys: Sequence[str], size: int) -> Iterable[Sequence[str]]:
    for start in range(0, len(keys), size):
        yield keys[start : start + size]


def presigned_url(
    key: str, *, ttl_s: int = PRESIGN_TTL_S, disposition: str = "attachment"
) -> str | None:
    """A short-lived read URL for one object, or None.

    ⚠ **IT SIGNS `Content-Disposition: attachment`, AND THAT IS A SECURITY CONTROL RATHER
    THAN A CONVENIENCE.** Every object behind this function is bytes SOMEBODY ELSE
    supplied — a knowledge-base upload from a client, a call recording of a caller's
    voice, an integration's delivery body — and an object store replays the
    `Content-Type` it was stored with. So a presigned GET renders attacker-chosen bytes
    in the reader's browser, and the reader is usually the person our own console told to
    click the link. The September 2026 audit found the upload path storing the type the
    UPLOADER chose (fixed at `kb/uploads.stored_content_type`, by deriving it from the
    accepted extension); this is the second lock on that door, and it lives HERE rather
    than at that one call site because all three callers have the same exposure —
    `crm/routes.py:226`, `kb/uploads.py:678`, `integrations/service.py:878`.

    `attachment` makes the browser SAVE rather than render, so a `text/html` object that
    slipped past every type check still cannot execute. It is signed INTO the URL as a
    query parameter, so it is covered by the signature and cannot be stripped from a link
    we handed out — `tests/presigned_disposition_test.py` asserts exactly that by signing
    the same key with and without it and requiring the signatures to differ.

    ⚠ **`disposition` IS A PARAMETER BECAUSE ONE CALLER PLAYS THE OBJECT RATHER THAN
    HANDING IT OVER.** `components/callAudioPlayer.tsx` feeds a recording's presigned URL
    to an `<audio src>`. Whether a browser honours `Content-Disposition` on a MEDIA
    SUBRESOURCE is a claim about four browsers that this repository cannot test — MinIO is
    not running here and the specifications are egress-blocked — so it is **UNVERIFIED**,
    and a control whose safety rests on an unverified browser behaviour is the wrong shape
    when the failure is "no client can play any recording". The default stays `attachment`,
    so a new caller is safe without thinking; the audio player asks for `inline`
    EXPLICITLY, which makes the exception visible at the one place it applies instead of
    silently weakening it for everything.

    That exception is narrow on its own merits rather than by assertion: a recording is
    audio WE wrote from the vendor's bytes under a key we minted, and its content type is
    ours. The dangerous object is the one a CLIENT uploaded, and that one is never played —
    it is downloaded, at the default.

    REJECTED: relying on the CSP. A presigned URL points at the OBJECT STORE's origin,
    not ours, so our `Content-Security-Policy` header is not in that response's path at
    all and could never have covered this.

    SYNCHRONOUS, alone in this module, and that is now defensible rather than an
    oversight: with the client cached, signing is a local HMAC over a canonical request —
    0.17ms, measured, no socket — so moving it to a thread would cost a handoff to save
    nothing. It was NOT defensible while `_client()` rebuilt the session per call, which
    is the other half of what that cache bought.
    """
    settings = get_settings()
    try:
        url = _client().generate_presigned_url(
            "get_object",
            Params={
                "Bucket": settings.object_store_bucket,
                "Key": key,
                "ResponseContentDisposition": disposition,
            },
            ExpiresIn=ttl_s,
        )
    except (BotoCoreError, ClientError) as exc:
        # The TYPE, because the commonest cause of this is `NoCredentialsError` on a host
        # whose environment never received `AWS_ACCESS_KEY_ID` — and a bare
        # "presign_failed" sent an operator looking at the bucket, the key and the object
        # lifecycle before the credential. Never the key: it names one of the client's
        # calls (hard rule 6). `/healthz/ready` reports the same condition by name before
        # a request ever gets here.
        log.warning("presign_failed", extra={"error": type(exc).__name__})
        return None
    return str(url)


async def presigned_put_url(key: str, *, ttl_s: int) -> str | None:
    """A link that writes ONE object, or None. For our own call loop to put a call's recording
    at `recording_key` without holding a storage credential (D-1097): the link names one call
    and dies on its own."""

    def _sign() -> str:
        return str(
            _client().generate_presigned_url(
                "put_object",
                Params={"Bucket": get_settings().object_store_bucket, "Key": key},
                ExpiresIn=ttl_s,
            )
        )

    try:
        return await asyncio.to_thread(_sign)
    except (BotoCoreError, ClientError) as exc:
        log.warning("presign_failed", extra={"error": type(exc).__name__})
        return None


# --- files a person hands Pip (D-781) ---------------------------------------------------
#
# A BUCKET OF THEIR OWN, ON A CREDENTIAL OF THEIR OWN. The API streams an upload into the
# store and back out to its owner; the browser never talks to the store. The credential is
# a dedicated R2 API token scoped to the uploads bucket alone, with object read and write
# (`runbooks/pip-uploads.md`), so a leak of it reaches Pip's uploads and no recording,
# transcript or document. Every helper below uses that client and that bucket; nothing
# here touches `_client()`.
#
# Nothing here parses, decodes or re-encodes an upload: bytes are counted, buffered for
# one multipart part at most, and sent on. No helper writes to local disk.

COPILOT_UPLOAD_PREFIX = "copilot-uploads"

_upload_client_lock = threading.Lock()
_cached_upload_client: tuple[str, Any] | None = None


class UploadsNotConfiguredError(Exception):
    """No uploads bucket or no dedicated credential: uploads are refused, never routed to
    the main bucket on the main credential."""


def uploads_configured() -> bool:
    settings = get_settings()
    return bool(
        settings.copilot_upload_bucket
        and settings.copilot_upload_access_key_id
        and settings.copilot_upload_secret_access_key
    )


def _upload_client() -> tuple[Any, str]:
    """The uploads client and bucket. RAISES `UploadsNotConfiguredError` when the bucket or
    its dedicated credential is missing. Cached on a digest of its inputs, `_client()`'s
    reasoning."""
    settings = get_settings()
    bucket = settings.copilot_upload_bucket
    key_id = settings.copilot_upload_access_key_id
    secret = settings.copilot_upload_secret_access_key
    if not bucket or not key_id or not secret:
        raise UploadsNotConfiguredError("the Pip uploads bucket is not configured")
    endpoint = settings.object_store_endpoint
    region = os.environ.get("AWS_REGION", "auto")
    fingerprint = hashlib.sha256(
        "\x00".join((endpoint, region, bucket, key_id, secret)).encode()
    ).hexdigest()

    global _cached_upload_client
    cached = _cached_upload_client
    if cached is not None and cached[0] == fingerprint:
        return cached[1], bucket
    with _upload_client_lock:
        cached = _cached_upload_client
        if cached is not None and cached[0] == fingerprint:
            return cached[1], bucket
        client = boto3.Session(aws_access_key_id=key_id, aws_secret_access_key=secret).client(
            "s3",
            endpoint_url=endpoint,
            region_name=region,
            config=_store_config(),
        )
        _cached_upload_client = (fingerprint, client)
        return client, bucket


def copilot_upload_key(*, scope: str, owner_id: UUID, upload_id: UUID, nonce: str) -> str:
    """`copilot-uploads/{scope}/{owner}/{upload}-{nonce}` — no filename, no extension.

    `scope` is the tenant id on the client realm and `platform` on the admin one, so an
    account erasure removes the account's files with one prefix listing, and each person's
    files sit under their own segment. `nonce` is random, so the key cannot be derived
    from the upload id.
    """
    return f"{COPILOT_UPLOAD_PREFIX}/{scope}/{owner_id}/{upload_id}-{nonce}"


def copilot_upload_scope_prefix(scope: str) -> str:
    """Every Pip upload of one account (or of the platform realm)."""
    return f"{COPILOT_UPLOAD_PREFIX}/{scope}/"


#: One multipart part. S3 requires every part but the last to be at least 5 MiB; 8 MiB keeps
#: a 20 MB file to three parts and bounds what one upload holds in memory to one part plus
#: the chunk being read.
UPLOAD_PART_BYTES = 8 * 1024 * 1024


class UploadWriter:
    """Stream one upload into the uploads bucket with bounded memory and no local disk.

    Bytes are buffered until a part's worth has arrived; a body that ends before the first
    part is complete becomes ONE `PutObject`, anything longer an S3 multipart upload. The
    caller counts and checks the bytes as they arrive and calls `abort` the moment one is
    wrong; an aborted multipart upload is aborted at the store (its parts are discarded),
    and a crash that leaves one behind is cleared by the bucket's
    `AbortIncompleteMultipartUpload` rule. Nothing here looks at what the bytes are.
    """

    def __init__(self, key: str, *, content_type: str) -> None:
        self.key = key
        self.content_type = content_type
        self.size = 0
        self._buffer = bytearray()
        self._multipart_id: str | None = None
        self._parts: list[dict[str, Any]] = []

    async def write(self, chunk: bytes) -> None:
        self._buffer += chunk
        self.size += len(chunk)
        while len(self._buffer) >= UPLOAD_PART_BYTES:
            part = bytes(self._buffer[:UPLOAD_PART_BYTES])
            del self._buffer[:UPLOAD_PART_BYTES]
            await self._send_part(part)

    async def _send_part(self, data: bytes) -> None:
        def _send() -> None:
            client, bucket = _upload_client()
            if self._multipart_id is None:
                created = client.create_multipart_upload(
                    Bucket=bucket, Key=self.key, ContentType=self.content_type
                )
                self._multipart_id = str(created["UploadId"])
            number = len(self._parts) + 1
            sent = client.upload_part(
                Bucket=bucket,
                Key=self.key,
                UploadId=self._multipart_id,
                PartNumber=number,
                Body=data,
            )
            self._parts.append({"ETag": sent["ETag"], "PartNumber": number})

        await self._call(_send)

    async def finish(self) -> int:
        """Store what was written. Returns its size."""
        remainder = bytes(self._buffer)
        self._buffer = bytearray()
        if self._multipart_id is None:

            def _put() -> None:
                client, bucket = _upload_client()
                client.put_object(
                    Bucket=bucket, Key=self.key, Body=remainder, ContentType=self.content_type
                )

            await self._call(_put)
            return self.size
        if remainder:
            await self._send_part(remainder)

        def _complete() -> None:
            client, bucket = _upload_client()
            client.complete_multipart_upload(
                Bucket=bucket,
                Key=self.key,
                UploadId=self._multipart_id,
                MultipartUpload={"Parts": self._parts},
            )

        await self._call(_complete)
        return self.size

    async def abort(self) -> None:
        """Discard everything written. Never raises: it runs on a path that is already
        refusing, and a leftover multipart upload is the bucket rule's to clear."""
        self._buffer = bytearray()
        if self._multipart_id is None:
            return

        def _abort() -> None:
            client, bucket = _upload_client()
            client.abort_multipart_upload(Bucket=bucket, Key=self.key, UploadId=self._multipart_id)

        try:
            await self._call(_abort)
        except StorageUnavailableError:
            log.warning("upload_abort_failed")

    @staticmethod
    async def _call(work: Callable[[], None]) -> None:
        try:
            await _in_thread(work, deadline_s=STORE_CALL_DEADLINE_S)
        except (BotoCoreError, ClientError, UploadsNotConfiguredError) as exc:
            raise StorageUnavailableError(f"upload write failed: {type(exc).__name__}") from exc


#: How much of a download is read from the store per step while it streams to its owner.
DOWNLOAD_CHUNK_BYTES = 256 * 1024


async def upload_chunks(key: str) -> AsyncIterator[bytes] | None:
    """One upload, streamed from the store in chunks for its owner, or None when it is
    gone. RAISES `StorageUnavailableError` when the store did not answer."""

    def _open() -> Any:
        client, bucket = _upload_client()
        try:
            return client.get_object(Bucket=bucket, Key=key)["Body"]
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code")) in _ABSENT_CODES:
                return None
            raise

    try:
        body = await _in_thread(_open, deadline_s=STORE_CALL_DEADLINE_S)
    except (BotoCoreError, ClientError, UploadsNotConfiguredError) as exc:
        raise StorageUnavailableError(f"upload read failed: {type(exc).__name__}") from exc
    if body is None:
        return None

    async def _stream() -> AsyncIterator[bytes]:
        try:
            while True:
                # A deadline per chunk, not per download: a large file on a slow phone is
                # a long download, and only a store that stops answering should end it.
                chunk: bytes = await _in_thread(
                    lambda: body.read(DOWNLOAD_CHUNK_BYTES), deadline_s=STORE_CALL_DEADLINE_S
                )
                if not chunk:
                    return
                yield chunk
        finally:
            await _in_thread(body.close, deadline_s=STORE_CALL_DEADLINE_S)

    return _stream()


async def upload_read(key: str, *, max_bytes: int, head_only: bool = False) -> bytes | None:
    """Up to `max_bytes` of one upload into memory (never to disk), or None when it is gone.

    `head_only` reads the first `max_bytes` with a ranged GET (a signature, or the start of
    a long text file). Otherwise the whole object is read, and one larger than `max_bytes`
    RAISES. Bytes, not a parse.
    """

    def _get() -> bytes | None:
        client, bucket = _upload_client()
        try:
            if head_only:
                response = client.get_object(
                    Bucket=bucket, Key=key, Range=f"bytes=0-{max_bytes - 1}"
                )
            else:
                response = client.get_object(Bucket=bucket, Key=key)
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code")) in _ABSENT_CODES:
                return None
            raise
        body: bytes = response["Body"].read(max_bytes + 1)
        if len(body) > max_bytes:
            if head_only:
                return body[:max_bytes]
            raise StorageUnavailableError("upload larger than allowed")
        return body

    try:
        return await _in_thread(_get, deadline_s=STORE_CALL_DEADLINE_S)
    except (BotoCoreError, ClientError, UploadsNotConfiguredError) as exc:
        raise StorageUnavailableError(f"upload read failed: {type(exc).__name__}") from exc


async def upload_keys_under(prefix: str) -> list[str]:
    """Every upload key under one prefix. RAISES on failure (`objects_under`'s contract)."""

    def _list() -> list[str]:
        client, bucket = _upload_client()
        found: list[str] = []
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
            found.extend(str(item["Key"]) for item in page.get("Contents", []))
        return found

    try:
        return await _in_thread(_list, deadline_s=STORE_BULK_DEADLINE_S)
    except (BotoCoreError, ClientError, UploadsNotConfiguredError) as exc:
        raise StorageUnavailableError(f"upload list failed: {type(exc).__name__}") from exc


async def delete_uploads(keys: Sequence[str]) -> int:
    """Delete uploads by key: `delete_objects`' contract, on the uploads bucket."""
    if not keys:
        return 0

    def _delete() -> None:
        client, bucket = _upload_client()
        for chunk in _chunks(keys, _DELETE_BATCH):
            response = client.delete_objects(
                Bucket=bucket, Delete={"Objects": [{"Key": key} for key in chunk], "Quiet": True}
            )
            if response.get("Errors"):
                raise StorageUnavailableError("upload delete refused")

    try:
        await _in_thread(_delete, deadline_s=STORE_BULK_DEADLINE_S)
    except (BotoCoreError, ClientError, UploadsNotConfiguredError) as exc:
        raise StorageUnavailableError(f"upload delete failed: {type(exc).__name__}") from exc
    return len(keys)


__all__ = [
    "COPILOT_UPLOAD_PREFIX",
    "DELIVERY_BODY_PREFIX",
    "DOWNLOAD_CHUNK_BYTES",
    "ENGINE_PAYLOAD_PREFIX",
    "MAX_RECORDING_BYTES",
    "MAX_RETAINED_BODY_BYTES",
    "PRESIGN_TTL_S",
    "RECORDING_FETCH_DEADLINE_S",
    "RECORDING_REDIRECT_LIMIT",
    "RECORDING_RETRY_DEFER_S",
    "RECORDING_UPLOAD_DEADLINE_S",
    "UPLOAD_PART_BYTES",
    "RecordingLeg",
    "StorageUnavailableError",
    "UploadWriter",
    "UploadsNotConfiguredError",
    "archive_payload",
    "build_delivery_body_document",
    "copilot_upload_key",
    "copilot_upload_scope_prefix",
    "copy_recording",
    "delete_objects",
    "delete_uploads",
    "delivery_body_key",
    "delivery_body_subject_prefix",
    "keys_under",
    "object_exists",
    "payload_call_prefix",
    "payload_key",
    "presigned_url",
    "read_delivery_body",
    "recording_key",
    "seen_recording",
    "sniff_audio_content_type",
    "store_delivery_body",
    "transfer_recording_key",
    "upload_chunks",
    "upload_keys_under",
    "upload_read",
    "uploads_configured",
]
